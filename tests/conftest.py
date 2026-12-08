"""Fixtures for Kroger Watch tests."""

from __future__ import annotations

import copy
import time
from typing import Any

import pytest
from yarl import URL

from homeassistant.components.application_credentials import (
    ClientCredential,
    async_import_client_credential,
)
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.kroger_watch.const import (
    API_BASE,
    CONF_LOCATION_ID,
    CONF_LOCATION_NAME,
    DOMAIN,
)

CLIENT_ID = "client-id"
CLIENT_SECRET = "client-secret"
LOCATION_ID = "02400776"
MILK = "0001111041700"
EGGS = "0001111060933"


def product(pid: str, desc: str, regular: float, promo: float, stock: str, delivery: bool) -> dict:
    return {
        "productId": pid,
        "upc": pid,
        "description": desc,
        "brand": "Kroger",
        "productPageURI": f"/p/x/{pid}?cid=abc",
        "images": [
            {"perspective": "front", "sizes": [{"size": "medium", "url": f"https://img/{pid}.jpg"}]}
        ],
        "items": [
            {
                "itemId": pid,
                "size": "1 gal",
                "price": {"regular": regular, "promo": promo},
                "inventory": {"stockLevel": stock},
                "fulfillment": {
                    "curbside": True,
                    "delivery": delivery,
                    "inStore": True,
                    "shiptohome": False,
                },
            }
        ],
    }


BASE_PRODUCTS = {
    MILK: product(MILK, "Kroger 2% Reduced Fat Milk", 3.49, 2.99, "HIGH", True),
    EGGS: product(EGGS, "Kroger Grade A Large Eggs", 4.29, 0, "TEMPORARILY_OUT_OF_STOCK", False),
}
BASE_PRODUCTS[MILK]["allergens"] = [
    {"name": "Milk and its derivatives", "levelOfContainmentName": "Contains"},
    {"name": "Wheat", "levelOfContainmentName": "May Contain"},
]
BASE_PRODUCTS[EGGS]["allergens"] = [
    {"name": "Eggs", "levelOfContainmentName": "Contains"},
    {"name": "Milk", "levelOfContainmentName": "Does Not Contain"},
]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Allow loading custom_components."""
    return


@pytest.fixture
def products() -> dict[str, dict]:
    """Mutable product catalog the mocks serve."""
    return copy.deepcopy(BASE_PRODUCTS)


FLIPP_SEARCH = "https://backflipp.wishabi.com/flipp/items/search"


@pytest.fixture
def flipp_items() -> dict[str, list[dict]]:
    """Weekly ad items Flipp returns, by search term."""
    return {}


@pytest.fixture
def delivery_by_location() -> dict[str, set[str]]:
    """Per-location override of which products have delivery=true."""
    return {}


@pytest.fixture
def batch_quirk() -> dict[str, int]:
    """Location -> batch size at/above which Kroger reports delivery=true for everything."""
    return {}


@pytest.fixture
def dth_ids() -> set[str] | None:
    """Products Kroger returns for filter.fulfillment=dth (None: follow the flag)."""
    return None


@pytest.fixture
def kroger_api(
    aioclient_mock: AiohttpClientMocker,
    products: dict[str, dict],
    flipp_items: dict[str, list[dict]],
    request: pytest.FixtureRequest,
) -> AiohttpClientMocker:
    """Mock the Kroger REST API."""

    async def products_side_effect(method: str, url: URL, data: Any) -> AiohttpClientMockResponse:
        query = url.query
        if "filter.productId" in query:
            ids = query["filter.productId"].split(",")
            body = {"data": [products[i] for i in ids if i in products]}
        else:
            # Like Kroger: every word must match.
            term = query.get("filter.term", "").lower()
            body = {
                "data": [
                    p for p in products.values() if all(w in p["description"].lower() for w in term.split())
                ]
            }
        loc = query.get("filter.locationId", "")
        quirk = request.getfixturevalue("batch_quirk").get(loc)
        if quirk and "filter.productId" in query and len(query["filter.productId"].split(",")) >= quirk:
            body = copy.deepcopy(body)
            for p in body["data"]:
                p["items"][0]["fulfillment"]["delivery"] = True
            return AiohttpClientMockResponse(method, url, json=body)
        override = request.getfixturevalue("delivery_by_location").get(loc)
        if override is not None:
            body = copy.deepcopy(body)
            for p in body["data"]:
                p["items"][0]["fulfillment"]["delivery"] = p["productId"] in override
        if query.get("filter.fulfillment") == "dth":
            override = request.getfixturevalue("dth_ids")
            allowed = (
                override
                if override is not None
                else {pid for pid, p in products.items() if p["items"][0]["fulfillment"]["delivery"]}
            )
            body = {"data": [p for p in body["data"] if p["productId"] in allowed]}
        return AiohttpClientMockResponse(method, url, json=body)

    aioclient_mock.get(f"{API_BASE}/products", side_effect=products_side_effect)

    async def single_side_effect(method: str, url: URL, data: Any) -> AiohttpClientMockResponse:
        pid = url.path.rsplit("/", 1)[-1]
        raw = products.get(pid)
        return AiohttpClientMockResponse(method, url, json={"data": raw} if raw else {"data": None})

    import re as _re

    aioclient_mock.get(_re.compile(r"/v1/products/\d{13}"), side_effect=single_side_effect)
    aioclient_mock.get(f"{API_BASE}/identity/profile", json={"data": {"id": "profile-123"}})
    aioclient_mock.get(
        f"{API_BASE}/locations",
        json={
            "data": [
                {
                    "locationId": "02400999",
                    "name": "Kroger Somewhere Else",
                    "address": {"addressLine1": "1 Main St", "city": "Clarksville", "state": "IN", "zipCode": "47129"},
                },
                {
                    "locationId": LOCATION_ID,
                    "name": "Jeffersonville Commons",
                    "address": {"addressLine1": "1027 Jeffersonville Commons Dr", "city": "Jeffersonville", "state": "IN", "zipCode": "47130"},
                },
            ]
        },
    )
    aioclient_mock.put(f"{API_BASE}/cart/add", status=204)

    async def flipp_side_effect(method: str, url: URL, data: Any) -> AiohttpClientMockResponse:
        assert url.query["postal_code"] == "47130"
        items = flipp_items.get(url.query["q"], [])
        return AiohttpClientMockResponse(method, url, json={"items": items, "ecom_items": []})

    aioclient_mock.get(FLIPP_SEARCH, side_effect=flipp_side_effect)
    return aioclient_mock


@pytest.fixture
async def setup_credentials(hass: HomeAssistant) -> None:
    """Import the Kroger developer app credentials."""
    assert await async_setup_component(hass, "application_credentials", {})
    await async_import_client_credential(
        hass, DOMAIN, ClientCredential(CLIENT_ID, CLIENT_SECRET), DOMAIN
    )


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """A configured Kroger Watch entry with a valid token."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Kroger Jeffersonville Commons",
        unique_id="profile-123",
        data={
            "auth_implementation": DOMAIN,
            "token": {
                "access_token": "access",
                "refresh_token": "refresh",
                "expires_in": 1800,
                "expires_at": time.time() + 1800,
                "token_type": "bearer",
            },
            CONF_LOCATION_ID: LOCATION_ID,
            CONF_LOCATION_NAME: "Jeffersonville Commons",
        },
    )
    entry.add_to_hass(hass)
    return entry
