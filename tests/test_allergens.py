"""Allergen warnings: "Contains" only, warn never block."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.kroger_watch.allergens import UNKNOWN, allergen_warning
from custom_components.kroger_watch.api import Product
from custom_components.kroger_watch.const import DOMAIN

from .conftest import EGGS, MILK


def _p(allergens=None, text=None) -> Product:
    raw = {"productId": "1", "description": "x", "items": [{}]}
    if allergens is not None:
        raw["allergens"] = allergens
    if text is not None:
        raw["allergensDescription"] = text
    return Product.from_api(raw)


def test_allergen_warning_rules() -> None:
    watch = ["dairy", "gluten"]
    assert allergen_warning(_p(), []) is None  # feature off
    assert allergen_warning(_p(), watch) == UNKNOWN  # no data is not "safe"
    assert (
        allergen_warning(
            _p([{"name": "Milk and its derivatives", "levelOfContainmentName": "Contains"},
                {"name": "Cereals containing gluten", "levelOfContainmentName": "Contains"}]),
            watch,
        )
        == "⚠ Contains dairy, gluten"
    )
    # Only "Contains": may-contain, does-not-contain and free-from are ignored.
    assert allergen_warning(_p([{"name": "Wheat", "levelOfContainmentName": "May Contain"}]), watch) is None
    assert allergen_warning(_p([{"name": "Milk", "levelOfContainmentName": "Does Not Contain"}]), watch) is None
    assert allergen_warning(_p([{"name": "Milk", "levelOfContainmentName": "Free From"}]), watch) is None
    # Gluten covers wheat, barley and rye.
    assert allergen_warning(_p([{"name": "Barley", "levelOfContainmentName": "Contains"}]), watch) == "⚠ Contains gluten"
    # Text-only statement.
    assert allergen_warning(_p(text="Contains: Wheat, Soy. May contain milk."), watch) == "⚠ Contains gluten"
    assert allergen_warning(_p(text="May contain milk."), watch) is None


async def test_allergen_warnings_on_tiles(
    hass: HomeAssistant, kroger_api, setup_credentials, config_entry
) -> None:
    hass.config_entries.async_update_entry(config_entry, options={"allergen_warnings": "dairy, gluten"})
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    for pid in (MILK, EGGS):
        await hass.services.async_call(DOMAIN, "watch", {"term": pid}, blocking=True)
    await hass.async_block_till_done()

    reg = er.async_get(hass)
    milk = hass.states.get(reg.async_get_entity_id("sensor", DOMAIN, f"{config_entry.entry_id}_product_{MILK}"))
    eggs = hass.states.get(reg.async_get_entity_id("sensor", DOMAIN, f"{config_entry.entry_id}_product_{EGGS}"))
    assert milk.attributes["allergen_warning"] == "⚠ Contains dairy"
    assert milk.attributes["notes"] == "⚠ Contains dairy · Save $0.50 (reg $3.49) · Delivery OK"
    assert eggs.attributes["allergen_warning"] is None
    assert eggs.attributes["notes"] == "Regular price · No delivery · out of stock in store"
    assert {"name": "Wheat", "level": "May Contain"} in milk.attributes["allergens"]

    # Status line when adding by name.
    text = reg.async_get_entity_id("text", DOMAIN, f"{config_entry.entry_id}_watch_text")
    await hass.services.async_call("text", "set_value", {"entity_id": text, "value": "milk"}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(text).attributes["status"].endswith("⚠ Contains dairy.")
