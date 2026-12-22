"""
JAY CRYPTO HOURLY ENGINE
BTC/USD + ETH/USD | 4H trend + 1H confirmation | UTC schedule
Actions:
prealert  -> minute 00-04
signal    -> minute 05-12
tracker   -> monitor open trades
diagnose  -> check system health
Data Sources:
Primary: Binance Public API (free, no rate limits, best for crypto)
Fallback: Twelve Data API (reliable backup)
News Integration: news_engine.py (High-impact news filter)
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
import news_engine  # NEW: Import the dedicated news module
from prealerts import get_prealert_message

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception:
    Image = ImageDraw = ImageFont = None

# ============================================================
# SETTINGS
# ============================================================
BRAND = "JAY CRYPTO TREND"
ASSETS = {
    "BTC/USD": {"name": "BITCOIN", "ticker": "BTC", "binance": "BTCUSDT"},
    "ETH/USD": {"name": "ETHEREUM", "ticker": "ETH", "binance": "ETHUSDT"},
}

EMA_FAST_4H = 50
EMA_SLOW_4H = 200
RSI_PERIOD = 14
ATR_PERIOD = 14
ADX_PERIOD = 14

# --- RELAXED TRADING PARAMETERS (Optimized for more signals) ---
ADX_MIN = 10.0              # Relaxed from 12.0 to catch weaker trends
RSI_BUY = 52.0              # Relaxed from 55.0 to catch early momentum
RSI_SELL = 48.0             # Relaxed from 45.0
MOMENTUM_VOTES_REQUIRED = 2 
SL_ATR = 1.5
TP_ATR_MULTIPLES = (1.5, 3.0, 4.5)
TP_R_MULTIPLES = (1.0, 2.0, 3.0)
MAX_HOLD_HOURS = 72
TP_WEIGHTS = (0.40, 0.30, 0.30)
MAX_OPEN_TRADES = 2
MAX_DATA_AGE_HOURS = 0.25
MAX_4H_DATA_AGE_HOURS = 4.25
PREALERT_WINDOW = (0, 4)
SIGNAL_WINDOW = (5, 12)
LIVE_GAP_ATR_MAX = 2.0      # Relaxed from 1.5 to allow larger spikes
RSI_OVERBOUGHT = 78.0       
RSI_OVERSOLD = 22.0         

# Production defaults to live publishing. GitHub Actions also sets this explicitly.
CRYPTO_MODE = (os.getenv("CRYPTO_MODE") or "live").strip().lower()
if CRYPTO_MODE not in {"live", "shadow"}:
    raise RuntimeError("CRYPTO_MODE must be live or shadow")

DATA_DIR = Path("data")
STATE_FILE = DATA_DIR / f"crypto_hourly_state_{CRYPTO_MODE}.json"
DIVIDER = "━━━━━━━━━━━━━━━━━━━━"

BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
DEFAULT_CHAT = (os.getenv("CHAT_ID") or "").strip()
CHANNEL_CHAT_ID = (
    os.getenv("CRYPTO_CHANNEL_ID")
    or os.getenv("VIP_CHAT_ID")
    or os.getenv("FREE_CHAT_ID")
    or DEFAULT_CHAT
).strip()

# Both public-facing message streams use the configured crypto channel.
VIP_CHAT_ID = CHANNEL_CHAT_ID
FREE_CHAT_ID = CHANNEL_CHAT_ID
ADMIN_CHAT_ID = (os.getenv("ADMIN_CHAT_ID") or "").strip()

# ============================================================
# BINANCE PUBLIC API (Primary data source for crypto)
# ============================================================
# Multiple endpoints to bypass GitHub Actions US-cloud IP blocks
BINANCE_ENDPOINTS = [
    "https://api.binance.com/api/v3",
    "https://data-api.binance.vision/api/v3",
    "https://api1.binance.com/api/v3",
]

def _binance_symbol(symbol: str) -> str:
    """Convert 'BTC/USD' to Binance format 'BTCUSDT'."""
    return ASSETS.get(symbol, {}).get("binance", symbol.replace("/", "USDT"))

def binance_live_price(symbol: str) -> float:
    """Fetch current live price from Binance ticker (tries mirrors)."""
    binance_sym = _binance_symbol(symbol)
    last_error = None
    for base_url in BINANCE_ENDPOINTS:
        try:
            url = f"{base_url}/ticker/price"
            resp = requests.get(url, params={"symbol": binance_sym}, timeout=8)
            resp.raise_for_status()
            return float(resp.json()["price"])
        except Exception as e:
            last_error = e
            continue
    raise RuntimeError(f"All Binance endpoints failed for {symbol}: {last_error}")

def binance_klines(symbol: str, interval: str, limit: int = 300) -> list:
    """Fetch klines from Binance and convert to dict format expected by indicators."""
    binance_sym = _binance_symbol(symbol)
    last_error = None
    for base_url in BINANCE_ENDPOINTS:
        try:
            url = f"{base_url}/klines"
            resp = requests.get(url, params={"symbol": binance_sym, "interval": interval, "limit": limit}, timeout=8)
            resp.raise_for_status()
            raw = resp.json()
            
            bars = []
            for k in raw:
                dt = datetime.fromtimestamp(int(k[0]) / 1000, tz=timezone.utc)
                bars.append({
                    "datetime": dt.strftime("%Y-%m-%d %H:%M:%S"),
                    "open": float(k[1]),
                    "high": float(k[2]),
                    "low": float(k[3]),
                    "close": float(k[4]),
                    "volume": float(k[5]),
                })
            return bars
        except Exception as e:
            last_error = e
            continue
    raise RuntimeError(f"All Binance endpoints failed for {symbol}: {last_error}")

# ============================================================
# MODE AND TIME
# ============================================================
def destination(channel_id):
    """Shadow mode can only deliver to the private admin chat."""
    if CRYPTO_MODE == "live":
        return channel_id
    if not ADMIN_CHAT_ID or ADMIN_CHAT_ID in {VIP_CHAT_ID, FREE_CHAT_ID}:
        raise RuntimeError(
            "Shadow mode requires a private ADMIN_CHAT_ID distinct from channel IDs"
        )
    return ADMIN_CHAT_ID

def utc_now():
    return datetime.now(timezone.utc)

def hour_key(now):
    return now.strftime("%Y-%m-%d-%H")

# ============================================================
# STATE MANAGEMENT
# ============================================================
def load_state():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    migrated_from_shadow = False
    source_file = STATE_FILE
    if not source_file.exists() and CRYPTO_MODE == "live":
        legacy_shadow_file = DATA_DIR / "crypto_hourly_state_shadow.json"
        if legacy_shadow_file.exists():
            source_file = legacy_shadow_file
            migrated_from_shadow = True
    try:
        with source_file.open("r", encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict):
            raise ValueError("State root is not an object")
    except FileNotFoundError:
        state = {}
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"State file is corrupt: {source_file}") from exc

    state.setdefault("open_trades", [])
    state.setdefault("closed_trades", [])
    state.setdefault("prealerts", {})
    state.setdefault("last_signal_hour", "")
    state.setdefault("signal_count", 0)

    if migrated_from_shadow:
        save_state(state)
        print(f"Migrated existing engine state from {source_file} to {STATE_FILE}")
    return state

def save_state(state):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp = STATE_FILE.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    temp.replace(STATE_FILE)

# ============================================================
# TELEGRAM DELIVERY
# ============================================================
def telegram(method, chat_id, payload, photo=None):
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN secret is missing")
    if not chat_id:
        raise RuntimeError(f"Telegram destination is missing for {method}")
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    try:
        if photo is not None:
            photo.seek(0)
            response = requests.post(url, data=payload, files={"photo": photo}, timeout=30)
        else:
            response = requests.post(url, json=payload, timeout=20)
        body = response.json() if response.content else {}
        if not response.ok or not body.get("ok", False):
            raise RuntimeError(
                f"Telegram {method} rejected request: "
                f"{body.get('description', response.text[:500])}"
            )
        return body.get("result", {})
    except requests.RequestException as exc:
        raise RuntimeError(f"Telegram {method} network error: {exc}") from exc

def send_text(chat_id, message):
    try:
        return telegram(
            "sendMessage", chat_id,
            {
                "chat_id": chat_id,
                "text": message[:3900],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )
    except Exception:
        return telegram(
            "sendMessage", chat_id,
            {"chat_id": chat_id, "text": message[:3900]},
        )

def send_photo(chat_id, image, caption):
    if image is None:
        return send_text(chat_id, caption)
    try:
        return telegram(
            "sendPhoto", chat_id,
            {
                "chat_id": chat_id,
                "caption": caption[:1000],
                "parse_mode": "HTML",
            },
            photo=image,
        )
    except Exception as photo_error:
        print(f"Photo send failed; trying text: {photo_error}")
        return send_text(chat_id, caption)

def notify_admin(message):
    if not ADMIN_CHAT_ID or ADMIN_CHAT_ID in {VIP_CHAT_ID, FREE_CHAT_ID}:
        print("ADMIN: " + message)
        return
    try:
        send_text(
            ADMIN_CHAT_ID,
            "🚨 <b>JAY CRYPTO TREND | SYSTEM ALERT</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "⚠️ <b>Action required / setup not published</b>\n"
            + html.escape(message)
            + "\n━━━━━━━━━━━━━━━━━━━━\n"
            "🛠️ Check the GitHub Actions run for the full traceback.",
        )
    except Exception as exc:
        print(f"Admin notification failed: {exc}")

# ============================================================
# MARKET DATA (Binance Primary, Twelve Data Fallback)
# ============================================================
def fetch_live_price(symbol):
    # 1. Try Binance first (Primary for crypto)
    try:
        price = binance_live_price(symbol)
        if price and price > 0:
            return price
    except Exception as e:
        print(f"⚠️ Binance live price failed for {symbol}: {e}. Trying Twelve Data...")

    # 2. Fallback to Twelve Data
    td_key = getattr(config, 'TWELVEDATA_API_KEY', None)
    if not td_key:
        raise RuntimeError("No Twelve Data API key configured (and Binance also failed)")
    
    data = data_client.twelvedata_get("price", {"symbol": symbol}, timeout=20)
    try:
        return float(data["price"])
    except (KeyError, TypeError, ValueError):
        raise RuntimeError(f"{symbol}: live price unavailable from both sources: {data}")

def fetch_closed_market(symbol, now):
    bars_1h = None
    bars_4h = None

    # 1. Try Binance first
    try:
        raw_1h = binance_klines(symbol, "1h", limit=300)
        raw_4h = binance_klines(symbol, "4h", limit=300)
        
        bars_1h = indicators.closed_bars(raw_1h, 1, now)
        bars_4h = indicators.closed_bars(raw_4h, 4, now)
        print(f"✅ {symbol}: Data fetched from Binance (1H={len(bars_1h)}, 4H={len(bars_4h)})")
    except Exception as e:
        print(f"⚠️ Binance klines failed for {symbol}: {e}. Falling back to Twelve Data...")
        bars_1h = None
        bars_4h = None

    # 2. Fallback to Twelve Data
    if bars_1h is None or bars_4h is None:
        bars_1h_raw = indicators.fetch_bars(symbol, "1h", 300)
        bars_4h_raw = indicators.fetch_bars(symbol, "4h", 300)
        bars_1h = indicators.closed_bars(bars_1h_raw, 1, now)
        bars_4h = indicators.closed_bars(bars_4h_raw, 4, now)
        print(f"🔄 {symbol}: Data fetched from Twelve Data (1H={len(bars_1h)}, 4H={len(bars_4h)})")

    # 3. Validation (Preserved from your original robust logic)
    if len(bars_1h) < 219:
        raise RuntimeError(f"{symbol}: need 219 closed 1H candles; got {len(bars_1h)}")
    if len(bars_4h) < 219:
        raise RuntimeError(f"{symbol}: need 219 closed 4H candles; got {len(bars_4h)}")

    bars_1h = bars_1h[-219:]
    bars_4h = bars_4h[-219:]

    last_bar = indicators.parse_bar_time(bars_1h[-1]["datetime"])
    age_1h = (now - (last_bar + timedelta(hours=1))).total_seconds() / 3600
    if age_1h < -0.05 or age_1h > MAX_DATA_AGE_HOURS:
        raise RuntimeError(f"{symbol}: latest closed 1H candle is stale ({age_1h:.2f}h)")

    last_4h_bar = indicators.parse_bar_time(bars_4h[-1]["datetime"])
    age_4h = (now - (last_4h_bar + timedelta(hours=4))).total_seconds() / 3600
    if age_4h < -0.05 or age_4h > MAX_4H_DATA_AGE_HOURS:
        raise RuntimeError(f"{symbol}: latest closed 4H candle is stale ({age_4h:.2f}h)")

    return bars_1h, bars_4h

# ============================================================
# STRATEGY ENGINE (Relaxed for Real-World Crypto)
# ============================================================
def analyse_asset(symbol, now):
    label = ASSETS[symbol]["name"]
    bars_1h, bars_4h = fetch_closed_market(symbol, now)

    closes_1h = [b["close"] for b in bars_1h]
    closes_4h = [b["close"] for b in bars_4h]
    candle_close = closes_1h[-1]

    ema50_4h = indicators.ema(closes_4h, EMA_FAST_4H)
    ema200_4h = indicators.ema(closes_4h, EMA_SLOW_4H)
    rsi_value = indicators.rsi(closes_1h, RSI_PERIOD)
    atr_value = indicators.atr(bars_1h, ATR_PERIOD)
    adx_value, plus_di, minus_di = indicators.adx(bars_1h, ADX_PERIOD)
    macd_hist = indicators.macd_histogram(closes_1h)

    if atr_value <= 0:
        raise RuntimeError(f"{symbol}: ATR calculation invalid")

    price = fetch_live_price(symbol)
    live_gap_atr = abs(price - candle_close) / atr_value

    # RELAXED: Allow normal crypto volatility (was 1.5, now 2.0)
    if live_gap_atr > LIVE_GAP_ATR_MAX:
        return None, (
            f"{symbol}: live price moved {live_gap_atr:.2f} ATR from the "
            f"last closed candle (max {LIVE_GAP_ATR_MAX})"
        )

    # RELAXED 4H TREND: Allow healthy pullbacks to EMA50
    bullish_trend = (closes_4h[-1] > ema200_4h) and (ema50_4h > ema200_4h)
    bearish_trend = (closes_4h[-1] < ema200_4h) and (ema50_4h < ema200_4h)

    # Three independent momentum confirmations.
    buy_votes = sum((
        rsi_value >= RSI_BUY,
        macd_hist > 0,
        plus_di > minus_di,
    ))
    sell_votes = sum((
        rsi_value <= RSI_SELL,
        macd_hist < 0,
        minus_di > plus_di,
    ))

    if bullish_trend and buy_votes >= MOMENTUM_VOTES_REQUIRED:
        direction = "BUY"
    elif bearish_trend and sell_votes >= MOMENTUM_VOTES_REQUIRED:
        direction = "SELL"
    else:
        return None, (
            f"{symbol}: trend/momentum not aligned "
            f"(RSI={rsi_value:.1f}, ADX={adx_value:.1f}, "
            f"buy votes={buy_votes}, sell votes={sell_votes})"
        )

    # RELAXED ADX (was 12.0, now 10.0)
    if adx_value < ADX_MIN:
        return None, f"{symbol}: ADX {adx_value:.1f} below minimum {ADX_MIN:.1f}"

    # RELAXED RSI EXTREMES: Let strong trends run
    if direction == "BUY" and rsi_value >= RSI_OVERBOUGHT:
        return None, f"{symbol}: BUY rejected as overbought (RSI {rsi_value:.1f})"
    if direction == "SELL" and rsi_value <= RSI_OVERSOLD:
        return None, f"{symbol}: SELL rejected as oversold (RSI {rsi_value:.1f})"

    sign = 1 if direction == "BUY" else -1
    risk_distance = SL_ATR * atr_value
    stop = price - sign * risk_distance
    targets = [price + sign * multiple * atr_value for multiple in TP_ATR_MULTIPLES]

    # Used only to rank BTC and ETH candidates.
    score = (
        min(adx_value, 40.0)
        + min(abs(rsi_value - 50.0), 18.0)
        + (5.0 if abs(macd_hist) > 0 else 0.0)
    )

    return {
        "symbol": symbol,
        "label": label,
        "direction": direction,
        "entry": price,
        "stop": stop,
        "risk_distance": risk_distance,
        "targets": targets,
        "weights": list(TP_WEIGHTS),
        "score": score,
        "adx": adx_value,
        "rsi": rsi_value,
        "atr": atr_value,
        "ema50_4h": ema50_4h,
        "ema200_4h": ema200_4h,
        "last_closed_1h": bars_1h[-1]["datetime"],
        "created_at": now.isoformat(),
    }, "QUALIFIED"

def scan_market(now):
    # NEW: Check News Safety First
    if not news_engine.is_market_safe():
        return [], ["HIGH IMPACT NEWS DETECTED - TRADING PAUSED"]

    candidates = []
    reasons = []
    state = load_state()
    open_symbols = {
        t.get("symbol") for t in state["open_trades"] if t.get("status") == "OPEN"
    }
    for symbol in ASSETS:
        if symbol in open_symbols:
            reasons.append(f"{symbol}: existing open trade")
            continue
        try:
            candidate, reason = analyse_asset(symbol, now)
            if candidate:
                candidates.append(candidate)
                reasons.append(f"{symbol}: QUALIFIED score={candidate['score']:.1f}")
            else:
                reasons.append(reason)
        except Exception as exc:
            reasons.append(f"{symbol}: DATA/ANALYSIS ERROR: {exc}")

    candidates.sort(key=lambda x: x["score"], reverse=True)
    return candidates, reasons

# ============================================================
# MESSAGE FORMATTING
# ============================================================
def money(value):
    return f"${value:,.2f}"

def prealert_message(signal, now):
    pair = signal.get("symbol", "BTC/USD")
    return get_prealert_message(pair, now.hour)

def signal_caption(signal, number, now):
    side_icon = "🟢" if signal["direction"] == "BUY" else "🔴"
    t1, t2, t3 = signal["targets"]
    return (
        f"👑 <b>{BRAND}</b>\n"
        f"{DIVIDER}\n"
        f"{side_icon} <b>{signal['direction']} {signal['symbol']}</b>\n"
        f"Signal #{number:04d} · {now:%d %b %Y %H:%M} UTC\n"
        f"{DIVIDER}\n"
        f"📍 Entry: <code>{money(signal['entry'])}</code>\n"
        f"🛑 Stop Loss: <code>{money(signal['stop'])}</code>\n\n"
        f"🎯 TP1: <code>{money(t1)}</code> — close 40%\n"
        f"🎯 TP2: <code>{money(t2)}</code> — close 30%\n"
        f"🎯 TP3: <code>{money(t3)}</code> — close remaining 30%\n\n"
        f"⚖️ Final target: 1:3 R:R\n"
        f"📊 ADX {signal['adx']:.1f} · RSI {signal['rsi']:.1f}\n"
        f"⏱ Timeframe: 4H trend / 1H entry\n"
        f"🛡 After TP1, move SL to entry and keep it there.\n\n"
        f"<i>Use position sizing based on the distance between entry and stop. "
        f"Never risk money you cannot afford to lose.</i>"
    )

# ============================================================
# SIGNAL CARD GENERATOR
# ============================================================
def make_signal_card(signal, number):
    """Minimal premium signal artwork: brand watermark + BUY/SELL only."""
    if Image is None:
        return None
    width, height = 1200, 675
    image = Image.new("RGB", (width, height), "#07172B")
    draw = ImageDraw.Draw(image)

    def load_font(size, bold=False):
        candidates = (
            ["DejaVuSerif-Bold.ttf", "LiberationSerif-Bold.ttf"]
            if bold else ["DejaVuSerif.ttf", "LiberationSerif-Regular.ttf"]
        )
        for candidate in candidates:
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                continue
        return ImageFont.load_default()

    gold = "#D8B65C"
    direction = str(signal.get("direction", "BUY")).upper()
    accent = "#28D7A0" if direction == "BUY" else "#FF6474"

    draw.rounded_rectangle((18, 18, width - 18, height - 18), radius=34, outline=gold, width=5)
    draw.rounded_rectangle((31, 31, width - 31, height - 31), radius=27, outline="#6F5A2A", width=2)

    header = "JAY CRYPTO TREND"
    f_header = load_font(38, True)
    box = draw.textbbox((0, 0), header, font=f_header)
    draw.text(((width - (box[2] - box[0])) / 2, 70), header, font=f_header, fill=gold)
    draw.line((260, 132, 940, 132), fill="#8E7438", width=2)

    f_main = load_font(116, True)
    box = draw.textbbox((0, 0), direction, font=f_main)
    draw.text(
        ((width - (box[2] - box[0])) / 2, 240),
        direction,
        font=f_main,
        fill=accent,
        stroke_width=1,
        stroke_fill=accent,
    )

    watermark = "JAY CRYPTO TREND"
    f_watermark = load_font(27, True)
    for x, y in ((65, 570), (width - 350, 570)):
        draw.text((x, y), watermark, font=f_watermark, fill="#34445A")

    bio = io.BytesIO()
    bio.name = "jay_crypto_trend_signal.png"
    image.save(bio, format="PNG", optimize=True)
    bio.seek(0)
    return bio

# ============================================================
# JOB 1: FREE PRE-ALERT
# ============================================================
def job_prealert(now=None):
    now = now or utc_now()
    if not PREALERT_WINDOW[0] <= now.minute <= PREALERT_WINDOW[1]:
        raise RuntimeError(f"Pre-alert called outside 00-04 UTC minute window: {now:%H:%M}")

    state = load_state()
    key = hour_key(now)
    if state["prealerts"].get(key, {}).get("sent"):
        print(f"Pre-alert already sent for {key}")
        return

    candidates, reasons = scan_market(now)
    if not candidates:
        detail = "\n".join(reasons)
        print("NO QUALIFIED SETUP:\n" + detail)
        # Only notify admin if it's NOT a news pause (news sends its own alert)
        if "HIGH IMPACT NEWS" not in detail:
            notify_admin(f"No qualifying setup at {now:%Y-%m-%d %H:%M} UTC.\n{detail}")
        state["prealerts"][key] = {
            "sent": False,
            "reason": reasons,
            "checked_at": now.isoformat(),
        }
        save_state(state)
        return

    winner = candidates[0]
    send_text(destination(FREE_CHAT_ID), prealert_message(winner, now))
    state["prealerts"][key] = {
        "sent": True,
        "symbol": winner["symbol"],
        "direction": winner["direction"],
        "entry": winner["entry"],
        "sent_at": now.isoformat(),
    }
    state["prealerts"] = dict(list(state["prealerts"].items())[-72:])
    save_state(state)
    print(f"Pre-alert successfully published: {winner['direction']} {winner['symbol']}")

# ============================================================
# JOB 2: MAIN SIGNAL
# ============================================================
def job_signal(now=None):
    now = now or utc_now()
    if not SIGNAL_WINDOW[0] <= now.minute <= SIGNAL_WINDOW[1]:
        raise RuntimeError(f"Signal action called outside 05-12 UTC minute window: {now:%H:%M}")

    state = load_state()
    key = hour_key(now)
    if state.get("last_signal_hour") == key:
        print(f"Signal already processed for {key}")
        return

    prealert = state["prealerts"].get(key, {})
    if not prealert.get("sent"):
        message = f"No confirmed pre-alert exists for {key}; final signal withheld."
        print(message)
        notify_admin(message)
        state["last_signal_hour"] = key
        save_state(state)
        return

    candidates, reasons = scan_market(now)
    matching = [
        c for c in candidates
        if c["symbol"] == prealert.get("symbol")
        and c["direction"] == prealert.get("direction")
    ]
    if not matching:
        message = (
            f"Pre-alert cancelled for {key}: the setup did not survive final "
            "confirmation. No signal was published.\n" + "\n".join(reasons)
        )
        print(message)
        notify_admin(message)
        state["last_signal_hour"] = key
        save_state(state)
        return

    winner = matching[0]
    if len(state["open_trades"]) >= MAX_OPEN_TRADES:
        message = f"Maximum open trades ({MAX_OPEN_TRADES}) reached. No new signal."
        print(message)
        notify_admin(message)
        state["last_signal_hour"] = key
        save_state(state)
        return

    number = int(state.get("signal_count", 0)) + 1
    caption = signal_caption(winner, number, now)
    card = make_signal_card(winner, number)

    send_photo(destination(VIP_CHAT_ID), card, caption)

    trade = {
        "id": f"{key}-{winner['symbol'].replace('/', '-')}",
        "signal_no": number,
        "symbol": winner["symbol"],
        "direction": winner["direction"],
        "entry": winner["entry"],
        "initial_stop": winner["stop"],
        "current_stop": winner["stop"],
        "risk_distance": winner["risk_distance"],
        "targets": winner["targets"],
        "weights": winner["weights"],
        "tp_hit": [False, False, False],
        "remaining_weight": 1.0,
        "realized_r": 0.0,
        "status": "OPEN",
        "opened_at": now.isoformat(),
        "adx": winner["adx"],
        "rsi": winner["rsi"],
    }
    state["open_trades"].append(trade)
    state["signal_count"] = number
    state["last_signal_hour"] = key
    save_state(state)
    print(f"Signal #{number} successfully published and recorded.")

# ============================================================
# JOB 3: TRADE TRACKER
# ============================================================
def job_tracker(now=None):
    now = now or utc_now()
    state = load_state()
    changed = False

    for trade in list(state["open_trades"]):
        symbol = trade["symbol"]
        try:
            price = fetch_live_price(symbol)
        except Exception as exc:
            notify_admin(f"Tracker price error for {symbol}: {exc}")
            continue

        direction = trade["direction"]
        sign = 1 if direction == "BUY" else -1
        entry = float(trade["entry"])
        current_stop = float(trade["current_stop"])
        risk = float(trade["risk_distance"])
        targets = trade["targets"]
        tp_hit = trade["tp_hit"]

        stop_hit = (price <= current_stop if direction == "BUY" else price >= current_stop)

        if stop_hit:
            remaining = float(trade["remaining_weight"])
            stop_r = sign * (current_stop - entry) / risk
            trade["realized_r"] += remaining * stop_r
            trade["remaining_weight"] = 0.0
            trade["status"] = "CLOSED"
            trade["closed_at"] = now.isoformat()
            result_r = trade["realized_r"]
            send_text(
                destination(VIP_CHAT_ID),
                f"🛑 <b>STOP / TRAILING STOP HIT</b>\n"
                f"{DIVIDER}\n"
                f"{symbol} · Signal #{trade['signal_no']:04d}\n"
                f"Exit price: <code>{money(price)}</code>\n"
                f"Realised result: <b>{result_r:+.2f}R</b>",
            )
            state["closed_trades"].append(trade)
            state["open_trades"].remove(trade)
            changed = True
            continue

        for i, target in enumerate(targets):
            if tp_hit[i]:
                continue
            reached = price >= target if direction == "BUY" else price <= target
            if not reached:
                break
            tp_hit[i] = True
            weight = float(trade["weights"][i])
            multiple = TP_R_MULTIPLES[i]
            trade["realized_r"] += weight * multiple
            trade["remaining_weight"] = max(0.0, trade["remaining_weight"] - weight)

            if i == 0:
                trade["current_stop"] = entry
                instruction = f"Move stop to breakeven: <code>{money(entry)}</code>."
                title = "🎯 <b>TAKE PROFIT 1 HIT</b>"
            elif i == 1:
                trade["current_stop"] = entry
                instruction = f"Keep stop at breakeven: <code>{money(entry)}</code>."
                title = "🎯 <b>TAKE PROFIT 2 HIT</b>"
            else:
                instruction = "All planned targets have been reached."
                title = "🏆 <b>TAKE PROFIT 3 HIT — TRADE COMPLETE</b>"

            send_text(
                destination(VIP_CHAT_ID),
                f"{title}\n"
                f"{DIVIDER}\n"
                f"{symbol} · Signal #{trade['signal_no']:04d}\n"
                f"Target: <code>{money(target)}</code>\n"
                f"{instruction}\n"
                f"Realised result so far: <b>{trade['realized_r']:+.2f}R</b>",
            )
            changed = True

            if i == 2:
                trade["remaining_weight"] = 0.0
                trade["status"] = "CLOSED"
                trade["closed_at"] = now.isoformat()
                state["closed_trades"].append(trade)
                state["open_trades"].remove(trade)
                break

        if trade in state["open_trades"]:
            try:
                opened = datetime.fromisoformat(trade["opened_at"])
                if opened.tzinfo is None:
                    opened = opened.replace(tzinfo=timezone.utc)
                held_hours = (now - opened).total_seconds() / 3600
            except Exception:
                held_hours = 0
            if held_hours >= MAX_HOLD_HOURS:
                remaining = float(trade["remaining_weight"])
                exit_r = sign * (price - entry) / risk
                trade["realized_r"] += remaining * exit_r
                trade["remaining_weight"] = 0.0
                trade["status"] = "CLOSED_TIME"
                trade["closed_at"] = now.isoformat()
                send_text(
                    destination(VIP_CHAT_ID),
                    f"⏱ <b>TIME EXIT — {symbol}</b>\n"
                    f"{DIVIDER}\n"
                    f"Signal #{trade['signal_no']:04d} closed after {MAX_HOLD_HOURS} hours.\n"
                    f"Exit: <code>{money(price)}</code> · Result: <b>{trade['realized_r']:+.2f}R</b>",
                )
                state["closed_trades"].append(trade)
                state["open_trades"].remove(trade)
                changed = True

    if changed:
        state["closed_trades"] = state["closed_trades"][-2000:]
        save_state(state)
    print(f"Tracker complete. Open={len(state['open_trades'])}; closed history={len(state['closed_trades'])}")

# ============================================================
# JOB 4: DIAGNOSTICS
# ============================================================
def job_diagnose(now=None):
    now = now or utc_now()
    td_key_exists = bool(getattr(config, 'TWELVEDATA_API_KEY', None))
    news_active = bool(os.getenv("CRYPTOPANIC_TOKEN"))
    
    lines = [
        f"Time: {now.isoformat()}",
        f"Mode: {CRYPTO_MODE.upper()}",
        f"BOT_TOKEN configured: {bool(BOT_TOKEN)}",
        f"CRYPTO_CHANNEL_ID configured: {bool(CHANNEL_CHAT_ID)}",
        f"FREE_CHAT_ID configured: {bool(FREE_CHAT_ID)}",
        f"VIP_CHAT_ID configured: {bool(VIP_CHAT_ID)}",
        f"ADMIN_CHAT_ID configured: {bool(ADMIN_CHAT_ID)}",
        f"Twelve Data API key configured: {td_key_exists}",
        f"Binance API: PRIMARY (no key required)",
        f"News Engine: {'ACTIVE' if news_active else 'INACTIVE'}",
    ]
    for symbol in ASSETS:
        try:
            price = fetch_live_price(symbol)
            bars_1h, bars_4h = fetch_closed_market(symbol, now)
            lines.append(f"{symbol}: OK | price={price:.2f} | closed 1H={len(bars_1h)} | closed 4H={len(bars_4h)}")
        except Exception as exc:
            lines.append(f"{symbol}: ERROR | {exc}")

    state = load_state()
    lines.append(f"Open trades: {len(state['open_trades'])}")
    lines.append(f"Signal count: {state['signal_count']}")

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
    if action not in actions:
        raise ValueError(f"Unknown crypto engine action: {action}")
    actions[action]()

if __name__ == "__main__":
    import sys
    selected = sys.argv[1] if len(sys.argv) > 1 else os.getenv("ACTION_TYPE", "diagnose")
    run(selected.strip().lower())
