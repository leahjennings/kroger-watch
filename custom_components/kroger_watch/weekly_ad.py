"""Weekly ad deals (for example "Buy 3 Get 2 FREE" on soda 12 packs).

Kroger's product API only has one sale price per item, so multi-buy deals never
show up there. Kroger's weekly ad is published through Flipp, so this searches
Flipp's weekly-ad data for your ZIP code and keeps Kroger items whose deal text
matches. Flipp's endpoint is unofficial and undocumented, so everything here is
defensive: unknown fields are ignored and failures never affect price watching.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    DEFAULT_AD_FILTER,
    DEFAULT_AD_TERMS,
    DEFAULT_ZIP,
    DOMAIN,
    EVENT_AD_DEAL,
    OPT_AD_ENABLED,
    OPT_AD_FILTER,
    OPT_AD_TERMS,
    OPT_AD_ZIP,
)
from .storage import KrogerStorage

_LOGGER = logging.getLogger(__name__)

FLIPP_SEARCH = "https://backflipp.wishabi.com/flipp/items/search"
AD_INTERVAL = timedelta(hours=8)
TIMEOUT = aiohttp.ClientTimeout(total=30)
HEADERS = {
    "Accept": "application/json",
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
    ),
}

# "Buy 3 Get 2 FREE", "buy 2, get 3 free", "B2G2", "Buy 2 get 1"
MULTI_BUY_RE = re.compile(
    r"\b(?:buy\s*(\d+)\s*,?\s*get\s*(\d+)(?:\s*free)?|b(\d+)\s*g(\d+))\b",
    re.IGNORECASE,
)
TEXT_FIELDS = (
    "name",
    "sale_story",
    "pre_price_text",
    "post_price_text",
    "description",
    "disclaimer_text",
)


def split_terms(value: str) -> list[str]:
    """'coca-cola, pepsi' -> ['coca-cola', 'pepsi']."""
    return [t.strip() for t in value.split(",") if t.strip()]


@dataclass(frozen=True)
class AdItem:
    """One Kroger item from the weekly ad."""

    item_id: str
    name: str
    deal_text: str
    buy: int | None
    get: int | None
    price: float | None
    price_text: str
    valid_from: str | None
    valid_to: str | None
    image_url: str | None
    all_text: str

    @property
    def is_multi_buy(self) -> bool:
        return self.buy is not None

    @property
    def deal(self) -> str:
        """Short deal label, e.g. 'Buy 3 Get 2 FREE'."""
        if self.is_multi_buy:
            return f"Buy {self.buy} Get {self.get} FREE"
        return self.deal_text or self.price_text

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.item_id,
            "name": self.name,
            "deal": self.deal,
            "deal_text": self.deal_text,
            "price": self.price,
            "price_text": self.price_text,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "image_url": self.image_url,
        }

    @classmethod
    def from_flipp(cls, raw: dict[str, Any]) -> AdItem:
        texts = {f: str(raw.get(f) or "").strip() for f in TEXT_FIELDS}
        all_text = " | ".join(t for t in texts.values() if t)
        match = MULTI_BUY_RE.search(all_text)
        buy = get = None
        if match:
            buy = int(match.group(1) or match.group(3))
            get = int(match.group(2) or match.group(4))
        price = raw.get("current_price")
        try:
            price = float(price) if price not in (None, "") else None
        except (TypeError, ValueError):
            price = None
        price_text = " ".join(
            t for t in (texts["pre_price_text"], f"${price:.2f}" if price else "", texts["post_price_text"]) if t
        )
        deal_text = texts["sale_story"] or (match.group(0) if match else "")
        item_id = str(
            raw.get("flyer_item_id") or raw.get("id") or f"{texts['name']}|{raw.get('valid_to')}"
        )
        return cls(
            item_id=item_id,
            name=texts["name"],
            deal_text=deal_text,
            buy=buy,
            get=get,
            price=price,
            price_text=price_text,
            valid_from=raw.get("valid_from"),
            valid_to=raw.get("valid_to"),
            image_url=raw.get("clean_image_url") or raw.get("clipping_image_url"),
            all_text=all_text,
        )


def _is_kroger(raw: dict[str, Any]) -> bool:
    merchant = str(raw.get("merchant_name") or raw.get("merchant") or "")
    return "kroger" in merchant.lower()


def _flipp_items(body: Any) -> list[dict[str, Any]]:
    if not isinstance(body, dict):
        return []
    items = body.get("items")
    if isinstance(items, list):
        return [i for i in items if isinstance(i, dict)]
    return []


async def async_search_flipp(
    session: aiohttp.ClientSession, zip_code: str, term: str
) -> list[AdItem]:
    """Kroger weekly-ad items matching one search term."""
    params = {"locale": "en-us", "postal_code": zip_code, "q": term}
    async with session.get(FLIPP_SEARCH, params=params, headers=HEADERS, timeout=TIMEOUT) as resp:
        if resp.status >= 400:
            raise UpdateFailed(f"Weekly ad search returned {resp.status}")
        body = await resp.json(content_type=None)
    return [AdItem.from_flipp(raw) for raw in _flipp_items(body) if _is_kroger(raw)]


def matches_filter(item: AdItem, filters: list[str]) -> bool:
    """True if any filter word/phrase appears in the item's text (or no filters)."""
    if not filters:
        return True
    text = item.all_text.lower().replace("-", " ")
    return any(f.lower().replace("-", " ") in text for f in filters)


class WeeklyAdCoordinator(DataUpdateCoordinator[list[AdItem]]):
    """Checks the weekly ad a few times a day."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, storage: KrogerStorage) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_weekly_ad",
            update_interval=AD_INTERVAL,
        )
        self.storage = storage
        self.kroger_items_seen = 0

    @property
    def enabled(self) -> bool:
        return self.config_entry.options.get(OPT_AD_ENABLED, True)

    @property
    def zip_code(self) -> str:
        return self.config_entry.options.get(OPT_AD_ZIP, DEFAULT_ZIP)

    @property
    def terms(self) -> list[str]:
        return split_terms(self.config_entry.options.get(OPT_AD_TERMS, DEFAULT_AD_TERMS))

    @property
    def filters(self) -> list[str]:
        return split_terms(self.config_entry.options.get(OPT_AD_FILTER, DEFAULT_AD_FILTER))

    async def async_search(self, terms: list[str]) -> list[AdItem]:
        """All Kroger weekly-ad items for these terms, de-duplicated."""
        session = async_get_clientsession(self.hass)
        found: dict[str, AdItem] = {}
        failures = 0
        for term in terms:
            try:
                for item in await async_search_flipp(session, self.zip_code, term):
                    found.setdefault(item.item_id, item)
            except (aiohttp.ClientError, TimeoutError, ValueError, UpdateFailed) as err:
                failures += 1
                _LOGGER.debug("Weekly ad search for %s failed: %s", term, err)
        if terms and failures == len(terms):
            raise UpdateFailed("Could not reach the weekly ad")
        return list(found.values())

    async def _async_update_data(self) -> list[AdItem]:
        if not self.enabled:
            return []
        items = await self.async_search(self.terms)
        self.kroger_items_seen = len(items)
        deals = [i for i in items if i.is_multi_buy and matches_filter(i, self.filters)]
        deals.sort(key=lambda d: d.name.lower())
        self._fire_new(deals)
        return deals

    def _fire_new(self, deals: list[AdItem]) -> None:
        seen = self.storage.seen_ad_deals
        now = dt_util.utcnow()
        # Forget deals whose ad has ended.
        for key, valid_to in list(seen.items()):
            end = dt_util.parse_datetime(valid_to or "")
            if end is not None and end < now - timedelta(days=1):
                del seen[key]
        for deal in deals:
            if deal.item_id in seen:
                continue
            seen[deal.item_id] = deal.valid_to or (now + timedelta(days=7)).isoformat()
            self.hass.bus.async_fire(EVENT_AD_DEAL, deal.as_dict())
        self.storage.async_schedule_save()
