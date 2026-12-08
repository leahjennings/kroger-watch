"""Kroger answering differently for batches: delivery is checked one by one."""

from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant

from custom_components.kroger_watch.const import DOMAIN

from .conftest import EGGS, MILK

DELIVERY_HUB = "02400999"


@pytest.fixture
def delivery_by_location() -> dict[str, set[str]]:
    return {DELIVERY_HUB: {MILK}}


@pytest.fixture
def batch_quirk() -> dict[str, int]:
    # Asked about several products at once, the hub says everything delivers.
    return {DELIVERY_HUB: 2}


async def test_delivery_checked_one_by_one(
    hass: HomeAssistant, kroger_api, setup_credentials, config_entry
) -> None:
    hass.config_entries.async_update_entry(config_entry, options={"delivery_location_id": DELIVERY_HUB})
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    for pid in (MILK, EGGS):
        await hass.services.async_call(DOMAIN, "watch", {"term": pid}, blocking=True)
    await hass.async_block_till_done()
    data = config_entry.runtime_data.coordinator.data
    assert data[MILK].delivery is True
    assert data[EGGS].delivery is False  # would be True if asked in a batch

    resp = await hass.services.async_call(
        DOMAIN, "inspect_product", {"product_id": EGGS}, blocking=True, return_response=True
    )
    assert resp["location_id"] == DELIVERY_HUB
    assert resp["alone"]["fulfillment"][0]["delivery"] is False
    assert resp["in_batch_of_2"]["fulfillment"][0]["delivery"] is True
