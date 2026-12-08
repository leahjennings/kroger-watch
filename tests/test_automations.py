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
