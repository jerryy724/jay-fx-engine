
"""
JAY CRYPTO TREND
Central configuration

All credentials are loaded from environment variables.
Never place actual API keys in this file.
"""

import os


def env_value(*names, default=""):
    """Return the first non-empty environment variable."""
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return default


def env_int(name, default):
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def env_float(name, default):
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


# ============================================================
# BRAND
# ============================================================

BRAND = "JAY CRYPTO TREND"
TIMEZONE = "UTC"


# ============================================================
# TELEGRAM
# ============================================================

BOT_TOKEN = env_value(
    "BOT_TOKEN",
    "TELEGRAM_BOT_TOKEN"
)

CRYPTO_CHANNEL_ID = env_value(
    "CRYPTO_CHANNEL_ID",
    "VIP_CHAT_ID",
    "FREE_CHAT_ID",
    "CHAT_ID"
)

ADMIN_CHAT_ID = env_value(
    "ADMIN_CHAT_ID"
)

SIGNAL_CHAT_ID = CRYPTO_CHANNEL_ID


# ============================================================
# MARKET DATA PROVIDERS
# ============================================================

BINANCE_ENDPOINTS = [
    "https://api.binance.com/api/v3",
    "https://data-api.binance.vision/api/v3",
    "https://api1.binance.com/api/v3",
]

TWELVEDATA_API_KEYS = tuple(dict.fromkeys(
    key for key in [
        env_value("TWELVE_DATA_API_KEY"),
        env_value("TWELVEDATA_API_KEY"),
        env_value("TWELVE_DATA_API_KEY_2"),
        env_value("TWELVE_DATA_API_KEY_3"),
        env_value("TWELVE_DATA_API_KEY_4"),
    ] if key
))

TWELVEDATA_API_KEY = (
    TWELVEDATA_API_KEYS[0]
    if TWELVEDATA_API_KEYS else ""
)

CRYPTOPANIC_TOKEN = env_value(
    "CRYPTOPANIC_TOKEN"
)

HTTP_TIMEOUT = env_int("HTTP_TIMEOUT", 12)
HTTP_RETRIES = env_int("HTTP_RETRIES", 3)


# ============================================================
# MARKET UNIVERSE
# ============================================================

ASSETS = {
    "BTC/USD": {
        "name": "BITCOIN",
        "ticker": "BTC",
        "binance": "BTCUSDT",
    },
    "ETH/USD": {
        "name": "ETHEREUM",
        "ticker": "ETH",
        "binance": "ETHUSDT",
    },
}


# ============================================================
# STRATEGY TIMEFRAMES
# ============================================================

DAILY_TIMEFRAME = "1day"
TREND_TIMEFRAME = "4h"
ENTRY_TIMEFRAME = "1h"

DAILY_CANDLES_REQUIRED = 260
FOUR_HOUR_CANDLES_REQUIRED = 260
HOURLY_CANDLES_REQUIRED = 260


# ============================================================
# DAILY TREND CONFIGURATION
# ============================================================

DAILY_EMA_FAST = 50
DAILY_EMA_SLOW = 200


# ============================================================
# FOUR-HOUR TREND CONFIGURATION
# ============================================================

FOUR_HOUR_EMA_FAST = 50
FOUR_HOUR_EMA_SLOW = 200


# ============================================================
# ONE-HOUR ENTRY CONFIGURATION
# ============================================================

ENTRY_EMA_FAST = 20
ENTRY_EMA_SLOW = 50

RSI_PERIOD = 14
ATR_PERIOD = 14
ADX_PERIOD = 14

ADX_MINIMUM = 15.0

RSI_BUY_MINIMUM = 50.0
RSI_SELL_MAXIMUM = 50.0


# ============================================================
# RISK AND TARGET CONFIGURATION
# ============================================================

STOP_ATR_MULTIPLE = 1.5

TAKE_PROFIT_R = (
    1.0,
    2.0,
    3.0,
)

TAKE_PROFIT_WEIGHTS = (
    0.40,
    0.30,
    0.30,
)

MAX_HOLD_HOURS = 72

MAX_OPEN_TRADES = 2

MAX_SIGNALS_PER_HOUR = 1

ONE_OPEN_TRADE_PER_ASSET = True


# ============================================================
# BTC / ETH ROTATION
# ============================================================

ROTATION_ENABLED = True

ROTATION_ASSETS = (
    "BTC/USD",
    "ETH/USD",
)

# Rotation priority alternates after successful publications.
# If the preferred asset is invalid, the other valid asset
# may be selected. Only one signal is published per hour.

ROTATION_FALLBACK_ENABLED = True


# ============================================================
# PRE-ALERT AND CONFIRMATION
# ============================================================

PREALERT_MINUTE = 0
CONFIRMATION_MINUTE = 5

PREALERT_EXPIRY_MINUTES = 15

MAX_ENTRY_GAP_ATR = 1.5


# ============================================================
# MARKET DATA FRESHNESS
# ============================================================

MAX_HOURLY_DATA_AGE_MINUTES = 90

MAX_FOUR_HOUR_DATA_AGE_HOURS = 8

MAX_DAILY_DATA_AGE_HOURS = 28


# ============================================================
# MARKET INTELLIGENCE
# ============================================================

NEWS_ENABLED = True

NEWS_LOOKBACK_HOURS = 4

NEWS_FAILURE_POLICY = "WARN"

# WARN:
# Continue strategy evaluation but notify the administrator
# that news verification was unavailable.
#
# BLOCK:
# Prevent new signals if the news provider is unavailable.


# ============================================================
# EXECUTION MODE
# ============================================================

CRYPTO_MODE = env_value(
    "CRYPTO_MODE",
    default="live"
).lower()

if CRYPTO_MODE not in ("live", "shadow"):
    raise ValueError(
        "CRYPTO_MODE must be either live or shadow."
    )


# ============================================================
# STATE STORAGE
# ============================================================

STATE_DIRECTORY = "data"

LIVE_STATE_FILE = (
    "data/crypto_hourly_state_live.json"
)

SHADOW_STATE_FILE = (
    "data/crypto_hourly_state_shadow.json"
)

STATE_FILE = (
    SHADOW_STATE_FILE
    if CRYPTO_MODE == "shadow"
    else LIVE_STATE_FILE
)
