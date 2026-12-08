"""Small async client for the Kroger public API."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any

import aiohttp

from .const import API_BASE, OUT_OF_STOCK

_LOGGER = logging.getLogger(__name__)

BATCH_SIZE = 50
TIMEOUT = aiohttp.ClientTimeout(total=30)

TokenGetter = Callable[[], Awaitable[str]]


class KrogerApiError(Exception):
    """Kroger API returned an error or could not be reached."""


class KrogerAuthError(KrogerApiError):
    """The Kroger login is no longer valid."""


def _float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


@dataclass(frozen=True)
class Product:
    """A product as priced at one store."""

    product_id: str
    upc: str
    description: str
    brand: str | None
    size: str | None
    regular_price: float | None
    promo_price: float | None
    stock_level: str | None
    delivery: bool
    curbside: bool
    in_store: bool
    image_url: str | None
    page_path: str | None
    # The per-item "delivery" flag as Kroger reported it. `delivery` above is
    # replaced by the filter.fulfillment=dth answer when that check succeeds.
    delivery_flag: bool = False
    delivery_source: str = "flag"
    # (name, level) pairs from Kroger, e.g. ("Milk and its derivatives", "Contains")
    allergens: tuple[tuple[str, str], ...] = ()
    allergens_text: str | None = None

    @property
    def has_allergen_data(self) -> bool:
        return bool(self.allergens or self.allergens_text)

    def contained_allergens(self) -> list[str]:
        """Lowercased text of everything Kroger says the product *contains*."""
        # Only "Contains" (or no level given). Not "May contain",
        # "Does not contain" or "Free from".
        found = [
            name.lower()
            for name, level in self.allergens
            if not level.strip() or level.strip().lower().startswith("contain")
        ]
        if self.allergens_text:
            # "Contains: Milk, Wheat." (ignore "may contain" sentences)
            for sentence in re.split(r"[.;]", self.allergens_text):
                lower = sentence.lower().strip()
                if lower.startswith("contains"):
                    found.append(lower)
        return found

    @property
    def on_sale(self) -> bool:
        """True when Kroger reports a promo price below the regular price."""
        return (
            self.regular_price is not None
            and self.promo_price is not None
            and self.promo_price < self.regular_price
        )

    @property
    def current_price(self) -> float | None:
        """Price you would pay right now."""
        return self.promo_price if self.on_sale else self.regular_price

    @property
    def savings(self) -> float | None:
        """Dollars off the regular price."""
        if not self.on_sale:
            return None
        return round(self.regular_price - self.promo_price, 2)  # type: ignore[operator]

    @property
    def in_stock(self) -> bool:
        """Store shelf stock (what pickup and in-store use).

        False only when Kroger says the item is temporarily out of stock at
        the store. Kroger Delivery can come from elsewhere, so this does not
        decide delivery.
        """
        return self.stock_level != OUT_OF_STOCK

    @property
    def available_for_delivery(self) -> bool:
        """Kroger offers this item for delivery from this store."""
        return self.delivery

    @property
    def url(self) -> str:
        """Link to the product on kroger.com."""
        if self.page_path:
            return f"https://www.kroger.com{self.page_path.split('?')[0]}"
        return f"https://www.kroger.com/search?query={self.upc}"

    @property
    def display_name(self) -> str:
        """Description plus size, for notifications and entity names."""
        if self.size and self.size.lower() not in self.description.lower():
            return f"{self.description} ({self.size})"
        return self.description

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> Product:
        """Build from one entry of the Products API 'data' list."""
        items = raw.get("items") or [{}]
        item = items[0] or {}
        price = item.get("price") or {}
        fulfillment = item.get("fulfillment") or {}
        inventory = item.get("inventory") or {}

        image_url = None
        for image in raw.get("images") or []:
            if image.get("perspective") == "front" or image_url is None:
                sizes = {s.get("size"): s.get("url") for s in image.get("sizes") or []}
                image_url = sizes.get("medium") or sizes.get("large") or next(
                    iter(sizes.values()), None
                )
                if image.get("perspective") == "front":
                    break

        allergens: list[tuple[str, str]] = []
        for entry in raw.get("allergens") or []:
            if isinstance(entry, dict):
                name = str(entry.get("name") or "").strip()
                level = str(
                    entry.get("levelOfContainmentName") or entry.get("levelOfContainment") or ""
                ).strip()
                if name:
                    allergens.append((name, level))
            elif isinstance(entry, str) and entry.strip():
                allergens.append((entry.strip(), "Contains"))

        product_id = str(raw.get("productId") or raw.get("upc") or "")
        return cls(
            product_id=product_id,
            upc=str(raw.get("upc") or product_id),
            description=str(raw.get("description") or product_id),
            brand=raw.get("brand"),
            size=item.get("size"),
            regular_price=_float(price.get("regular")),
            promo_price=_float(price.get("promo")),
            stock_level=inventory.get("stockLevel"),
            delivery=bool(fulfillment.get("delivery")),
            delivery_flag=bool(fulfillment.get("delivery")),
            curbside=bool(fulfillment.get("curbside")),
            in_store=bool(fulfillment.get("instore")),
            image_url=image_url,
            page_path=raw.get("productPageURI"),
            allergens=tuple(allergens),
            allergens_text=raw.get("allergensDescription") or None,
        )

    def as_dict(self) -> dict[str, Any]:
        """Plain dict for service responses."""
        return {
            "product_id": self.product_id,
            "name": self.display_name,
            "brand": self.brand,
            "regular_price": self.regular_price,
            "promo_price": self.promo_price if self.on_sale else None,
            "on_sale": self.on_sale,
            "stock_level": self.stock_level,
            "delivery": self.delivery,
            "delivery_flag": self.delivery_flag,
            "curbside": self.curbside,
            "url": self.url,
        }


@dataclass(frozen=True)
class Location:
    """A Kroger store."""

    location_id: str
    name: str
    address: str
    city: str
    state: str
    zip_code: str

    @property
    def label(self) -> str:
        """Readable label for the store picker."""
        return f"{self.name}, {self.address}, {self.city} ({self.location_id})"

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> Location:
        """Build from one entry of the Locations API 'data' list."""
        address = raw.get("address") or {}
        return cls(
            location_id=str(raw.get("locationId")),
            name=str(raw.get("name") or raw.get("chain") or "Kroger"),
            address=str(address.get("addressLine1") or ""),
            city=str(address.get("city") or ""),
            state=str(address.get("state") or ""),
            zip_code=str(address.get("zipCode") or ""),
        )


def _with_dth(product: Product, deliverable: set[str]) -> Product:
    return replace(
        product, delivery=product.product_id in deliverable, delivery_source="dth"
    )


def pick_best_match(products: list[Product]) -> Product | None:
    """Kroger ranks search results; prefer the first one actually sold here."""
    for product in products:
        if product.regular_price is not None:
            return product
    return products[0] if products else None


class KrogerApi:
    """Calls the Kroger API with the signed-in user's token."""

    def __init__(self, session: aiohttp.ClientSession, token_getter: TokenGetter) -> None:
        self._session = session
        self._token_getter = token_getter

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
    ) -> Any:
        token = await self._token_getter()
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        try:
            async with self._session.request(
                method,
                f"{API_BASE}{path}",
                params=params,
                json=json_body,
                headers=headers,
                timeout=TIMEOUT,
            ) as resp:
                if resp.status == 401:
                    raise KrogerAuthError("Kroger rejected the login token")
                if resp.status >= 400:
                    body = await resp.text()
                    raise KrogerApiError(f"Kroger API {resp.status} on {path}: {body[:300]}")
                if resp.status == 204:
                    return None
                body = await resp.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise KrogerApiError(f"Could not reach Kroger: {err}") from err
        if not body.strip():
            return None
        try:
            return json.loads(body)
        except ValueError as err:
            raise KrogerApiError(f"Kroger returned invalid JSON on {path}") from err

    async def async_get_profile_id(self) -> str:
        """Return the signed-in shopper's profile ID."""
        data = await self._request("GET", "/identity/profile")
        return str(data["data"]["id"])

    async def async_find_locations(self, zip_code: str, limit: int = 15) -> list[Location]:
        """Stores near a ZIP code, nearest first."""
        data = await self._request(
            "GET",
            "/locations",
            params={
                "filter.zipCode.near": zip_code,
                "filter.radiusInMiles": 15,
                "filter.limit": limit,
            },
        )
        return [Location.from_api(raw) for raw in (data or {}).get("data", [])]

    async def async_search_products(
        self, term: str, location_id: str, limit: int = 10
    ) -> list[Product]:
        """Search the catalog with prices for one store."""
        words = term.split()
        term = " ".join(words[:8])  # Kroger caps search terms at 8 words.
        data = await self._request(
            "GET",
            "/products",
            params={
                "filter.term": term,
                "filter.locationId": location_id,
                "filter.limit": limit,
            },
        )
        products = [Product.from_api(raw) for raw in (data or {}).get("data", [])]
        try:
            dth = await self._request(
                "GET",
                "/products",
                params={
                    "filter.term": term,
                    "filter.locationId": location_id,
                    "filter.fulfillment": "dth",
                    "filter.limit": 50,
                },
            )
        except KrogerAuthError:
            raise
        except KrogerApiError as err:
            _LOGGER.debug("Delivery-to-home search failed: %s", err)
            return products
        deliverable = {str(raw.get("productId")) for raw in (dth or {}).get("data", [])}
        return [_with_dth(p, deliverable) for p in products]

    async def async_get_products(
        self, product_ids: Iterable[str], location_id: str
    ) -> dict[str, Product]:
        """Look up specific products, batching where Kroger allows it."""
        ids = list(dict.fromkeys(product_ids))
        result: dict[str, Product] = {}
        for start in range(0, len(ids), BATCH_SIZE):
            chunk = ids[start : start + BATCH_SIZE]
            try:
                data = await self._request(
                    "GET",
                    "/products",
                    params={
                        "filter.productId": ",".join(chunk),
                        "filter.locationId": location_id,
                        "filter.limit": len(chunk),
                    },
                )
                for raw in (data or {}).get("data", []):
                    product = Product.from_api(raw)
                    result[product.product_id] = product
            except KrogerAuthError:
                raise
            except KrogerApiError as err:
                _LOGGER.debug("Batch lookup failed (%s), falling back to one at a time", err)
            missing = [pid for pid in chunk if pid not in result]
            for pid in missing:
                try:
                    data = await self._request(
                        "GET", f"/products/{pid}", params={"filter.locationId": location_id}
                    )
                except KrogerAuthError:
                    raise
                except KrogerApiError as err:
                    _LOGGER.warning("Could not look up Kroger product %s: %s", pid, err)
                    continue
                if data and data.get("data"):
                    product = Product.from_api(data["data"])
                    result[pid] = product
        deliverable = await self._async_deliverable_ids(list(result), location_id)
        if not deliverable and any(p.delivery_flag for p in result.values()):
            # An empty answer while the flags say otherwise looks like the
            # filter isn't applied to product lookups; trust the flags.
            deliverable = None
        if deliverable is not None:
            result = {pid: _with_dth(p, deliverable) for pid, p in result.items()}
        return result

    async def _async_deliverable_ids(
        self, product_ids: list[str], location_id: str
    ) -> set[str] | None:
        """Which products Kroger returns when asked for delivery to home only.

        Uses filter.fulfillment=dth, which can disagree with the per-item
        delivery flag (the Kroger app's Kroger Delivery). None if the check
        failed, so callers fall back to the flag.
        """
        deliverable: set[str] = set()
        for start in range(0, len(product_ids), BATCH_SIZE):
            chunk = product_ids[start : start + BATCH_SIZE]
            try:
                data = await self._request(
                    "GET",
                    "/products",
                    params={
                        "filter.productId": ",".join(chunk),
                        "filter.locationId": location_id,
                        "filter.fulfillment": "dth",
                        "filter.limit": len(chunk),
                    },
                )
            except KrogerAuthError:
                raise
            except KrogerApiError as err:
                _LOGGER.debug("Delivery-to-home check failed: %s", err)
                return None
            deliverable.update(
                str(raw.get("productId")) for raw in (data or {}).get("data", [])
            )
        return deliverable

    async def async_add_to_cart(
        self, items: list[tuple[str, int]], modality: str | None = None
    ) -> None:
        """Add (upc, quantity) pairs to the shopper's Kroger cart."""
        payload = []
        for upc, quantity in items:
            entry: dict[str, Any] = {"upc": upc, "quantity": quantity}
            if modality:
                entry["modality"] = modality
            payload.append(entry)
        await self._request("PUT", "/cart/add", json_body={"items": payload})
