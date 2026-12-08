"""Constants for the Kroger Watch integration."""

from __future__ import annotations

DOMAIN = "kroger_watch"

API_BASE = "https://api.kroger.com/v1"
OAUTH2_AUTHORIZE = f"{API_BASE}/connect/oauth2/authorize"
OAUTH2_TOKEN = f"{API_BASE}/connect/oauth2/token"
SCOPES = ["product.compact", "cart.basic:write", "profile.compact"]

CONF_LOCATION_ID = "location_id"
CONF_LOCATION_NAME = "location_name"
CONF_ZIP = "zip_code"

DEFAULT_ZIP = "47130"
# Kroger Jeffersonville Commons (replaced the old E 10th St store).
PREFERRED_LOCATION_ID = "02400776"

OPT_SCAN_HOURS = "scan_interval_hours"
OPT_MODALITY = "cart_modality"
OPT_FREQUENT_COUNT = "frequent_count"
OPT_FREQUENT_DAYS = "frequent_days"
OPT_FREQUENT_MIN = "frequent_min_purchases"

DEFAULT_SCAN_HOURS = 3
DEFAULT_MODALITY = "DELIVERY"
DEFAULT_FREQUENT_COUNT = 15
DEFAULT_FREQUENT_DAYS = 90
DEFAULT_FREQUENT_MIN = 2

MODALITIES = ["DELIVERY", "PICKUP"]

OUT_OF_STOCK = "TEMPORARILY_OUT_OF_STOCK"

EVENT_SALE = f"{DOMAIN}_sale"
EVENT_AVAILABLE = f"{DOMAIN}_available"

SOURCE_WATCHLIST = "watchlist"
SOURCE_FREQUENT = "frequent"

SERVICE_ADD_TO_CART = "add_to_cart"
SERVICE_SEARCH = "search"
SERVICE_LOG_PURCHASE = "log_purchase"
SERVICE_REBUILD_FREQUENT = "rebuild_frequent"
SERVICE_STOP_WATCHING = "stop_watching"
SERVICE_WATCH = "watch"
