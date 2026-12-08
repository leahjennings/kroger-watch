"""Fallback searches for items Kroger can't match as typed."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.kroger_watch.const import DOMAIN
from custom_components.kroger_watch.coordinator import search_candidates

from .conftest import MILK


def test_search_candidates() -> None:
    assert search_candidates("Dr pepper zero vanilla") == [
        "Dr pepper zero vanilla",
        "Dr pepper zero",
        "Dr pepper vanilla",
        "Dr zero vanilla",
        "Dr pepper",
    ]
    cands = search_candidates("Vanilla Dr Pepper zero 12 pk")
    assert cands[:2] == ["Vanilla Dr Pepper zero 12 pk", "Vanilla Dr Pepper zero"]
    assert all(c.split()[0] == "Vanilla" for c in cands)
    assert search_candidates("Dr Pepper zero sugar and cream")[1] == "Dr Pepper zero sugar cream"
    assert search_candidates("Ritz gluten free") == [
        "Ritz gluten free",
        "Ritz gluten",
        "Ritz free",
    ]
    assert search_candidates("milk") == ["milk"]
    assert len(search_candidates("a b c d e f g h i j k")) <= 8


async def test_closest_match_and_retry_throttle(
    hass: HomeAssistant, kroger_api, products, setup_credentials, config_entry
) -> None:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = config_entry.runtime_data.coordinator
    text = er.async_get(hass).async_get_entity_id("text", DOMAIN, f"{config_entry.entry_id}_watch_text")

    # "vanilla" isn't in the product name, so the exact search finds nothing.
    await hass.services.async_call(
        "text", "set_value", {"entity_id": text, "value": "kroger milk 12 pk vanilla"}, blocking=True
    )
    await hass.async_block_till_done()
    status = hass.states.get(text).attributes["status"]
    assert status.startswith('Now watching "kroger milk 12 pk vanilla": closest match was Kroger 2% Reduced Fat Milk')
    assert '(searched "kroger milk")' in status
    item = coordinator.storage.watchlist[-1]
    assert item["product_id"] == MILK and item["matched_term"] == "kroger milk"

    todo = er.async_get(hass).async_get_entity_id("todo", DOMAIN, f"{config_entry.entry_id}_watchlist")
    items = (await hass.services.async_call("todo", "get_items", {"entity_id": todo}, blocking=True, return_response=True))[todo]["items"]
    assert items[-1]["description"].startswith("Closest match: Kroger 2% Reduced Fat Milk")

    # Nothing matches at all: searched once, then not again on the next refresh.
    await hass.services.async_call(
        "text", "set_value", {"entity_id": text, "value": "zzqx blorp widget"}, blocking=True
    )
    await hass.async_block_till_done()
    assert "even with fewer words" in hass.states.get(text).attributes["status"]
    searches = lambda: len(  # noqa: E731
        [c for c in kroger_api.mock_calls if "filter.term" in str(c[1])]
    )
    before = searches()
    await coordinator.async_refresh()
    assert searches() == before
