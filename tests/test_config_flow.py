"""Config flow: Kroger sign-in, then store pick."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_entry_oauth2_flow

from custom_components.kroger_watch.const import (
    CONF_LOCATION_ID,
    DOMAIN,
    OAUTH2_AUTHORIZE,
    OAUTH2_TOKEN,
)

from .conftest import CLIENT_ID, LOCATION_ID

REDIRECT = "https://example.com/auth/external/callback"


async def test_full_flow(
    hass: HomeAssistant,
    hass_client_no_auth,
    kroger_api,
    current_request_with_host,
    setup_credentials,
) -> None:
    # Even with my.home-assistant.io available, Kroger redirects straight back to HA.
    hass.config.components.add("my")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert "redirect_uri=https://example.com/auth/external/callback" in result["url"]
    state = config_entry_oauth2_flow._encode_jwt(
        hass, {"flow_id": result["flow_id"], "redirect_uri": REDIRECT}
    )
    assert result["type"] is FlowResultType.EXTERNAL_STEP
    assert result["url"].startswith(f"{OAUTH2_AUTHORIZE}?response_type=code&client_id={CLIENT_ID}")
    assert "scope=product.compact+cart.basic:write+profile.compact" in result["url"]

    client = await hass_client_no_auth()
    resp = await client.get(f"/auth/external/callback?code=abcd&state={state}")
    assert resp.status == 200

    kroger_api.post(
        OAUTH2_TOKEN,
        json={
            "access_token": "access",
            "refresh_token": "refresh",
            "expires_in": 1800,
            "token_type": "bearer",
        },
    )

    with patch(
        "custom_components.kroger_watch.async_setup_entry", return_value=True
    ) as mock_setup:
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "store"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"zip_code": "47130"}
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "pick_store"
        # Preferred store is preselected even though it isn't first.
        schema_default = next(
            k.default() for k in result["data_schema"].schema if str(k) == CONF_LOCATION_ID
        )
        assert schema_default == LOCATION_ID

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_LOCATION_ID: LOCATION_ID}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Kroger Jeffersonville Commons"
    assert result["result"].unique_id == "profile-123"
    assert result["data"][CONF_LOCATION_ID] == LOCATION_ID
    assert result["data"]["token"]["refresh_token"] == "refresh"
    assert len(mock_setup.mock_calls) == 1

    # Token request used HTTP Basic auth with the developer app credentials.
    token_call = next(c for c in kroger_api.mock_calls if str(c[1]) == OAUTH2_TOKEN)
    assert token_call[2]["grant_type"] == "authorization_code"
    assert "client_secret" not in token_call[2]


async def test_options_flow(hass: HomeAssistant, kroger_api, setup_credentials, config_entry) -> None:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "scan_interval_hours": 6.0,
            "cart_modality": "PICKUP",
            "frequent_count": 10.0,
            "frequent_days": 60.0,
            "frequent_min_purchases": 3.0,
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    expected = {
        "scan_interval_hours": 6,
        "cart_modality": "PICKUP",
        "frequent_count": 10,
        "frequent_days": 60,
        "frequent_min_purchases": 3,
        "weekly_ad_enabled": True,
        "weekly_ad_zip": "47130",
    }
    assert {k: config_entry.options[k] for k in expected} == expected
    assert "coca-cola" in config_entry.options["weekly_ad_terms"]
    assert config_entry.runtime_data.coordinator.update_interval.total_seconds() == 6 * 3600
