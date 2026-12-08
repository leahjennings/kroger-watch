"""'Watch an item' text box for the dashboard."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.text import TextEntity, TextMode
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import KrogerCoordinator
from .entity import KrogerEntity

if TYPE_CHECKING:
    from . import KrogerConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KrogerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the text box."""
    async_add_entities([KrogerWatchText(entry.runtime_data.coordinator)])


def watch_status(coordinator: KrogerCoordinator, uid: str | None) -> str | None:
    """One line describing what happened to the last item typed in."""
    item = next((i for i in coordinator.storage.watchlist if i["uid"] == uid), None)
    if item is None:
        return None
    if item.get("product_id"):
        name = item.get("matched_name") or item["product_id"]
        warning = coordinator.allergen_warning(
            (coordinator.data or {}).get(item["product_id"])
        )
        suffix = f" {warning}." if warning else ""
        if item.get("matched_term"):
            return (
                f'Now watching "{item["summary"]}": closest match was {name} '
                f'(searched "{item["matched_term"]}"). Not right? Edit it in the '
                f"Kroger Watchlist list.{suffix}"
            )
        return f'Now watching "{item["summary"]}": matched {name}.{suffix}'
    if item.get("no_match"):
        return (
            f'No Kroger match for "{item["summary"]}", even with fewer words. Try '
            "different wording, or edit it in the Kroger Watchlist list."
        )
    return f'Looking for "{item["summary"]}"...'


class KrogerWatchText(KrogerEntity, TextEntity):
    """Type a product here to start watching it. The box clears itself."""

    _attr_name = "Watch an item"
    _attr_icon = "mdi:cart-plus"
    _attr_mode = TextMode.TEXT
    _attr_native_min = 0
    _attr_native_max = 120
    _attr_native_value = ""

    def __init__(self, coordinator: KrogerCoordinator) -> None:
        super().__init__(coordinator, "watch_text")
        self._last_uid: str | None = None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        unmatched = [
            i["summary"]
            for i in self.coordinator.storage.watchlist
            if i.get("status") == "needs_action" and not i.get("product_id")
        ]
        return {
            "status": watch_status(self.coordinator, self._last_uid),
            "unmatched": unmatched,
        }

    async def async_set_value(self, value: str) -> None:
        value = value.strip()
        if not value:
            self._attr_native_value = ""
            self.async_write_ha_state()
            return
        # Show what was typed while matching, then clear. The change from the
        # typed text back to empty is what makes the app empty the box.
        self._last_uid = self.coordinator.add_watch(value)["uid"]
        self._attr_native_value = value
        self.async_write_ha_state()
        await self.coordinator.async_refresh()
        self._attr_native_value = ""
        self.async_write_ha_state()
