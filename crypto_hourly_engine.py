
"""
JAY CRYPTO TREND — HOURLY TREND ENGINE

Markets:
    BTC/USD
    ETH/USD

Strategy:
    Daily: directional market bias
    4H: trend structure and strength
    1H: entry confirmation

Actions:
    prealert  -> scan and publish a watch alert
    signal    -> final confirmation and signal publication
    tracker   -> monitor existing trades
    diagnose  -> check data, Telegram and engine health

Important:
    - One published signal maximum per hourly cycle.
    - No global open-trade limit.
    - An open trade on one asset does not block the other asset.
    - Duplicate open trades on the same asset are blocked.
    - Rotation advances only after successful signal publication.
    - Existing state and trade history are preserved.
    - News and operational errors are sent to the admin, not the channel.
"""

import html
import io
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

import config
import data_client
import indicators

from prealerts import get_prealert_message


try:
    from PIL import Image, ImageDraw, ImageFont
except Exception:
    Image = ImageDraw = ImageFont = None


# ============================================================
# CORE SETTINGS
# ============================================================

BRAND = "JAY CRYPTO TREND"

ASSETS = {
    "BTC/USD": {
        "name": "BITCOIN",
        "ticker": "BTC",
    },
    "ETH/USD": {
        "name": "ETHEREUM",
        "ticker": "ETH",
    },
}

ASSET_ORDER = ("BTC/USD", "ETH/USD")

# Daily directional trend
DAILY_EMA_FAST = 50
DAILY_EMA_SLOW = 200

# Four-hour trend structure
EMA_FAST_4H = 50
EMA_SLOW_4H = 200

# One-hour entry confirmation
EMA_FAST_1H = 20
EMA_SLOW_1H = 50

RSI_PERIOD = 14
ATR_PERIOD = 14
ADX_PERIOD = 14

# Trend quality filters
ADX_MIN = 14.0
RSI_BUY_MIN = 52.0
RSI_SELL_MAX = 48.0

RSI_OVERBOUGHT = 78.0
RSI_OVERSOLD = 22.0

# Risk and targets
SL_ATR = 1.5

TP_R_MULTIPLES = (1.0, 2.0, 3.0)
TP_WEIGHTS = (0.40, 0.30, 0.30)

MAX_HOLD_HOURS = 120

# Do not enter if live price has moved too far from the
# most recently closed 1H candle.
LIVE_GAP_ATR_MAX = 2.0

# Required history
DAILY_CANDLE_LIMIT = 260
FOUR_HOUR_CANDLE_LIMIT = 260
ONE_HOUR_CANDLE_LIMIT = 260

# Data freshness tolerances
MAX_1H_DATA_AGE_HOURS = 1.25
MAX_4H_DATA_AGE_HOURS = 4.25
MAX_1D_DATA_AGE_HOURS = 26.0

# Scheduled action windows
PREALERT_WINDOW = (0, 4)
SIGNAL_WINDOW = (5, 12)

# One newly published signal per hourly cycle.
MAX_SIGNALS_PER_HOUR = 1

DIVIDER = "━━━━━━━━━━━━━━━━━━━━"


# ============================================================
# ENVIRONMENT AND DESTINATIONS
# ============================================================

CRYPTO_MODE = (
    os.getenv("CRYPTO_MODE")
    or getattr(config, "CRYPTO_MODE", "live")
    or "live"
).strip().lower()

if CRYPTO_MODE not in {"live", "shadow"}:
    raise RuntimeError("CRYPTO_MODE must be either 'live' or 'shadow'.")

BOT_TOKEN = (
    os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_BOT_TOKEN")
    or getattr(config, "BOT_TOKEN", "")
    or getattr(config, "TELEGRAM_BOT_TOKEN", "")
).strip()

DEFAULT_CHAT = (
    os.getenv("CHAT_ID")
    or getattr(config, "CHAT_ID", "")
    or ""
).strip()

CHANNEL_CHAT_ID = (
    os.getenv("CRYPTO_CHANNEL_ID")
    or os.getenv("VIP_CHAT_ID")
    or os.getenv("FREE_CHAT_ID")
    or getattr(config, "CRYPTO_CHANNEL_ID", "")
    or DEFAULT_CHAT
).strip()

VIP_CHAT_ID = CHANNEL_CHAT_ID
FREE_CHAT_ID = CHANNEL_CHAT_ID

ADMIN_CHAT_ID = (
    os.getenv("ADMIN_CHAT_ID")
    or getattr(config, "ADMIN_CHAT_ID", "")
    or ""
).strip()


# ============================================================
# STATE FILE
# ============================================================

DATA_DIR = Path(getattr(config, "DATA_DIR", "data"))

STATE_FILE = DATA_DIR / f"crypto_hourly_state_{CRYPTO_MODE}.json"

# Existing state is retained. This file is only a compatibility
# fallback if an older version used a different state filename.
LEGACY_STATE_FILES = (
    DATA_DIR / "crypto_hourly_state.json",
    DATA_DIR / "crypto_state.json",
)

# Rotation index:
# 0 = BTC preferred
# 1 = ETH preferred


# ============================================================
# TIME HELPERS
# ============================================================

def utc_now():
    return datetime.now(timezone.utc)


def ensure_utc(value):
    if value is None:
        return utc_now()

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def hour_key(now):
    return ensure_utc(now).strftime("%Y-%m-%d-%H")


def parse_datetime(value):
    return indicators.parse_bar_time(value)


def money(value):
    return f"${float(value):,.2f}"


# ============================================================
# ADMIN NOTIFICATIONS
# ============================================================

def notify_admin(message):
    """
    Operational alerts are private.

    This function never sends system errors to the public
    signal channel.
    """

    message = str(message)

    if not ADMIN_CHAT_ID:
        print("[ADMIN ALERT] " + message)
        return False

    if not BOT_TOKEN:
        print("[ADMIN ALERT] Cannot send: BOT_TOKEN is missing.")
        print(message)
        return False

    payload = {
        "chat_id": ADMIN_CHAT_ID,
        "text": (
            "🚨 <b>JAY CRYPTO TREND | SYSTEM NOTICE</b>\n"
            f"{DIVIDER}\n"
            f"{html.escape(message)[:3200]}\n"
            f"{DIVIDER}"
        ),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }

    try:
        response = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json=payload,
            timeout=15,
        )

        if not response.ok:
            print(f"Admin notification failed: {response.text[:500]}")
            return False

        body = response.json()

        if not body.get("ok"):
            print(f"Admin notification rejected: {body}")
            return False

        return True

    except Exception as exc:
        print(f"Admin notification error: {exc}")
        return False


# ============================================================
# TELEGRAM DELIVERY
# ============================================================

def destination(channel_id):
    """
    Live mode:
        Send to the configured channel.

    Shadow mode:
        Send only to the private admin chat.
    """

    if CRYPTO_MODE == "live":
        return channel_id

    if not ADMIN_CHAT_ID:
        raise RuntimeError(
            "Shadow mode requires ADMIN_CHAT_ID."
        )

    if ADMIN_CHAT_ID in {VIP_CHAT_ID, FREE_CHAT_ID}:
        raise RuntimeError(
            "Shadow mode requires a private admin chat "
            "different from the public channel."
        )

    return ADMIN_CHAT_ID


def telegram(method, chat_id, payload, photo=None):
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing.")

    if not chat_id:
        raise RuntimeError(
            f"Telegram destination is missing for {method}."
        )

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"

    try:
        if photo is not None:
            photo.seek(0)

            response = requests.post(
                url,
                data=payload,
                files={"photo": photo},
                timeout=30,
            )
        else:
            response = requests.post(
                url,
                json=payload,
                timeout=20,
            )

        try:
            body = response.json()
        except Exception:
            body = {}

        if not response.ok or not body.get("ok"):
            description = body.get(
                "description",
                response.text[:500],
            )

            raise RuntimeError(
                f"Telegram {method} failed: {description}"
            )

        return body.get("result", {})

    except requests.RequestException as exc:
        raise RuntimeError(
            f"Telegram network error during {method}: {exc}"
        ) from exc


def send_text(chat_id, message):
    payload = {
        "chat_id": chat_id,
        "text": str(message)[:3900],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }

    try:
        return telegram("sendMessage", chat_id, payload)

    except Exception:
        # Retry without HTML in case a message contains
        # unexpected formatting characters.
        fallback = {
            "chat_id": chat_id,
            "text": str(message)[:3900],
            "disable_web_page_preview": True,
        }

        return telegram("sendMessage", chat_id, fallback)


def send_photo(chat_id, photo, caption):
    if photo is None:
        return send_text(chat_id, caption)

    payload = {
        "chat_id": chat_id,
        "caption": caption[:1000],
        "parse_mode": "HTML",
    }

    try:
        return telegram(
            "sendPhoto",
            chat_id,
            payload,
            photo=photo,
        )

    except Exception as exc:
        print(f"Signal card delivery failed: {exc}")
        print("Trying text-only signal delivery.")

        return send_text(chat_id, caption)


# ============================================================
# STATE MANAGEMENT
# ============================================================

def _empty_state():
    return {
        "open_trades": [],
        "closed_trades": [],
        "prealerts": {},
        "last_signal_hour": "",
        "last_signal_attempt_hour": "",
        "signal_count": 0,
        "rotation_index": 0,
    }


def load_state():
    """
    Load the existing state without discarding trade history.

    Existing keys not used by this version are preserved.
    """

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    source = STATE_FILE

    if not source.exists() and CRYPTO_MODE == "live":
        shadow_file = DATA_DIR / "crypto_hourly_state_shadow.json"

        if shadow_file.exists():
            source = shadow_file

    if not source.exists():
        for legacy_file in LEGACY_STATE_FILES:
            if legacy_file.exists():
                source = legacy_file
                break

    if source.exists():
        try:
            with source.open("r", encoding="utf-8") as file:
                state = json.load(file)

            if not isinstance(state, dict):
                raise ValueError("State root must be a JSON object.")

        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"State file is corrupt: {source}. "
                "The original file has not been deleted."
            ) from exc

    else:
        state = _empty_state()

    state.setdefault("open_trades", [])
    state.setdefault("closed_trades", [])
    state.setdefault("prealerts", {})
    state.setdefault("last_signal_hour", "")
    state.setdefault("last_signal_attempt_hour", "")
    state.setdefault("signal_count", 0)
    state.setdefault("rotation_index", 0)

    if not isinstance(state["open_trades"], list):
        state["open_trades"] = []

    if not isinstance(state["closed_trades"], list):
        state["closed_trades"] = []

    if not isinstance(state["prealerts"], dict):
        state["prealerts"] = {}

    state["rotation_index"] = int(
        state.get("rotation_index", 0)
    ) % len(ASSET_ORDER)

    # Migrate only by copying the loaded state to the active
    # state filename. The source file is never deleted.
    if source != STATE_FILE and not STATE_FILE.exists():
        save_state(state)
        print(f"State copied from {source} to {STATE_FILE}")

    return state


def save_state(state):
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    temporary_file = STATE_FILE.with_suffix(".tmp")

    with temporary_file.open("w", encoding="utf-8") as file:
        json.dump(
            state,
            file,
            indent=2,
            ensure_ascii=False,
        )

    temporary_file.replace(STATE_FILE)


# ============================================================
# MARKET DATA
# ============================================================

def fetch_live_price(symbol):
    """
    Uses the unified data client.

    The data client handles Binance and Twelve Data fallback.
    """

    price = data_client.get_live_price(symbol)

    price = float(price)

    if price <= 0:
        raise RuntimeError(
            f"{symbol}: invalid live price returned."
        )

    return price


def fetch_timeframe(symbol, interval, limit, now):
    raw = data_client.fetch_bars(
        symbol,
        interval=interval,
        limit=limit,
    )

    if not raw:
        raise RuntimeError(
            f"{symbol}: no {interval} market candles returned."
        )

    closed = indicators.closed_bars(
        raw,
        {"1h": 1, "4h": 4, "1d": 24}[interval],
        now,
    )

    if not closed:
        raise RuntimeError(
            f"{symbol}: no closed {interval} candles available."
        )

    return closed


def validate_freshness(symbol, bars, interval, now):
    latest = parse_datetime(bars[-1]["datetime"])

    interval_hours = {
        "1h": 1,
        "4h": 4,
        "1d": 24,
    }[interval]

    candle_close = latest + timedelta(hours=interval_hours)

    age_hours = (
        ensure_utc(now) - candle_close
    ).total_seconds() / 3600

    maximum_age = {
        "1h": MAX_1H_DATA_AGE_HOURS,
        "4h": MAX_4H_DATA_AGE_HOURS,
        "1d": MAX_1D_DATA_AGE_HOURS,
    }[interval]

    if age_hours < -0.10:
        raise RuntimeError(
            f"{symbol}: {interval} candle timestamp is in the future."
        )

    if age_hours > maximum_age:
        raise RuntimeError(
            f"{symbol}: stale {interval} data "
            f"({age_hours:.2f} hours old; "
            f"maximum {maximum_age:.2f})."
        )

    return age_hours


def fetch_closed_market(symbol, now):
    """
    Fetches closed 1D, 4H and 1H candles.

    The strategy uses completed candles for its calculations.
    The live price is used separately for entry and stop levels.
    """

    daily = fetch_timeframe(
        symbol,
        "1d",
        DAILY_CANDLE_LIMIT,
        now,
    )

    four_hour = fetch_timeframe(
        symbol,
        "4h",
        FOUR_HOUR_CANDLE_LIMIT,
        now,
    )

    hourly = fetch_timeframe(
        symbol,
        "1h",
        ONE_HOUR_CANDLE_LIMIT,
        now,
    )

    minimums = {
        "1d": DAILY_EMA_SLOW,
        "4h": EMA_SLOW_4H,
        "1h": max(EMA_SLOW_1H + 5, 80),
    }

    counts = {
        "1d": len(daily),
        "4h": len(four_hour),
        "1h": len(hourly),
    }

    for timeframe, minimum in minimums.items():
        if counts[timeframe] < minimum:
            raise RuntimeError(
                f"{symbol}: insufficient {timeframe} history. "
                f"Need at least {minimum}; received {counts[timeframe]}."
            )

    validate_freshness(symbol, daily, "1d", now)
    validate_freshness(symbol, four_hour, "4h", now)
    validate_freshness(symbol, hourly, "1h", now)

    return daily, four_hour, hourly


# ============================================================
# STRATEGY CALCULATIONS
# ============================================================

def _safe_float(value, label):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise RuntimeError(f"Invalid {label} value.")

    if number != number:
        raise RuntimeError(f"{label} is not a valid number.")

    return number


def get_daily_bias(daily_bars):
    closes = [float(bar["close"]) for bar in daily_bars]

    ema_fast = indicators.ema(
        closes,
        DAILY_EMA_FAST,
    )

    ema_slow = indicators.ema(
        closes,
        DAILY_EMA_SLOW,
    )

    last_close = closes[-1]

    if last_close > ema_slow and ema_fast > ema_slow:
        return {
            "direction": "BUY",
            "ema_fast": ema_fast,
            "ema_slow": ema_slow,
            "close": last_close,
        }

    if last_close < ema_slow and ema_fast < ema_slow:
        return {
            "direction": "SELL",
            "ema_fast": ema_fast,
            "ema_slow": ema_slow,
            "close": last_close,
        }

    return {
        "direction": None,
        "ema_fast": ema_fast,
        "ema_slow": ema_slow,
        "close": last_close,
    }


def analyse_asset(symbol, now):
    """
    Trend-following strategy.

    Daily:
        Establishes the directional bias.

    4H:
        Confirms the wider trend structure.

    1H:
        Confirms the actual entry opportunity.
    """

    label = ASSETS[symbol]["name"]

    daily, four_hour, hourly = fetch_closed_market(
        symbol,
        now,
    )

    daily_bias = get_daily_bias(daily)
    direction = daily_bias["direction"]

    if direction is None:
        return None, (
            f"{symbol}: daily trend is not clearly bullish or bearish."
        )

    closes_4h = [
        float(bar["close"])
        for bar in four_hour
    ]

    closes_1h = [
        float(bar["close"])
        for bar in hourly
    ]

    close_4h = closes_4h[-1]
    close_1h = closes_1h[-1]

    ema50_4h = indicators.ema(
        closes_4h,
        EMA_FAST_4H,
    )

    ema200_4h = indicators.ema(
        closes_4h,
        EMA_SLOW_4H,
    )

    ema20_1h = indicators.ema(
        closes_1h,
        EMA_FAST_1H,
    )

    ema50_1h = indicators.ema(
        closes_1h,
        EMA_SLOW_1H,
    )

    rsi_value = indicators.rsi(
        closes_1h,
        RSI_PERIOD,
    )

    atr_value = indicators.atr(
        hourly,
        ATR_PERIOD,
    )

    adx_value, plus_di, minus_di = indicators.adx(
        hourly,
        ADX_PERIOD,
    )

    macd_hist = indicators.macd_histogram(
        closes_1h,
    )

    values = {
        "RSI": rsi_value,
        "ATR": atr_value,
        "ADX": adx_value,
        "EMA 20": ema20_1h,
        "EMA 50": ema50_1h,
        "EMA 50 4H": ema50_4h,
        "EMA 200 4H": ema200_4h,
    }

    for label_name, value in values.items():
        _safe_float(value, label_name)

    if atr_value <= 0:
        return None, f"{symbol}: ATR is invalid."

    # --------------------------------------------------------
    # 4H TREND CONFIRMATION
    # --------------------------------------------------------

    if direction == "BUY":
        four_hour_aligned = (
            close_4h > ema200_4h
            and ema50_4h > ema200_4h
        )
    else:
        four_hour_aligned = (
            close_4h < ema200_4h
            and ema50_4h < ema200_4h
        )

    if not four_hour_aligned:
        return None, (
            f"{symbol}: daily direction is {direction}, "
            "but the 4H trend is not aligned."
        )

    # --------------------------------------------------------
    # 1H ENTRY CONFIRMATION
    # --------------------------------------------------------

    if direction == "BUY":
        hourly_structure = (
            close_1h > ema20_1h
            and ema20_1h > ema50_1h
        )

        momentum_confirmed = (
            rsi_value >= RSI_BUY_MIN
            and plus_di > minus_di
            and macd_hist > 0
        )

        if rsi_value >= RSI_OVERBOUGHT:
            return None, (
                f"{symbol}: BUY rejected; RSI is overbought "
                f"({rsi_value:.1f})."
            )

    else:
        hourly_structure = (
            close_1h < ema20_1h
            and ema20_1h < ema50_1h
        )

        momentum_confirmed = (
            rsi_value <= RSI_SELL_MAX
            and minus_di > plus_di
            and macd_hist < 0
        )

        if rsi_value <= RSI_OVERSOLD:
            return None, (
                f"{symbol}: SELL rejected; RSI is oversold "
                f"({rsi_value:.1f})."
            )

    if not hourly_structure:
        return None, (
            f"{symbol}: 1H price structure has not confirmed "
            f"the {direction} trend."
        )

    if not momentum_confirmed:
        return None, (
            f"{symbol}: 1H momentum has not confirmed "
            f"the {direction} setup."
        )

    if adx_value < ADX_MIN:
        return None, (
            f"{symbol}: ADX {adx_value:.1f} is below "
            f"the minimum trend-strength filter of {ADX_MIN:.1f}."
        )

    # --------------------------------------------------------
    # LIVE PRICE VALIDATION
    # --------------------------------------------------------

    price = fetch_live_price(symbol)

    live_gap_atr = abs(price - close_1h) / atr_value

    if live_gap_atr > LIVE_GAP_ATR_MAX:
        return None, (
            f"{symbol}: live price is {live_gap_atr:.2f} ATR "
            "away from the last closed 1H candle. "
            "Entry is too extended."
        )

    # --------------------------------------------------------
    # ENTRY, STOP AND TARGETS
    # --------------------------------------------------------

    sign = 1 if direction == "BUY" else -1

    risk_distance = SL_ATR * atr_value

    stop = price - (sign * risk_distance)

    targets = [
        price + (
            sign * multiple * risk_distance
        )
        for multiple in TP_R_MULTIPLES
    ]

    # --------------------------------------------------------
    # CANDIDATE SCORE
    # --------------------------------------------------------

    # Used to compare valid BTC and ETH opportunities.
    # It does not override the trend filters.
    score = (
        min(adx_value, 50.0) * 1.2
        + min(abs(rsi_value - 50.0), 20.0)
        + min(live_gap_atr * -2.0 + 4.0, 4.0)
    )

    candidate = {
        "symbol": symbol,
        "label": label,
        "direction": direction,
        "entry": price,
        "stop": stop,
        "risk_distance": risk_distance,
        "targets": targets,
        "weights": list(TP_WEIGHTS),
        "r_multiples": list(TP_R_MULTIPLES),
        "score": score,
        "adx": adx_value,
        "rsi": rsi_value,
        "atr": atr_value,
        "daily_ema_fast": daily_bias["ema_fast"],
        "daily_ema_slow": daily_bias["ema_slow"],
        "ema50_4h": ema50_4h,
        "ema200_4h": ema200_4h,
        "ema20_1h": ema20_1h,
        "ema50_1h": ema50_1h,
        "last_closed_1h": hourly[-1]["datetime"],
        "created_at": ensure_utc(now).isoformat(),
    }

    return candidate, "QUALIFIED"


# ============================================================
# ROTATION AND MARKET SCANNING
# ============================================================

def get_open_symbols(state):
    return {
        trade.get("symbol")
        for trade in state.get("open_trades", [])
        if trade.get("status", "OPEN") == "OPEN"
    }


def order_candidates_by_rotation(candidates, state):
    """
    The rotation index determines which asset is preferred.

    If the preferred asset has no valid setup, the other
    qualified asset can still be selected.

    Rotation advances only after a signal is successfully
    published and recorded.
    """

    if not candidates:
        return []

    preferred_index = int(
        state.get("rotation_index", 0)
    ) % len(ASSET_ORDER)

    preferred_symbol = ASSET_ORDER[preferred_index]

    candidates = sorted(
        candidates,
        key=lambda item: item["score"],
        reverse=True,
    )

    preferred = [
        item for item in candidates
        if item["symbol"] == preferred_symbol
    ]

    alternatives = [
        item for item in candidates
        if item["symbol"] != preferred_symbol
    ]

    if preferred:
        return preferred + alternatives

    return alternatives


def scan_market(now):
    state = load_state()

    candidates = []
    reasons = []

    open_symbols = get_open_symbols(state)

    for symbol in ASSET_ORDER:
        # Duplicate protection is per asset, not global.
        # An open BTC trade does not block ETH.
        if symbol in open_symbols:
            reasons.append(
                f"{symbol}: an existing open trade is already being tracked."
            )
            continue

        try:
            candidate, reason = analyse_asset(
                symbol,
                now,
            )

            if candidate:
                candidates.append(candidate)

                reasons.append(
                    f"{symbol}: QUALIFIED "
                    f"{candidate['direction']} "
                    f"| score={candidate['score']:.1f}"
                )
            else:
                reasons.append(reason)

        except Exception as exc:
            reasons.append(
                f"{symbol}: DATA/ANALYSIS ERROR: {exc}"
            )

    candidates = order_candidates_by_rotation(
        candidates,
        state,
    )

    return candidates, reasons


# ============================================================
# NEWS SAFETY CHECK
# ============================================================

def check_news_safety():
    """
    Checks the existing news engine without calling its
    public-channel alert function.

    News alerts and pauses are private admin notifications.
    """

    try:
        import news_engine

        fetcher = getattr(
            news_engine,
            "fetch_high_impact_news",
            None,
        )

        if not callable(fetcher):
            return True, None

        news = fetcher()

        if not news:
            return True, None

        headline = (
            news.get("headline")
            or news.get("title")
            or "High-impact market news detected."
        )

        source = news.get("source", "Unknown source")
        link = news.get("url", "")

        details = (
            "Trading scan paused because the news filter "
            "detected a potentially high-impact event.\n\n"
            f"Headline: {headline}\n"
            f"Source: {source}"
        )

        if link:
            details += f"\nLink: {link}"

        notify_admin(details)

        return False, headline

    except Exception as exc:
        # Do not silently ignore a broken news service.
        # Notify admin, but do not permanently disable the
        # trading engine because an optional news service failed.
        notify_admin(
            f"News service could not be checked: {exc}\n"
            "The technical strategy scan will continue."
        )

        return True, None


# ============================================================
# MESSAGE FORMATTING
# ============================================================

def prealert_message(signal, now):
    pair = signal.get("symbol", "BTC/USD")

    return get_prealert_message(
        pair,
        ensure_utc(now).hour,
    )


def signal_caption(signal, number, now):
    direction = signal["direction"]

    side_icon = (
        "🟢" if direction == "BUY" else "🔴"
    )

    t1, t2, t3 = signal["targets"]

    return (
        f"👑 <b>{BRAND}</b>\n"
        f"{DIVIDER}\n"
        f"📈 <b>TREND TRADE</b>\n"
        f"{side_icon} <b>{direction} {signal['symbol']}</b>\n"
        f"Signal #{number:04d} · "
        f"{ensure_utc(now):%d %b %Y %H:%M} UTC\n"
        f"{DIVIDER}\n"
        f"📍 Entry: <code>{money(signal['entry'])}</code>\n"
        f"🛑 Stop Loss: <code>{money(signal['stop'])}</code>\n\n"
        f"🎯 TP1: <code>{money(t1)}</code> — 40%\n"
        f"🎯 TP2: <code>{money(t2)}</code> — 30%\n"
        f"🎯 TP3: <code>{money(t3)}</code> — 30%\n\n"
        f"⚖️ Planned targets: 1R / 2R / 3R\n"
        f"📊 ADX: {signal['adx']:.1f} · "
        f"RSI: {signal['rsi']:.1f}\n"
        f"⏱ Timeframes: Daily trend / 4H structure / 1H entry\n"
        f"{DIVIDER}\n"
        f"💡 <b>Trend-trading guidance:</b>\n"
        f"This trade follows the prevailing market trend. "
        f"You may manually close your position when you are "
        f"satisfied with the profit. You do not have to wait "
        f"for TP3. Manage your stop and position size carefully.\n\n"
        f"<i>Use position sizing based on the distance "
        f"between entry and stop. Never risk money you "
        f"cannot afford to lose.</i>"
    )


# ============================================================
# SIGNAL CARD
# ============================================================

def make_signal_card(signal, number):
    if Image is None:
        return None

    width, height = 1200, 675

    image = Image.new(
        "RGB",
        (width, height),
        "#07172B",
    )

    draw = ImageDraw.Draw(image)

    def load_font(size, bold=False):
        candidates = (
            [
                "DejaVuSerif-Bold.ttf",
                "LiberationSerif-Bold.ttf",
            ]
            if bold else [
                "DejaVuSerif.ttf",
                "LiberationSerif-Regular.ttf",
            ]
        )

        for candidate in candidates:
            try:
                return ImageFont.truetype(
                    candidate,
                    size,
                )
            except OSError:
                continue

        return ImageFont.load_default()

    gold = "#D8B65C"
    white = "#FFFFFF"
    muted = "#71839A"

    direction = str(
        signal.get("direction", "BUY")
    ).upper()

    accent = (
        "#28D7A0"
        if direction == "BUY"
        else "#FF6474"
    )

    draw.rounded_rectangle(
        (18, 18, width - 18, height - 18),
        radius=34,
        outline=gold,
        width=5,
    )

    draw.rounded_rectangle(
        (31, 31, width - 31, height - 31),
        radius=27,
        outline="#6F5A2A",
        width=2,
    )

    header = BRAND
    header_font = load_font(38, True)

    header_box = draw.textbbox(
        (0, 0),
        header,
        font=header_font,
    )

    draw.text(
        (
            (width - (header_box[2] - header_box[0])) / 2,
            65,
        ),
        header,
        font=header_font,
        fill=gold,
    )

    draw.line(
        (260, 125, 940, 125),
        fill="#8E7438",
        width=2,
    )

    trend_text = "TREND TRADE"
    trend_font = load_font(34, True)

    trend_box = draw.textbbox(
        (0, 0),
        trend_text,
        font=trend_font,
    )

    draw.text(
        (
            (width - (trend_box[2] - trend_box[0])) / 2,
            165,
        ),
        trend_text,
        font=trend_font,
        fill=white,
    )

    main_font = load_font(112, True)

    main_box = draw.textbbox(
        (0, 0),
        direction,
        font=main_font,
    )

    draw.text(
        (
            (width - (main_box[2] - main_box[0])) / 2,
            235,
        ),
        direction,
        font=main_font,
        fill=accent,
        stroke_width=1,
        stroke_fill=accent,
    )

    pair = signal.get("symbol", "")
    pair_font = load_font(40, True)

    pair_box = draw.textbbox(
        (0, 0),
        pair,
        font=pair_font,
    )

    draw.text(
        (
            (width - (pair_box[2] - pair_box[0])) / 2,
            390,
        ),
        pair,
        font=pair_font,
        fill=white,
    )

    footer = f"SIGNAL #{number:04d}"
    footer_font = load_font(25, True)

    footer_box = draw.textbbox(
        (0, 0),
        footer,
        font=footer_font,
    )

    draw.text(
        (
            (width - (footer_box[2] - footer_box[0])) / 2,
            475,
        ),
        footer,
        font=footer_font,
        fill=gold,
    )

    draw.text(
        (65, 570),
        BRAND,
        font=load_font(25, True),
        fill=muted,
    )

    draw.text(
        (width - 350, 570),
        BRAND,
        font=load_font(25, True),
        fill=muted,
    )

    output = io.BytesIO()
    output.name = "jay_crypto_trend_signal.png"

    image.save(
        output,
        format="PNG",
        optimize=True,
    )

    output.seek(0)

    return output


# ============================================================
# PRE-ALERT JOB
# ============================================================

def job_prealert(now=None):
    now = ensure_utc(now)

    if not (
        PREALERT_WINDOW[0]
        <= now.minute
        <= PREALERT_WINDOW[1]
    ):
        raise RuntimeError(
            f"Pre-alert called outside its scheduled window: "
            f"{now:%H:%M} UTC."
        )

    state = load_state()
    key = hour_key(now)

    existing = state["prealerts"].get(key, {})

    if existing.get("sent"):
        print(f"Pre-alert already sent for {key}.")
        return

    safe, headline = check_news_safety()

    if not safe:
        state["prealerts"][key] = {
            "sent": False,
            "blocked_by_news": True,
            "reason": headline,
            "checked_at": now.isoformat(),
        }

        save_state(state)
        print("Pre-alert withheld because of high-impact news.")
        return

    candidates, reasons = scan_market(now)

    if not candidates:
        detail = "\n".join(reasons)

        print("NO QUALIFIED SETUP:")
        print(detail)

        notify_admin(
            f"No qualifying setup at {now:%Y-%m-%d %H:%M} UTC.\n"
            f"{detail}"
        )

        state["prealerts"][key] = {
            "sent": False,
            "reason": reasons,
            "checked_at": now.isoformat(),
        }

        state["prealerts"] = dict(
            list(state["prealerts"].items())[-96:]
        )

        save_state(state)
        return

    winner = candidates[0]

    message = prealert_message(
        winner,
        now,
    )

    try:
        send_text(
            destination(FREE_CHAT_ID),
            message,
        )

    except Exception as exc:
        notify_admin(
            f"Pre-alert delivery failed for "
            f"{winner['symbol']}: {exc}"
        )
        raise

    state["prealerts"][key] = {
        "sent": True,
        "symbol": winner["symbol"],
        "direction": winner["direction"],
        "entry": winner["entry"],
        "sent_at": now.isoformat(),
    }

    state["prealerts"] = dict(
        list(state["prealerts"].items())[-96:]
    )

    save_state(state)

    print(
        f"Pre-alert published: "
        f"{winner['direction']} {winner['symbol']}"
    )


# ============================================================
# SIGNAL RECORDING
# ============================================================

def build_trade_record(signal, number, now):
    return {
        "id": (
            f"{hour_key(now)}-"
            f"{signal['symbol'].replace('/', '-')}"
        ),
        "signal_no": number,
        "symbol": signal["symbol"],
        "direction": signal["direction"],
        "entry": signal["entry"],
        "initial_stop": signal["stop"],
        "current_stop": signal["stop"],
        "risk_distance": signal["risk_distance"],
        "targets": signal["targets"],
        "weights": signal["weights"],
        "r_multiples": signal["r_multiples"],
        "tp_hit": [False, False, False],
        "remaining_weight": 1.0,
        "realized_r": 0.0,
        "status": "OPEN",
        "opened_at": now.isoformat(),
        "adx": signal["adx"],
        "rsi": signal["rsi"],
        "atr": signal["atr"],
        "strategy": "DAILY_4H_1H_TREND",
    }


# ============================================================
# MAIN SIGNAL JOB
# ============================================================

def job_signal(now=None):
    now = ensure_utc(now)

    if not (
        SIGNAL_WINDOW[0]
        <= now.minute
        <= SIGNAL_WINDOW[1]
    ):
        raise RuntimeError(
            f"Signal action called outside its scheduled window: "
            f"{now:%H:%M} UTC."
        )

    state = load_state()
    key = hour_key(now)

    # Prevent multiple publications in the same hourly cycle.
    if state.get("last_signal_hour") == key:
        print(f"A signal has already been published for {key}.")
        return

    # Prevent repeated attempts from duplicate workflow runs.
    if state.get("last_signal_attempt_hour") == key:
        print(f"Signal attempt already completed for {key}.")
        return

    prealert = state["prealerts"].get(key, {})

    if not prealert.get("sent"):
        message = (
            f"No successful pre-alert exists for {key}. "
            "Final signal withheld."
        )

        print(message)
        notify_admin(message)

        state["last_signal_attempt_hour"] = key
        save_state(state)
        return

    safe, headline = check_news_safety()

    if not safe:
        message = (
            "Final confirmation paused because high-impact "
            f"news was detected: {headline}"
        )

        print(message)
        notify_admin(message)

        state["last_signal_attempt_hour"] = key
        save_state(state)
        return

    candidates, reasons = scan_market(now)

    if not candidates:
        message = (
            f"No valid setup survived final confirmation for {key}.\n"
            + "\n".join(reasons)
        )

        print(message)
        notify_admin(message)

        state["last_signal_attempt_hour"] = key
        save_state(state)
        return

    # Prefer the pre-alerted pair if it remains valid.
    # If it is no longer valid, use the best other valid setup.
    prealert_symbol = prealert.get("symbol")
    prealert_direction = prealert.get("direction")

    matching_prealert = [
        candidate
        for candidate in candidates
        if (
            candidate["symbol"] == prealert_symbol
            and candidate["direction"] == prealert_direction
        )
    ]

    if matching_prealert:
        winner = matching_prealert[0]
    else:
        winner = candidates[0]

        print(
            "The pre-alerted setup did not survive final review. "
            f"Using the best valid alternative: "
            f"{winner['direction']} {winner['symbol']}."
        )

    # Final duplicate protection for the selected asset.
    open_symbols = get_open_symbols(state)

    if winner["symbol"] in open_symbols:
        message = (
            f"{winner['symbol']} already has an open trade. "
            "Duplicate signal blocked."
        )

        print(message)
        notify_admin(message)

        state["last_signal_attempt_hour"] = key
        save_state(state)
        return

    number = int(state.get("signal_count", 0)) + 1

    caption = signal_caption(
        winner,
        number,
        now,
    )

    card = make_signal_card(
        winner,
        number,
    )

    try:
        send_photo(
            destination(VIP_CHAT_ID),
            card,
            caption,
        )

    except Exception as exc:
        message = (
            f"Signal delivery failed for "
            f"{winner['direction']} {winner['symbol']}: {exc}"
        )

        notify_admin(message)
        raise

    # Record the trade only after Telegram confirms delivery.
    trade = build_trade_record(
        winner,
        number,
        now,
    )

    state["open_trades"].append(trade)
    state["signal_count"] = number
    state["last_signal_hour"] = key
    state["last_signal_attempt_hour"] = key

    # Advance rotation only after successful publication.
    current_index = int(
        state.get("rotation_index", 0)
    ) % len(ASSET_ORDER)

    state["rotation_index"] = (
        current_index + 1
    ) % len(ASSET_ORDER)

    save_state(state)

    print(
        f"Signal #{number} successfully published: "
        f"{winner['direction']} {winner['symbol']}."
    )


# ============================================================
# TRADE TRACKER HELPERS
# ============================================================

def _trade_r_multiples(trade):
    values = trade.get("r_multiples")

    if isinstance(values, list) and len(values) >= 3:
        return [
            float(values[0]),
            float(values[1]),
            float(values[2]),
        ]

    # Compatibility with existing trade records.
    return [1.0, 2.0, 3.0]


def _trade_tp_hit(trade):
    values = trade.get("tp_hit")

    if not isinstance(values, list) or len(values) < 3:
        values = [False, False, False]
        trade["tp_hit"] = values

    return values


def _close_trade(state, trade, now, status="CLOSED"):
    trade["status"] = status
    trade["closed_at"] = now.isoformat()

    if trade in state["open_trades"]:
        state["open_trades"].remove(trade)

    state["closed_trades"].append(trade)


# ============================================================
# TRADE TRACKER
# ============================================================

def job_tracker(now=None):
    now = ensure_utc(now)

    state = load_state()
    changed = False

    if not state["open_trades"]:
        print("Tracker complete. No open trades.")
        return

    # A single failed asset price must not stop tracking
    # the other asset's trades.
    price_cache = {}

    for trade in list(state["open_trades"]):
        symbol = trade.get("symbol")

        if not symbol:
            notify_admin(
                "An open trade has no symbol. "
                "It was skipped by the tracker."
            )
            continue

        try:
            if symbol not in price_cache:
                price_cache[symbol] = fetch_live_price(symbol)

            price = price_cache[symbol]

        except Exception as exc:
            notify_admin(
                f"Tracker price error for {symbol}: {exc}"
            )
            continue

        try:
            direction = trade["direction"].upper()

            sign = 1 if direction == "BUY" else -1

            entry = float(trade["entry"])
            current_stop = float(
                trade.get(
                    "current_stop",
                    trade.get("initial_stop"),
                )
            )

            risk = float(trade["risk_distance"])

            if risk <= 0:
                raise ValueError("Trade risk distance is invalid.")

            targets = [
                float(value)
                for value in trade["targets"]
            ]

            weights = [
                float(value)
                for value in trade.get(
                    "weights",
                    TP_WEIGHTS,
                )
            ]

            tp_hit = _trade_tp_hit(trade)
            r_multiples = _trade_r_multiples(trade)

            remaining = float(
                trade.get("remaining_weight", 1.0)
            )

        except Exception as exc:
            notify_admin(
                f"Invalid trade record for {symbol}: {exc}"
            )
            continue

        # ----------------------------------------------------
        # STOP CHECK
        # ----------------------------------------------------

        stop_hit = (
            price <= current_stop
            if direction == "BUY"
            else price >= current_stop
        )

        if stop_hit:
            stop_r = sign * (
                current_stop - entry
            ) / risk

            trade["realized_r"] = (
                float(trade.get("realized_r", 0.0))
                + remaining * stop_r
            )

            trade["remaining_weight"] = 0.0

            result_r = float(trade["realized_r"])

            try:
                send_text(
                    destination(VIP_CHAT_ID),
                    (
                        f"🛑 <b>STOP / TRAILING STOP HIT</b>\n"
                        f"{DIVIDER}\n"
                        f"{symbol} · Signal #{trade.get('signal_no', 0):04d}\n"
                        f"Exit price: <code>{money(price)}</code>\n"
                        f"Realised result: <b>{result_r:+.2f}R</b>"
                    ),
                )
            except Exception as exc:
                notify_admin(
                    f"Stop update delivery failed for {symbol}: {exc}"
                )

            _close_trade(
                state,
                trade,
                now,
                "CLOSED",
            )

            changed = True
            continue

        # ----------------------------------------------------
        # TAKE PROFIT CHECKS
        # ----------------------------------------------------

        for index, target in enumerate(targets[:3]):
            if tp_hit[index]:
                continue

            reached = (
                price >= target
                if direction == "BUY"
                else price <= target
            )

            if not reached:
                break

            tp_hit[index] = True

            weight = weights[index]
            multiple = r_multiples[index]

            trade["realized_r"] = (
                float(trade.get("realized_r", 0.0))
                + weight * multiple
            )

            trade["remaining_weight"] = max(
                0.0,
                float(trade.get("remaining_weight", 1.0))
                - weight,
            )

            if index == 0:
                trade["current_stop"] = entry

                title = "🎯 <b>TAKE PROFIT 1 HIT</b>"

                instruction = (
                    f"Move stop to breakeven: "
                    f"<code>{money(entry)}</code>."
                )

            elif index == 1:
                trade["current_stop"] = entry

                title = "🎯 <b>TAKE PROFIT 2 HIT</b>"

                instruction = (
                    f"Stop remains at breakeven: "
                    f"<code>{money(entry)}</code>."
                )

            else:
                title = (
                    "🏆 <b>TAKE PROFIT 3 HIT — TRADE COMPLETE</b>"
                )

                instruction = (
                    "All planned targets have been reached."
                )

            try:
                send_text(
                    destination(VIP_CHAT_ID),
                    (
                        f"{title}\n"
                        f"{DIVIDER}\n"
                        f"{symbol} · Signal #{trade.get('signal_no', 0):04d}\n"
                        f"Target: <code>{money(target)}</code>\n"
                        f"{instruction}\n"
                        f"Realised result so far: "
                        f"<b>{float(trade['realized_r']):+.2f}R</b>"
                    ),
                )
            except Exception as exc:
                notify_admin(
                    f"Take-profit update failed for {symbol}: {exc}"
                )

            changed = True

            if index == 2:
                trade["remaining_weight"] = 0.0

                _close_trade(
                    state,
                    trade,
                    now,
                    "CLOSED",
                )

                break

        if trade not in state["open_trades"]:
            continue

        # ----------------------------------------------------
        # MAXIMUM HOLD PERIOD
        # ----------------------------------------------------

        try:
            opened = datetime.fromisoformat(
                trade["opened_at"]
            )

            opened = ensure_utc(opened)

            held_hours = (
                now - opened
            ).total_seconds() / 3600

        except Exception:
            held_hours = 0

        if held_hours >= MAX_HOLD_HOURS:
            remaining = float(
                trade.get("remaining_weight", 0.0)
            )

            exit_r = sign * (
                price - entry
            ) / risk

            trade["realized_r"] = (
                float(trade.get("realized_r", 0.0))
                + remaining * exit_r
            )

            trade["remaining_weight"] = 0.0

            try:
                send_text(
                    destination(VIP_CHAT_ID),
                    (
                        f"⏱ <b>TIME EXIT — {symbol}</b>\n"
                        f"{DIVIDER}\n"
                        f"Signal #{trade.get('signal_no', 0):04d} "
                        f"closed after {MAX_HOLD_HOURS} hours.\n"
                        f"Exit: <code>{money(price)}</code>\n"
                        f"Result: "
                        f"<b>{float(trade['realized_r']):+.2f}R</b>"
                    ),
                )
            except Exception as exc:
                notify_admin(
                    f"Time-exit update failed for {symbol}: {exc}"
                )

            _close_trade(
                state,
                trade,
                now,
                "CLOSED_TIME",
            )

            changed = True

    if changed:
        # Preserve history while keeping the file manageable.
        state["closed_trades"] = (
            state["closed_trades"][-5000:]
        )

        save_state(state)

    print(
        f"Tracker complete. "
        f"Open={len(state['open_trades'])}; "
        f"closed history={len(state['closed_trades'])}."
    )


# ============================================================
# DIAGNOSTICS
# ============================================================

def job_diagnose(now=None):
    now = ensure_utc(now)

    lines = [
        f"Time: {now.isoformat()}",
        f"Mode: {CRYPTO_MODE.upper()}",
        f"Bot token configured: {bool(BOT_TOKEN)}",
        f"Channel configured: {bool(CHANNEL_CHAT_ID)}",
        f"Admin chat configured: {bool(ADMIN_CHAT_ID)}",
        f"Data client: {bool(data_client)}",
        "Strategy: Daily / 4H / 1H trend confirmation",
        "Assets: BTC/USD and ETH/USD",
        "Global open-trade limit: NONE",
        f"Maximum signals per hour: {MAX_SIGNALS_PER_HOUR}",
    ]

    news_token = bool(
        os.getenv("CRYPTOPANIC_TOKEN")
        or getattr(config, "CRYPTOPANIC_TOKEN", "")
    )

    lines.append(
        f"News filter token configured: {news_token}"
    )

    for symbol in ASSET_ORDER:
        try:
            price = fetch_live_price(symbol)

            daily, four_hour, hourly = fetch_closed_market(
                symbol,
                now,
            )

            bias = get_daily_bias(daily)

            lines.append(
                f"{symbol}: OK | "
                f"price={money(price)} | "
                f"1D={len(daily)} | "
                f"4H={len(four_hour)} | "
                f"1H={len(hourly)} | "
                f"daily bias={bias['direction'] or 'NEUTRAL'}"
            )

        except Exception as exc:
            lines.append(
                f"{symbol}: ERROR | {exc}"
            )

    try:
        state = load_state()

        lines.append(
            f"Open trades: {len(state['open_trades'])}"
        )

        lines.append(
            f"Closed trade history: {len(state['closed_trades'])}"
        )

        lines.append(
            f"Signal count: {state['signal_count']}"
        )

        preferred = ASSET_ORDER[
            int(state.get("rotation_index", 0))
            % len(ASSET_ORDER)
        ]

        lines.append(
            f"Next rotation preference: {preferred}"
        )

        lines.append(
            f"State file: {STATE_FILE}"
        )

    except Exception as exc:
        lines.append(
            f"State error: {exc}"
        )

    report = "\n".join(lines)

    print(report)
    notify_admin(report)


# ============================================================
# ACTION ROUTER
# ============================================================

def run(action):
    actions = {
        "prealert": job_prealert,
        "pre-alert": job_prealert,
        "free_alert": job_prealert,

        "signal": job_signal,
        "engine": job_signal,
        "engine_trigger": job_signal,

        "tracker": job_tracker,
        "watch": job_tracker,
        "order_tracker": job_tracker,

        "diagnose": job_diagnose,
        "diagnostics": job_diagnose,
        "health": job_diagnose,
    }

    selected = str(action or "").strip().lower()

    if selected not in actions:
        raise ValueError(
            f"Unknown crypto engine action: {selected}"
        )

    actions[selected]()


if __name__ == "__main__":
    import sys

    selected = (
        sys.argv[1]
        if len(sys.argv) > 1
        else os.getenv("ACTION_TYPE", "diagnose")
    )

    try:
        run(selected)

    except Exception as exc:
        print(f"CRYPTO ENGINE FAILED: {exc}")
        notify_admin(
            f"Crypto engine failed during "
            f"{os.getenv('ACTION_TYPE', 'unknown action')}:\n{exc}"
        )
        raise
