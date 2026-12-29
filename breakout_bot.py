"""
JAY CRYPTO TREND - Breakout 55, 4-hour, trailing stop.

Same entry and exit rules as the winner in master_backtest.py.
Needs master_backtest.py and engine_backtest.py.

One "auto" run does everything: moves stops, scans a freshly closed
4H candle, sends the pre-alert, waits 5 minutes, sends the signal and
posts the news when it is due. Running it again is safe.
"""

import json
import os
import time
from datetime import datetime, timezone

import crypto_hourly_engine as engine
import data_client
import master_backtest as m

# True = only the stronger coin when both break out.
# The backtest sent both, so True is untested.
ONLY_STRONGEST = False

LENGTH = 55
STOP_ATR = 3
CANDLE = 4 * 3600
FRESH = 45 * 60             # act only within 45 minutes of a close
SIGNAL_DELAY = 5 * 60       # pre-alert to signal
NEWS_HOURS = (6, 18)        # UTC, news goes out once after each hour
STATE_FILE = engine.DATA_DIR / f"breakout_state_{engine.CRYPTO_MODE}.json"
breakout = m.breakout(LENGTH)

NOTE = "🧪 <i>Testing phase. Manage your own risk.</i>"


def load_state():
    state = {
        "trades": {}, "pending": {}, "count": 0,
        "scanned": 0, "news": "",
    }

    if STATE_FILE.exists():
        state.update(json.loads(STATE_FILE.read_text()))

    return state


def save_state(state):
    engine.DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2))


def post(message):
    engine.send_text(engine.destination(engine.VIP_CHAT_ID), message)


def get_bars(coin):
    raw = data_client.fetch_bars(coin, interval="4h", limit=1000)
    return m.resample(raw, 4)


def last_close():
    """Time the latest 4H candle closed."""
    return int(time.time()) // CANDLE * CANDLE


def side_name(side):
    return "BUY" if side == 1 else "SELL"


def scan(coin, close_time):
    """Return the breakout on the candle that just closed, or None."""
    bars = [b for b in get_bars(coin) if b["t"] < close_time]

    if len(bars) < 300 or bars[-1]["t"] != close_time - CANDLE:
        raise RuntimeError(f"{coin}: 4H data is missing or late.")

    x = m.prepare(bars)
    i = len(bars) - 1
    side = breakout(bars, x, i)
    past = bars[i - LENGTH:i]
    line = max(b["h"] for b in past) if side != -1 else min(
        b["l"] for b in past
    )
    atr = x["atr"][i]

    if not side:
        high = max(b["h"] for b in past)
        low = min(b["l"] for b in past)
        print(f"{coin}: close {x['c'][i]:.2f}, range {low:.2f}-{high:.2f}")
        return None

    return {
        "coin": coin, "side": side, "atr": atr, "line": line,
        "strength": abs(x["c"][i] - line) / atr,
    }


def job_prealert():
    close_time = last_close()

    if time.time() - close_time > FRESH:
        print("No 4H candle just closed. Nothing to do.")
        return

    state = load_state()

    if state["scanned"] == close_time:
        print("This candle was already scanned.")
        return

    found = [
        setup for coin in m.COINS if coin not in state["trades"]
        for setup in [scan(coin, close_time)] if setup
    ]
    found.sort(key=lambda s: s["strength"], reverse=True)

    if ONLY_STRONGEST:
        found = found[:1]

    if found:
        names = "\n".join(f"💎 <b>{s['coin']}</b>" for s in found)
        post(
            f"⚡ <b>{engine.BRAND}</b>\n{engine.DIVIDER}\n"
            f"🟡 <b>PRE-ALERT</b>\n\n{names}\n\n"
            "⏳ Signal in about <b>5 minutes</b>. Get ready.\n"
            f"{engine.DIVIDER}\n{NOTE}"
        )

    state["pending"] = {
        "close": close_time, "setups": found, "alerted": time.time(),
    }
    state["scanned"] = close_time
    save_state(state)
    engine.notify_admin(
        "4H scan done. Breakouts: "
        + (", ".join(s["coin"] for s in found) or "none")
    )


def job_signal():
    state = load_state()
    pending = state.get("pending", {})

    if not pending.get("setups") or pending.get("close") != last_close():
        return

    if time.time() - last_close() > FRESH:
        engine.notify_admin("Signal missed: the run came too late.")
        return

    wait = pending.get("alerted", 0) + SIGNAL_DELAY - time.time()

    if wait > 0:
        print(f"Waiting {wait:.0f} seconds before the signal.")
        time.sleep(wait)

    for setup in list(pending["setups"]):
        coin, side = setup["coin"], setup["side"]

        if coin in state["trades"]:
            pending["setups"].remove(setup)
            continue

        entry = engine.fetch_live_price(coin)
        risk = STOP_ATR * setup["atr"]
        stop = entry - side * risk
        state["count"] += 1
        number = state["count"]
        icon = "🟢" if side == 1 else "🔴"
        caption = (
            f"👑 <b>{engine.BRAND}</b>\n{engine.DIVIDER}\n"
            f"{icon} <b>{side_name(side)} {coin}</b>\n"
            f"Signal #{number:04d} · 4H breakout\n\n"
            f"📍 Entry: <code>{engine.money(entry)}</code>\n"
            f"🛑 Stop Loss: <code>{engine.money(stop)}</code>\n\n"
            "🚀 <b>No fixed target.</b> The stop will follow the price. "
            "Watch for stop updates here.\n"
            f"{engine.DIVIDER}\n{NOTE}"
        )
        card = engine.make_signal_card(
            {"direction": side_name(side), "symbol": coin}, number
        )
        engine.send_photo(
            engine.destination(engine.VIP_CHAT_ID), card, caption
        )
        state["trades"][coin] = {
            "number": number, "side": side, "entry": entry,
            "risk": risk, "stop": stop, "bar": pending["close"],
        }
        pending["setups"].remove(setup)    # never send it twice
        save_state(state)


def replay(trade, bars, now):
    """Return (current stop, exit price or None), as the backtest does."""
    side, risk = trade["side"], trade["risk"]
    stop = trade["entry"] - side * risk
    best = trade["entry"]

    for b in bars:
        if b["t"] < trade["bar"]:
            continue

        worst = b["l"] if side == 1 else b["h"]

        if side * (worst - stop) <= 0:
            gap = side * (b["o"] - stop) < 0 and b["t"] > trade["bar"]
            return stop, b["o"] if gap else stop

        if b["t"] + CANDLE <= now:          # trail on closed candles
            best = max(best, b["c"]) if side == 1 else min(best, b["c"])
            moved = best - side * risk
            stop = max(stop, moved) if side == 1 else min(stop, moved)

    return stop, None


def job_tracker():
    state = load_state()

    for coin, trade in list(state["trades"].items()):
        stop, exit_price = replay(trade, get_bars(coin), time.time())
        tag = f"{coin} · Signal #{trade['number']:04d}"
        side = trade["side"]

        if exit_price is not None:
            result = side * (exit_price - trade["entry"]) / trade["risk"]
            icon = "✅" if result > 0 else "🛑"
            post(
                f"{icon} <b>TRADE CLOSED</b>\n{engine.DIVIDER}\n{tag}\n"
                f"Exit: <code>{engine.money(exit_price)}</code>\n"
                f"Result: <b>{result:+.2f}R</b> before fees\n{NOTE}"
            )
            del state["trades"][coin]
            save_state(state)

        elif abs(stop - trade["stop"]) >= 0.01:
            post(
                f"🔒 <b>MOVE YOUR STOP</b>\n{engine.DIVIDER}\n{tag}\n"
                f"New Stop Loss: <code>{engine.money(stop)}</code>"
            )
            trade["stop"] = stop
            save_state(state)

    print(f"Breakout tracker done. Open: {list(state['trades'])}")


def job_news(force=False):
    now = datetime.now(timezone.utc)
    due = [hour for hour in NEWS_HOURS if now.hour >= hour]
    state = load_state()
    slot = f"{now:%Y-%m-%d}-{max(due)}" if due else ""

    if not force and (not slot or state["news"] == slot):
        print("News is not due.")
        return

    # One try per slot, so a broken feed cannot spam the channel.
    state["news"] = slot or state["news"]
    save_state(state)

    import news_engine

    news_engine.run_market_briefing()


def job_status():
    """Private report: how far each coin is from a signal."""
    state = load_state()
    close_time = last_close()
    lines = [f"Mode: {engine.CRYPTO_MODE} | Strategy: 4H Breakout 55"]

    for coin in m.COINS:
        bars = [b for b in get_bars(coin) if b["t"] < close_time]
        # The next closed candle is compared with these 55.
        past = bars[-LENGTH:]
        high = max(b["h"] for b in past)
        low = min(b["l"] for b in past)
        price = engine.fetch_live_price(coin)
        lines.append(
            f"\n{coin}: {engine.money(price)}\n"
            f"BUY if a 4H candle closes above {engine.money(high)} "
            f"({(high - price) / price * 100:+.2f}%)\n"
            f"SELL if a 4H candle closes below {engine.money(low)} "
            f"({(low - price) / price * 100:+.2f}%)"
        )

    scanned = state["scanned"]
    last = (
        f"{datetime.fromtimestamp(scanned, timezone.utc):%d %b %H:%M} UTC"
        if scanned else "never"
    )
    lines.append(f"\nLast candle scanned: {last}")
    lines.append(f"Open trades: {', '.join(state['trades']) or 'none'}")
    report = "\n".join(lines)
    print(report)
    engine.notify_admin(report)


def job_test():
    post(
        f"✅ <b>{engine.BRAND}</b>\n{engine.DIVIDER}\n"
        "System check. The bot can post here.\nThis is not a signal."
    )


def job_auto():
    job_tracker()
    job_prealert()
    job_signal()
    job_news()


def run(action):
    if action == "diagnose":
        job_status()
    elif action == "test":
        job_test()
    elif action == "news":
        # The manual button always sends. Cron calls wait until due.
        job_news(os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch")
    else:
        job_auto()
