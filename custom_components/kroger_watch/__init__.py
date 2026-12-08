"""Kroger Watch: price, sale and delivery alerts for your Kroger store."""

from __future__ import annotations

from dataclasses import dataclass

import aiohttp
import homeassistant.helpers.config_validation as cv
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.typing import ConfigType

from .api import KrogerApi, KrogerApiError, KrogerAuthError
from .const import DOMAIN
from .coordinator import KrogerCoordinator
from .services import async_setup_services
from .storage import KrogerStorage
from .weekly_ad import WeeklyAdCoordinator

PLATFORMS = [Platform.SENSOR, Platform.TEXT, Platform.TODO]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class KrogerRuntime:
    """Objects shared by the platforms and services."""

    api: KrogerApi
    storage: KrogerStorage
    coordinator: KrogerCoordinator
    weekly_ad: WeeklyAdCoordinator


type KrogerConfigEntry = ConfigEntry[KrogerRuntime]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register services once."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: KrogerConfigEntry) -> bool:
    """Set up Kroger Watch from a config entry."""
    implementation = (
        await config_entry_oauth2_flow.async_get_config_entry_implementation(hass, entry)
    )
    oauth_session = config_entry_oauth2_flow.OAuth2Session(hass, entry, implementation)

    async def _token() -> str:
        try:
            await oauth_session.async_ensure_token_valid()
        except aiohttp.ClientResponseError as err:
            if 400 <= err.status < 500:
                raise KrogerAuthError("Kroger login expired") from err
            raise KrogerApiError(f"Token refresh failed: {err}") from err
        except aiohttp.ClientError as err:
            raise KrogerApiError(f"Token refresh failed: {err}") from err
        return oauth_session.token["access_token"]

    api = KrogerApi(async_get_clientsession(hass), _token)
    storage = KrogerStorage(hass, entry.entry_id)
    await storage.async_load()

    coordinator = KrogerCoordinator(hass, entry, api, storage)
    await coordinator.async_config_entry_first_refresh()

    weekly_ad = WeeklyAdCoordinator(hass, entry, storage)
    # The weekly ad is unofficial; never let it block setup.
    await weekly_ad.async_refresh()

    entry.runtime_data = KrogerRuntime(
        api=api, storage=storage, coordinator=coordinator, weekly_ad=weekly_ad
    )

    entry.async_on_unload(
        async_track_time_change(
            hass, coordinator.async_daily_check, hour=4, minute=0, second=0
        )
    )
    entry.async_on_unload(entry.add_update_listener(_async_reload))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: KrogerConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: KrogerConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    runtime = getattr(entry, "runtime_data", None)
    if unloaded and runtime is not None:
        await runtime.storage.async_save()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: KrogerConfigEntry) -> None:
    """Delete stored data when the integration is removed."""
    await KrogerStorage(hass, entry.entry_id).async_remove()
