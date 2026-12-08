"""Persistent state for Kroger Watch (watchlist, purchase log, alert history)."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STORAGE_VERSION = 1
SAVE_DELAY = 5


class KrogerStorage:
    """Everything the integration needs to remember between restarts."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}"
        )
        # Watchlist items: uid, summary, status, product_id, matched_name, matched_for
        self.watchlist: list[dict[str, Any]] = []
        # Purchases made through HA: product_id, name, quantity, ts (ISO)
        self.purchases: list[dict[str, Any]] = []
        # Auto list: product_id, name, count
        self.frequent: list[dict[str, Any]] = []
        self.excluded: list[str] = []
        # Last alert state per product: on_sale, promo, available
        self.last_state: dict[str, dict[str, Any]] = {}
        self.frequent_built: str | None = None
        # Weekly ad deals already announced: item id -> valid_to (ISO)
        self.seen_ad_deals: dict[str, str] = {}

    async def async_load(self) -> None:
        """Load from disk."""
        data = await self._store.async_load() or {}
        self.watchlist = data.get("watchlist", [])
        self.purchases = data.get("purchases", [])
        self.frequent = data.get("frequent", [])
        self.excluded = data.get("excluded", [])
        self.last_state = data.get("last_state", {})
        self.frequent_built = data.get("frequent_built")
        self.seen_ad_deals = data.get("seen_ad_deals", {})

    def _data(self) -> dict[str, Any]:
        return {
            "watchlist": self.watchlist,
            "purchases": self.purchases,
            "frequent": self.frequent,
            "excluded": self.excluded,
            "last_state": self.last_state,
            "frequent_built": self.frequent_built,
            "seen_ad_deals": self.seen_ad_deals,
        }

    def async_schedule_save(self) -> None:
        """Save soon, batching rapid changes."""
        self._store.async_delay_save(self._data, SAVE_DELAY)

    async def async_save(self) -> None:
        """Save now."""
        await self._store.async_save(self._data())

    async def async_remove(self) -> None:
        """Delete the file when the integration is removed."""
        await self._store.async_remove()
