
"""
JAY CRYPTO TREND
INDICATORS ENGINE — VERSION 2

Strategy support:
    - Daily trend analysis
    - 4H trend confirmation
    - 1H entry analysis

Indicators:
    - EMA 20 / 50 / 200
    - Wilder RSI
    - Wilder ATR
    - Wilder ADX
    - +DI / -DI
    - MACD histogram

Responsibilities:
    - Retrieve and normalise OHLCV candles.
    - Remove incomplete candles.
    - Calculate technical indicators.
    - Provide indicator snapshots.

No BUY/SELL decisions are made here.
"""

from datetime import datetime, timezone, timedelta
import math

import data_client


# ============================================================
# TIME UTILITIES
# ============================================================

def parse_bar_time(value):
    """Convert a candle timestamp to an aware UTC datetime."""

    if isinstance(value, datetime):
        ts = value
    elif isinstance(value, (int, float)):
        ts = datetime.fromtimestamp(
            value,
            tz=timezone.utc,
        )
    else:
        text = str(value).strip()

        if text.endswith("Z"):
            text = text.replace("Z", "+00:00")

        ts = datetime.fromisoformat(text)

    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)

    return ts.astimezone(timezone.utc)


def clean_row(row):
    """Validate and normalise one OHLCV candle."""

    try:
        timestamp = row.get("timestamp")

        if timestamp is not None:
            dt = parse_bar_time(timestamp)
        else:
            dt = parse_bar_time(row["datetime"])

        bar = {
            "datetime": dt.isoformat(),
            "timestamp": int(dt.timestamp()),
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row.get("volume", 0) or 0),
        }

    except (KeyError, TypeError, ValueError, OverflowError):
        return None

    values = [
        bar["open"],
        bar["high"],
        bar["low"],
        bar["close"],
        bar["volume"],
    ]

    if not all(math.isfinite(x) for x in values):
        return None

    if min(
        bar["open"],
        bar["high"],
        bar["low"],
        bar["close"],
    ) <= 0:
        return None

    if bar["volume"] < 0:
        return None

    if bar["high"] < bar["low"]:
        return None

    if not (
        bar["low"] <= bar["open"] <= bar["high"]
    ):
        return None

    if not (
        bar["low"] <= bar["close"] <= bar["high"]
    ):
        return None

    return bar


# ============================================================
# MARKET DATA
# ============================================================

def fetch_bars(
    symbol,
    interval="1h",
    outputsize=220,
    end_date=None,
):
    """
    Retrieve candles through the unified data client.

    Binance is preferred.
    Twelve Data is the fallback.

    If end_date is supplied, use Twelve Data's historical
    endpoint to preserve compatibility with research tools.
    """

    if end_date:

        params = {
            "symbol": symbol,
            "interval": {
                "1h": "1h",
                "4h": "4h",
                "1d": "1day",
                "1day": "1day",
            }.get(interval, interval),
            "outputsize": int(outputsize),
            "order": "ASC",
            "timezone": "UTC",
            "format": "JSON",
            "end_date": end_date,
        }

        data = data_client.twelvedata_get(
            "time_series",
            params,
            timeout=60,
        )

        if not isinstance(data, dict) or "values" not in data:
            raise RuntimeError(
                f"Invalid historical response for {symbol}: {data}"
            )

        raw_bars = data["values"]

    else:

        raw_bars = data_client.fetch_bars(
            symbol,
            interval,
            int(outputsize),
        )

    bars = []

    for row in raw_bars:

        bar = clean_row(row)

        if bar is not None:
            bars.append(bar)

    unique = {
        bar["timestamp"]: bar
        for bar in bars
    }

    result = [
        unique[key]
        for key in sorted(unique)
    ]

    if not result:
        raise RuntimeError(
            f"No valid candles returned for {symbol} {interval}."
        )

    return result


def fetch_price(symbol):
    """
    Backward-compatible live price interface.
    """

    return data_client.get_live_price(symbol)


# ============================================================
# CLOSED CANDLE FILTER
# ============================================================

def closed_bars(
    bars,
    interval_hours,
    now=None,
):
    """
    Return only fully completed candles.

    Candle timestamps represent candle opening times.

    Example:
        A 1H candle opened at 10:00.
        It becomes eligible after 11:00 UTC.
    """

    now = now or datetime.now(timezone.utc)

    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    now = now.astimezone(timezone.utc)

    duration = timedelta(hours=float(interval_hours))

    result = []

    for row in bars:

        bar = clean_row(row)

        if bar is None:
            continue

        start = parse_bar_time(bar["datetime"])
        close_time = start + duration

        if close_time <= now:
            result.append(bar)

    result.sort(
        key=lambda item: item["timestamp"]
    )

    return result


def latest_closed_bar(bars):
    """Return the most recent completed candle."""

    if not bars:
        raise ValueError("No completed candles available.")

    return bars[-1]


# ============================================================
# DATA EXTRACTION
# ============================================================

def extract_closes(bars):
    return [
        float(bar["close"])
        for bar in bars
    ]


def extract_highs(bars):
    return [
        float(bar["high"])
        for bar in bars
    ]


def extract_lows(bars):
    return [
        float(bar["low"])
        for bar in bars
    ]


def extract_volumes(bars):
    return [
        float(bar.get("volume", 0))
        for bar in bars
    ]


# ============================================================
# EXPONENTIAL MOVING AVERAGE
# ============================================================

def ema_series(values, period):
    """
    Calculate EMA using an SMA seed.

    Returns a list with None values before the first
    valid EMA observation.
    """

    period = int(period)

    if period <= 0:
        raise ValueError("EMA period must be positive.")

    values = [float(x) for x in values]

    if not all(math.isfinite(x) for x in values):
        raise ValueError("EMA input contains invalid values.")

    result = [None] * len(values)

    if len(values) < period:
        return result

    multiplier = 2.0 / (period + 1.0)

    current = sum(values[:period]) / period

    result[period - 1] = current

    for i in range(period, len(values)):

        current = (
            values[i] * multiplier
            + current * (1.0 - multiplier)
        )

        result[i] = current

    return result


def ema(values, period):
    """Return the latest EMA value."""

    series = ema_series(values, period)

    if not series or series[-1] is None:
        raise ValueError(
            f"Not enough data for EMA{period}."
        )

    return float(series[-1])


def ema_previous(values, period):
    """Return the previous completed EMA observation."""

    series = ema_series(values, period)

    if len(series) < 2 or series[-2] is None:
        raise ValueError(
            f"Not enough data for previous EMA{period}."
        )

    return float(series[-2])


# ============================================================
# WILDER SMOOTHING
# ============================================================

def wilder_series(values, period):
    """
    Wilder's recursive moving average.

    First value is seeded using a simple average.
    """

    period = int(period)

    if period <= 0:
        raise ValueError(
            "Wilder period must be positive."
        )

    values = [float(x) for x in values]

    result = [None] * len(values)

    if len(values) < period:
        return result

    current = sum(values[:period]) / period

    result[period - 1] = current

    for i in range(period, len(values)):

        current = (
            current * (period - 1) + values[i]
        ) / period

        result[i] = current

    return result


def wilder_average(values, period):
    """Return the latest Wilder average."""

    series = wilder_series(values, period)

    if not series or series[-1] is None:
        raise ValueError(
            f"Not enough data for Wilder average {period}."
        )

    return float(series[-1])


# ============================================================
# RELATIVE STRENGTH INDEX
# ============================================================

def rsi_series(closes, period=14):
    """
    Wilder RSI series.

    RSI is bounded between 0 and 100.
    """

    period = int(period)

    if period <= 0:
        raise ValueError("RSI period must be positive.")

    closes = [float(x) for x in closes]

    result = [None] * len(closes)

    if len(closes) <= period:
        return result

    changes = [
        closes[i] - closes[i - 1]
        for i in range(1, len(closes))
    ]

    gains = [
        max(change, 0.0)
        for change in changes
    ]

    losses = [
        max(-change, 0.0)
        for change in changes
    ]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    def calculate(gain, loss):

        if loss == 0:

            return 100.0 if gain > 0 else 50.0

        rs = gain / loss

        return 100.0 - (
            100.0 / (1.0 + rs)
        )

    result[period] = calculate(
        avg_gain,
        avg_loss,
    )

    for i in range(period + 1, len(closes)):

        change_index = i - 1

        avg_gain = (
            avg_gain * (period - 1)
            + gains[change_index]
        ) / period

        avg_loss = (
            avg_loss * (period - 1)
            + losses[change_index]
        ) / period

        result[i] = calculate(
            avg_gain,
            avg_loss,
        )

    return result


def rsi(closes, period=14):
    """Return the latest RSI."""

    series = rsi_series(closes, period)

    if not series or series[-1] is None:
        raise ValueError("Not enough data for RSI.")

    return float(series[-1])


# ============================================================
# TRUE RANGE AND ATR
# ============================================================

def true_ranges(bars):
    """Calculate True Range for each candle after the first."""

    result = []

    for i in range(1, len(bars)):

        high = float(bars[i]["high"])
        low = float(bars[i]["low"])
        previous_close = float(
            bars[i - 1]["close"]
        )

        result.append(
            max(
                high - low,
                abs(high - previous_close),
                abs(low - previous_close),
            )
        )

    return result


def atr_series(bars, period=14):
    """
    Calculate Wilder ATR.

    First ATR appears at index equal to period.
    """

    ranges = true_ranges(bars)

    smoothed = wilder_series(
        ranges,
        period,
    )

    result = [None] * len(bars)

    for i, value in enumerate(smoothed):

        if value is not None:
            result[i + 1] = float(value)

    return result


def atr(bars, period=14):
    """Return the latest ATR."""

    series = atr_series(bars, period)

    if not series or series[-1] is None:
        raise ValueError("Not enough data for ATR.")

    return float(series[-1])


# ============================================================
# DIRECTIONAL MOVEMENT
# ============================================================

def directional_movement(bars):
    """
    Calculate raw positive and negative directional movement
    and True Range.
    """

    plus_dm = []
    minus_dm = []
    ranges = []

    for i in range(1, len(bars)):

        current = bars[i]
        previous = bars[i - 1]

        up_move = (
            float(current["high"])
            - float(previous["high"])
        )

        down_move = (
            float(previous["low"])
            - float(current["low"])
        )

        plus_dm.append(
            up_move
            if up_move > down_move and up_move > 0
            else 0.0
        )

        minus_dm.append(
            down_move
            if down_move > up_move and down_move > 0
            else 0.0
        )

        ranges.append(
            max(
                float(current["high"])
                - float(current["low"]),

                abs(
                    float(current["high"])
                    - float(previous["close"])
                ),

                abs(
                    float(current["low"])
                    - float(previous["close"])
                ),
            )
        )

    return plus_dm, minus_dm, ranges


# ============================================================
# ADX AND DIRECTIONAL INDICATORS
# ============================================================

def adx_series(bars, period=14):
    """
    Calculate ADX, +DI and -DI series.

    Returns:
        [
            {
                "adx": value,
                "plus_di": value,
                "minus_di": value
            },
            ...
        ]

    Insufficient observations are represented by None.
    """

    period = int(period)

    if period <= 0:
        raise ValueError("ADX period must be positive.")

    count = len(bars)

    result = [None] * count

    if count < (2 * period + 1):
        return result

    plus_dm, minus_dm, ranges = directional_movement(
        bars
    )

    smoothed_tr = wilder_series(
        ranges,
        period,
    )

    smoothed_plus = wilder_series(
        plus_dm,
        period,
    )

    smoothed_minus = wilder_series(
        minus_dm,
        period,
    )

    dx_values = [None] * len(ranges)

    plus_di_values = [None] * len(ranges)
    minus_di_values = [None] * len(ranges)

    for i in range(len(ranges)):

        tr = smoothed_tr[i]
        plus = smoothed_plus[i]
        minus = smoothed_minus[i]

        if (
            tr is None
            or plus is None
            or minus is None
            or tr == 0
        ):
            continue

        pdi = 100.0 * plus / tr
        mdi = 100.0 * minus / tr

        total = pdi + mdi

        dx = (
            0.0
            if total == 0
            else 100.0 * abs(pdi - mdi) / total
        )

        plus_di_values[i] = pdi
        minus_di_values[i] = mdi
        dx_values[i] = dx

    valid_dx = [
        (i, value)
        for i, value in enumerate(dx_values)
        if value is not None
    ]

    if len(valid_dx) < period:
        return result

    first_adx_index = valid_dx[period - 1][0]

    current_adx = sum(
        value
        for _, value in valid_dx[:period]
    ) / period

    for i in range(first_adx_index, len(dx_values)):

        dx = dx_values[i]

        if dx is None:
            continue

        if i == first_adx_index:

            adx_value = current_adx

        else:

            current_adx = (
                current_adx * (period - 1) + dx
            ) / period

            adx_value = current_adx

        result[i + 1] = {
            "adx": float(adx_value),
            "plus_di": float(plus_di_values[i]),
            "minus_di": float(minus_di_values[i]),
        }

    return result


def adx(bars, period=14):
    """
    Backward-compatible ADX interface.

    Returns:
        ADX, +DI, -DI
    """

    series = adx_series(
        bars,
        period,
    )

    valid = [
        item
        for item in series
        if item is not None
    ]

    if not valid:
        raise ValueError(
            "Not enough data to calculate ADX."
        )

    latest = valid[-1]

    return (
        latest["adx"],
        latest["plus_di"],
        latest["minus_di"],
    )


# ============================================================
# MACD
# ============================================================

def macd_series(
    closes,
    fast=12,
    slow=26,
    signal=9,
):
    """
    Calculate MACD line, signal line and histogram.

    Returns a list of dictionaries.
    """

    if fast >= slow:
        raise ValueError(
            "MACD fast period must be smaller than slow period."
        )

    fast_values = ema_series(
        closes,
        fast,
    )

    slow_values = ema_series(
        closes,
        slow,
    )

    macd_values = [None] * len(closes)

    valid_macd = []

    valid_indices = []

    for i in range(len(closes)):

        f = fast_values[i]
        s = slow_values[i]

        if f is None or s is None:
            continue

        value = f - s

        macd_values[i] = value

        valid_macd.append(value)
        valid_indices.append(i)

    signal_values = ema_series(
        valid_macd,
        signal,
    )

    result = [None] * len(closes)

    for j, original_index in enumerate(valid_indices):

        signal_value = signal_values[j]

        if signal_value is None:
            continue

        macd_value = macd_values[original_index]

        result[original_index] = {
            "macd": float(macd_value),
            "signal": float(signal_value),
            "histogram": float(
                macd_value - signal_value
            ),
        }

    return result


def macd_histogram(
    closes,
    fast=12,
    slow=26,
    signal=9,
):
    """Return the latest MACD histogram."""

    series = macd_series(
        closes,
        fast,
        slow,
        signal,
    )

    valid = [
        item
        for item in series
        if item is not None
    ]

    if not valid:
        raise ValueError(
            "Not enough data for MACD."
        )

    return float(valid[-1]["histogram"])


# ============================================================
# VOLUME ANALYSIS
# ============================================================

def average_volume(bars, period=20):
    """Return average volume over the requested period."""

    volumes = extract_volumes(bars)

    if len(volumes) < period:
        raise ValueError(
            "Not enough data for average volume."
        )

    return sum(volumes[-period:]) / period


def relative_volume(bars, period=20):
    """
    Latest candle volume divided by average volume.

    A value of 1.5 means 150% of average volume.
    """

    volumes = extract_volumes(bars)

    if len(volumes) < period + 1:
        raise ValueError(
            "Not enough data for relative volume."
        )

    average = sum(volumes[-period - 1:-1]) / period

    if average <= 0:
        return 0.0

    return volumes[-1] / average


# ============================================================
# INDICATOR SNAPSHOT
# ============================================================

def indicator_snapshot(
    bars,
    ema_periods=(20, 50, 200),
    rsi_period=14,
    atr_period=14,
    adx_period=14,
):
    """
    Calculate all primary indicators from completed candles.

    The caller is responsible for passing closed candles.

    Returns a consistent dictionary for the strategy engine.
    """

    if not bars:
        raise ValueError(
            "Cannot calculate indicators without candles."
        )

    closes = extract_closes(bars)

    required = max(
        max(ema_periods),
        rsi_period + 1,
        atr_period + 1,
        (adx_period * 2) + 1,
        35,
    )

    if len(bars) < required:
        raise ValueError(
            f"Insufficient candles: {len(bars)}. "
            f"At least {required} required."
        )

    result = {
        "close": closes[-1],
        "ema": {},
        "rsi": rsi(
            closes,
            rsi_period,
        ),
        "atr": atr(
            bars,
            atr_period,
        ),
        "adx": None,
        "plus_di": None,
        "minus_di": None,
        "macd_histogram": macd_histogram(
            closes
        ),
        "relative_volume": None,
        "candle_time": bars[-1]["datetime"],
    }

    for period in ema_periods:

        result["ema"][str(period)] = ema(
            closes,
            period,
        )

    adx_value, plus_di, minus_di = adx(
        bars,
        adx_period,
    )

    result["adx"] = adx_value
    result["plus_di"] = plus_di
    result["minus_di"] = minus_di

    try:

        result["relative_volume"] = relative_volume(
            bars,
            20,
        )

    except ValueError:

        result["relative_volume"] = None

    return result


# ============================================================
# MULTI-TIMEFRAME SNAPSHOT
# ============================================================

def multi_timeframe_snapshot(
    daily_bars,
    four_hour_bars,
    hourly_bars,
):
    """
    Build a combined indicator report.

    This function does not decide BUY or SELL.

    Daily:
        EMA50 and EMA200.

    4H:
        EMA20, EMA50 and EMA200.

    1H:
        EMA20, EMA50, RSI, ATR, ADX, DI, MACD and volume.
    """

    daily = indicator_snapshot(
        daily_bars,
        ema_periods=(50, 200),
    )

    four_hour = indicator_snapshot(
        four_hour_bars,
        ema_periods=(20, 50, 200),
    )

    hourly = indicator_snapshot(
        hourly_bars,
        ema_periods=(20, 50),
    )

    return {
        "daily": daily,
        "four_hour": four_hour,
        "hourly": hourly,
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),
    }


# ============================================================
# INDICATOR HEALTH CHECK
# ============================================================

def indicator_health_check():
    """
    Basic numerical integrity test using synthetic candles.

    Does not access live market data.
    """

    bars = []

    base_price = 100.0

    for i in range(300):

        close = base_price + (i * 0.25)

        bars.append({
            "datetime": datetime.fromtimestamp(
                1700000000 + i * 3600,
                tz=timezone.utc,
            ).isoformat(),
            "open": close - 0.10,
            "high": close + 0.50,
            "low": close - 0.50,
            "close": close,
            "volume": 1000 + i,
        })

    closes = extract_closes(bars)

    results = {
        "ema20": ema(closes, 20),
        "ema50": ema(closes, 50),
        "ema200": ema(closes, 200),
        "rsi": rsi(closes, 14),
        "atr": atr(bars, 14),
        "adx": adx(bars, 14)[0],
        "macd": macd_histogram(closes),
    }

    if not all(
        math.isfinite(float(value))
        for value in results.values()
    ):
        raise RuntimeError(
            "Indicator health check produced invalid values."
        )

    results["healthy"] = True

    return results
