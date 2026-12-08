"""Polling, matching, alerting and the 'frequently bought' list."""

from __future__ import annotations

import logging
import re
from collections import Counter
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .allergens import allergen_warning, parse_watch_list
from .api import (
    KrogerApi,
    KrogerApiError,
    KrogerAuthError,
    Product,
    pick_best_match,
    with_delivery_from,
)
from .const import (
    CONF_LOCATION_ID,
    CONF_LOCATION_NAME,
    DEFAULT_FREQUENT_COUNT,
    DEFAULT_FREQUENT_DAYS,
    DEFAULT_FREQUENT_MIN,
    DEFAULT_SCAN_HOURS,
    DOMAIN,
    EVENT_AVAILABLE,
    EVENT_SALE,
    OPT_ALLERGENS,
    OPT_DELIVERY_LOCATION,
    OPT_FREQUENT_COUNT,
    OPT_FREQUENT_DAYS,
    OPT_FREQUENT_MIN,
    OPT_SCAN_HOURS,
    SOURCE_FREQUENT,
    SOURCE_WATCHLIST,
)
from .storage import KrogerStorage

_LOGGER = logging.getLogger(__name__)

PRODUCT_ID_RE = re.compile(r"\b(\d{13})\b")
PURCHASE_LOG_DAYS = 365
NO_MATCH_RETRY = timedelta(hours=24)
MAX_SEARCHES_PER_ITEM = 8

# Words Kroger's search trips over; sizes are better left to the matched product.
FILLER_WORDS = {
    "a", "an", "and", "&", "or", "of", "the", "with", "for",
    "pk", "pks", "pack", "packs", "ct", "count", "oz", "fl", "lb", "lbs",
    "can", "cans", "bottle", "bottles", "box", "bag",
}
SIZE_RE = re.compile(r"^\d+(\.\d+)?(pk|ct|oz|lb|lbs|l|ml|g)?$")


def search_candidates(text: str) -> list[str]:
    """Search terms to try, most specific first.

    1. exactly what was typed
    2. without filler words and sizes ("and", "12 pk", "oz")
    3. dropping one word at a time, starting from the end (never the first
       word, which is usually the brand)
    4. shorter and shorter, keeping the first two words at least
    """
    words = text.split()
    cleaned = [
        w
        for w in words
        if w.lower().strip(",.()") not in FILLER_WORDS
        and not SIZE_RE.match(w.lower().strip(",.()"))
    ] or words
    candidates = [text, " ".join(cleaned)]
    if len(cleaned) >= 3:
        for i in range(len(cleaned) - 1, 0, -1):
            candidates.append(" ".join(cleaned[:i] + cleaned[i + 1 :]))
    for n in range(len(cleaned) - 1, 1, -1):
        candidates.append(" ".join(cleaned[:n]))

    seen: set[str] = set()
    unique = []
    for term in candidates:
        key = term.lower()
        if len(term) >= 3 and key not in seen:
            seen.add(key)
            unique.append(term)
    return unique[:MAX_SEARCHES_PER_ITEM]


def find_product_id(text: str | None) -> str | None:
    """Pull a 13-digit Kroger product ID / UPC out of free text."""
    if not text:
        return None
    match = PRODUCT_ID_RE.search(text)
    return match.group(1) if match else None


class KrogerCoordinator(DataUpdateCoordinator[dict[str, Product]]):
    """Fetches prices for every watched product at the chosen store."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: KrogerApi,
        storage: KrogerStorage,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                hours=entry.options.get(OPT_SCAN_HOURS, DEFAULT_SCAN_HOURS)
            ),
        )
        self.api = api
        self.storage = storage
        # product_id -> {"watchlist", "frequent"}
        self.sources: dict[str, set[str]] = {}

    @property
    def location_id(self) -> str:
        """Store whose prices we watch."""
        return self.config_entry.data[CONF_LOCATION_ID]

    @property
    def delivery_location_id(self) -> str | None:
        """Where Kroger Delivery availability is checked, if not the store."""
        value = (self.config_entry.options.get(OPT_DELIVERY_LOCATION) or "").strip()
        return value if value and value != self.location_id else None

    @property
    def allergen_watch(self) -> list[str]:
        """Allergens to warn about (from options)."""
        return parse_watch_list(self.config_entry.options.get(OPT_ALLERGENS))

    def allergen_warning(self, product: Product | None) -> str | None:
        """Warning text for a product, or None."""
        return allergen_warning(product, self.allergen_watch) if product else None

    @property
    def location_name(self) -> str:
        """Store label."""
        return self.config_entry.data.get(CONF_LOCATION_NAME, self.location_id)

    # ----- watched set -------------------------------------------------

    def _compute_sources(self) -> dict[str, set[str]]:
        sources: dict[str, set[str]] = {}
        for item in self.storage.watchlist:
            if item.get("status") == "needs_action" and item.get("product_id"):
                sources.setdefault(item["product_id"], set()).add(SOURCE_WATCHLIST)
        for item in self.storage.frequent:
            pid = item["product_id"]
            if pid not in self.storage.excluded:
                sources.setdefault(pid, set()).add(SOURCE_FREQUENT)
        return sources

    async def _async_resolve_watchlist(self) -> None:
        """Match watchlist text to Kroger products (once per wording)."""
        for item in self.storage.watchlist:
            if item.get("status") != "needs_action":
                continue
            summary = item["summary"]
            if item.get("product_id") and item.get("matched_for") == summary:
                continue
            explicit = find_product_id(summary)
            if explicit:
                item.update(
                    product_id=explicit,
                    matched_for=summary,
                    matched_name=None,
                    matched_term=None,
                    no_match=False,
                )
                continue
            # Don't re-search a wording that found nothing more than once a day.
            if item.get("no_match") and item.get("matched_for") == summary:
                tried = dt_util.parse_datetime(item.get("no_match_at") or "")
                if tried and dt_util.utcnow() - tried < NO_MATCH_RETRY:
                    continue

            best = None
            matched_term = None
            for term in search_candidates(summary):
                best = pick_best_match(
                    await self.api.async_search_products(term, self.location_id)
                )
                if best is not None:
                    matched_term = term
                    break

            if best is None:
                item.update(
                    product_id=None,
                    matched_name=None,
                    matched_term=None,
                    matched_for=summary,
                    no_match=True,
                    no_match_at=dt_util.utcnow().isoformat(),
                )
            else:
                item.update(
                    product_id=best.product_id,
                    matched_name=best.display_name,
                    matched_term=None if matched_term == summary else matched_term,
                    matched_for=summary,
                    no_match=False,
                )
            self.storage.async_schedule_save()

    async def _async_update_data(self) -> dict[str, Product]:
        try:
            await self._async_resolve_watchlist()
            sources = self._compute_sources()
            products = (
                await self.api.async_get_products(sources, self.location_id)
                if sources
                else {}
            )
            if products and (delivery_loc := self.delivery_location_id):
                at_delivery = await self.api.async_get_products_one_by_one(
                    products, delivery_loc
                )
                products = {
                    pid: with_delivery_from(p, at_delivery.get(pid))
                    for pid, p in products.items()
                }
        except KrogerAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except KrogerApiError as err:
            raise UpdateFailed(str(err)) from err

        self.sources = sources
        for item in self.storage.watchlist:
            product = products.get(item.get("product_id") or "")
            if product:
                item["matched_name"] = product.display_name
        for item in self.storage.frequent:
            product = products.get(item["product_id"])
            if product:
                item["name"] = product.display_name

        self._fire_alerts(products)
        self.storage.async_schedule_save()
        return products

    # ----- alerts ------------------------------------------------------

    def _fire_alerts(self, products: dict[str, Product]) -> None:
        last = self.storage.last_state
        for pid, product in products.items():
            prev = last.get(pid)
            sale_price = product.promo_price if product.on_sale else None
            event_data = self._event_data(product)

            if product.on_sale:
                new_sale = prev is None or not prev.get("on_sale")
                deeper = (
                    prev is not None
                    and prev.get("promo") is not None
                    and sale_price is not None
                    and sale_price < prev["promo"] - 0.005
                )
                if new_sale or deeper:
                    self.hass.bus.async_fire(EVENT_SALE, event_data)

            if (
                prev is not None
                and product.available_for_delivery
                and not prev.get("available")
            ):
                self.hass.bus.async_fire(EVENT_AVAILABLE, event_data)

            last[pid] = {
                "on_sale": product.on_sale,
                "promo": sale_price,
                "available": product.available_for_delivery,
            }

        for pid in list(last):
            if pid not in self.sources:
                del last[pid]

    def _event_data(self, product: Product) -> dict[str, Any]:
        return {
            "product_id": product.product_id,
            "name": product.display_name,
            "regular_price": product.regular_price,
            "sale_price": product.promo_price if product.on_sale else None,
            "price": product.current_price,
            "savings": product.savings,
            "stock_level": product.stock_level,
            "delivery": product.delivery,
            "url": product.url,
            "image_url": product.image_url,
            "allergen_warning": self.allergen_warning(product),
            "lists": sorted(self.sources.get(product.product_id, set())),
            "store": self.location_name,
        }

    # ----- watchlist edits shared by the to-do list, text box and services --

    def add_watch(self, summary: str, description: str | None = None) -> dict[str, Any]:
        """Add an item to the watchlist (matched to a product on next refresh)."""
        summary = summary.strip()
        item: dict[str, Any] = {
            "uid": uuid4().hex,
            "summary": summary,
            "status": "needs_action",
            "product_id": None,
            "matched_name": None,
            "matched_for": None,
        }
        if explicit := find_product_id(description) or find_product_id(summary):
            item.update(product_id=explicit, matched_for=summary)
            if explicit in self.storage.excluded:
                self.storage.excluded.remove(explicit)
        self.storage.watchlist.append(item)
        self.storage.async_schedule_save()
        return item

    def stop_watching(self, product_id: str) -> bool:
        """Remove a product from the watchlist and the frequently bought list."""
        before = len(self.storage.watchlist)
        self.storage.watchlist = [
            i for i in self.storage.watchlist if i.get("product_id") != product_id
        ]
        removed = len(self.storage.watchlist) != before
        if any(f["product_id"] == product_id for f in self.storage.frequent):
            if product_id not in self.storage.excluded:
                self.storage.excluded.append(product_id)
            removed = True
        self.storage.async_schedule_save()
        return removed

    # ----- purchases / frequently bought -------------------------------

    def log_purchase(self, product_id: str, name: str, quantity: int = 1) -> None:
        """Record a purchase made through HA."""
        self.storage.purchases.append(
            {
                "product_id": product_id,
                "name": name,
                "quantity": quantity,
                "ts": dt_util.utcnow().isoformat(),
            }
        )
        cutoff = dt_util.utcnow() - timedelta(days=PURCHASE_LOG_DAYS)
        self.storage.purchases = [
            p
            for p in self.storage.purchases
            if (dt_util.parse_datetime(p["ts"]) or cutoff) >= cutoff
        ]
        self.storage.async_schedule_save()

    def rebuild_frequent(self) -> list[dict[str, Any]]:
        """Recompute the top purchased products from the purchase log."""
        options = self.config_entry.options
        days = options.get(OPT_FREQUENT_DAYS, DEFAULT_FREQUENT_DAYS)
        top_n = options.get(OPT_FREQUENT_COUNT, DEFAULT_FREQUENT_COUNT)
        minimum = options.get(OPT_FREQUENT_MIN, DEFAULT_FREQUENT_MIN)

        cutoff = dt_util.utcnow() - timedelta(days=days)
        counts: Counter[str] = Counter()
        names: dict[str, str] = {}
        for purchase in self.storage.purchases:
            ts = dt_util.parse_datetime(purchase["ts"])
            if ts is None or ts < cutoff:
                continue
            counts[purchase["product_id"]] += 1
            names[purchase["product_id"]] = purchase.get("name") or purchase["product_id"]

        frequent = [
            {"product_id": pid, "name": names[pid], "count": count}
            for pid, count in counts.most_common()
            if count >= minimum and pid not in self.storage.excluded
        ][:top_n]

        self.storage.frequent = frequent
        self.storage.frequent_built = dt_util.utcnow().isoformat()
        self.storage.async_schedule_save()
        return frequent

    async def async_daily_check(self, now: datetime) -> None:
        """Rebuild the frequent list monthly (the 1st, or if it is stale)."""
        built = dt_util.parse_datetime(self.storage.frequent_built or "")
        stale = built is None or dt_util.utcnow() - built > timedelta(days=31)
        if dt_util.as_local(now).day == 1 or stale:
            self.rebuild_frequent()
            await self.async_request_refresh()
