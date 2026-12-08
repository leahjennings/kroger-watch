"""Application credentials (Kroger developer app) for Kroger Watch."""

from __future__ import annotations

import logging
from typing import cast

import aiohttp
from homeassistant.components.application_credentials import ClientCredential
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_entry_oauth2_flow, http
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import OAUTH2_AUTHORIZE, OAUTH2_TOKEN

_LOGGER = logging.getLogger(__name__)


CALLBACK_PATH = config_entry_oauth2_flow.AUTH_CALLBACK_PATH


class KrogerOAuth2Implementation(config_entry_oauth2_flow.LocalOAuth2Implementation):
    """Kroger OAuth with two tweaks.

    1. Kroger wants the client ID and secret as HTTP Basic auth on token calls.
    2. Kroger sends you straight back to the Home Assistant address you started
       from, instead of through my.home-assistant.io. On a phone, the
       my.home-assistant.io link opens the HA app and loses the setup window.
    """

    @property
    def redirect_uri(self) -> str:
        req = http.current_request.get()
        base = req.headers.get(config_entry_oauth2_flow.HEADER_FRONTEND_BASE) if req else None
        if base is None and req is not None:
            base = f"{req.scheme}://{req.host}"
        if base is None:
            return super().redirect_uri
        return f"{base.rstrip('/')}{CALLBACK_PATH}"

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
    try:
        base = get_url(hass, prefer_external=True)
        redirect = f"{base}{CALLBACK_PATH}"
    except NoURLAvailableError:
        redirect = f"https://YOUR-HOME-ASSISTANT-ADDRESS{CALLBACK_PATH}"
    return {
        "developer_url": "https://developer.kroger.com/manage/apps",
        "redirect_url": redirect,
    }
