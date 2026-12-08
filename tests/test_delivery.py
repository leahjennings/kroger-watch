"""Delivery follows Kroger's per-item flag; nothing offered = unavailable."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.kroger_watch.const import DOMAIN

from .conftest import EGGS, MILK


async def test_delivery_follows_flag_and_unavailable_items(
    hass: HomeAssistant, kroger_api, products, setup_credentials, config_entry
) -> None:
    # Like the holiday Coke Zero: in stock, but Kroger offers it no way at all.
    products[EGGS]["items"][0]["inventory"]["stockLevel"] = "HIGH"
    products[EGGS]["items"][0]["fulfillment"] = {
        "curbside": False, "delivery": False, "inStore": False, "shipToHome": False
    }
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    for pid in (MILK, EGGS):
        await hass.services.async_call(DOMAIN, "watch", {"term": pid}, blocking=True)
    await hass.async_block_till_done()

    reg = er.async_get(hass)

    def attrs(pid: str) -> dict:
        eid = reg.async_get_entity_id("sensor", DOMAIN, f"{config_entry.entry_id}_product_{pid}")
        return hass.states.get(eid).attributes

    assert attrs(EGGS)["delivery_status"] == "Not available at this store"
    assert attrs(EGGS)["tile_color"] == "red"
    assert "delivery_flag" not in attrs(EGGS)
    assert attrs(MILK)["delivery_status"] == "Delivery OK"

    # No extra delivery-to-home lookups any more.
    assert not [c for c in kroger_api.mock_calls if "filter.fulfillment" in str(c[1])]

    # Out of stock in store but still offered for pickup only.
    products[EGGS]["items"][0]["fulfillment"]["curbside"] = True
    products[EGGS]["items"][0]["inventory"]["stockLevel"] = "TEMPORARILY_OUT_OF_STOCK"
    await config_entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert attrs(EGGS)["delivery_status"] == "No delivery · out of stock in store"
