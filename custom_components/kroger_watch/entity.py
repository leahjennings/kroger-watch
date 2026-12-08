"""Shared entity base for Kroger Watch."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import KrogerCoordinator


def kroger_device_info(coordinator: KrogerCoordinator) -> DeviceInfo:
    """The one 'Kroger <store>' device every entity belongs to."""
    return DeviceInfo(
        identifiers={(DOMAIN, coordinator.config_entry.entry_id)},
        name=f"Kroger {coordinator.location_name}",
        manufacturer="Kroger",
        model="Store prices",
        entry_type=DeviceEntryType.SERVICE,
        configuration_url="https://www.kroger.com",
    )


class KrogerEntity(CoordinatorEntity[KrogerCoordinator]):
    """Groups every entity under one 'Kroger <store>' device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: KrogerCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = kroger_device_info(coordinator)
