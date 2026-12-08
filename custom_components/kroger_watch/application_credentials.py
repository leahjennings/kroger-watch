"""Application credentials (Kroger developer app) for Kroger Watch."""

from __future__ import annotations

import logging
from typing import cast

import aiohttp

from homeassistant.components.application_credentials import ClientCredential
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import OAUTH2_AUTHORIZE, OAUTH2_TOKEN

_LOGGER = logging.getLogger(__name__)


class KrogerOAuth2Implementation(config_entry_oauth2_flow.LocalOAuth2Implementation):
    """Kroger wants the client ID and secret as HTTP Basic auth on token calls."""

    async def _token_request(self, data: dict) -> dict:
        session = async_get_clientsession(self.hass)
        resp = await session.post(
            self.token_url,
            data=data,
            auth=aiohttp.BasicAuth(self.client_id, self.client_secret),
        )
        if resp.status >= 400:
            _LOGGER.error(
                "Kroger token request failed (%s): %s", resp.status, (await resp.text())[:300]
            )
        resp.raise_for_status()
        return cast(dict, await resp.json(content_type=None))


async def async_get_auth_implementation(
    hass: HomeAssistant, auth_domain: str, credential: ClientCredential
) -> config_entry_oauth2_flow.AbstractOAuth2Implementation:
    """Return the Kroger OAuth implementation."""
    return KrogerOAuth2Implementation(
        hass,
        auth_domain,
        credential.client_id,
        credential.client_secret,
        OAUTH2_AUTHORIZE,
        OAUTH2_TOKEN,
    )


async def async_get_description_placeholders(hass: HomeAssistant) -> dict[str, str]:
    """Text shown when adding the Kroger developer app credentials."""
    return {
        "developer_url": "https://developer.kroger.com/manage/apps",
        "redirect_url": "https://my.home-assistant.io/redirect/oauth",
    }
