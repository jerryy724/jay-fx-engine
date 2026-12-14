"""
crypto_core.py - JAY CRYPTO TREND (Bitcoin and Ethereum, daily trend following)

Everything for the crypto channel lives here: settings, data, the tested
trend engine, cards, messages and the four jobs that your existing cron
jobs trigger through main.py (signal, prealert, tracker, reports).

THE ENGINE (the same rules that were backtested)
- Lookbacks (days): 5, 10, 20, 30, 60, 90, 150, 250, 360.
- Each lookback goes long when the daily close is above the highest close of
  the last N days. Its trailing stop is the higher of yesterday's stop and
  the midpoint of the highest and lowest close of the last N days. It leaves
  when the close falls below that stop.
- TREND SCORE = how many of the 9 lookbacks are long (0 to 9).
- MODEL EXPOSURE = score / 9, scaled to a 25% volatility target, capped at
  100% (spot, no leverage). It only changes by 10 points or more (or to zero).
- Decisions are made on the daily close only (00:00 UTC).

MODE (GitHub Actions variable CRYPTO_MODE)
- "live" (default): posts go to the channel (CHAT_ID), with cards.
- "shadow": everything goes to your private admin chat instead.
Changing the mode restarts the model's track record from that day.

Secrets needed: BOT_TOKEN, CHAT_ID, ADMIN_CHAT_ID, TWELVE_DATA_API_KEY
(optional _2, _3, _4). This is educational market analysis, not financial advice.
"""

import io
import json
import math
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception:  # cards fall back to text only
    Image = None


# ============================================================
# SETTINGS
# ============================================================

BRAND = "JAY CRYPTO TREND"

ASSETS = {
    "BTC/USD": {"name": "Bitcoin", "tag": "BTC", "icon": "₿"},
    "ETH/USD": {"name": "Ethereum", "tag": "ETH", "icon": "Ξ"},
}

LOOKBACKS = (5, 10, 20, 30, 60, 90, 150, 250, 360)
TARGET_VOL = 0.25
VOL_WINDOW = 90
EXPOSURE_CAP = 1.0
REBALANCE_THRESHOLD = 0.10
COST_PER_SIDE = 0.0025          # only used for the model's own track record

ENTRY_ZONE_PCT = 0.004          # entry zone: the close up to 0.4% beyond it
EMERGENCY_STOP_PCT = 0.10       # optional crash protection, 10% under the trigger
STOP_UPDATE_MIN_RISE = 0.015    # post a stop update when it rises 1.5% or more

PREALERT_START = (23, 40)       # UTC: pre-alerts only in the last 20 minutes of the day
TRACKER_MIN_INTERVAL_MIN = 50   # stop-zone watch at most once every 50 minutes

HISTORY_BARS = 1500
MIN_BARS = 500


def _env(name, default=""):
    return (os.getenv(name) or default).strip()


MODE = _env("CRYPTO_MODE", "live").lower()

BOT_TOKEN = _env("BOT_TOKEN")
CHAT_ID = _env("CHAT_ID")
ADMIN_CHAT_ID = _env("ADMIN_CHAT_ID")

DATA_DIR = Path("data")
STATE_FILE = DATA_DIR / "crypto_state.json"

DIVIDER = "━━━━━━━━━━━━━━━"

SHORT_DISCLAIMER = "⚠️ Crypto is volatile. Size small. Not financial advice."

DISCLAIMER = (
    "⚠️ Crypto is volatile and can fall more than 50%. Trend following has "
    "many small losses and long flat periods. Exposure means the share of "
    "the money you set aside for that coin. Not financial advice."
)


def utc_now():
    return datetime.now(timezone.utc)


# ============================================================
# TELEGRAM (live = channel with cards, shadow = admin chat)
# ============================================================

def _post(method, payload, files=None):
    if not BOT_TOKEN:
        print("Telegram skipped: BOT_TOKEN is empty.")
        return False

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"

    try:
        if files:
            response = requests.post(url, data=payload, files=files, timeout=30)
        else:
            response = requests.post(url, json=payload, timeout=20)

        if not response.ok:
            print(f"Telegram {method} failed: {response.text}")

        return response.ok

    except Exception as error:
        print(f"Telegram {method} error: {error}")
        return False


def send_text(chat_id, text):
    if not chat_id:
        print("Telegram skipped: chat id is empty.")
        return False

    payload = {
        "chat_id": chat_id,
        "text": text[:3900],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }

    if _post("sendMessage", payload):
        return True

    payload.pop("parse_mode")

    return _post("sendMessage", payload)


def send_photo(chat_id, image, caption):
    if not chat_id:
        return False

    if image is None:
        return send_text(chat_id, caption)

    image.seek(0)

    if len(caption) <= 1000:
        ok = _post(
            "sendPhoto",
            {"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"},
            files={"photo": image},
        )

        if ok:
            return True

        image.seek(0)

        return _post(
            "sendPhoto",
            {"chat_id": chat_id},
            files={"photo": image},
        ) and send_text(chat_id, caption)

    ok = _post("sendPhoto", {"chat_id": chat_id}, files={"photo": image})

    return send_text(chat_id, caption) and ok


def admin_is_channel():
    """Protects the channel: admin notes must never land in the member channel."""
    return bool(ADMIN_CHAT_ID) and ADMIN_CHAT_ID == CHAT_ID


def target_chat():
    if MODE == "live":
        return CHAT_ID

    if admin_is_channel():
        print("Shadow mode skipped: ADMIN_CHAT_ID equals CHAT_ID (the channel).")
        return ""

    return ADMIN_CHAT_ID


def publish_text(text):
    prefix = "" if MODE == "live" else "🧪 <b>SHADOW MODE</b>\n\n"
    return send_text(target_chat(), prefix + text)


def publish_card(image, caption):
    prefix = "" if MODE == "live" else "🧪 <b>SHADOW MODE</b>\n"
    return send_photo(target_chat(), image, prefix + caption)


def notify_admin(text):
    if admin_is_channel():
        print("Admin note skipped: ADMIN_CHAT_ID equals CHAT_ID (the channel).")
        return False

    return send_text(ADMIN_CHAT_ID, text)


# ============================================================
# TWELVE DATA
# ============================================================

def td_get(endpoint, params, timeout=60):
    keys = [
        _env(name)
        for name in (
            "TWELVE_DATA_API_KEY",
            "TWELVE_DATA_API_KEY_2",
            "TWELVE_DATA_API_KEY_3",
            "TWELVE_DATA_API_KEY_4",
        )
    ]
    keys = [k for k in keys if k]

    if not keys:
        raise RuntimeError("No TWELVE_DATA_API_KEY secret found.")

    last = {"status": "error", "message": "no response"}

    for attempt in range(4):
        rate_limited = False

        for key in keys:
            query = dict(params)
            query["apikey"] = key

            try:
                res = requests.get(
                    f"https://api.twelvedata.com/{endpoint}",
                    params=query,
                    timeout=timeout,
                ).json()
            except Exception as error:
                last = {"status": "error", "message": str(error)}
                continue

            failed = isinstance(res, dict) and (
                res.get("status") == "error"
                or (isinstance(res.get("code"), int) and res["code"] >= 400)
            )

            if not failed:
                return res

            last = res
            text = str(res.get("message", "")).lower()

            if res.get("code") == 429 or "credits" in text or "limit" in text:
                rate_limited = True

        if not rate_limited:
            return last

        time.sleep(25)

    return last


def fetch_daily(symbol, today, size=HISTORY_BARS):
    """
    Returns (completed, partial_close).
    completed: [(date, close)] for finished UTC days only.
    partial_close: the live close of today's unfinished candle, or None.
    """

    data = td_get(
        "time_series",
        {
            "symbol": symbol,
            "interval": "1day",
            "outputsize": size,
            "order": "ASC",
            "timezone": "UTC",
            "format": "JSON",
        },
    )

    if not isinstance(data, dict) or "values" not in data:
        raise RuntimeError(f"{symbol}: unexpected Twelve Data reply: {data}")

    completed = []
    partial = None

    for row in data["values"]:
        try:
            day = datetime.fromisoformat(
                str(row["datetime"]).replace("Z", "+00:00")
            ).date()

            close = float(row["close"])

        except (KeyError, TypeError, ValueError):
            continue

        if day < today:
            completed.append((day, close))
        elif day == today:
            partial = close

    completed.sort()

    if size >= MIN_BARS and len(completed) < MIN_BARS:
        raise RuntimeError(f"{symbol}: only {len(completed)} daily candles returned")

    return completed, partial


def fetch_price(symbol):
    data = td_get("price", {"symbol": symbol}, timeout=30)

    try:
        return float(data["price"])
    except (KeyError, TypeError, ValueError):
        raise RuntimeError(f"{symbol}: no live price ({data})")


# ============================================================
# THE ENGINE (same maths as the tested ensemble)
# ============================================================

def lookback_states(closes):
    n = len(closes)
    states = []

    for lookback in LOOKBACKS:
        in_position = False
        stop = 0.0

        for t in range(lookback, n):
            window = closes[t - lookback:t + 1]
            previous_high = max(closes[t - lookback:t])
            midpoint = (max(window) + min(window)) / 2.0

            if in_position:
                stop = max(stop, midpoint)

                if closes[t] < stop:
                    in_position = False

            if not in_position and closes[t] > previous_high:
                in_position = True
                stop = midpoint

        states.append(
            {
                "lookback": lookback,
                "long": in_position,
                "stop": stop if in_position else None,
            }
        )

    return states


def stdev(values):
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))


def vol_scalar(closes):
    rets = [
        closes[i] / closes[i - 1] - 1.0
        for i in range(len(closes) - VOL_WINDOW, len(closes))
    ]
    vol = stdev(rets) * math.sqrt(365)

    return min(EXPOSURE_CAP, TARGET_VOL / vol) if vol > 0 else EXPOSURE_CAP


def evaluate(closes, previous_exposure):
    states = lookback_states(closes)
    score = sum(1 for s in states if s["long"])

    target = (score / len(LOOKBACKS)) * vol_scalar(closes)

    if target == 0.0 or abs(target - previous_exposure) > REBALANCE_THRESHOLD:
        exposure = target
    else:
        exposure = previous_exposure

    if previous_exposure == 0.0 and exposure > 0.0:
        action = "ENTER"
    elif exposure == 0.0 and previous_exposure > 0.0:
        action = "EXIT"
    elif exposure > previous_exposure + 1e-9:
        action = "ADD"
    elif exposure < previous_exposure - 1e-9:
        action = "REDUCE"
    else:
        action = "HOLD"

    stops = [s["stop"] for s in states if s["long"]]

    recent = [closes[i] / closes[i - 1] - 1.0 for i in range(len(closes) - 20, len(closes))]

    return {
        "typical_move": stdev(recent),
        "score": score,
        "exposure": exposure,
        "action": action,
        "next_stop": max(stops) if stops else None,
        "entry_trigger": max(closes[-LOOKBACKS[0]:]),
        "price": closes[-1],
    }


# ============================================================
# CARDS
# ============================================================

CARD_COLORS = {
    "ENTER": "#00E676",
    "ADD": "#00E676",
    "REDUCE": "#FF9100",
    "EXIT": "#FF2D55",
    "STOP": "#00B0FF",
}

CARD_WORDS = {
    "ENTER": "BUY",
    "ADD": "ADD",
    "REDUCE": "REDUCE",
    "EXIT": "EXIT",
    "STOP": "RAISE STOP",
}


def _font(size, bold=True):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"

    try:
        return ImageFont.truetype(name, size)
    except Exception:
        return ImageFont.load_default()


def _centered(draw, y, text, font, fill, width):
    box = draw.textbbox((0, 0), text, font=font)
    draw.text(((width - (box[2] - box[0])) // 2, y), text, fill=fill, font=font)


def make_card(symbol, kind, price, score, line_one, line_two):
    """Signal card in the channel style. Returns a PNG in memory (or None)."""

    if Image is None:
        return None

    meta = ASSETS[symbol]
    width, height = 1000, 562
    color = CARD_COLORS[kind]

    img = Image.new("RGB", (width, height), "#0A0E14")
    draw = ImageDraw.Draw(img)

    draw.rectangle([12, 12, width - 12, height - 12], outline=color, width=3)
    draw.rectangle([18, 18, width - 18, height - 18], outline="#D4AF37", width=2)

    header = f"★ {BRAND} ★"
    _centered(draw, 40, header, _font(34), "#FFFFFF", width)
    draw.line([(330, 90), (670, 90)], fill="#D4AF37", width=2)

    _centered(draw, 108, f"{meta['name'].upper()}  ({meta['tag']}/USD)", _font(26), "#8A99AD", width)
    _centered(draw, 150, CARD_WORDS[kind], _font(86), color, width)
    _centered(draw, 262, f"Daily close ${price:,.2f}" if price < 100 else f"Daily close ${price:,.0f}", _font(28, False), "#FFFFFF", width)

    box = 54
    gap = 12
    total = len(LOOKBACKS) * box + (len(LOOKBACKS) - 1) * gap
    x = (width - total) // 2
    y = 318

    for i in range(len(LOOKBACKS)):
        fill = color if i < score else "#1A2230"
        draw.rounded_rectangle([x, y, x + box, y + box], radius=8, fill=fill, outline="#2A3446")
        x += box + gap

    _centered(draw, 384, f"Trend score {score}/9", _font(22, False), "#8A99AD", width)
    _centered(draw, 424, line_one, _font(26), "#FFFFFF", width)
    _centered(draw, 462, line_two, _font(22, False), "#8A99AD", width)

    _centered(draw, height - 52, f"⚡ {BRAND} ⚡", _font(22), "#D4AF37", width)

    bio = io.BytesIO()
    bio.name = "jay_crypto_card.png"
    img.save(bio, "PNG")
    bio.seek(0)

    return bio


# ============================================================
# MESSAGES
# ============================================================

def money(x):
    return f"{x:,.0f}" if x >= 100 else f"{x:,.2f}"


def bar(score):
    return "🟩" * score + "⬜" * (len(LOOKBACKS) - score)


def pct_text(value):
    return f"{100 * value:+.1f}%"


def asset_block(symbol, result, previous, change):
    meta = ASSETS[symbol]

    lines = [
        f"<b>{meta['name']} ({meta['tag']})</b>  ${money(result['price'])}  "
        f"({change:+.1f}% today)",
        f"Trend score {bar(result['score'])} <b>{result['score']}/9</b> "
        f"(was {previous.get('score', 0)}/9)",
        f"Model exposure: <b>{100 * result['exposure']:.0f}%</b> "
        f"(was {100 * previous.get('exposure', 0.0):.0f}%)  →  "
        f"<b>{result['action']}</b>",
    ]

    if result["next_stop"]:
        lines.append(
            f"🛡 Exit trigger: close below <code>{money(result['next_stop'])}</code> "
            f"({pct_text(result['next_stop'] / result['price'] - 1.0)})"
        )
    else:
        lines.append(
            f"⏳ Flat. Buy trigger: close above "
            f"<code>{money(result['entry_trigger'])}</code>"
        )

    return "\n".join(lines)


def daily_message(day, blocks):
    return (
        f"📈 <b>{BRAND}</b>  ·  {day:%d %b %Y} (00:00 UTC close)\n"
        f"{DIVIDER}\n" + "\n\n".join(blocks) + f"\n{DIVIDER}\n{DISCLAIMER}"
    )


def signal_caption(symbol, kind, result, previous):
    """How we enter (or exit) and how we close, for a card caption."""

    meta = ASSETS[symbol]
    price = result["price"]
    before = 100 * previous.get("exposure", 0.0)
    after = 100 * result["exposure"]

    if kind in ("ENTER", "ADD"):
        title = f"🟢 <b>{meta['tag']} — {'BUY' if kind == 'ENTER' else 'ADD'}</b>"
        zone_low = price
        zone_high = price * (1.0 + ENTRY_ZONE_PCT)

        lines = [
            title + f"  ·  {BRAND}",
            DIVIDER,
            f"📊 {meta['name']} daily close: <b>${money(price)}</b>",
            f"🎯 Entry zone: <code>{money(zone_low)}</code> - <code>{money(zone_high)}</code>",
            f"📦 Size: {before:.0f}% → <b>{after:.0f}%</b> of your {meta['tag']} money",
        ]

        if result["next_stop"]:
            trigger = result["next_stop"]
            lines += [
                f"🛡 Exit trigger: a daily close below <code>{money(trigger)}</code> "
                f"({pct_text(trigger / price - 1.0)})",
                f"🧯 Optional crash stop: <code>{money(trigger * (1 - EMERGENCY_STOP_PCT))}</code> "
                f"(not part of the model)",
            ]

        move = result.get("typical_move", 0.0)

        if move > 0:
            tp1 = price * (1.0 + 2.0 * move)
            tp2 = price * (1.0 + 4.0 * move)
            lines.append(
                f"💰 Optional quick profits: TP1 <code>{money(tp1)}</code> "
                f"({pct_text(tp1 / price - 1.0)}) · TP2 <code>{money(tp2)}</code> "
                f"({pct_text(tp2 / price - 1.0)})"
            )

        lines += [
            "🔔 How to close: ride the trend with the exit trigger, take the "
            "quick profits above, or close at a time you choose. We post every "
            "REDUCE, EXIT and stop raise. The model re-checks at each 00:00 UTC close.",
            "👆 Tap any number to copy it.",
        ]

    elif kind == "STOP":
        title = f"🛡 <b>{meta['tag']} — RAISE YOUR EXIT TRIGGER</b>"

        lines = [
            title + f"  ·  {BRAND}",
            DIVIDER,
            f"📊 {meta['name']} daily close: <b>${money(price)}</b>",
            f"🛡 New exit trigger: a daily close below <code>{money(result['next_stop'])}</code>",
            f"Was: <code>{money(previous.get('posted_stop', result['next_stop']))}</code>",
            "The trend is paying. The stop follows it up.",
        ]

    else:
        label = "REDUCE" if kind == "REDUCE" else "EXIT (sell to cash)"
        emoji = "🟠" if kind == "REDUCE" else "🔴"
        title = f"{emoji} <b>{meta['tag']} — {label}</b>"

        lines = [
            title + f"  ·  {BRAND}",
            DIVIDER,
            f"📊 {meta['name']} daily close: <b>${money(price)}</b>",
            f"💱 Sell zone: <code>{money(price * (1 - ENTRY_ZONE_PCT))}</code> - "
            f"<code>{money(price)}</code>",
            f"📦 Size: {before:.0f}% → <b>{after:.0f}%</b> of your {meta['tag']} money",
        ]

        if result["next_stop"]:
            lines.append(
                f"🛡 Remaining exit trigger: close below "
                f"<code>{money(result['next_stop'])}</code>"
            )
        else:
            lines.append(
                f"⏳ Back in when a daily close is above "
                f"<code>{money(result['entry_trigger'])}</code>"
            )

    lines += [f"📈 Trend score {previous.get('score', 0)}/9 → <b>{result['score']}/9</b>", SHORT_DISCLAIMER]

    return "\n".join(lines)


def card_lines(kind, result, previous):
    before = 100 * previous.get("exposure", 0.0)
    after = 100 * result["exposure"]

    line_one = f"Exposure {before:.0f}% → {after:.0f}%"

    if kind == "STOP":
        line_one = f"New exit trigger {money(result['next_stop'])}"

    if result["next_stop"]:
        line_two = f"Exit trigger: daily close below {money(result['next_stop'])}"
    else:
        line_two = f"Buy trigger: daily close above {money(result['entry_trigger'])}"

    return line_one, line_two


def prealert_message(symbol, kind, price, base):
    meta = ASSETS[symbol]

    if kind in ("ENTER", "ADD"):
        level = f"a daily close above <code>{money(base['entry_trigger'])}</code>"
        verb = "BUY" if kind == "ENTER" else "ADD"
    else:
        level = (
            f"a daily close below <code>{money(base['next_stop'])}</code>"
            if base["next_stop"]
            else "today's close holding at this level"
        )
        verb = "REDUCE" if kind == "REDUCE" else "EXIT"

    return (
        f"⏳ <b>{meta['tag']} PRE-ALERT</b>\n"
        f"{meta['name']} is trading near <b>${money(price)}</b> and a signal "
        f"is forming: <b>{verb}</b>.\n"
        f"It needs {level}.\n"
        f"The decision is made at the 00:00 UTC close. No close, no signal."
    )


def prealert_miss_message(symbol, kind):
    meta = ASSETS[symbol]

    return (
        f"🧭 <b>{meta['tag']} update</b>\n"
        f"The {kind} flagged before the close did not confirm. "
        "No change in position."
    )


def stop_zone_message(symbol, price, trigger):
    meta = ASSETS[symbol]

    return (
        f"⚠️ <b>{meta['tag']} is below its exit trigger right now</b>\n"
        f"Price <b>${money(price)}</b> is under <code>{money(trigger)}</code>.\n"
        "The model decides at the 00:00 UTC daily close. If it closes below, "
        "we post a REDUCE or EXIT. If it recovers, nothing changes."
    )


def recap_message(label, day, state):
    rows = []

    for symbol, meta in ASSETS.items():
        info = state["assets"].get(symbol)

        if not info:
            continue

        rows.append(
            f"<b>{meta['tag']}</b>: model {100 * (info['model_equity'] - 1.0):+.1f}% · "
            f"holding {100 * (info['hold_equity'] - 1.0):+.1f}% · "
            f"exposure now {100 * info['exposure']:.0f}% · "
            f"worst dip {100 * info['max_dd']:.1f}%"
        )

    return (
        f"🗓 <b>{BRAND}: {label} RECAP</b>  ·  {day:%d %b %Y}\n"
        f"{DIVIDER}\n"
        f"Since launch ({state['launch_date']}), after assumed costs:\n\n"
        + "\n".join(rows)
        + f"\n{DIVIDER}\nThe model aims to protect you in downtrends, so it "
        "can trail simply holding in strong rallies.\n" + DISCLAIMER
    )


def launch_message(day):
    return (
        f"🚀 <b>{BRAND} is live</b>  ·  {day:%d %b %Y}\n"
        f"{DIVIDER}\n"
        "Bitcoin and Ethereum. Daily trend trading, covered 24/7.\n\n"
        "• One update after every 00:00 UTC daily close\n"
        "• BUY, ADD, REDUCE and EXIT cards when the model changes\n"
        "• A trailing exit trigger on every position, no fixed target\n"
        "• A pre-alert only when a signal is forming before the close\n"
        "• Weekly and monthly recaps against simply holding\n\n"
        "Trend following wins by catching a few big moves and loses small "
        "amounts in choppy markets. Be patient and size small.\n" + DISCLAIMER
    )


# ============================================================
# STATE
# ============================================================

def load_state():
    try:
        with open(STATE_FILE) as handle:
            return json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state):
    DATA_DIR.mkdir(exist_ok=True)

    with open(STATE_FILE, "w") as handle:
        json.dump(state, handle, indent=2)


def fresh_if_mode_changed(state):
    """A mode change (shadow to live) restarts the model's track record."""

    if state and state.get("mode") != MODE:
        print(f"Mode changed to {MODE}. Starting a fresh track record.")
        return {}

    return state


# ============================================================
# JOB 1: DAILY ENGINE (cron action: signal)
# ============================================================

def job_signal():
    now = utc_now()
    today = now.date()

    state = fresh_if_mode_changed(load_state())
    first_run = not state.get("launch_date")

    yesterday = today - timedelta(days=1)

    if state.get("last_date") == yesterday.isoformat():
        print(f"Already processed {yesterday}. Nothing to do.")
        return

    # Right after midnight the data provider can take a moment to publish
    # yesterday's finished candle. Wait up to 4 minutes for it.
    for attempt in range(5):
        bars = {}

        for symbol in ASSETS:
            completed, _ = fetch_daily(symbol, today)
            bars[symbol] = completed

        day = max(series[-1][0] for series in bars.values())

        if min(series[-1][0] for series in bars.values()) >= yesterday:
            break

        if attempt < 4:
            print("Yesterday's candle is not published yet. Waiting 60 seconds.")
            time.sleep(60)

    if state.get("last_date") == day.isoformat():
        print(f"Already processed {day}. Nothing to do.")
        return

    state["mode"] = MODE
    state.setdefault("assets", {})
    state.setdefault("launch_date", day.isoformat())
    state.setdefault("prealert", {})

    blocks = []
    cards = []
    notes = []

    for symbol, series in bars.items():
        closes = [c for _, c in series]
        info = state["assets"].get(symbol, {})

        previous_exposure = info.get("exposure", 0.0)
        previous_close = info.get("last_close")

        result = evaluate(closes, previous_exposure)
        change = 100 * (closes[-1] / closes[-2] - 1.0)

        model_equity = info.get("model_equity", 1.0)
        hold_equity = info.get("hold_equity", 1.0)
        peak = info.get("peak", 1.0)
        max_dd = info.get("max_dd", 0.0)

        if previous_close:
            r = closes[-1] / previous_close - 1.0
            model_equity *= 1.0 + previous_exposure * r
            hold_equity *= 1.0 + r

        model_equity *= 1.0 - COST_PER_SIDE * abs(result["exposure"] - previous_exposure)
        peak = max(peak, model_equity)
        max_dd = max(max_dd, 1.0 - model_equity / peak)

        previous = {
            "score": info.get("score", 0),
            "exposure": previous_exposure,
            "posted_stop": info.get("posted_stop"),
        }

        blocks.append(asset_block(symbol, result, previous, change))

        action = result["action"]

        if first_run and result["exposure"] > 0:
            action = "ENTER"

        posted_stop = info.get("posted_stop")

        if action != "HOLD":
            cards.append((symbol, action, result, previous))
            posted_stop = result["next_stop"]

        elif (
            result["next_stop"]
            and posted_stop
            and result["next_stop"] >= posted_stop * (1.0 + STOP_UPDATE_MIN_RISE)
        ):
            cards.append((symbol, "STOP", result, previous))
            posted_stop = result["next_stop"]

        elif result["exposure"] == 0.0:
            posted_stop = None

        flagged = state["prealert"].get(symbol)

        if (
            flagged
            and flagged.get("date") == day.isoformat()
            and action == "HOLD"
        ):
            notes.append(prealert_miss_message(symbol, flagged["action"]))

        state["assets"][symbol] = {
            "score": result["score"],
            "exposure": result["exposure"],
            "last_close": closes[-1],
            "model_equity": model_equity,
            "hold_equity": hold_equity,
            "peak": peak,
            "max_dd": max_dd,
            "next_stop": result["next_stop"],
            "entry_trigger": result["entry_trigger"],
            "posted_stop": posted_stop,
        }

    if first_run:
        publish_text(launch_message(day))

    publish_text(daily_message(day, blocks))

    for symbol, kind, result, previous in cards:
        line_one, line_two = card_lines(kind, result, previous)

        image = make_card(symbol, kind, result["price"], result["score"], line_one, line_two)

        publish_card(image, signal_caption(symbol, kind, result, previous))

    for text in notes:
        publish_text(text)

    state["last_date"] = day.isoformat()
    state["last_tracker_alert"] = {}
    save_state(state)

    if MODE == "live":
        notify_admin(
            f"✅ {BRAND} posted for {day}: daily update and "
            f"{len(cards)} card(s) in the channel."
        )

    print(f"Daily run done for {day}. Mode={MODE}. Cards={len(cards)}")


# ============================================================
# JOB 2: PRE-ALERT (cron action: prealert)
# Only speaks when a signal is forming before the daily close.
# ============================================================

def job_prealert():
    now = utc_now()

    if (now.hour, now.minute) < PREALERT_START:
        print("Outside the pre-alert window (the last 20 minutes of the UTC day).")
        return

    state = load_state()

    if not state.get("launch_date") or state.get("mode") != MODE:
        print("Engine not launched yet. No pre-alert.")
        return

    today = now.date()
    state.setdefault("prealert", {})
    sent = 0

    for symbol in ASSETS:
        info = state["assets"].get(symbol)

        if not info:
            continue

        flagged = state["prealert"].get(symbol, {})

        if flagged.get("date") == today.isoformat():
            continue

        completed, partial = fetch_daily(symbol, today)

        if partial is None:
            continue

        closes = [c for _, c in completed]
        previous_exposure = info.get("exposure", 0.0)

        base = evaluate(closes, previous_exposure)
        hypothetical = evaluate(closes + [partial], previous_exposure)

        kind = hypothetical["action"]

        if kind == "HOLD":
            continue

        publish_text(prealert_message(symbol, kind, partial, base))

        state["prealert"][symbol] = {
            "date": today.isoformat(),
            "action": kind,
            "price": partial,
        }
        sent += 1

    if sent:
        save_state(state)

    print(f"Pre-alert check done. Sent={sent}")


# ============================================================
# JOB 3: TRACKER (cron action: tracker)
# Cheap stop-zone watch: tells you when price is under an exit trigger.
# ============================================================

def job_tracker():
    now = utc_now()
    state = load_state()

    if not state.get("launch_date") or state.get("mode") != MODE:
        print("Engine not launched yet. Tracker idle.")
        return

    last_run = state.get("last_tracker_run")

    if last_run:
        minutes = (now - datetime.fromisoformat(last_run)).total_seconds() / 60

        if minutes < TRACKER_MIN_INTERVAL_MIN:
            print(f"Tracker ran {minutes:.0f} minutes ago. Skipping.")
            return

    state["last_tracker_run"] = now.isoformat()
    state.setdefault("last_tracker_alert", {})
    alerts = 0

    for symbol in ASSETS:
        info = state["assets"].get(symbol, {})
        trigger = info.get("next_stop")

        if not trigger or info.get("exposure", 0.0) <= 0:
            continue

        if state["last_tracker_alert"].get(symbol) == now.date().isoformat():
            continue

        price = fetch_price(symbol)

        if price < trigger:
            publish_text(stop_zone_message(symbol, price, trigger))
            state["last_tracker_alert"][symbol] = now.date().isoformat()
            alerts += 1

    save_state(state)
    print(f"Tracker done. Alerts={alerts}")


# ============================================================
# JOB 4: RECAPS (cron action: scheduled_reports)
# ============================================================

def job_reports():
    now = utc_now()
    state = load_state()

    if not state.get("launch_date") or state.get("mode") != MODE:
        print("Engine not launched yet. No recap.")
        return

    sent = []

    week_key = now.date().isoformat()

    if now.weekday() == 6 and state.get("last_weekly") != week_key:
        publish_text(recap_message("WEEKLY", now.date(), state))
        state["last_weekly"] = week_key
        sent.append("weekly")

    month_key = now.strftime("%Y-%m")

    if now.day == 1 and state.get("last_monthly") != month_key:
        publish_text(recap_message("MONTHLY", now.date(), state))
        state["last_monthly"] = month_key
        sent.append("monthly")

    if sent:
        save_state(state)

    print(f"Recap check done. Sent={sent}")
