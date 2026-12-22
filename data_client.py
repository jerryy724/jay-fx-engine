"""
Data Client for JAY FX Engine
Primary: Binance Public API (Free, no rate limits, best for crypto)
Fallback: Twelve Data API (For FX pairs or if Binance fails)
"""
import requests
import time
import os
import config

# Safely get config variables to prevent startup crashes
TWELVEDATA_API_KEY = getattr(config, 'TWELVEDATA_API_KEY', '')
BINANCE_BASE_URL = getattr(config, 'BINANCE_BASE_URL', 'https://api.binance.com/api/v3')


def twelvedata_get(endpoint, params, timeout=20):
    """
    Core wrapper for Twelve Data API calls.
    (This was the missing function causing your AttributeError crash).
    """
    params = dict(params)
    params["apikey"] = TWELVEDATA_API_KEY
    url = f"https://api.twelvedata.com/{endpoint}"
    response = requests.get(url, params=params, timeout=timeout)
    response.raise_for_status()
    return response.json()


def get_klines(pair: str, interval: str, limit: int = 100):
    """
    Fetches OHLCV data. Prioritizes Binance for crypto, falls back to Twelve Data.
    Returns: dict with 'opens', 'highs', 'lows', 'closes', 'volumes', 'timestamps'
    """
    # Determine if this is a crypto pair (contains BTC or ETH)
    is_crypto = "BTC" in pair.upper() or "ETH" in pair.upper()
    
    if is_crypto:
        data = fetch_binance_klines(pair, interval, limit)
        if data:
            return data
            
    # Fallback to Twelve Data for FX or if Binance fails
    return fetch_twelvedata_klines(pair, interval, limit)


def fetch_binance_klines(pair: str, interval: str, limit: int):
    """Fetch data from Binance Public API (with GitHub Actions bypass)"""
    try:
        # Format pair for Binance (e.g., "BTC/USD" -> "BTCUSDT", "ETH/USD" -> "ETHUSDT")
        symbol = pair.replace("/", "").replace("USD", "USDT").upper()
        
        # Map interval to Binance format
        interval_map = {"1h": "1h", "4h": "4h", "15m": "15m", "1d": "1d"}
        binance_interval = interval_map.get(interval, "1h")
        
        # Multiple endpoints to bypass GitHub Actions US-cloud IP blocks
        endpoints = [
            BINANCE_BASE_URL,
            "https://data-api.binance.vision/api/v3",
            "https://api1.binance.com/api/v3"
        ]
        
        for base_url in endpoints:
            try:
                url = f"{base_url}/klines"
                params = {
                    "symbol": symbol,
                    "interval": binance_interval,
                    "limit": limit
                }
                
                response = requests.get(url, params=params, timeout=10)
                response.raise_for_status()
                data = response.json()
                
                if not data or not isinstance(data, list):
                    continue
                    
                # Binance returns: [open_time, open, high, low, close, volume, close_time, ...]
                opens = [float(k[1]) for k in data]
                highs = [float(k[2]) for k in data]
                lows = [float(k[3]) for k in data]
                closes = [float(k[4]) for k in data]
                volumes = [float(k[5]) for k in data]
                # Convert milliseconds to seconds
                timestamps = [int(k[0]) // 1000 for k in data]
                
                return {
                    "opens": opens,
                    "highs": highs,
                    "lows": lows,
                    "closes": closes,
                    "volumes": volumes,
                    "timestamps": timestamps
                }
            except Exception:
                # Try the next endpoint if this one fails
                continue
                
        return None
        
    except Exception as e:
        print(f"⚠️ Binance API failed for {pair}: {e}. Falling back to Twelve Data...")
        return None


def fetch_twelvedata_klines(pair: str, interval: str, limit: int):
    """Fallback data fetcher using Twelve Data API"""
    try:
        symbol = pair.replace("/", "")
        url = "https://api.twelvedata.com/time_series"
        params = {
            "symbol": symbol,
            "interval": interval,
            "outputsize": limit,
            "apikey": TWELVEDATA_API_KEY
        }
        
        response = requests.get(url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        
        if "values" not in data:
            print(f"❌ Twelve Data error for {pair}: {data.get('message', 'Unknown error')}")
            return None
            
        values = data["values"]
        # Twelve Data returns newest first, we need oldest first for indicator calculations
        values.reverse()
        
        opens = [float(v["open"]) for v in values]
        highs = [float(v["high"]) for v in values]
        lows = [float(v["low"]) for v in values]
        closes = [float(v["close"]) for v in values]
        volumes = [float(v["volume"]) for v in values]
        timestamps = [int(time.mktime(time.strptime(v["datetime"], "%Y-%m-%d %H:%M:%S"))) for v in values]
        
        return {
            "opens": opens,
            "highs": highs,
            "lows": lows,
            "closes": closes,
            "volumes": volumes,
            "timestamps": timestamps
        }
        
    except Exception as e:
        print(f"❌ Twelve Data API failed for {pair}: {e}")
        return None
