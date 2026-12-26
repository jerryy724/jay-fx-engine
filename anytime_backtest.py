"""
Any-time backtest: watch every 5 minutes, pre-alert, then enter
5 minutes later. Reports go only to ADMIN_CHAT_ID.

Needs master_backtest.py and engine_backtest.py.
"""

import html
import os
import time

import engine_backtest as bt
import master_backtest as m

DAYS = int(os.getenv("BACKTEST_DAYS") or 1460)
STEP = 300                  # 5 minutes
HOUR, DAY = 3600, 86400
COOLDOWN = 6 * HOUR         # rest after a trade closes
MAX_HOLD = 10 * DAY
STOP_ATR = 1.5              # stop size in 4-hour ATRs

bt.SIZES["5m"] = STEP

VARIANTS = [
    (style, hours, trend_only, target)
    for style in ("Breakout", "Fakeout")
    for hours in (12, 24, 48)
    for trend_only in (True, False)
    for target in (2, 3)
]


def label(style, hours, trend_only, target):
    trend = "with trend" if trend_only else "any trend"
    return f"{style} {hours}h · {trend} · {target}R"


def context(bars):
    """What the bot knows at each 5-minute candle."""
    hourly = m.resample(bars, 1)
    four = m.resample(bars, 4)
    x = m.prepare(four)
    levels = {}

    for n in (12, 24, 48):
        levels[n] = [None] * len(hourly)

        for k in range(n, len(hourly)):
            past = hourly[k - n:k]      # completed hours only
            levels[n][k] = (
                max(b["h"] for b in past), min(b["l"] for b in past)
            )

    rows, h, q = [], 0, 0

    for bar in bars:
        stamp = bar["timestamp"]

        while h + 1 < len(hourly) and hourly[h + 1]["t"] <= stamp:
            h += 1
        while q + 1 < len(four) and four[q + 1]["t"] <= stamp:
            q += 1

        last = q - 1                    # last completed 4H candle
        trend = 1 if x["c"][last] > x["e200"][last] else -1
        rows.append((h, x["atr"][last], trend))

    return levels, rows


def find_alert(style, level, before, after):
    """Return (side, line) if this candle triggers a pre-alert."""
    high, low = level

    if style == "Breakout":
        if before["close"] <= high < after["close"]:
            return 1, high
        if before["close"] >= low > after["close"]:
            return -1, low
    else:
        # Price pokes past the level, then closes back inside.
        if after["high"] > high > after["close"]:
            return -1, high
        if after["low"] < low < after["close"]:
            return 1, low

    return 0, 0


def run_variant(bars, levels, rows, start, variant):
    style, hours, trend_only, target_r = variant
    trades, i, size = [], 1, len(bars)

    while i < size - 3:
        h, atr, trend = rows[i]
        level = levels[hours][h]

        if level is None or bars[i]["timestamp"] < start:
            i += 1
            continue

        side, line = find_alert(style, level, bars[i - 1], bars[i])

        if not side or (trend_only and side != trend):
            i += 1
            continue

        # Pre-alert now. 5 minutes later, confirm or cancel.
        if side * (bars[i + 1]["close"] - line) <= 0:
            i += 2
            continue

        entry = bars[i + 2]["open"]
        opened = bars[i + 2]["timestamp"]
        risk = STOP_ATR * atr
        stop = entry - side * risk
        target = entry + side * target_r * risk
        price, j = None, i + 2

        while j < size:
            b = bars[j]
            worst = b["low"] if side == 1 else b["high"]
            good = b["high"] if side == 1 else b["low"]

            if side * (worst - stop) <= 0:      # stop counts first
                gap = side * (b["open"] - stop) < 0
                price = b["open"] if gap else stop
                break

            if side * (good - target) >= 0:
                price = target
                break

            if b["timestamp"] - opened >= MAX_HOLD:
                price = b["close"]
                break

            j += 1

        if price is None:
            break

        r = side * (price - entry) / risk - bt.COST * entry / risk
        trades.append((opened, r))
        i = j + COOLDOWN // STEP

    return trades


def run():
    end = int(time.time()) // DAY * DAY
    start = end - DAYS * DAY
    exam = end - 365 * DAY
    by_coin = {}

    for coin in m.COINS:
        bars = bt.fetch_history(coin, "5m", start - 60 * DAY, end)

        if len(bars) < 100000:
            raise RuntimeError(f"{coin}: not enough 5-minute history.")

        levels, rows = context(bars)

        for variant in VARIANTS:
            by_coin.setdefault(label(*variant), {})[coin] = run_variant(
                bars, levels, rows, start, variant
            )

        print(f"{coin} done")

    results = {n: m.judge(t, start, exam) for n, t in by_coin.items()}
    answer, table, everything = m.reports(results, start, exam, end)
    answer = "⏰ <b>ANY-TIME SIGNAL TEST</b>\n\n" + answer

    with open("anytime_report.txt", "w", encoding="utf-8") as file:
        file.write("\n\n".join([answer, table, everything]))

    bt.send_private(answer)
    bt.send_private(table)


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        bt.send_private(
            "🚨 <b>ANY-TIME BACKTEST FAILED</b>\n\n"
            f"{html.escape(str(exc)[:1500])}"
        )
        raise
