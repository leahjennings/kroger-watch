"""Weekly ad multi-buy deals via Flipp."""

from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.kroger_watch.const import DOMAIN, EVENT_AD_DEAL
from custom_components.kroger_watch.weekly_ad import MULTI_BUY_RE, AdItem

SODA_12 = {
    "flyer_item_id": 111,
    "merchant_name": "Kroger",
    "name": "Coca-Cola, Sprite or Dr Pepper Soft Drinks, 12 pk, 12 oz cans",
    "sale_story": "Buy 3 Get 2 FREE",
    "current_price": 8.99,
    "pre_price_text": "",
    "post_price_text": "with Card",
    "valid_from": "2026-12-02T05:00:00+00:00",
    "valid_to": "2099-12-09T04:59:59+00:00",
    "clean_image_url": "https://img/soda.png",
}
SODA_2L = {
    "flyer_item_id": 112,
    "merchant_name": "Kroger",
    "name": "Coca-Cola 2 L",
    "current_price": 2.5,
    "valid_to": "2099-12-09T04:59:59+00:00",
}
PEPSI_6 = {
    "flyer_item_id": 113,
    "merchant_name": "Kroger",
    "name": "Pepsi 6 pk, 16.9 oz bottles",
    "sale_story": "Buy 2 Get 1 FREE",
    "valid_to": "2099-12-09T04:59:59+00:00",
}
MEIJER_SODA = {
    "flyer_item_id": 114,
    "merchant_name": "Meijer",
    "name": "Coca-Cola 12 pk",
    "sale_story": "Buy 2 Get 2 FREE",
}
DORITOS = {
    "flyer_item_id": 220,
    "merchant_name": "Kroger",
    "name": "Doritos 9-10.75 oz or Lay's Potato Chips 5-9.63 oz",
    "pre_price_text": "Buy 2 Get 2 FREE",
    "valid_to": "2099-12-09T04:59:59+00:00",
}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Buy 3 Get 2 FREE", ("3", "2")),
        ("buy 2, get 3 free", ("2", "3")),
        ("BUY 2 GET 2", ("2", "2")),
        ("B2G1", None),
        ("2/$5", None),
        ("Buy 5 Save $5", None),
    ],
)
def test_multi_buy_regex(text: str, expected) -> None:
    match = MULTI_BUY_RE.search(text)
    if text == "B2G1":
        assert match and match.group(3, 4) == ("2", "1")
    elif expected is None:
        assert match is None
    else:
        assert match.group(1, 2) == expected


def test_parse_handles_missing_fields() -> None:
    item = AdItem.from_flipp({"name": "Soda"})
    assert item.name == "Soda" and not item.is_multi_buy and item.price is None


async def test_weekly_ad_deals(
    hass: HomeAssistant, kroger_api, flipp_items, setup_credentials, config_entry
) -> None:
    flipp_items["coca-cola"] = [SODA_12, SODA_2L, MEIJER_SODA]
    flipp_items["coke"] = [SODA_12]  # duplicate across terms
    flipp_items["pepsi"] = [PEPSI_6]
    flipp_items["doritos"] = [DORITOS]
    events = async_capture_events(hass, EVENT_AD_DEAL)

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    sensor = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{config_entry.entry_id}_weekly_ad_deals"
    )
    state = hass.states.get(sensor)
    # Only the Kroger 12 pk buy-get deal: 2 L isn't multi-buy, 6 pk fails the
    # 12 pk filter, Meijer isn't Kroger.
    assert state.state == "1"
    deal = state.attributes["ad_deals"][0]
    assert deal["deal"] == "Buy 3 Get 2 FREE"
    assert deal["name"].startswith("Coca-Cola, Sprite or Dr Pepper")
    assert deal["price_text"] == "$8.99 with Card"
    assert state.attributes["kroger_ad_items_checked"] == 3
    assert [e.data["id"] for e in events] == ["111"]

    # Rechecking doesn't re-announce.
    await config_entry.runtime_data.weekly_ad.async_refresh()
    assert len(events) == 1

    # The test action shows everything Kroger has for a term, including the
    # Doritos deal (deal text in pre_price_text) that the soda filter skips.
    resp = await hass.services.async_call(
        DOMAIN, "check_weekly_ad", {"term": "doritos"}, blocking=True, return_response=True
    )
    item = resp["kroger_items"][0]
    assert item["multi_buy"] is True
    assert item["deal"] == "Buy 2 Get 2 FREE"
    assert item["passes_filter"] is False

    # Blank filter: every buy-get deal counts.
    hass.config_entries.async_update_entry(
        config_entry, options={**config_entry.options, "weekly_ad_filter": ""}
    )
    await hass.async_block_till_done()
    state = hass.states.get(sensor)
    names = [d["name"] for d in state.attributes["ad_deals"]]
    assert any(n.startswith("Pepsi 6 pk") for n in names)
    assert {e.data["id"] for e in events} >= {"111", "113"}


async def test_weekly_ad_failure_does_not_break_setup(
    hass: HomeAssistant, aioclient_mock, kroger_api, setup_credentials, config_entry
) -> None:
    aioclient_mock.clear_requests()
    # Re-register Kroger mocks but make Flipp fail.
    from .conftest import FLIPP_SEARCH

    aioclient_mock.get(FLIPP_SEARCH, status=500)
    aioclient_mock.get("https://api.kroger.com/v1/identity/profile", json={"data": {"id": "x"}})
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    sensor = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{config_entry.entry_id}_weekly_ad_deals"
    )
    assert hass.states.get(sensor).state == "unavailable"
