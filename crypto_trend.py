"""
JAY CRYPTO TREND - daily trend-following engine for Bitcoin and Ethereum

Runs once a day, right after the 00:00 UTC daily close. It uses the SAME
rules that were tested (crypto_trend_test.py):

- Lookbacks (days): 5, 10, 20, 30, 60, 90, 150, 250, 360.
- Each lookback goes long when the daily close is above the highest close of
  the last N days. Its trailing stop is the higher of yesterday's stop and
  the midpoint of the highest and lowest close of the last N days. It leaves
  when the close falls below that stop.
- TREND SCORE = how many of the 9 lookbacks are long (0 to 9).
- MODEL EXPOSURE = score / 9, scaled to a 25% volatility target, capped at
  100% (spot, no leverage). It only changes when it moves by 10 points or more
  (or goes to zero), to keep costs low.

What it posts
- One daily update (always): trend score, model exposure, next exit trigger.
- An action post when the exposure changes: ENTER, ADD, REDUCE or EXIT.
- A weekly recap on Sundays: model result versus simply holding, since launch.

MODE (GitHub Actions variable CRYPTO_MODE)
- "shadow" (default): everything goes to YOUR private admin chat only.
- "live": posts go to the main channel (CHAT_ID).

Needs only the GitHub secrets: BOT_TOKEN, CHAT_ID, ADMIN_CHAT_ID and
TWELVE_DATA_API_KEY (optional _2, _3, _4). Nothing else from the repo.
This is educational market analysis, not financial advice.
"""

import json
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import requests


# ============================================================
# SETTINGS
# ============================================================

ASSETS = {
    "BTC/USD": {"name": "Bitcoin", "tag": "BTC"},
    "ETH/USD": {"name": "Ethereum", "tag": "ETH"},
}

LOOKBACKS = (5, 10, 20, 30, 60, 90, 150, 250, 360)
TARGET_VOL = 0.25
VOL_WINDOW = 90
EXPOSURE_CAP = 1.0
REBALANCE_THRESHOLD = 0.10
COST_PER_SIDE = 0.0025     # used only for the model's own track record

HISTORY_BARS = 1500
MIN_BARS = 500

MODE = (os.getenv("CRYPTO_MODE") or "shadow").strip().lower()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("CHAT_ID", "").strip()
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID", "").strip()

DATA_DIR = Path("data")
STATE_FILE = DATA_DIR / "crypto_state.json"

DIVIDER = "━━━━━━━━━━━━━━━"

DISCLAIMER = (
    "⚠️ Crypto is volatile and can fall more than 50%. Trend following has "
    "many small losses and long flat periods. Exposure means the share of "
    "the money you set aside for that coin. Not financial advice."
)


def utc_now():
    return datetime.now(timezone.utc)


# ============================================================
# TELEGRAM (shadow = admin chat only, live = channel)
# ============================================================

def send_telegram(chat_id, text):
    if not BOT_TOKEN or not chat_id:
        print("Telegram skipped: BOT_TOKEN or chat id is empty.")
        return False

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text[:3900],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }

    try:
        response = requests.post(url, json=payload, timeout=20)

        if not response.ok:
            payload.pop("parse_mode")
            response = requests.post(url, json=payload, timeout=20)

        if not response.ok:
            print(f"Telegram failed: {response.text}")

        return response.ok

    except Exception as error:
        print(f"Telegram error: {error}")
        return False


def deliver(text):
    """Channel when live, admin chat when in shadow mode."""

    if MODE == "live":
        return send_telegram(CHAT_ID, text)

    return send_telegram(ADMIN_CHAT_ID, "🧪 <b>SHADOW MODE</b>\n\n" + text)


def notify_admin(text):
    return send_telegram(ADMIN_CHAT_ID, text)


# ============================================================
# TWELVE DATA
# ============================================================

def td_get(endpoint, params, timeout=60):
    keys = [
        os.getenv(name, "").strip()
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


def fetch_daily(symbol, today):
    """Completed daily candles only (today's unfinished candle is dropped)."""

    data = td_get(
        "time_series",
        {
            "symbol": symbol,
            "interval": "1day",
            "outputsize": HISTORY_BARS,
            "order": "ASC",
            "timezone": "UTC",
            "format": "JSON",
        },
    )

    if not isinstance(data, dict) or "values" not in data:
        raise RuntimeError(f"{symbol}: unexpected Twelve Data reply: {data}")

    bars = []

    for row in data["values"]:
        try:
            day = datetime.fromisoformat(
                str(row["datetime"]).replace("Z", "+00:00")
            ).date()

            close = float(row["close"])

        except (KeyError, TypeError, ValueError):
            continue

        if day >= today:
            continue

        bars.append((day, close))

    bars.sort()

    if len(bars) < MIN_BARS:
        raise RuntimeError(f"{symbol}: only {len(bars)} daily candles returned")

    return bars


# ============================================================
# THE ENGINE (same maths as the tested ensemble)
# ============================================================

def lookback_states(closes):
    """For each lookback: is it long today, and where is its trailing stop?"""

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
    rets = [closes[i] / closes[i - 1] - 1.0 for i in range(len(closes) - VOL_WINDOW, len(closes))]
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
    price = closes[-1]

    return {
        "score": score,
        "exposure": exposure,
        "action": action,
        "next_stop": max(stops) if stops else None,
        "entry_trigger": max(closes[-LOOKBACKS[0]:]),
        "price": price,
    }


# ============================================================
# MESSAGES
# ============================================================

def money(x):
    return f"{x:,.0f}" if x >= 100 else f"{x:,.2f}"


def bar(score):
    return "🟩" * score + "⬜" * (len(LOOKBACKS) - score)


def asset_block(symbol, result, previous, change):
    meta = ASSETS[symbol]
    prev_score = previous.get("score", 0)
    prev_exposure = previous.get("exposure", 0.0)

    lines = [
        f"<b>{meta['name']} ({meta['tag']})</b>  ${money(result['price'])}  "
        f"({change:+.1f}% today)",
        f"Trend score {bar(result['score'])} <b>{result['score']}/9</b> "
        f"(was {prev_score}/9)",
        f"Model exposure: <b>{100 * result['exposure']:.0f}%</b> "
        f"(was {100 * prev_exposure:.0f}%)  →  <b>{result['action']}</b>",
    ]

    if result["next_stop"]:
        distance = 100 * (result["next_stop"] / result["price"] - 1.0)
        lines.append(
            f"🛡 Next exit trigger: close below <code>{money(result['next_stop'])}</code> "
            f"({distance:+.1f}%)"
        )
    else:
        lines.append(
            f"⏳ Flat. Next entry trigger: close above "
            f"<code>{money(result['entry_trigger'])}</code>"
        )

    return "\n".join(lines)


def daily_message(day, blocks):
    return (
        f"📈 <b>JAY CRYPTO TREND</b>  ·  {day:%d %b %Y} (00:00 UTC close)\n"
        f"{DIVIDER}\n" + "\n\n".join(blocks) + f"\n{DIVIDER}\n{DISCLAIMER}"
    )


ACTION_TEXT = {
    "ENTER": ("🟢", "BUY (start a position)"),
    "ADD": ("🟢", "ADD to the position"),
    "REDUCE": ("🟠", "REDUCE the position"),
    "EXIT": ("🔴", "EXIT (sell to cash)"),
}


def action_message(symbol, result, previous):
    meta = ASSETS[symbol]
    emoji, text = ACTION_TEXT[result["action"]]

    lines = [
        f"{emoji} <b>{meta['tag']} — {text}</b>",
        DIVIDER,
        f"{meta['name']} closed at <b>${money(result['price'])}</b>",
        f"Exposure: {100 * previous.get('exposure', 0.0):.0f}% → "
        f"<b>{100 * result['exposure']:.0f}%</b> of your {meta['tag']} money",
        f"Trend score: {previous.get('score', 0)}/9 → <b>{result['score']}/9</b>",
    ]

    if result["next_stop"]:
        distance = 100 * (result["next_stop"] / result["price"] - 1.0)
        lines.append(
            f"🛡 Exit trigger: a daily close below "
            f"<code>{money(result['next_stop'])}</code> ({distance:+.1f}%)"
        )

    lines += [
        "",
        "Decisions use the daily close only. No fixed take-profit: the trailing "
        "stop does the work.",
        DISCLAIMER,
    ]

    return "\n".join(lines)


def weekly_message(day, state):
    rows = []

    for symbol, meta in ASSETS.items():
        info = state["assets"].get(symbol)

        if not info:
            continue

        model = 100 * (info["model_equity"] - 1.0)
        hold = 100 * (info["hold_equity"] - 1.0)

        rows.append(
            f"<b>{meta['tag']}</b>: model {model:+.1f}% · simply holding "
            f"{hold:+.1f}% · exposure now {100 * info['exposure']:.0f}% · "
            f"worst dip {100 * info['max_dd']:.1f}%"
        )

    return (
        f"🗓 <b>JAY CRYPTO TREND: WEEKLY RECAP</b>  ·  {day:%d %b %Y}\n"
        f"{DIVIDER}\n"
        f"Since launch ({state['launch_date']}), after assumed costs:\n\n"
        + "\n".join(rows)
        + f"\n{DIVIDER}\nThe model aims to protect you in downtrends, so it "
        "can trail holding in strong rallies.\n" + DISCLAIMER
    )


def launch_message(day):
    return (
        f"🚀 <b>JAY CRYPTO TREND is live</b>  ·  {day:%d %b %Y}\n"
        f"{DIVIDER}\n"
        "Bitcoin and Ethereum, daily, 24/7 coverage.\n\n"
        "• One update every day after the 00:00 UTC close\n"
        "• BUY / ADD / REDUCE / EXIT posts when the model changes\n"
        "• A trailing stop level on every position, no fixed target\n"
        "• A weekly recap against simply holding\n\n"
        "Trend following wins by catching a few big moves, and loses small "
        "amounts in choppy markets. Be patient and size small.\n"
        + DISCLAIMER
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


# ============================================================
# MAIN
# ============================================================

def run(today=None):
    now = utc_now()
    today = today or now.date()

    state = load_state()
    first_run = not state.get("launch_date")

    bars = {}

    for symbol in ASSETS:
        bars[symbol] = fetch_daily(symbol, today)

    day = max(series[-1][0] for series in bars.values())

    if state.get("last_date") == day.isoformat():
        print(f"Already processed {day}. Nothing to do.")
        return

    state.setdefault("assets", {})
    state.setdefault("launch_date", day.isoformat())

    blocks = []
    actions = []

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

        previous = {"score": info.get("score", 0), "exposure": previous_exposure}

        blocks.append(asset_block(symbol, result, previous, change))

        if result["action"] != "HOLD" and not first_run:
            actions.append(action_message(symbol, result, previous))

        if first_run and result["exposure"] > 0:
            actions.append(action_message(symbol, dict(result, action="ENTER"), previous))

        state["assets"][symbol] = {
            "score": result["score"],
            "exposure": result["exposure"],
            "last_close": closes[-1],
            "model_equity": model_equity,
            "hold_equity": hold_equity,
            "peak": peak,
            "max_dd": max_dd,
        }

    if first_run:
        deliver(launch_message(day))

    deliver(daily_message(day, blocks))

    for text in actions:
        deliver(text)

    if now.weekday() == 6 and not first_run:
        deliver(weekly_message(day, state))

    state["last_date"] = day.isoformat()
    save_state(state)

    if MODE == "live":
        notify_admin(f"✅ Crypto trend posted for {day} ({len(actions)} action post(s)).")

    print(f"Done for {day}. Mode={MODE}. Actions={len(actions)}")


def main():
    if MODE not in ("shadow", "live"):
        raise RuntimeError("CRYPTO_MODE must be 'shadow' or 'live'.")

    try:
        run()
    except Exception as error:
        notify_admin(f"❌ Crypto trend run FAILED: {error}")
        raise


if __name__ == "__main__":
    main()
