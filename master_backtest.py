"""
Master backtest: 6 strategy families x 3 timeframes x 2 exits
on BTC and ETH. Reports go only to ADMIN_CHAT_ID.

The last 12 months are a final exam for one winner only.
"""

import html
import os
import time
from datetime import datetime, timezone

import engine_backtest as bt

DAYS = int(os.getenv("BACKTEST_DAYS") or 2555)
HOUR = 3600
DAY = 86400
COINS = ("BTC/USD", "ETH/USD")
FRAMES = {"1H": 1, "4H": 4, "1D": 24}
EXITS = ("Target 2R", "Trailing stop")
MAX_BARS = 100
DIV = "━━━━━━━━━━━━━━━━"


# ---------------- data and indicators ----------------

def resample(bars, hours):
    out = []

    for b in bars:
        stamp = b["timestamp"] // (hours * HOUR) * hours * HOUR

        if out and out[-1]["t"] == stamp:
            last = out[-1]
            last["h"] = max(last["h"], b["high"])
            last["l"] = min(last["l"], b["low"])
            last["c"] = b["close"]
        else:
            out.append({
                "t": stamp, "o": b["open"], "h": b["high"],
                "l": b["low"], "c": b["close"],
            })

    return out


def ema(values, period):
    out, current = [], values[0]
    k = 2 / (period + 1)

    for value in values:
        current += k * (value - current)
        out.append(current)

    return out


def smooth(values, period):
    out, current = [], values[0]

    for value in values:
        current += (value - current) / period
        out.append(current)

    return out


def prepare(bars):
    c = [b["c"] for b in bars]
    changes = [0.0] + [c[i] - c[i - 1] for i in range(1, len(c))]
    up = smooth([max(x, 0) for x in changes], 14)
    down = smooth([max(-x, 0) for x in changes], 14)
    ranges = [bars[0]["h"] - bars[0]["l"]] + [
        max(b["h"], p["c"]) - min(b["l"], p["c"])
        for p, b in zip(bars, bars[1:])
    ]
    mean, width = [], []

    for i in range(len(c)):
        window = c[max(0, i - 19):i + 1]
        m = sum(window) / len(window)
        sd = (sum((x - m) ** 2 for x in window) / len(window)) ** 0.5
        mean.append(m)
        width.append(sd)

    return {
        "c": c,
        "e20": ema(c, 20),
        "e50": ema(c, 50),
        "e200": ema(c, 200),
        "atr": smooth(ranges, 14),
        "rsi": [100 * u / (u + d) if u + d else 50 for u, d in zip(up, down)],
        "mean": mean,
        "sd": width,
    }


# ---------------- strategies: 1 = buy, -1 = sell, 0 = wait -------

def pullback(bars, x, i):
    c, e20, e200 = x["c"], x["e20"], x["e200"]

    if c[i] > e200[i] and bars[i]["l"] <= e20[i] < c[i] and c[i - 1] > e200[i]:
        return 1
    if c[i] < e200[i] and bars[i]["h"] >= e20[i] > c[i] and c[i - 1] < e200[i]:
        return -1
    return 0


def breakout(length):
    def rule(bars, x, i):
        past = bars[i - length:i]

        if x["c"][i] > max(b["h"] for b in past):
            return 1
        if x["c"][i] < min(b["l"] for b in past):
            return -1
        return 0

    return rule


def bounce(bars, x, i):
    c, rsi, e200 = x["c"], x["rsi"], x["e200"]

    if c[i] > e200[i] and rsi[i - 1] < 35 <= rsi[i]:
        return 1
    if c[i] < e200[i] and rsi[i - 1] > 65 >= rsi[i]:
        return -1
    return 0


def squeeze(bars, x, i):
    c, mean, sd = x["c"], x["mean"], x["sd"]
    usual = sum(sd[i - 100:i]) / 100

    if sd[i - 1] >= 0.8 * usual:
        return 0
    if c[i] > mean[i - 1] + 2 * sd[i - 1]:
        return 1
    if c[i] < mean[i - 1] - 2 * sd[i - 1]:
        return -1
    return 0


def cross(bars, x, i):
    now = x["e20"][i] - x["e50"][i]
    before = x["e20"][i - 1] - x["e50"][i - 1]

    if before <= 0 < now:
        return 1
    if before >= 0 > now:
        return -1
    return 0


STRATEGIES = {
    "Trend pullback": pullback,
    "Breakout 20": breakout(20),
    "Breakout 55": breakout(55),
    "RSI bounce": bounce,
    "Squeeze break": squeeze,
    "EMA cross": cross,
}


# ---------------- trade simulation ----------------

def run_trades(bars, x, signals, trailing):
    trades, i = [], 250

    while i < len(bars) - 1:
        side = signals[i]

        if not side:
            i += 1
            continue

        entry = bars[i + 1]["o"]
        risk = (3 if trailing else 2) * x["atr"][i]
        stop = entry - side * risk
        target = entry + side * 2 * risk
        best, price, j = entry, None, i + 1

        while j < len(bars):
            b = bars[j]
            worst = b["l"] if side == 1 else b["h"]
            good = b["h"] if side == 1 else b["l"]

            if side * (worst - stop) <= 0:
                # A gap through the stop fills at the open.
                gap = side * (b["o"] - stop) < 0
                price = b["o"] if gap else stop
                break

            if not trailing and side * (good - target) >= 0:
                price = target
                break

            if j - i >= MAX_BARS and not trailing:
                price = b["c"]
                break

            if trailing:
                best = max(best, b["c"]) if side == 1 else min(best, b["c"])
                moved = best - side * risk
                stop = max(stop, moved) if side == 1 else min(stop, moved)

            j += 1

        if price is None:
            break          # still open at the end

        r = side * (price - entry) / risk - bt.COST * entry / risk
        trades.append((bars[i + 1]["t"], r))
        i = max(j, i + 1)

    return trades


# ---------------- judging ----------------

def stats(trades):
    total = peak = drop = 0.0

    for _, r in sorted(trades):
        total += r
        peak = max(peak, total)
        drop = max(drop, peak - total)

    count = len(trades)

    return {
        "count": count, "net": total, "drop": drop,
        "rate": 100 * sum(r > 0 for _, r in trades) / count if count else 0,
    }


def between(trades, first, last):
    return [t for t in trades if first <= t[0] < last]


def judge(by_coin, start, exam):
    trades = by_coin["BTC/USD"] + by_coin["ETH/USD"]
    size = (exam - start) // 3
    blocks = [
        stats(between(trades, start + k * size,
                      exam if k == 2 else start + (k + 1) * size))["net"]
        for k in range(3)
    ]
    study = stats(between(trades, start, exam))
    coins = [stats(between(t, start, exam))["net"] for t in by_coin.values()]
    passed = (
        study["count"] >= 100 and min(blocks) > 0 and min(coins) > 0
    )

    return {
        "trades": trades, "study": study, "passed": passed,
        "good_blocks": sum(b > 0 for b in blocks),
        "score": study["net"] / max(study["drop"], 1),
    }


def reports(results, start, exam, end):
    ranked = sorted(
        results.items(),
        key=lambda kv: (kv[1]["passed"], kv[1]["good_blocks"], kv[1]["score"]),
        reverse=True,
    )
    passers = [name for name, res in ranked if res["passed"]]
    first = datetime.fromtimestamp(start, timezone.utc)
    last = datetime.fromtimestamp(end, timezone.utc)
    top = [
        "👑 <b>JAY CRYPTO MASTER BACKTEST</b>",
        f"📅 {first:%b %Y} to {last:%b %Y}",
        f"🔬 Strategies tested: {len(results)}",
        f"✅ Passed the study: {len(passers)}",
        DIV, "",
    ]

    if not passers:
        top += [
            "🏁 <b>NO WINNER</b>",
            "🔴 Nothing made money in all three time blocks on both coins.",
            "👉 Do not sell or trade these as signals.",
        ]
    else:
        name = passers[0]
        s = stats(between(results[name]["trades"], exam, end))
        ok = s["net"] > 0 and s["count"] >= 20
        per_week = s["count"] / 52
        top += [
            f"🥇 <b>{name}</b>",
            "",
            "📝 <b>FINAL EXAM (last 12 months)</b>",
            "🟢 <b>PASSED</b>" if ok else "🔴 <b>NOT PASSED</b>",
            f"📬 {s['count']} trades, about {per_week:.1f} a week",
            f"🎯 Win rate: {s['rate']:.0f}%",
            f"💰 At ${bt.RISK_MONEY} risk: <b>{bt.money(s['net'])}</b>",
            f"⚠️ Biggest fall: {bt.money(-s['drop'])}",
            "",
            "👉 " + (
                "Test it in private with live prices next."
                if ok else "Do not use it. Do not pick the runner-up."
            ),
        ]

    table = ["🏆 <b>TOP 8 (study years, after fees)</b>", DIV]

    for place, (name, res) in enumerate(ranked[:8], 1):
        s = res["study"]
        table += [
            "",
            f"{place}. <b>{name}</b> {'🟢' if res['passed'] else '🔴'}",
            f"📬 {s['count']} trades, 🎯 {s['rate']:.0f}% won",
            f"💰 {bt.money(s['net'])}, ⚠️ fall {bt.money(-s['drop'])}",
            f"🧱 Good time blocks: {res['good_blocks']} of 3",
        ]

    table += [
        "", DIV, "",
        "📖 <b>SIMPLE WORDS</b>",
        "🟢 = made money in every time block and on both coins.",
        "A winner can still be luck, so it must pass the exam too.",
        "The past does not promise the future.",
    ]

    everything = [
        f"{name}: {res['study']['count']} trades, "
        f"{res['study']['net']:+.1f}R, blocks {res['good_blocks']}/3"
        for name, res in ranked
    ]

    return "\n".join(top), "\n".join(table), "\n".join(everything)


def run():
    end = int(time.time()) // DAY * DAY
    start = end - DAYS * DAY
    exam = end - 365 * DAY
    by_coin = {}

    for coin in COINS:
        hourly = bt.fetch_history(coin, "1h", start - 300 * DAY, end)

        if len(hourly) < 10000:
            raise RuntimeError(f"{coin}: not enough history.")

        for frame, hours in FRAMES.items():
            bars = resample(hourly, hours)
            x = prepare(bars)

            for strategy, rule in STRATEGIES.items():
                signals = [
                    rule(bars, x, i)
                    if i >= 250 and bars[i]["t"] >= start else 0
                    for i in range(len(bars))
                ]

                for exit_name in EXITS:
                    name = f"{strategy} · {frame} · {exit_name}"
                    by_coin.setdefault(name, {})[coin] = run_trades(
                        bars, x, signals, exit_name == "Trailing stop"
                    )

        print(f"{coin} done")

    results = {n: judge(t, start, exam) for n, t in by_coin.items()}
    answer, table, everything = reports(results, start, exam, end)

    with open("master_report.txt", "w", encoding="utf-8") as file:
        file.write("\n\n".join([answer, table, everything]))

    bt.send_private(answer)
    bt.send_private(table)


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        bt.send_private(
            "🚨 <b>MASTER BACKTEST FAILED</b>\n\n"
            f"{html.escape(str(exc)[:1500])}"
        )
        raise
