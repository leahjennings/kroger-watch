"""Dashboard support: text box, tile attributes, add/stop by entity."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.kroger_watch.const import DOMAIN

from .conftest import EGGS, MILK


def _entity(hass: HomeAssistant, entry_id: str, pid: str) -> str | None:
    return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry_id}_product_{pid}")


def _text_entity(hass: HomeAssistant, entry_id: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id("text", DOMAIN, f"{entry_id}_watch_text")
    assert entity_id
    return entity_id


async def test_dashboard_flow(
    hass: HomeAssistant, kroger_api, products, setup_credentials, config_entry
) -> None:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = config_entry.runtime_data.coordinator

    # Typing in the text box starts watching and clears the box.
    text = _text_entity(hass, config_entry.entry_id)
    assert hass.states.get(text).name == "Kroger Jeffersonville Commons Watch an item"
    await hass.services.async_call("text", "set_value", {"entity_id": text, "value": "milk"}, blocking=True)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(text).state == ""

    # The watch action works too (for scripts and automations).
    await hass.services.async_call(DOMAIN, "watch", {"term": f"eggs {EGGS}"}, blocking=True)
    await hass.async_block_till_done()

    milk = hass.states.get(_entity(hass, config_entry.entry_id, MILK))
    eggs = hass.states.get(_entity(hass, config_entry.entry_id, EGGS))
    # Tile-friendly name and attributes.
    assert milk.name == "Kroger 2% Reduced Fat Milk (1 gal)"
    assert milk.attributes["section"] == "sale"
    assert milk.attributes["deal"] == "Save $0.50 (reg $3.49)"
    assert milk.attributes["delivery_status"] == "Delivery OK"
    assert eggs.attributes["section"] == "watchlist"
    assert eggs.attributes["deal"] == "Regular price"
    assert eggs.attributes["delivery_status"] == "Out of stock"

    # Voice list still shows both.
    todo = er.async_get(hass).async_get_entity_id("todo", DOMAIN, f"{config_entry.entry_id}_watchlist")
    items = (await hass.services.async_call("todo", "get_items", {"entity_id": todo}, blocking=True, return_response=True))[todo]["items"]
    assert len(items) == 2

    # Tap a tile: add to cart by entity.
    resp = await hass.services.async_call(
        DOMAIN, "add_to_cart", {"entity_id": milk.entity_id}, blocking=True, return_response=True
    )
    assert resp["product_id"] == MILK
    put = [c for c in kroger_api.mock_calls if c[0].lower() == "put"]
    assert put[-1][2]["items"][0]["upc"] == MILK

    # Hold a tile: stop watching removes the sensor and the to-do item.
    await hass.services.async_call(DOMAIN, "stop_watching", {"entity_id": eggs.entity_id}, blocking=True)
    await hass.async_block_till_done()
    assert _entity(hass, config_entry.entry_id, EGGS) is None
    items = (await hass.services.async_call("todo", "get_items", {"entity_id": todo}, blocking=True, return_response=True))[todo]["items"]
    assert [i["summary"] for i in items] == ["milk"]

    # Frequently bought section, and stop watching excludes it.
    for _ in range(2):
        await hass.services.async_call(DOMAIN, "log_purchase", {"product_id": EGGS}, blocking=True)
    await hass.services.async_call(DOMAIN, "rebuild_frequent", {}, blocking=True)
    await hass.async_block_till_done()
    eggs = hass.states.get(_entity(hass, config_entry.entry_id, EGGS))
    assert eggs.attributes["section"] == "frequent"
    await hass.services.async_call(DOMAIN, "stop_watching", {"product_id": EGGS}, blocking=True)
    await hass.async_block_till_done()
    assert _entity(hass, config_entry.entry_id, EGGS) is None
    assert EGGS in coordinator.storage.excluded

    # Re-adding by product ID un-excludes it.
    await hass.services.async_call(DOMAIN, "watch", {"term": EGGS}, blocking=True)
    await hass.async_block_till_done()
    assert EGGS not in coordinator.storage.excluded
    assert _entity(hass, config_entry.entry_id, EGGS) is not None
