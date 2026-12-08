"""Services: add to cart, search, log a purchase, rebuild the frequent list."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import voluptuous as vol

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import homeassistant.helpers.config_validation as cv

from .api import KrogerApiError, pick_best_match
from .const import (
    DEFAULT_MODALITY,
    DOMAIN,
    MODALITIES,
    OPT_MODALITY,
    SERVICE_ADD_TO_CART,
    SERVICE_LOG_PURCHASE,
    SERVICE_REBUILD_FREQUENT,
    SERVICE_SEARCH,
)

if TYPE_CHECKING:
    from . import KrogerConfigEntry

ATTR_PRODUCT_ID = "product_id"
ATTR_TERM = "term"
ATTR_QUANTITY = "quantity"
ATTR_MODALITY = "modality"
ATTR_LIMIT = "limit"

ADD_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_PRODUCT_ID): cv.string,
            vol.Optional(ATTR_TERM): cv.string,
            vol.Optional(ATTR_QUANTITY, default=1): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=50)
            ),
            vol.Optional(ATTR_MODALITY): vol.In(MODALITIES),
        }
    ),
    cv.has_at_least_one_key(ATTR_PRODUCT_ID, ATTR_TERM),
)

LOG_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_PRODUCT_ID): cv.string,
            vol.Optional(ATTR_TERM): cv.string,
            vol.Optional(ATTR_QUANTITY, default=1): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=50)
            ),
        }
    ),
    cv.has_at_least_one_key(ATTR_PRODUCT_ID, ATTR_TERM),
)

SEARCH_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_TERM): cv.string,
        vol.Optional(ATTR_LIMIT, default=10): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=50)
        ),
    }
)


def _entry(hass: HomeAssistant) -> KrogerConfigEntry:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError("Kroger Watch is not set up or not loaded")
    return entries[0]


async def _resolve(entry: KrogerConfigEntry, call: ServiceCall) -> tuple[str, str]:
    """Return (product_id, name) for a call with product_id or term."""
    runtime = entry.runtime_data
    coordinator = runtime.coordinator
    try:
        if pid := call.data.get(ATTR_PRODUCT_ID):
            product = (coordinator.data or {}).get(pid)
            if product is None:
                found = await runtime.api.async_get_products([pid], coordinator.location_id)
                product = found.get(pid)
            return pid, product.display_name if product else pid
        results = await runtime.api.async_search_products(
            call.data[ATTR_TERM], coordinator.location_id
        )
    except KrogerApiError as err:
        raise HomeAssistantError(str(err)) from err
    best = pick_best_match(results)
    if best is None:
        raise ServiceValidationError(f"No Kroger product found for '{call.data[ATTR_TERM]}'")
    return best.product_id, best.display_name


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register integration services."""

    async def add_to_cart(call: ServiceCall) -> ServiceResponse:
        entry = _entry(hass)
        product_id, name = await _resolve(entry, call)
        quantity = call.data[ATTR_QUANTITY]
        modality = call.data.get(ATTR_MODALITY) or entry.options.get(
            OPT_MODALITY, DEFAULT_MODALITY
        )
        try:
            await entry.runtime_data.api.async_add_to_cart([(product_id, quantity)], modality)
        except KrogerApiError as err:
            raise HomeAssistantError(f"Could not add {name} to your cart: {err}") from err
        entry.runtime_data.coordinator.log_purchase(product_id, name, quantity)
        return {"product_id": product_id, "name": name, "quantity": quantity}

    async def log_purchase(call: ServiceCall) -> None:
        entry = _entry(hass)
        product_id, name = await _resolve(entry, call)
        entry.runtime_data.coordinator.log_purchase(product_id, name, call.data[ATTR_QUANTITY])

    async def search(call: ServiceCall) -> ServiceResponse:
        entry = _entry(hass)
        coordinator = entry.runtime_data.coordinator
        try:
            results = await entry.runtime_data.api.async_search_products(
                call.data[ATTR_TERM], coordinator.location_id, call.data[ATTR_LIMIT]
            )
        except KrogerApiError as err:
            raise HomeAssistantError(str(err)) from err
        products: list[dict[str, Any]] = [p.as_dict() for p in results]
        return {"products": products}

    async def rebuild_frequent(call: ServiceCall) -> ServiceResponse:
        entry = _entry(hass)
        frequent = entry.runtime_data.coordinator.rebuild_frequent()
        await entry.runtime_data.coordinator.async_request_refresh()
        return {"frequent": frequent}

    hass.services.async_register(
        DOMAIN,
        SERVICE_ADD_TO_CART,
        add_to_cart,
        schema=ADD_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_LOG_PURCHASE, log_purchase, schema=LOG_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SEARCH,
        search,
        schema=SEARCH_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_REBUILD_FREQUENT,
        rebuild_frequent,
        supports_response=SupportsResponse.OPTIONAL,
    )
