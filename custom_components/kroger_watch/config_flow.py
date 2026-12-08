"""Config flow: sign in to Kroger, then choose a store."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .api import KrogerApi, KrogerApiError, Location
from .const import (
    CONF_LOCATION_ID,
    CONF_LOCATION_NAME,
    CONF_ZIP,
    DEFAULT_AD_FILTER,
    DEFAULT_AD_TERMS,
    DEFAULT_FREQUENT_COUNT,
    DEFAULT_FREQUENT_DAYS,
    DEFAULT_FREQUENT_MIN,
    DEFAULT_MODALITY,
    DEFAULT_SCAN_HOURS,
    DEFAULT_ZIP,
    DOMAIN,
    MODALITIES,
    OPT_AD_ENABLED,
    OPT_AD_FILTER,
    OPT_AD_TERMS,
    OPT_AD_ZIP,
    OPT_ALLERGENS,
    OPT_DELIVERY_LOCATION,
    OPT_FREQUENT_COUNT,
    OPT_FREQUENT_DAYS,
    OPT_FREQUENT_MIN,
    OPT_MODALITY,
    OPT_SCAN_HOURS,
    PREFERRED_LOCATION_ID,
    SCOPES,
)


class OAuth2FlowHandler(
    config_entry_oauth2_flow.AbstractOAuth2FlowHandler, domain=DOMAIN
):
    """Sign in with a Kroger account."""

    DOMAIN = DOMAIN
    VERSION = 1

    def __init__(self) -> None:
        super().__init__()
        self._oauth_data: dict[str, Any] = {}
        self._locations: list[Location] = []

    @property
    def logger(self) -> logging.Logger:
        return logging.getLogger(__name__)

    @property
    def extra_authorize_data(self) -> dict[str, Any]:
        return {"scope": " ".join(SCOPES)}

    def _api(self) -> KrogerApi:
        token = self._oauth_data["token"]["access_token"]

        async def _token() -> str:
            return token

        return KrogerApi(async_get_clientsession(self.hass), _token)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="reauth_confirm")
        return await self.async_step_user()

    async def async_oauth_create_entry(self, data: dict[str, Any]) -> ConfigFlowResult:
        self._oauth_data = data
        try:
            profile_id = await self._api().async_get_profile_id()
        except KrogerApiError as err:
            self.logger.error("Could not read Kroger profile: %s", err)
            return self.async_abort(reason="cannot_connect")

        await self.async_set_unique_id(profile_id)
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data_updates=data
            )
        self._abort_if_unique_id_configured()
        return await self.async_step_store()

    async def async_step_store(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the ZIP code to search near."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                self._locations = await self._api().async_find_locations(
                    user_input[CONF_ZIP].strip()
                )
            except KrogerApiError as err:
                self.logger.error("Kroger store search failed: %s", err)
                errors["base"] = "cannot_connect"
            else:
                if self._locations:
                    return await self.async_step_pick_store()
                errors["base"] = "no_stores"

        return self.async_show_form(
            step_id="store",
            data_schema=vol.Schema(
                {vol.Required(CONF_ZIP, default=DEFAULT_ZIP): str}
            ),
            errors=errors,
        )

    async def async_step_pick_store(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose one store from the search results."""
        if user_input is not None:
            location = next(
                loc for loc in self._locations if loc.location_id == user_input[CONF_LOCATION_ID]
            )
            return self.async_create_entry(
                title=f"Kroger {location.name}",
                data={
                    **self._oauth_data,
                    CONF_LOCATION_ID: location.location_id,
                    CONF_LOCATION_NAME: location.name,
                },
            )

        ids = [loc.location_id for loc in self._locations]
        default = next(
            (
                loc.location_id
                for loc in self._locations
                if loc.location_id == PREFERRED_LOCATION_ID
            ),
            next(
                (
                    loc.location_id
                    for loc in self._locations
                    if "10th" in loc.address.lower()
                ),
                ids[0],
            ),
        )
        return self.async_show_form(
            step_id="pick_store",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_LOCATION_ID, default=default): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=loc.location_id, label=loc.label)
                                for loc in self._locations
                            ],
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return KrogerOptionsFlow()


def _number(minimum: int, maximum: int, unit: str | None = None) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=minimum, max=maximum, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement=unit
        )
    )


class KrogerOptionsFlow(OptionsFlow):
    """Polling, cart and 'frequently bought' settings."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            data = dict(user_input)
            for key in (OPT_SCAN_HOURS, OPT_FREQUENT_COUNT, OPT_FREQUENT_DAYS, OPT_FREQUENT_MIN):
                data[key] = int(data[key])
            return self.async_create_entry(data=data)

        opts = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    OPT_SCAN_HOURS, default=opts.get(OPT_SCAN_HOURS, DEFAULT_SCAN_HOURS)
                ): _number(1, 24, "hours"),
                vol.Required(
                    OPT_MODALITY, default=opts.get(OPT_MODALITY, DEFAULT_MODALITY)
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=MODALITIES, mode=SelectSelectorMode.LIST, translation_key="modality"
                    )
                ),
                vol.Required(
                    OPT_FREQUENT_COUNT,
                    default=opts.get(OPT_FREQUENT_COUNT, DEFAULT_FREQUENT_COUNT),
                ): _number(0, 50, "items"),
                vol.Required(
                    OPT_FREQUENT_DAYS,
                    default=opts.get(OPT_FREQUENT_DAYS, DEFAULT_FREQUENT_DAYS),
                ): _number(14, 365, "days"),
                vol.Required(
                    OPT_FREQUENT_MIN,
                    default=opts.get(OPT_FREQUENT_MIN, DEFAULT_FREQUENT_MIN),
                ): _number(1, 10, "purchases"),
                vol.Optional(
                    OPT_DELIVERY_LOCATION, default=opts.get(OPT_DELIVERY_LOCATION, "")
                ): TextSelector(),
                vol.Optional(
                    OPT_ALLERGENS, default=opts.get(OPT_ALLERGENS, "")
                ): TextSelector(),
                vol.Required(
                    OPT_AD_ENABLED, default=opts.get(OPT_AD_ENABLED, True)
                ): BooleanSelector(),
                vol.Required(
                    OPT_AD_ZIP, default=opts.get(OPT_AD_ZIP, DEFAULT_ZIP)
                ): TextSelector(),
                vol.Required(
                    OPT_AD_TERMS, default=opts.get(OPT_AD_TERMS, DEFAULT_AD_TERMS)
                ): TextSelector(),
                vol.Optional(
                    OPT_AD_FILTER, default=opts.get(OPT_AD_FILTER, DEFAULT_AD_FILTER)
                ): TextSelector(),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
