"""
Phase 3 backtest: can the current entries be made profitable?

Uses three years of data. Changes are chosen on the older data
("study"). The latest six months ("final exam") only judge the
chosen one. Reports go only to ADMIN_CHAT_ID.
"""

import html
import os
import time
from datetime import datetime, timezone
from statistics import median

import best_setup
import crypto_hourly_engine as engine
import engine_backtest as bt

DAYS = int(os.getenv("BACKTEST_DAYS") or 1095)
EXAM_DAYS = 182
HOUR = 3600
DIV = "━━━━━━━━━━━━━━━━"

# name: wide stop, TP number that moves stop to entry, strong setups only
VARIANTS = {
    "1️⃣ Current rules": (False, 1, False),
    "2️⃣ Wider stop (4H)": (True, 1, False),
    "3️⃣ Let winners run": (False, 2, False),
    "4️⃣ Strong setups only": (False, 1, True),
    "5️⃣ Wider stop + let run": (True, 2, False),
    "6️⃣ All three": (True, 2, True),
}


def find_setups(start, end):
    """Every qualifying setup, hour by hour."""
    found = {}

    for stamp in range(start, end, HOUR):
        now = datetime.fromtimestamp(stamp, timezone.utc)

        for symbol in engine.ASSET_ORDER:
            setup, _ = engine.analyse_asset(symbol, now)

            if not setup:
                continue

            four_hour = engine.fetch_closed_market(symbol, now)[1]
            setup["score"] = best_setup.score_setup(setup)
            setup["atr_4h"] = engine.indicators.atr(
                four_hour, engine.ATR_PERIOD
            )
            found.setdefault(stamp, []).append(setup)

    return found


def open_trade(setup, stamp, wide):
    sign = 1 if setup["direction"] == "BUY" else -1
    entry = setup["entry"]
    risk = engine.SL_ATR * setup["atr_4h" if wide else "atr"]

    return {
        "symbol": setup["symbol"],
        "direction": setup["direction"],
        "entry": entry,
        "risk": risk,
        "stop": entry - sign * risk,
        "targets": [entry + sign * m * risk for m in engine.TP_R_MULTIPLES],
        "opened": stamp,
        "hits": 0,
        "left": 1.0,
        "r": 0.0,
    }


def manage(trade, bar, move_after, max_hours):
    """Update one trade with one candle. Returns True when it closes."""
    sign = 1 if trade["direction"] == "BUY" else -1
    good = bar["high"] if sign == 1 else bar["low"]
    bad = bar["low"] if sign == 1 else bar["high"]

    def r_at(price):
        return sign * (price - trade["entry"]) / trade["risk"]

    # Stop and target in one candle: count the stop first.
    if sign * (bad - trade["stop"]) <= 0:
        trade["r"] += trade["left"] * r_at(trade["stop"])
        return True

    while trade["hits"] < 3:
        i = trade["hits"]

        if sign * (good - trade["targets"][i]) < 0:
            break

        trade["r"] += engine.TP_WEIGHTS[i] * engine.TP_R_MULTIPLES[i]
        trade["left"] -= engine.TP_WEIGHTS[i]
        trade["hits"] += 1

        if trade["hits"] >= move_after:
            trade["stop"] = trade["entry"]

    if trade["hits"] == 3:
        return True

    if bar["timestamp"] + HOUR - trade["opened"] >= max_hours * HOUR:
        trade["r"] += trade["left"] * r_at(bar["close"])
        return True

    return False


def simulate(index, setups, start, end, rules, min_score):
    wide, move_after, strong = rules
    max_hours = engine.MAX_HOLD_HOURS * (2 if wide else 1)
    opened, closed = {}, []

    for stamp in range(start, end, HOUR):
        choices = [
            s for s in setups.get(stamp, [])
            if s["symbol"] not in opened
            and (not strong or s["score"] >= min_score)
        ]

        if choices:
            win = max(choices, key=lambda s: s["score"])
            opened[win["symbol"]] = open_trade(win, stamp, wide)

        for symbol, trade in list(opened.items()):
            bar = index[symbol].get(stamp)

            if bar and manage(trade, bar, move_after, max_hours):
                trade["fee"] = bt.COST * trade["entry"] / trade["risk"]
                trade["net"] = trade["r"] - trade["fee"]
                closed.append(trade)
                del opened[symbol]

    return closed


def stats(trades):
    total = peak = drop = 0.0

    for trade in sorted(trades, key=lambda t: t["opened"]):
        total += trade["net"]
        peak = max(peak, total)
        drop = max(drop, peak - total)

    count = len(trades)
    wins = sum(t["net"] > 0 for t in trades)

    return {
        "count": count,
        "net": total,
        "gross": sum(t["r"] for t in trades),
        "fees": sum(t["fee"] for t in trades),
        "drop": drop,
        "rate": 100 * wins / count if count else 0,
        "average": total / count if count else 0,
    }


def between(trades, first, last):
    return [t for t in trades if first <= t["opened"] < last]


def choose(results, start, middle, exam):
    """Pick using study data only. None means nothing qualified."""
    good = []

    for name, trades in results.items():
        older = stats(between(trades, start, middle))
        newer = stats(between(trades, middle, exam))

        if (older["net"] > 0 and newer["net"] > 0
                and older["count"] + newer["count"] >= 100):
            good.append(
                (stats(between(trades, start, exam))["average"], name)
            )

    return max(good)[1] if good else None


def date(stamp):
    return f"{datetime.fromtimestamp(stamp, timezone.utc):%b %Y}"


def answer_report(results, chosen, start, exam, end):
    lines = [
        "👑 <b>JAY CRYPTO TREND</b>",
        "🧪 <b>PHASE 3 REPORT</b>",
        f"📅 {date(start)} to {date(end)}",
        DIV, "",
        "🏁 <b>THE ANSWER</b>",
    ]

    if not chosen:
        lines += [
            "🔴 <b>NO VERSION PASSED THE STUDY</b>",
            "",
            "None made money in both study halves.",
            "👉 Do not change the live bot.",
            "👉 Next step: test a new entry idea.",
        ]
        return "\n".join(lines)

    s = stats(between(results[chosen], exam, end))
    passed = s["net"] > 0 and s["count"] >= 20

    lines += [
        f"🥇 Best in the study: <b>{chosen}</b>",
        "",
        "📝 <b>FINAL EXAM (last 6 months)</b>",
        "🟢 <b>PASSED</b>" if passed else "🔴 <b>NOT PASSED</b>",
        "",
        f"📬 Trades: {s['count']}",
        f"✅ Win rate: {s['rate']:.0f}%",
        f"💰 At ${bt.RISK_MONEY} risk: <b>{bt.money(s['net'])}</b>",
        f"⚠️ Biggest fall: {bt.money(-s['drop'])}",
        "",
        "👉 " + (
            "Worth a trial in private before members use it."
            if passed else "Do not change the live bot."
        ),
    ]

    return "\n".join(lines)


def fee_report(trades):
    s = stats(trades)
    per_trade = s["fees"] / s["count"] if s["count"] else 0

    if s["gross"] <= 0:
        meaning = "🔴 It loses even with no fees. The entries are weak."
    elif s["net"] <= 0:
        meaning = "🟡 It wins before fees, but fees eat all the profit."
    else:
        meaning = "🟢 It still wins after fees."

    return "\n".join([
        "💸 <b>WHERE DOES THE MONEY GO?</b>",
        "Current rules, whole test",
        DIV, "",
        f"📬 Trades: {s['count']}",
        f"🍎 Before fees: <b>{bt.money(s['gross'])}</b>",
        f"🧾 Fees paid: <b>{bt.money(-s['fees'])}</b>",
        f"🍏 After fees: <b>{bt.money(s['net'])}</b>",
        "",
        f"Each trade pays about ${per_trade * bt.RISK_MONEY:.2f} in fees.",
        "",
        meaning,
    ])


def compare_report(results, start, middle, exam):
    lines = [
        "🔬 <b>ALL VERSIONS (study only)</b>",
        f"Half A: {date(start)} to {date(middle)}",
        f"Half B: {date(middle)} to {date(exam)}",
        DIV,
    ]

    for name, trades in results.items():
        a = stats(between(trades, start, middle))
        b = stats(between(trades, middle, exam))
        both = a["net"] > 0 and b["net"] > 0
        lines += [
            "",
            f"<b>{name}</b> {'🟢' if both else '🔴'}",
            f"📬 {a['count'] + b['count']} trades",
            f"🅰️ {bt.money(a['net'])}   🅱️ {bt.money(b['net'])}",
        ]

    lines += [
        "", DIV, "",
        "📖 <b>SIMPLE WORDS</b>",
        "🟢 = made money in both halves.",
        f"Money assumes ${bt.RISK_MONEY} risked per trade, after fees.",
        "The past does not promise the future.",
    ]

    return "\n".join(lines)


def run():
    end = int(time.time()) // HOUR * HOUR - HOUR
    start = end - DAYS * 24 * HOUR
    exam = end - EXAM_DAYS * 24 * HOUR
    middle = start + (exam - start) // 2

    market = bt.load_market(start, end)
    bt.use_history(market)
    index = {
        s: {b["timestamp"]: b for b in market[s]["1h"]["bars"]}
        for s in engine.ASSET_ORDER
    }
    setups = find_setups(start, end)

    # "Strong" means the top half of scores seen in the study data.
    scores = [
        s["score"] for stamp, group in setups.items()
        if stamp < exam for s in group
    ]

    if not scores:
        raise RuntimeError("No setups found in the study period.")

    min_score = median(scores)

    results = {
        name: simulate(index, setups, start, end, rules, min_score)
        for name, rules in VARIANTS.items()
    }
    chosen = choose(results, start, middle, exam)

    reports = [
        answer_report(results, chosen, start, exam, end),
        fee_report(results["1️⃣ Current rules"]),
        compare_report(results, start, middle, exam)
        + f"\n💪 Strong setup = score {min_score:.0f} or higher.",
    ]

    with open("phase3_report.txt", "w", encoding="utf-8") as file:
        file.write("\n\n".join(reports))

    for report in reports:
        bt.send_private(report)


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        bt.send_private(
            "🚨 <b>PHASE 3 BACKTEST FAILED</b>\n\n"
            f"{html.escape(str(exc)[:1500])}"
        )
        raise
