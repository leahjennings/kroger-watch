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
    assert hub["deliverable_item"]["delivery"] is True
    assert hub["not_deliverable_item"]["delivery"] is False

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

