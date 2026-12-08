"""Setup, watchlist matching, alerts, cart and the frequent list."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.kroger_watch.const import (
    API_BASE,
    DOMAIN,
    EVENT_AVAILABLE,
    EVENT_SALE,
)

from .conftest import EGGS, MILK


def _product_entity(hass: HomeAssistant, entry_id: str, pid: str) -> str | None:
    return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry_id}_product_{pid}")


async def _get_items(hass: HomeAssistant, entity_id: str) -> list[dict]:
    resp = await hass.services.async_call(
        "todo", "get_items", {"entity_id": entity_id}, blocking=True, return_response=True
    )
    return resp[entity_id]["items"]


async def test_watchlist_alerts_cart_and_frequent(
    hass: HomeAssistant, kroger_api, products, setup_credentials, config_entry
) -> None:
    sale_events = async_capture_events(hass, EVENT_SALE)
    available_events = async_capture_events(hass, EVENT_AVAILABLE)

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED

    watchlist = "todo.kroger_jeffersonville_commons_watchlist"
    assert hass.states.get(watchlist) is not None, [s.entity_id for s in hass.states.async_all("todo")]
    assert hass.states.get("sensor.kroger_jeffersonville_commons_items_watched").state == "0"

    # Add by name: matched by search. Add by product ID: used as-is.
    await hass.services.async_call("todo", "add_item", {"entity_id": watchlist, "item": "milk"}, blocking=True)
    await hass.services.async_call("todo", "add_item", {"entity_id": watchlist, "item": f"eggs {EGGS}"}, blocking=True)
    await hass.async_block_till_done()
    # Debounced refresh
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=15))
    await hass.async_block_till_done()

    milk_entity = _product_entity(hass, config_entry.entry_id, MILK)
    eggs_entity = _product_entity(hass, config_entry.entry_id, EGGS)
    assert milk_entity and eggs_entity
    milk = hass.states.get(milk_entity)
    assert float(milk.state) == 2.99
    assert milk.attributes["on_sale"] is True
    assert milk.attributes["savings"] == 0.5
    assert milk.attributes["url"] == f"https://www.kroger.com/p/x/{MILK}"
    eggs = hass.states.get(eggs_entity)
    assert float(eggs.state) == 4.29
    assert eggs.attributes["available_for_delivery"] is False

    items = await _get_items(hass, watchlist)
    assert "Matched: Kroger 2% Reduced Fat Milk (1 gal)" in items[0]["description"]
    assert "ON SALE $2.99" in items[0]["description"]

    assert [e.data["product_id"] for e in sale_events] == [MILK]
    assert sale_events[0].data["sale_price"] == 2.99
    assert available_events == []

    # Eggs come back in stock for delivery and go on sale.
    products[EGGS]["items"][0]["inventory"]["stockLevel"] = "LOW"
    products[EGGS]["items"][0]["fulfillment"]["delivery"] = True
    products[EGGS]["items"][0]["price"]["promo"] = 3.99
    await config_entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert [e.data["product_id"] for e in available_events] == [EGGS]
    assert [e.data["product_id"] for e in sale_events] == [MILK, EGGS]

    # A refresh with no change fires nothing new.
    await config_entry.runtime_data.coordinator.async_refresh()
    assert len(sale_events) == 2 and len(available_events) == 1

    # Pausing an item (checking it off) stops watching and removes its sensor.
    eggs_uid = items[1]["uid"]
    await hass.services.async_call(
        "todo", "update_item", {"entity_id": watchlist, "item": eggs_uid, "status": "completed"}, blocking=True
    )
    await config_entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _product_entity(hass, config_entry.entry_id, EGGS) is None

    # Add to cart twice, then rebuild the frequent list.
    for _ in range(2):
        resp = await hass.services.async_call(
            DOMAIN, "add_to_cart", {"product_id": EGGS, "quantity": 2}, blocking=True, return_response=True
        )
    assert resp == {"product_id": EGGS, "name": "Kroger Grade A Large Eggs (1 gal)", "quantity": 2}
    cart_calls = [c for c in kroger_api.mock_calls if c[0].lower() == "put"]
    assert cart_calls[-1][2] == {"items": [{"upc": EGGS, "quantity": 2, "modality": "DELIVERY"}]}

    await hass.services.async_call(DOMAIN, "add_to_cart", {"term": "milk"}, blocking=True)
    resp = await hass.services.async_call(DOMAIN, "rebuild_frequent", {}, blocking=True, return_response=True)
    assert [f["product_id"] for f in resp["frequent"]] == [EGGS]  # milk only bought once
    await hass.async_block_till_done()

    frequent = "todo.kroger_jeffersonville_commons_frequently_bought"
    freq_items = await _get_items(hass, frequent)
    assert freq_items[0]["summary"] == "Kroger Grade A Large Eggs (1 gal)"
    assert "Bought 2x recently" in freq_items[0]["description"]
    # Eggs are watched again via the frequent list even though paused on the watchlist.
    assert _product_entity(hass, config_entry.entry_id, EGGS) is not None

    # Deleting from the frequent list excludes it.
    await hass.services.async_call("todo", "remove_item", {"entity_id": frequent, "item": EGGS}, blocking=True)
    await config_entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert await _get_items(hass, frequent) == []
    assert _product_entity(hass, config_entry.entry_id, EGGS) is None

    # Search service returns products.
    resp = await hass.services.async_call(DOMAIN, "search", {"term": "milk"}, blocking=True, return_response=True)
    assert resp["products"][0]["product_id"] == MILK

    # Survives a reload with state intact (no duplicate sale alert for milk).
    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    assert len([e for e in sale_events if e.data["product_id"] == MILK]) == 1
    assert hass.states.get(_product_entity(hass, config_entry.entry_id, MILK)).state == "2.99"

    assert await hass.config_entries.async_unload(config_entry.entry_id)


async def test_auth_failure_starts_reauth(
    hass: HomeAssistant, aioclient_mock, setup_credentials, config_entry
) -> None:
    aioclient_mock.get(f"{API_BASE}/products", status=401)
    entry_data = dict(config_entry.data)
    # Need a watched item so the product endpoint is hit.
    hass_storage_key = f"{DOMAIN}.{config_entry.entry_id}"
    from pytest_homeassistant_custom_component.common import async_test_home_assistant  # noqa: F401

    from custom_components.kroger_watch.storage import KrogerStorage

    storage = KrogerStorage(hass, config_entry.entry_id)
    storage.watchlist = [
        {"uid": "1", "summary": f"milk {MILK}", "status": "needs_action", "product_id": MILK, "matched_for": f"milk {MILK}"}
    ]
    await storage.async_save()
    assert hass_storage_key and entry_data

    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_expired_token_is_refreshed_with_basic_auth(
    hass: HomeAssistant, kroger_api, setup_credentials, config_entry
) -> None:
    from custom_components.kroger_watch.const import OAUTH2_TOKEN

    data = dict(config_entry.data)
    data["token"] = {**data["token"], "expires_at": 0}
    hass.config_entries.async_update_entry(config_entry, data=data)
    kroger_api.post(
        OAUTH2_TOKEN,
        json={"access_token": "new-access", "refresh_token": "new-refresh", "expires_in": 1800, "token_type": "bearer"},
    )
    # Something to fetch.
    from custom_components.kroger_watch.storage import KrogerStorage

    storage = KrogerStorage(hass, config_entry.entry_id)
    storage.watchlist = [
        {"uid": "1", "summary": MILK, "status": "needs_action", "product_id": MILK, "matched_for": MILK}
    ]
    await storage.async_save()

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.data["token"]["access_token"] == "new-access"
    product_call = next(c for c in kroger_api.mock_calls if c[0].lower() == "get" and "products" in str(c[1]))
    assert product_call[3]["Authorization"] == "Bearer new-access"
