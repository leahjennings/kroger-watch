"""Services: add to cart, search, log a purchase, rebuild the frequent list."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import homeassistant.helpers.config_validation as cv
import voluptuous as vol
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.update_coordinator import UpdateFailed

from .api import KrogerApiError, deliverable_at, pick_best_match
from .const import (
    DEFAULT_MODALITY,
    DOMAIN,
    MODALITIES,
    OPT_MODALITY,
    SERVICE_ADD_TO_CART,
    SERVICE_CHECK_WEEKLY_AD,
    SERVICE_FIND_DELIVERY_LOCATION,
    SERVICE_INSPECT_PRODUCT,
    SERVICE_LOG_PURCHASE,
    SERVICE_REBUILD_FREQUENT,
    SERVICE_SEARCH,
    SERVICE_STOP_WATCHING,
    SERVICE_WATCH,
)
from .weekly_ad import matches_filter, split_terms

if TYPE_CHECKING:
    from . import KrogerConfigEntry

ATTR_PRODUCT_ID = "product_id"
ATTR_TERM = "term"
ATTR_QUANTITY = "quantity"
ATTR_MODALITY = "modality"
ATTR_LIMIT = "limit"
ATTR_ENTITY_ID = "entity_id"

ADD_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
            vol.Optional(ATTR_PRODUCT_ID): cv.string,
            vol.Optional(ATTR_TERM): cv.string,
            vol.Optional(ATTR_QUANTITY, default=1): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=50)
            ),
            vol.Optional(ATTR_MODALITY): vol.In(MODALITIES),
        }
    ),
    cv.has_at_least_one_key(ATTR_ENTITY_ID, ATTR_PRODUCT_ID, ATTR_TERM),
)

STOP_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
            vol.Optional(ATTR_PRODUCT_ID): cv.string,
        }
    ),
    cv.has_at_least_one_key(ATTR_ENTITY_ID, ATTR_PRODUCT_ID),
)

WATCH_SCHEMA = vol.Schema({vol.Required(ATTR_TERM): cv.string})

CHECK_AD_SCHEMA = vol.Schema({vol.Optional(ATTR_TERM): cv.string})

ATTR_DELIVERABLE = "deliverable"
ATTR_NOT_DELIVERABLE = "not_deliverable"
ATTR_RADIUS = "radius"
FIND_DELIVERY_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DELIVERABLE): cv.string,
        vol.Optional(ATTR_NOT_DELIVERABLE): cv.string,
        vol.Optional(ATTR_RADIUS, default=50): vol.All(
            vol.Coerce(int), vol.Range(min=5, max=100)
        ),
        vol.Optional(ATTR_LIMIT, default=50): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=200)
        ),
    }
)


ATTR_LOCATION_ID = "location_id"
INSPECT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PRODUCT_ID): cv.string,
        vol.Optional(ATTR_LOCATION_ID): cv.string,
    }
)


def _pid(hass: HomeAssistant, value: str) -> str:
    """A product ID from a product ID or a Kroger Watch product sensor."""
    value = value.strip()
    if "." in value:
        return _product_id_from_entity(hass, value)
    return value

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


def _product_id_from_entity(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    pid = state.attributes.get(ATTR_PRODUCT_ID) if state else None
    if not pid:
        raise ServiceValidationError(f"{entity_id} is not a Kroger Watch product")
    return str(pid)


async def _resolve(entry: KrogerConfigEntry, call: ServiceCall) -> tuple[str, str]:
    """Return (product_id, name) for a call with entity_id, product_id or term."""
    runtime = entry.runtime_data
    coordinator = runtime.coordinator
    pid = call.data.get(ATTR_PRODUCT_ID)
    if entity_id := call.data.get(ATTR_ENTITY_ID):
        pid = _product_id_from_entity(call.hass, entity_id)
    try:
        if pid:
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

    async def stop_watching(call: ServiceCall) -> None:
        entry = _entry(hass)
        pid = call.data.get(ATTR_PRODUCT_ID)
        if entity_id := call.data.get(ATTR_ENTITY_ID):
            pid = _product_id_from_entity(hass, entity_id)
        coordinator = entry.runtime_data.coordinator
        if not coordinator.stop_watching(pid):
            raise ServiceValidationError(f"Product {pid} is not being watched")
        await coordinator.async_refresh()

    async def watch(call: ServiceCall) -> None:
        entry = _entry(hass)
        coordinator = entry.runtime_data.coordinator
        coordinator.add_watch(call.data[ATTR_TERM])
        await coordinator.async_refresh()

    async def check_weekly_ad(call: ServiceCall) -> ServiceResponse:
        """Show every Kroger weekly-ad item for a term, and which count as deals."""
        entry = _entry(hass)
        weekly_ad = entry.runtime_data.weekly_ad
        terms = split_terms(call.data.get(ATTR_TERM) or "") or weekly_ad.terms
        try:
            items = await weekly_ad.async_search(terms)
        except UpdateFailed as err:
            raise HomeAssistantError(str(err)) from err
        if not call.data.get(ATTR_TERM):
            await weekly_ad.async_refresh()
        return {
            "zip_code": weekly_ad.zip_code,
            "terms": terms,
            "kroger_items": [
                {
                    **item.as_dict(),
                    "multi_buy": item.is_multi_buy,
                    "passes_filter": matches_filter(item, weekly_ad.filters),
                    "text": item.all_text,
                }
                for item in items
            ],
        }

    async def find_delivery_location(call: ServiceCall) -> ServiceResponse:
        """Check two products' delivery flags at every nearby Kroger location.

        Give one item the Kroger app says IS deliverable and (ideally) one it
        says is NOT. Locations where the first is deliverable and the second
        isn't are candidates for where your Kroger Delivery comes from.
        """
        entry = _entry(hass)
        runtime = entry.runtime_data
        yes = _pid(hass, call.data[ATTR_DELIVERABLE])
        no = _pid(hass, call.data[ATTR_NOT_DELIVERABLE]) if call.data.get(ATTR_NOT_DELIVERABLE) else None
        ids = [yes] + ([no] if no else [])
        zip_code = runtime.weekly_ad.zip_code
        try:
            locations = await runtime.api.async_find_locations(
                zip_code, limit=call.data[ATTR_LIMIT], radius=call.data[ATTR_RADIUS]
            )
        except KrogerApiError as err:
            raise HomeAssistantError(str(err)) from err

        def flags(product):
            if product is None:
                return "not carried"
            return {
                "deliverable": deliverable_at(product),
                "delivery_flag": product.delivery,
                "stock": product.stock_level,
                "price": product.regular_price,
                "pickup": product.curbside,
                "in_store": product.in_store,
            }

        results = []
        candidates = []
        for loc in locations:
            try:
                found = await runtime.api.async_get_products_one_by_one(ids, loc.location_id)
            except KrogerApiError as err:
                results.append({"location_id": loc.location_id, "error": str(err)})
                continue
            a, b = found.get(yes), found.get(no) if no else None
            row = {
                "location_id": loc.location_id,
                "name": loc.name,
                "chain": loc.chain,
                "address": f"{loc.address}, {loc.city}",
                "deliverable_item": flags(a),
            }
            if no:
                row["not_deliverable_item"] = flags(b)
            results.append(row)
            if deliverable_at(a) and (not no or not deliverable_at(b)):
                candidates.append(row)
        return {
            "store": runtime.coordinator.location_id,
            "zip_code": zip_code,
            "locations_checked": len(locations),
            "candidates": candidates,
            "all_locations": results,
        }

    async def inspect_product(call: ServiceCall) -> ServiceResponse:
        """What Kroger returns for one product, alone vs. in a batch vs. by ID."""
        entry = _entry(hass)
        coordinator = entry.runtime_data.coordinator
        pid = _pid(hass, call.data[ATTR_PRODUCT_ID])
        location = (
            call.data.get(ATTR_LOCATION_ID)
            or coordinator.delivery_location_id
            or coordinator.location_id
        ).strip()
        others = [p for p in coordinator.sources if p != pid]
        try:
            return await entry.runtime_data.api.async_inspect(pid, location, others)
        except KrogerApiError as err:
            raise HomeAssistantError(str(err)) from err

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
        DOMAIN, SERVICE_STOP_WATCHING, stop_watching, schema=STOP_SCHEMA
    )
    hass.services.async_register(DOMAIN, SERVICE_WATCH, watch, schema=WATCH_SCHEMA)
    hass.services.async_register(
        DOMAIN,
        SERVICE_INSPECT_PRODUCT,
        inspect_product,
        schema=INSPECT_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_FIND_DELIVERY_LOCATION,
        find_delivery_location,
        schema=FIND_DELIVERY_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CHECK_WEEKLY_AD,
        check_weekly_ad,
        schema=CHECK_AD_SCHEMA,
        supports_response=SupportsResponse.ONLY,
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
