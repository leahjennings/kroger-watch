"""Finding and using the location Kroger Delivery comes from."""

from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.kroger_watch.const import DOMAIN

from .conftest import EGGS, LOCATION_ID, MILK

DELIVERY_HUB = "02400999"


@pytest.fixture
def delivery_by_location() -> dict[str, set[str]]:
    # Like Dr Pepper (MILK) vs holiday Coke Zero (EGGS): the store says
    # neither is deliverable; another location says Dr Pepper is.
    return {LOCATION_ID: set(), DELIVERY_HUB: {MILK}}


async def test_find_and_use_delivery_location(
    hass: HomeAssistant, kroger_api, setup_credentials, config_entry
) -> None:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    for pid in (MILK, EGGS):
        await hass.services.async_call(DOMAIN, "watch", {"term": pid}, blocking=True)
    await hass.async_block_till_done()
    reg = er.async_get(hass)
    milk_entity = reg.async_get_entity_id("sensor", DOMAIN, f"{config_entry.entry_id}_product_{MILK}")

    def attrs(pid: str) -> dict:
        eid = reg.async_get_entity_id("sensor", DOMAIN, f"{config_entry.entry_id}_product_{pid}")
        return hass.states.get(eid).attributes

    assert attrs(MILK)["delivery_status"] == "No delivery"

    resp = await hass.services.async_call(
        DOMAIN,
        "find_delivery_location",
        {"deliverable": milk_entity, "not_deliverable": EGGS},
        blocking=True,
        return_response=True,
    )
    assert resp["locations_checked"] == 2
    assert [c["location_id"] for c in resp["candidates"]] == [DELIVERY_HUB]
    hub = resp["candidates"][0]
    assert hub["deliverable_item"]["deliverable"] is True
    assert hub["not_deliverable_item"]["deliverable"] is False

    hass.config_entries.async_update_entry(
        config_entry, options={**config_entry.options, "delivery_location_id": DELIVERY_HUB}
    )
    await hass.async_block_till_done()
    assert attrs(MILK)["delivery_status"] == "Delivery OK"
    assert attrs(MILK)["delivery_checked_at"] == DELIVERY_HUB
    assert attrs(MILK)["tile_color"] == "green"
    # Price and stock still come from your store.
    assert attrs(MILK)["regular_price"] == 3.49
    assert attrs(EGGS)["delivery_status"] == "No delivery · out of stock in store"



async def test_out_of_stock_at_hub_is_not_deliverable(
    hass: HomeAssistant, kroger_api, products, setup_credentials, config_entry, delivery_by_location
) -> None:
    """Like the holiday Coke Zero: delivery=true at the spoke, but out of stock, no price."""
    delivery_by_location[DELIVERY_HUB] = {MILK, EGGS}
    hass.config_entries.async_update_entry(config_entry, options={"delivery_location_id": DELIVERY_HUB})
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    for pid in (MILK, EGGS):
        await hass.services.async_call(DOMAIN, "watch", {"term": pid}, blocking=True)
    await hass.async_block_till_done()
    data = config_entry.runtime_data.coordinator.data
    # EGGS fixture is TEMPORARILY_OUT_OF_STOCK (same answer at the hub in this mock).
    assert data[EGGS].delivery is False
    assert data[MILK].delivery is True

    # In stock but no price at the hub: still not deliverable.
    products[EGGS]["items"][0]["inventory"]["stockLevel"] = "HIGH"
    products[EGGS]["items"][0]["fulfillment"]["delivery"] = True
    products[EGGS]["items"][0]["price"] = None
    from custom_components.kroger_watch.api import Product, deliverable_at

    assert deliverable_at(Product.from_api(products[EGGS])) is False
    products[EGGS]["items"][0]["price"] = {"regular": 4.29, "promo": 0}
    assert deliverable_at(Product.from_api(products[EGGS])) is True
    # inStore (camelCase) is read correctly.
    assert Product.from_api(products[EGGS]).in_store is True
