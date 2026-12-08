"""The shipped notification automations render and the button adds to cart."""

from __future__ import annotations

from pathlib import Path

import yaml

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.kroger_watch.const import EVENT_AVAILABLE, EVENT_SALE

from .conftest import MILK

AUTOMATIONS = Path(__file__).parent.parent / "automations" / "kroger_watch_notifications.yaml"
UI_DIR = Path(__file__).parent.parent / "automations" / "ui"


def test_ui_files_match_combined_file() -> None:
    combined = yaml.safe_load(AUTOMATIONS.read_text())
    ui = [yaml.safe_load(p.read_text()) for p in sorted(UI_DIR.glob("*.yaml"))]
    assert [{k: v for k, v in a.items() if k != "id"} for a in combined] == ui


async def test_notifications_and_button(
    hass: HomeAssistant, kroger_api, setup_credentials, config_entry
) -> None:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    calls = async_mock_service(hass, "notify", "mobile_app_YOUR_PHONE")
    config = yaml.safe_load(AUTOMATIONS.read_text())
    assert await async_setup_component(hass, "automation", {"automation": config})
    await hass.async_block_till_done()

    base = {
        "product_id": MILK,
        "name": "Kroger 2% Reduced Fat Milk (1 gal)",
        "regular_price": 3.49,
        "sale_price": 2.99,
        "price": 2.99,
        "savings": 0.5,
        "delivery": True,
        "url": "https://www.kroger.com/p/x/1",
        "image_url": "https://img/1.jpg",
        "store": "Jeffersonville Commons",
    }
    hass.bus.async_fire(EVENT_SALE, base)
    await hass.async_block_till_done()
    msg = calls[-1].data
    assert msg["title"] == "On sale at Kroger"
    assert msg["message"] == (
        "Kroger 2% Reduced Fat Milk (1 gal): $2.99 (reg $3.49, save $0.50)."
    )
    assert msg["data"]["actions"][0]["action"] == f"KROGER_ADD_{MILK}"

    hass.bus.async_fire(EVENT_AVAILABLE, {**base, "sale_price": None, "savings": None, "price": 3.49})
    await hass.async_block_till_done()
    assert calls[-1].data["message"] == (
        "Kroger 2% Reduced Fat Milk (1 gal) is available for delivery from Kroger "
        "Jeffersonville Commons at $3.49."
    )

    hass.bus.async_fire("mobile_app_notification_action", {"action": f"KROGER_ADD_{MILK}"})
    await hass.async_block_till_done()
    cart = [c for c in kroger_api.mock_calls if c[0].lower() == "put"]
    assert cart[-1][2]["items"][0]["upc"] == MILK
    assert calls[-1].data["title"] == "Added to your Kroger cart"
    assert calls[-1].data["message"] == "Kroger 2% Reduced Fat Milk (1 gal)"

    # Other apps' notification buttons are ignored.
    before = len(cart)
    hass.bus.async_fire("mobile_app_notification_action", {"action": "SOMETHING_ELSE"})
    await hass.async_block_till_done()
    assert len([c for c in kroger_api.mock_calls if c[0].lower() == "put"]) == before


async def test_weekly_ad_notification_and_card(
    hass: HomeAssistant, kroger_api, setup_credentials, config_entry
) -> None:
    from homeassistant.helpers.template import Template

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    calls = async_mock_service(hass, "notify", "mobile_app_YOUR_PHONE")
    config = yaml.safe_load(AUTOMATIONS.read_text())
    assert await async_setup_component(hass, "automation", {"automation": config})
    await hass.async_block_till_done()

    deal = {
        "id": "111",
        "name": "Coca-Cola Soft Drinks, 12 pk",
        "deal": "Buy 3 Get 2 FREE",
        "price_text": "$8.99 with Card",
        "valid_to": "2026-12-09T04:59:59+00:00",
        "image_url": None,
    }
    hass.bus.async_fire("kroger_watch_ad_deal", deal)
    await hass.async_block_till_done()
    assert calls[-1].data["title"] == "Kroger ad: Buy 3 Get 2 FREE"
    assert calls[-1].data["message"].startswith(
        "Coca-Cola Soft Drinks, 12 pk ($8.99 with Card). Ends "
    )

    # Dashboard markdown card renders the sensor's deals.
    dashboard = yaml.safe_load(
        (Path(__file__).parent.parent / "dashboards" / "kroger.yaml").read_text()
    )
    card = next(c for c in dashboard["views"][0]["cards"] if c.get("title") == "Weekly ad deals")
    from homeassistant.helpers import entity_registry as er

    ad_sensor = er.async_get(hass).async_get_entity_id(
        "sensor", "kroger_watch", f"{config_entry.entry_id}_weekly_ad_deals"
    )
    rendered = Template(card["content"], hass).async_render()
    assert "No buy-get deals on your list" in rendered
    hass.states.async_set(ad_sensor, "1", {"ad_deals": [deal]})
    rendered = Template(card["content"], hass).async_render()
    assert "**Buy 3 Get 2 FREE**: Coca-Cola Soft Drinks, 12 pk ($8.99 with Card), ends" in rendered
