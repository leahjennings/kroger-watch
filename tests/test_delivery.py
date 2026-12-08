"""Delivery availability comes from filter.fulfillment=dth."""

from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.kroger_watch.const import DOMAIN

from .conftest import EGGS, MILK


@pytest.fixture
def dth_ids() -> set[str]:
    # Kroger Delivery has eggs even though the item flag says no delivery,
    # and doesn't have milk even though the flag says yes.
    return {EGGS}


async def test_dth_overrides_flag(
    hass: HomeAssistant, kroger_api, setup_credentials, config_entry
) -> None:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = config_entry.runtime_data.coordinator
    await hass.services.async_call(DOMAIN, "watch", {"term": MILK}, blocking=True)
    await hass.services.async_call(DOMAIN, "watch", {"term": EGGS}, blocking=True)
    await hass.async_block_till_done()

    reg = er.async_get(hass)
    eggs = hass.states.get(reg.async_get_entity_id("sensor", DOMAIN, f"{config_entry.entry_id}_product_{EGGS}"))
    milk = hass.states.get(reg.async_get_entity_id("sensor", DOMAIN, f"{config_entry.entry_id}_product_{MILK}"))
    assert eggs.attributes["delivery_status"] == "Delivery OK · out of stock in store"
    assert eggs.attributes["delivery_flag"] is False
    assert eggs.attributes["delivery_source"] == "dth"
    assert milk.attributes["delivery_status"] == "No delivery"
    assert milk.attributes["delivery_flag"] is True

    # Search action shows both answers too.
    resp = await hass.services.async_call(DOMAIN, "search", {"term": "eggs"}, blocking=True, return_response=True)
    assert resp["products"][0]["delivery"] is True
    assert resp["products"][0]["delivery_flag"] is False
    assert coordinator.data[EGGS].available_for_delivery is True


@pytest.mark.parametrize("dth_ids", [set()])
async def test_empty_dth_answer_falls_back_to_flag(
    hass: HomeAssistant, kroger_api, setup_credentials, config_entry, dth_ids
) -> None:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    await hass.services.async_call(DOMAIN, "watch", {"term": MILK}, blocking=True)
    await hass.async_block_till_done()
    milk = config_entry.runtime_data.coordinator.data[MILK]
    assert milk.delivery is True and milk.delivery_source == "flag"
