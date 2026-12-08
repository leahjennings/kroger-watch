"""Price sensors for each watched product, plus summary sensors."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import Product
from .const import DOMAIN, SOURCE_WATCHLIST
from .coordinator import KrogerCoordinator
from .entity import KrogerEntity, kroger_device_info
from .weekly_ad import WeeklyAdCoordinator

if TYPE_CHECKING:
    from . import KrogerConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KrogerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create sensors, adding and removing product sensors as lists change."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        [
            KrogerOnSaleSensor(coordinator),
            KrogerWatchingSensor(coordinator),
            KrogerAdDealsSensor(entry.runtime_data.weekly_ad, coordinator),
        ]
    )

    known: set[str] = set()
    registry = er.async_get(hass)

    # Product sensors left over from a previous run.
    for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if reg_entry.domain == "sensor" and reg_entry.unique_id.startswith(
            f"{entry.entry_id}_product_"
        ):
            known.add(reg_entry.unique_id.removeprefix(f"{entry.entry_id}_product_"))

    @callback
    def _sync() -> None:
        watched = set(coordinator.sources)
        new = [pid for pid in (coordinator.data or {}) if pid not in known]
        if new:
            known.update(new)
            async_add_entities(KrogerProductSensor(coordinator, pid) for pid in new)
        for pid in list(known - watched):
            unique_id = f"{entry.entry_id}_product_{pid}"
            if entity_id := registry.async_get_entity_id("sensor", DOMAIN, unique_id):
                registry.async_remove(entity_id)
            known.discard(pid)

    # Re-add sensors for products still watched after a restart.
    restore = [pid for pid in known if pid in coordinator.sources]
    if restore:
        async_add_entities(KrogerProductSensor(coordinator, pid) for pid in restore)

    _sync()
    entry.async_on_unload(coordinator.async_add_listener(_sync))


class KrogerProductSensor(KrogerEntity, SensorEntity):
    """Current price of one product; details in attributes."""

    # Product name alone reads better on dashboard tiles.
    _attr_has_entity_name = False
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = "USD"
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: KrogerCoordinator, product_id: str) -> None:
        super().__init__(coordinator, f"product_{product_id}")
        self._product_id = product_id
        product = (coordinator.data or {}).get(product_id)
        self._attr_name = product.display_name if product else product_id

    @property
    def _product(self) -> Product | None:
        return (self.coordinator.data or {}).get(self._product_id)

    @property
    def available(self) -> bool:
        return super().available and self._product is not None

    @property
    def native_value(self) -> float | None:
        product = self._product
        return product.current_price if product else None

    @property
    def icon(self) -> str:
        product = self._product
        if product and product.on_sale:
            return "mdi:sale"
        if product and not product.delivery and not product.in_stock:
            return "mdi:cart-off"
        return "mdi:cart-outline"

    @property
    def entity_picture(self) -> str | None:
        product = self._product
        return product.image_url if product else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        product = self._product
        if product is None:
            return {"product_id": self._product_id}
        lists = self.coordinator.sources.get(product.product_id, set())
        if product.on_sale:
            section = "sale"
            deal = f"Save ${product.savings:.2f} (reg ${product.regular_price:.2f})"
        else:
            section = "watchlist" if SOURCE_WATCHLIST in lists else "frequent"
            deal = "Regular price"
        if not product.offered_here:
            delivery_status = "Not available at this store"
        else:
            delivery_status = "Delivery OK" if product.delivery else "No delivery"
        if product.offered_here and not product.in_stock:
            delivery_status += " · out of stock in store"
        warning = self.coordinator.allergen_warning(product)
        notes = " · ".join(p for p in (warning, deal, delivery_status) if p)
        # Dashboard color: red = no delivery, yellow = allergen warning
        # (including unknown), green = good.
        if not product.delivery:
            tile_color = "red"
        elif warning:
            tile_color = "yellow"
        else:
            tile_color = "green"
        return {
            "product_id": product.product_id,
            "section": section,
            "tile_color": tile_color,
            "notes": notes,
            "deal": deal,
            "delivery_status": delivery_status,
            "allergen_warning": warning,
            "allergens": [
                {"name": name, "level": level or "Contains"} for name, level in product.allergens
            ],
            "allergens_text": product.allergens_text,
            "brand": product.brand,
            "size": product.size,
            "regular_price": product.regular_price,
            "sale_price": product.promo_price if product.on_sale else None,
            "on_sale": product.on_sale,
            "savings": product.savings,
            "stock_level": product.stock_level,
            "in_stock_at_store": product.in_stock,
            "delivery": product.delivery,
            "delivery_checked_at": self.coordinator.delivery_location_id
            or self.coordinator.location_id,
            "available_for_delivery": product.available_for_delivery,
            "curbside": product.curbside,
            "in_store": product.in_store,
            "lists": sorted(lists),
            "url": product.url,
        }


class KrogerOnSaleSensor(KrogerEntity, SensorEntity):
    """How many watched items are on sale, with the list in attributes."""

    _attr_name = "Items on sale"
    _attr_icon = "mdi:sale"
    _attr_native_unit_of_measurement = "items"

    def __init__(self, coordinator: KrogerCoordinator) -> None:
        super().__init__(coordinator, "on_sale")

    def _on_sale(self) -> list[Product]:
        return sorted(
            (p for p in (self.coordinator.data or {}).values() if p.on_sale),
            key=lambda p: -(p.savings or 0),
        )

    @property
    def native_value(self) -> int:
        return len(self._on_sale())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "items": [
                {
                    "product_id": p.product_id,
                    "name": p.display_name,
                    "sale_price": p.promo_price,
                    "regular_price": p.regular_price,
                    "savings": p.savings,
                    "available_for_delivery": p.available_for_delivery,
                }
                for p in self._on_sale()
            ]
        }


class KrogerWatchingSensor(KrogerEntity, SensorEntity):
    """How many products are being watched, and which aren't deliverable."""

    _attr_name = "Items watched"
    _attr_icon = "mdi:eye-outline"
    _attr_native_unit_of_measurement = "items"

    def __init__(self, coordinator: KrogerCoordinator) -> None:
        super().__init__(coordinator, "watching")

    @property
    def native_value(self) -> int:
        return len(self.coordinator.sources)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        return {
            "store": self.coordinator.location_name,
            "not_available_for_delivery": [
                p.display_name for p in data.values() if not p.available_for_delivery
            ],
            "not_found_at_store": [
                pid for pid in self.coordinator.sources if pid not in data
            ],
        }


class KrogerAdDealsSensor(CoordinatorEntity[WeeklyAdCoordinator], SensorEntity):
    """Buy-X-get-Y deals in this week's Kroger ad that match your filter."""

    _attr_has_entity_name = True
    _attr_name = "Weekly ad deals"
    _attr_icon = "mdi:newspaper-variant-outline"
    _attr_native_unit_of_measurement = "deals"

    def __init__(self, weekly_ad: WeeklyAdCoordinator, main: KrogerCoordinator) -> None:
        super().__init__(weekly_ad)
        self._attr_unique_id = f"{main.config_entry.entry_id}_weekly_ad_deals"
        self._attr_device_info = kroger_device_info(main)

    @property
    def available(self) -> bool:
        # Stay available with the last good list if one check fails.
        return self.coordinator.data is not None

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return len(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "ad_deals": [d.as_dict() for d in self.coordinator.data or []],
            "kroger_ad_items_checked": self.coordinator.kroger_items_seen,
            "search_terms": self.coordinator.terms,
            "filter": self.coordinator.filters,
            "zip_code": self.coordinator.zip_code,
            "last_check_ok": self.coordinator.last_update_success,
        }
