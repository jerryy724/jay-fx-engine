
"""
JAY CRYPTO TREND
DATA CLIENT — VERSION 2

Primary provider:
    Binance Public API

Fallback provider:
    Twelve Data API

Responsibilities:
    - Fetch live prices.
    - Fetch historical OHLCV candles.
    - Retry failed requests.
    - Rotate Twelve Data API keys.
    - Validate market data.
    - Normalise timestamps to UTC.
    - Reject malformed or incomplete responses.

This module does not generate trading signals.
"""

import os
import time
import math
import requests

from datetime import datetime, timezone
from urllib.parse import urljoin

import config


# ============================================================
# CONFIGURATION
# ============================================================

BINANCE_ENDPOINTS = getattr(
    config,
    "BINANCE_ENDPOINTS",
    [
        "https://api.binance.com/api/v3",
        "https://data-api.binance.vision/api/v3",
        "https://api1.binance.com/api/v3",
    ],
)

HTTP_TIMEOUT = getattr(config, "HTTP_TIMEOUT", 12)
HTTP_RETRIES = getattr(config, "HTTP_RETRIES", 3)

TWELVEDATA_API_KEYS = getattr(
    config,
    "TWELVEDATA_API_KEYS",
    (),
)

if not TWELVEDATA_API_KEYS:
    fallback_key = getattr(
        config,
        "TWELVEDATA_API_KEY",
        "",
    )
    TWELVEDATA_API_KEYS = (fallback_key,) if fallback_key else ()

TWELVEDATA_BASE_URL = "https://api.twelvedata.com"

BINANCE_INTERVALS = {
    "15m": "15m",
    "30m": "30m",
    "1h": "1h",
    "2h": "2h",
    "4h": "4h",
    "6h": "6h",
    "8h": "8h",
    "12h": "12h",
    "1d": "1d",
    "1day": "1d",
    "1w": "1w",
}

TWELVEDATA_INTERVALS = {
    "15m": "15min",
    "30m": "30min",
    "1h": "1h",
    "2h": "2h",
    "4h": "4h",
    "6h": "6h",
    "8h": "8h",
    "12h": "12h",
    "1d": "1day",
    "1day": "1day",
    "1w": "1week",
}


# ============================================================
# HTTP SESSION
# ============================================================

SESSION = requests.Session()

SESSION.headers.update({
    "User-Agent": "Jay-Crypto-Trend/2.0",
    "Accept": "application/json",
})


# ============================================================
# PROVIDER STATUS
# ============================================================

LAST_DATA_SOURCE = None
LAST_DATA_ERROR = None

API_KEY_INDEX = 0


def set_data_status(source=None, error=None):
    global LAST_DATA_SOURCE
    global LAST_DATA_ERROR

    LAST_DATA_SOURCE = source
    LAST_DATA_ERROR = error


# ============================================================
# SYMBOL NORMALISATION
# ============================================================

def normalise_pair(pair):
    """
    Convert BTC/USD into BTCUSDT for Binance.
    """

    pair = str(pair).upper().strip()

    mapping = {
        "BTC/USD": "BTCUSDT",
        "ETH/USD": "ETHUSDT",
        "BTCUSDT": "BTCUSDT",
        "ETHUSDT": "ETHUSDT",
    }

    if pair in mapping:
        return mapping[pair]

    return pair.replace("/", "").replace("USD", "USDT")


def normalise_twelvedata_symbol(pair):
    """
    Twelve Data symbol representation.

    Preserve the slash for crypto pairs.
    """

    pair = str(pair).upper().strip()

    if "/" in pair:
        return pair

    mapping = {
        "BTCUSDT": "BTC/USD",
        "ETHUSDT": "ETH/USD",
    }

    return mapping.get(pair, pair)


# ============================================================
# VALIDATION HELPERS
# ============================================================

def valid_number(value):
    try:
        number = float(value)
        return math.isfinite(number)
    except (TypeError, ValueError):
        return False


def validate_ohlcv(bar):
    """
    Validate an OHLCV candle.
    """

    required = [
        "open",
        "high",
        "low",
        "close",
        "volume",
    ]

    for field in required:
        if not valid_number(bar.get(field)):
            return False

    o = float(bar["open"])
    h = float(bar["high"])
    l = float(bar["low"])
    c = float(bar["close"])
    v = float(bar["volume"])

    if min(o, h, l, c) <= 0:
        return False

    if v < 0:
        return False

    if h < l:
        return False

    if not (l <= o <= h):
        return False

    if not (l <= c <= h):
        return False

    return True


def validate_bars(bars):
    """
    Remove malformed candles and duplicate timestamps.
    Return chronological data.
    """

    if not isinstance(bars, list):
        raise ValueError("Market data must be a list.")

    cleaned = {}

    for bar in bars:

        if not isinstance(bar, dict):
            continue

        if not validate_ohlcv(bar):
            continue

        timestamp = bar.get("timestamp")

        if not isinstance(timestamp, (int, float)):
            continue

        timestamp = int(timestamp)

        cleaned[timestamp] = {
            "timestamp": timestamp,
            "datetime": datetime.fromtimestamp(
                timestamp,
                tz=timezone.utc,
            ).strftime("%Y-%m-%d %H:%M:%S"),
            "open": float(bar["open"]),
            "high": float(bar["high"]),
            "low": float(bar["low"]),
            "close": float(bar["close"]),
            "volume": float(bar["volume"]),
        }

    return [
        cleaned[key]
        for key in sorted(cleaned)
    ]


def bars_to_arrays(bars):
    """
    Convert candles into the original array format
    expected by the existing FX-compatible interface.
    """

    return {
        "opens": [b["open"] for b in bars],
        "highs": [b["high"] for b in bars],
        "lows": [b["low"] for b in bars],
        "closes": [b["close"] for b in bars],
        "volumes": [b["volume"] for b in bars],
        "timestamps": [b["timestamp"] for b in bars],
    }


# ============================================================
# HTTP REQUEST HANDLER
# ============================================================

def request_json(
    url,
    params=None,
    timeout=None,
    retries=None,
):
    """
    Reliable JSON request with retry and backoff.
    """

    timeout = timeout or HTTP_TIMEOUT
    retries = retries if retries is not None else HTTP_RETRIES

    last_error = None

    for attempt in range(max(1, retries)):

        try:

            response = SESSION.get(
                url,
                params=params,
                timeout=timeout,
            )

            response.raise_for_status()

            data = response.json()

            if not isinstance(data, (dict, list)):
                raise ValueError(
                    "API returned an unexpected response."
                )

            return data

        except (
            requests.RequestException,
            ValueError,
        ) as exc:

            last_error = exc

            if attempt < retries - 1:

                delay = min(
                    2 ** attempt,
                    8,
                )

                time.sleep(delay)

    raise RuntimeError(
        f"API request failed: {last_error}"
    )


# ============================================================
# BINANCE DATA
# ============================================================

def fetch_binance_price(pair):
    """
    Retrieve the latest Binance ticker price.
    """

    symbol = normalise_pair(pair)

    errors = []

    for endpoint in BINANCE_ENDPOINTS:

        url = urljoin(
            endpoint.rstrip("/") + "/",
            "ticker/price",
        )

        try:

            data = request_json(
                url,
                params={"symbol": symbol},
                timeout=HTTP_TIMEOUT,
                retries=2,
            )

            if not isinstance(data, dict):
                raise ValueError("Invalid ticker response.")

            price = data.get("price")

            if not valid_number(price) or float(price) <= 0:
                raise ValueError("Invalid ticker price.")

            set_data_status(
                source="BINANCE",
                error=None,
            )

            return float(price)

        except Exception as exc:

            errors.append(
                f"{endpoint}: {exc}"
            )

    set_data_status(
        source=None,
        error=" | ".join(errors),
    )

    raise RuntimeError(
        f"All Binance price endpoints failed for {pair}: "
        + " | ".join(errors)
    )


def fetch_binance_klines(
    pair,
    interval="1h",
    limit=300,
):
    """
    Retrieve historical Binance OHLCV candles.

    Returns candles in chronological order.
    """

    symbol = normalise_pair(pair)

    interval = BINANCE_INTERVALS.get(interval)

    if not interval:
        raise ValueError(
            f"Unsupported Binance interval: {interval}"
        )

    if not 1 <= int(limit) <= 1000:
        raise ValueError(
            "Binance candle limit must be between 1 and 1000."
        )

    errors = []

    for endpoint in BINANCE_ENDPOINTS:

        url = urljoin(
            endpoint.rstrip("/") + "/",
            "klines",
        )

        try:

            data = request_json(
                url,
                params={
                    "symbol": symbol,
                    "interval": interval,
                    "limit": int(limit),
                },
                timeout=HTTP_TIMEOUT,
                retries=2,
            )

            if not isinstance(data, list):
                raise ValueError(
                    "Invalid Binance candle response."
                )

            bars = []

            for candle in data:

                if not isinstance(candle, list) or len(candle) < 6:
                    continue

                bars.append({
                    "timestamp": int(candle[0]) // 1000,
                    "open": candle[1],
                    "high": candle[2],
                    "low": candle[3],
                    "close": candle[4],
                    "volume": candle[5],
                })

            bars = validate_bars(bars)

            if not bars:
                raise ValueError(
                    "Binance returned no valid candles."
                )

            set_data_status(
                source="BINANCE",
                error=None,
            )

            return bars

        except Exception as exc:

            errors.append(
                f"{endpoint}: {exc}"
            )

    set_data_status(
        source=None,
        error=" | ".join(errors),
    )

    raise RuntimeError(
        f"All Binance candle endpoints failed for {pair}: "
        + " | ".join(errors)
    )


# ============================================================
# TWELVE DATA API KEY MANAGEMENT
# ============================================================

def get_twelvedata_keys():
    """
    Return configured API keys.

    Environment variables supported:

    TWELVE_DATA_API_KEY
    TWELVEDATA_API_KEY
    TWELVE_DATA_API_KEY_2
    TWELVE_DATA_API_KEY_3
    TWELVE_DATA_API_KEY_4
    """

    keys = []

    for key in TWELVEDATA_API_KEYS:

        if key and key not in keys:
            keys.append(key)

    if not keys:

        for name in [
            "TWELVE_DATA_API_KEY",
            "TWELVEDATA_API_KEY",
            "TWELVE_DATA_API_KEY_2",
            "TWELVE_DATA_API_KEY_3",
            "TWELVE_DATA_API_KEY_4",
        ]:

            key = os.getenv(name, "").strip()

            if key and key not in keys:
                keys.append(key)

    return keys


def twelvedata_request(
    endpoint,
    params,
    timeout=20,
):
    """
    Request Twelve Data using configured keys.

    Automatically tries another configured key
    when a request fails.
    """

    global API_KEY_INDEX

    keys = get_twelvedata_keys()

    if not keys:
        raise RuntimeError(
            "No Twelve Data API key configured."
        )

    errors = []

    start = API_KEY_INDEX % len(keys)

    for offset in range(len(keys)):

        index = (start + offset) % len(keys)

        key = keys[index]

        request_params = dict(params)
        request_params["apikey"] = key

        url = (
            f"{TWELVEDATA_BASE_URL}/"
            f"{endpoint.lstrip('/')}"
        )

        try:

            data = request_json(
                url,
                params=request_params,
                timeout=timeout,
                retries=2,
            )

            if not isinstance(data, dict):
                raise ValueError(
                    "Invalid Twelve Data response."
                )

            if data.get("status") == "error":
                raise RuntimeError(
                    data.get(
                        "message",
                        "Twelve Data returned an error.",
                    )
                )

            if "code" in data and "message" in data:
                raise RuntimeError(
                    f"Twelve Data error {data['code']}: "
                    f"{data['message']}"
                )

            API_KEY_INDEX = index

            return data

        except Exception as exc:

            errors.append(
                f"Key ending {key[-4:]}: {exc}"
            )

    raise RuntimeError(
        "All Twelve Data API keys failed: "
        + " | ".join(errors)
    )


# ============================================================
# TWELVE DATA COMPATIBILITY INTERFACE
# ============================================================

def twelvedata_get(
    endpoint,
    params,
    timeout=20,
):
    """
    Compatibility interface used by indicators.py
    and the existing hourly engine.

    Examples:

    twelvedata_get(
        "price",
        {"symbol": "BTC/USD"}
    )

    twelvedata_get(
        "time_series",
        {
            "symbol": "BTC/USD",
            "interval": "1h",
            "outputsize": 300
        }
    )
    """

    return twelvedata_request(
        endpoint,
        params,
        timeout=timeout,
    )


# ============================================================
# TWELVE DATA CANDLE FETCHING
# ============================================================

def fetch_twelvedata_klines(
    pair,
    interval="1h",
    limit=300,
):
    """
    Retrieve Twelve Data OHLCV candles.

    Twelve Data returns newest-first data.
    This function normalises it to oldest-first.
    """

    td_interval = TWELVEDATA_INTERVALS.get(interval)

    if not td_interval:
        raise ValueError(
            f"Unsupported Twelve Data interval: {interval}"
        )

    symbol = normalise_twelvedata_symbol(pair)

    data = twelvedata_get(
        "time_series",
        {
            "symbol": symbol,
            "interval": td_interval,
            "outputsize": int(limit),
            "timezone": "UTC",
            "format": "JSON",
        },
        timeout=HTTP_TIMEOUT,
    )

    if not isinstance(data, dict) or "values" not in data:
        raise RuntimeError(
            f"Invalid Twelve Data candle response for {pair}: "
            f"{data}"
        )

    bars = []

    for row in data["values"]:

        try:

            dt = datetime.strptime(
                row["datetime"],
                "%Y-%m-%d %H:%M:%S",
            ).replace(tzinfo=timezone.utc)

            bars.append({
                "timestamp": int(dt.timestamp()),
                "open": row["open"],
                "high": row["high"],
                "low": row["low"],
                "close": row["close"],
                "volume": row.get("volume", 0),
            })

        except (
            KeyError,
            TypeError,
            ValueError,
        ):

            continue

    bars = validate_bars(bars)

    if not bars:
        raise RuntimeError(
            f"Twelve Data returned no valid candles for {pair}."
        )

    set_data_status(
        source="TWELVE_DATA",
        error=None,
    )

    return bars


# ============================================================
# UNIFIED CANDLE FETCHER
# ============================================================

def fetch_bars(
    pair,
    interval="1h",
    limit=300,
    prefer="binance",
):
    """
    Unified candle interface.

    Binance is preferred for BTC and ETH.
    Twelve Data is used as fallback.

    Returns a list of normalised OHLCV dictionaries.
    """

    errors = []

    is_crypto = pair.upper() in (
        "BTC/USD",
        "ETH/USD",
        "BTCUSDT",
        "ETHUSDT",
    )

    providers = []

    if is_crypto and prefer == "binance":

        providers = [
            ("BINANCE", fetch_binance_klines),
            ("TWELVE_DATA", fetch_twelvedata_klines),
        ]

    else:

        providers = [
            ("TWELVE_DATA", fetch_twelvedata_klines),
            ("BINANCE", fetch_binance_klines),
        ]

    for provider_name, provider in providers:

        try:

            bars = provider(
                pair,
                interval,
                limit,
            )

            if not bars:
                raise RuntimeError(
                    f"{provider_name} returned empty data."
                )

            set_data_status(
                source=provider_name,
                error=None,
            )

            return bars

        except Exception as exc:

            errors.append(
                f"{provider_name}: {exc}"
            )

            print(
                f"WARNING: {provider_name} failed for "
                f"{pair} {interval}: {exc}"
            )

    set_data_status(
        source=None,
        error=" | ".join(errors),
    )

    raise RuntimeError(
        f"All market data providers failed for "
        f"{pair} {interval}: "
        + " | ".join(errors)
    )


# ============================================================
# ORIGINAL ARRAY INTERFACE
# ============================================================

def get_klines(
    pair,
    interval="1h",
    limit=300,
):
    """
    Backward-compatible interface.

    Returns:

    {
        opens: [],
        highs: [],
        lows: [],
        closes: [],
        volumes: [],
        timestamps: []
    }
    """

    bars = fetch_bars(
        pair,
        interval,
        limit,
    )

    return bars_to_arrays(bars)


# ============================================================
# LIVE PRICE WITH FALLBACK
# ============================================================

def get_live_price(pair):
    """
    Retrieve current market price.

    Binance first, Twelve Data second.
    """

    try:

        return fetch_binance_price(pair)

    except Exception as binance_error:

        print(
            f"WARNING: Binance price failed for "
            f"{pair}: {binance_error}"
        )

    try:

        data = twelvedata_get(
            "price",
            {
                "symbol": normalise_twelvedata_symbol(pair),
            },
            timeout=HTTP_TIMEOUT,
        )

        price = data.get("price")

        if not valid_number(price) or float(price) <= 0:
            raise ValueError(
                "Twelve Data returned an invalid price."
            )

        set_data_status(
            source="TWELVE_DATA",
            error=None,
        )

        return float(price)

    except Exception as exc:

        set_data_status(
            source=None,
            error=str(exc),
        )

        raise RuntimeError(
            f"Unable to retrieve live price for {pair}: {exc}"
        )


# ============================================================
# HEALTH CHECK
# ============================================================

def health_check():
    """
    Check configured providers.

    Does not generate trading signals.
    """

    result = {
        "binance": False,
        "twelve_data": False,
        "twelve_data_keys": len(get_twelvedata_keys()),
        "checked_at": datetime.now(
            timezone.utc
        ).isoformat(),
    }

    try:

        fetch_binance_price("BTC/USD")

        result["binance"] = True

    except Exception as exc:

        result["binance_error"] = str(exc)

    keys = get_twelvedata_keys()

    if keys:

        try:

            twelvedata_get(
                "price",
                {"symbol": "BTC/USD"},
                timeout=HTTP_TIMEOUT,
            )

            result["twelve_data"] = True

        except Exception as exc:

            result["twelve_data_error"] = str(exc)

    else:

        result["twelve_data_error"] = (
            "No Twelve Data API keys configured."
        )

    result["healthy"] = (
        result["binance"] or result["twelve_data"]
    )

    return result
