"""
JAY CRYPTO TREND - best setup selection.

Scans BTC and ETH, scores every setup that passes the engine's
rules, and locks the winning pair at pre-alert time.
"""

import crypto_hourly_engine as engine

# The engine's filters already decide what qualifies.
# Raise this (for example to 40) only after testing.
MIN_SCORE = 0.0


def clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def score_setup(setup):
    """Score a qualified setup out of 100."""
    buy = setup["direction"] == "BUY"

    # 1H trend strength (30 points)
    trend = 30 * clamp((setup["adx"] - 14) / 26)

    # Momentum (25 points). SELL RSI is mirrored, so both
    # directions are judged the same way. Stretched moves lose points.
    rsi = setup["rsi"] if buy else 100 - setup["rsi"]
    if rsi <= 65:
        momentum = 15 + 10 * clamp((rsi - 52) / 13)
    else:
        momentum = 25 * clamp((78 - rsi) / 13)

    # Entry location (25 points): closer to the 1H EMA20 is better
    distance = abs(setup["entry"] - setup["ema20_1h"]) / setup["atr"]
    location = 25 * clamp(1 - max(distance - 0.5, 0) / 2)

    # 4H trend (20 points): gap between EMA50 and EMA200
    gap = abs(setup["ema50_4h"] - setup["ema200_4h"]) / setup["ema200_4h"]
    structure = 20 * clamp(gap / 0.05)

    return trend + momentum + location + structure


def check_pair(symbol, state, now):
    """Return (setup or None, explanation) for one pair."""
    if symbol in engine.get_open_symbols(state):
        return None, f"{symbol}: skipped, a trade is already open."

    setup, reason = engine.analyse_asset(symbol, now)

    if not setup:
        return None, reason

    setup["score"] = score_setup(setup)
    text = f"{symbol}: {setup['direction']} score {setup['score']:.0f}/100"

    if setup["score"] < MIN_SCORE:
        return None, f"{text}, below the minimum of {MIN_SCORE:.0f}."

    return setup, text + " - qualified."


def scan_both(state, now):
    setups, report, errors = [], [], 0

    for symbol in engine.ASSET_ORDER:
        try:
            setup, line = check_pair(symbol, state, now)
        except Exception as exc:
            setup, line = None, f"{symbol}: DATA ERROR: {exc}"
            errors += 1

        report.append(line)

        if setup:
            setups.append(setup)

    setups.sort(key=lambda item: item["score"], reverse=True)

    return setups, report, errors


def save_prealert(state, key, record):
    state["prealerts"][key] = record
    state["prealerts"] = dict(list(state["prealerts"].items())[-96:])
    engine.save_state(state)


def check_window(window, name, now):
    if not window[0] <= now.minute <= window[1]:
        raise RuntimeError(
            f"{name} called outside its window: {now:%H:%M} UTC."
        )


def job_prealert(now=None):
    now = engine.ensure_utc(now)
    check_window(engine.PREALERT_WINDOW, "Pre-alert", now)

    state = engine.load_state()
    key = engine.hour_key(now)

    if state["prealerts"].get(key, {}).get("sent"):
        print(f"Pre-alert already sent for {key}.")
        return

    safe, headline = engine.check_news_safety()

    if not safe:
        save_prealert(state, key, {
            "sent": False,
            "reason": f"News: {headline}",
            "checked_at": now.isoformat(),
        })
        print("Pre-alert withheld because of news.")
        return

    setups, report, errors = scan_both(state, now)

    winner = setups[0] if setups else None
    result = (
        f"WINNER: {winner['direction']} {winner['symbol']}"
        if winner else "No pre-alert this hour."
    )
    summary = f"Scan {key} UTC\n" + "\n".join(report) + f"\n{result}"

    print(summary)
    engine.notify_admin(summary)

    if not winner:
        save_prealert(state, key, {
            "sent": False,
            "reason": report,
            "checked_at": now.isoformat(),
        })
        if errors == len(engine.ASSET_ORDER):
            raise RuntimeError("Both pairs failed to load market data.")
        return

    message = engine.prealert_message(winner, now) + (
        f"\n🔒 This alert is for <b>{winner['symbol']}</b> only."
    )

    engine.send_text(engine.destination(engine.FREE_CHAT_ID), message)

    save_prealert(state, key, {
        "sent": True,
        "symbol": winner["symbol"],
        "direction": winner["direction"],
        "entry": winner["entry"],
        "score": winner["score"],
        "sent_at": now.isoformat(),
    })


def cancel(state, key, symbol, reason):
    """Tell the channel the alert is off, and tell the admin why."""
    engine.send_text(
        engine.destination(engine.VIP_CHAT_ID),
        (
            f"❌ <b>{engine.BRAND}</b>\n"
            f"{engine.DIVIDER}\n"
            f"<b>{symbol}</b> setup cancelled.\n"
            "It did not pass final confirmation. No trade."
        ),
    )
    engine.notify_admin(f"Cancelled {symbol} for {key}: {reason}")

    state["last_signal_attempt_hour"] = key
    engine.save_state(state)


def job_signal(now=None):
    now = engine.ensure_utc(now)
    check_window(engine.SIGNAL_WINDOW, "Signal", now)

    state = engine.load_state()
    key = engine.hour_key(now)

    if key in (
        state.get("last_signal_hour"),
        state.get("last_signal_attempt_hour"),
    ):
        print(f"Signal step already completed for {key}.")
        return

    prealert = state["prealerts"].get(key, {})

    if not prealert.get("sent"):
        print(f"No pre-alert for {key}, so no signal.")
        state["last_signal_attempt_hour"] = key
        engine.save_state(state)
        return

    symbol = prealert["symbol"]
    safe, headline = engine.check_news_safety()

    if not safe:
        cancel(state, key, symbol, f"News: {headline}")
        return

    # Only the pre-alerted pair is checked. No switching.
    setup, reason = check_pair(symbol, state, now)

    if not setup or setup["direction"] != prealert["direction"]:
        cancel(state, key, symbol, reason)
        return

    number = int(state.get("signal_count", 0)) + 1

    engine.send_photo(
        engine.destination(engine.VIP_CHAT_ID),
        engine.make_signal_card(setup, number),
        engine.signal_caption(setup, number, now),
    )

    # Recorded only after Telegram accepts the message.
    state["open_trades"].append(
        engine.build_trade_record(setup, number, now)
    )
    state["signal_count"] = number
    state["last_signal_hour"] = key
    state["last_signal_attempt_hour"] = key
    engine.save_state(state)

    print(f"Signal #{number}: {setup['direction']} {symbol}")
