"""'Watch an item' text box for the dashboard."""

from __future__ import annotations

from typing import TYPE_CHECKING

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

    async def async_set_value(self, value: str) -> None:
        if value.strip():
            self.coordinator.add_watch(value)
            await self.coordinator.async_request_refresh()
        self._attr_native_value = ""
        self.async_write_ha_state()
