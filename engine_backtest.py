"""
Backtest of the live JAY CRYPTO TREND entry rules.

Replays past BTC and ETH candles hour by hour through the engine's
own analyse_asset() and best_setup's score. The report goes only
to ADMIN_CHAT_ID, never to the channel.
"""

import html
import os
import time
from bisect import bisect_right
from datetime import datetime, timezone

import requests

import best_setup
import crypto_hourly_engine as engine

DAYS = int(os.getenv("BACKTEST_DAYS") or 365)
COST = 0.0015          # fees + slippage for entry and exit together (0.15%)
RISK_MONEY = 10        # example money risked per trade, in dollars
HOUR = 3600
SIZES = {"1h": HOUR, "4h": 4 * HOUR, "1d": 24 * HOUR}
URL = "https://data-api.binance.vision/api/v3/klines"
DIV = "━━━━━━━━━━━━━━━━"


class Pass:
    """Makes a momentum check always pass, to test life without it."""
    def __gt__(self, other):
        return True

    def __lt__(self, other):
        return True


def fetch_history(pair, interval, start, end):
    symbol = pair.replace("/USD", "USDT")
    bars, cursor = [], start

    while cursor < end:
        response = requests.get(URL, params={
            "symbol": symbol, "interval": interval, "limit": 1000,
            "startTime": cursor * 1000, "endTime": end * 1000 - 1,
        }, timeout=30)
        response.raise_for_status()
        rows = response.json()

        if not rows:
            break

        for row in rows:
            stamp = row[0] // 1000
            bars.append({
                "timestamp": stamp,
                "datetime": datetime.fromtimestamp(
                    stamp, timezone.utc
                ).strftime("%Y-%m-%d %H:%M:%S"),
                "open": float(row[1]), "high": float(row[2]),
                "low": float(row[3]), "close": float(row[4]),
                "volume": float(row[5]),
            })

        cursor = bars[-1]["timestamp"] + SIZES[interval]
        time.sleep(0.1)

    return bars


def load_market(start, end):
    market = {}

    for symbol in engine.ASSET_ORDER:
        market[symbol] = {}

        for interval, size in SIZES.items():
            bars = fetch_history(symbol, interval, start - 300 * size, end)

            if len(bars) < 300:
                raise RuntimeError(f"{symbol}: not enough {interval} data.")

            market[symbol][interval] = {
                "bars": bars,
                "times": [bar["timestamp"] for bar in bars],
            }

    return market


def use_history(market):
    """Point the engine at past candles instead of the live market."""
    clock = {"now": 0}

    def closed(symbol, interval):
        data = market[symbol][interval]
        cut = bisect_right(data["times"], clock["now"] - SIZES[interval])
        return data["bars"][max(0, cut - 260):cut]

    def fake_market(symbol, now):
        clock["now"] = int(now.timestamp())
        return tuple(closed(symbol, i) for i in ("1d", "4h", "1h"))

    def fake_price(symbol):
        data = market[symbol]["1h"]
        index = bisect_right(data["times"], clock["now"]) - 1
        return data["bars"][index]["open"]

    engine.fetch_closed_market = fake_market
    engine.fetch_live_price = fake_price


def manage(trade, bar):
    """Update one trade with one candle. Returns True when it closes."""
    sign = 1 if trade["direction"] == "BUY" else -1
    good = bar["high"] if sign == 1 else bar["low"]
    bad = bar["low"] if sign == 1 else bar["high"]

    def r_at(price):
        return sign * (price - trade["entry"]) / trade["risk_distance"]

    # If stop and target are in the same candle, count the stop first.
    if sign * (bad - trade["stop"]) <= 0:
        trade["r"] += trade["left"] * r_at(trade["stop"])
        return True

    for i, target in enumerate(trade["targets"]):
        if i < trade["hits"]:
            continue

        if sign * (good - target) < 0:
            break

        trade["r"] += trade["weights"][i] * trade["r_multiples"][i]
        trade["left"] -= trade["weights"][i]
        trade["hits"] += 1
        trade["stop"] = trade["entry"]

    if trade["hits"] == 3:
        return True

    if bar["timestamp"] + HOUR - trade["opened"] >= engine.MAX_HOLD_HOURS * HOUR:
        trade["r"] += trade["left"] * r_at(bar["close"])
        return True

    return False


def simulate(market, start, end):
    opened, closed = {}, []
    index = {
        s: {b["timestamp"]: b for b in market[s]["1h"]["bars"]}
        for s in engine.ASSET_ORDER
    }

    for stamp in range(start, end, HOUR):
        now = datetime.fromtimestamp(stamp, timezone.utc)
        setups = []

        for symbol in engine.ASSET_ORDER:
            if symbol in opened or stamp not in index[symbol]:
                continue

            setup, _ = engine.analyse_asset(symbol, now)

            if setup:
                setup["score"] = best_setup.score_setup(setup)
                if setup["score"] >= best_setup.MIN_SCORE:
                    setups.append(setup)

        if setups:
            win = max(setups, key=lambda s: s["score"])
            opened[win["symbol"]] = dict(
                win, opened=stamp, hits=0, left=1.0, r=0.0
            )

        for symbol, trade in list(opened.items()):
            bar = index[symbol].get(stamp)

            if bar and manage(trade, bar):
                trade["r"] -= COST * trade["entry"] / trade["risk_distance"]
                closed.append(trade)
                del opened[symbol]

    return sorted(closed, key=lambda t: t["opened"])


def stats(trades):
    total = peak = drop = 0.0
    wins = streak = worst = 0

    for trade in trades:
        total += trade["r"]
        peak = max(peak, total)
        drop = max(drop, peak - total)

        if trade["r"] > 0:
            wins += 1
            streak = 0
        else:
            streak += 1
            worst = max(worst, streak)

    count = len(trades)

    return {
        "count": count, "wins": wins, "total": total, "drop": drop,
        "streak": worst, "rate": 100 * wins / count if count else 0,
    }


def money(r):
    sign = "+" if r >= 0 else "-"
    return f"{sign}${abs(r) * RISK_MONEY:,.0f}"


def verdict(older, newer, count):
    if count < 30:
        return "🟡 TOO FEW TRADES to trust yet"
    if older > 0 and newer > 0:
        return "🟢 PASSED: made money in both periods"
    if older <= 0 and newer <= 0:
        return "🔴 FAILED: lost money in both periods"
    return "🟡 MIXED: good in one period, bad in the other"


def main_report(trades, start, end, split):
    all_ = stats(trades)
    old = stats([t for t in trades if t["opened"] < split])
    new = stats([t for t in trades if t["opened"] >= split])
    stamps = [start] + [t["opened"] for t in trades] + [end]
    quiet = max(b - a for a, b in zip(stamps, stamps[1:])) / 86400
    per_week = all_["count"] / ((end - start) / (7 * 86400))
    first = datetime.fromtimestamp(start, timezone.utc)
    last = datetime.fromtimestamp(end, timezone.utc)

    lines = [
        "👑 <b>JAY CRYPTO TREND</b>",
        "🧪 <b>BACKTEST REPORT</b>",
        f"📅 {first:%d %b %Y} to {last:%d %b %Y}",
        DIV, "",
        "🏁 <b>THE ANSWER</b>",
        verdict(old["total"], new["total"], all_["count"]),
        "",
        f"💰 If you risked ${RISK_MONEY} on every trade:",
        f"<b>{money(all_['total'])}</b> ({all_['total']:+.1f}R)",
        "", DIV, "",
        "📬 <b>HOW OFTEN?</b>",
        f"Signals: <b>{all_['count']}</b>",
        f"About <b>{per_week:.1f}</b> per week",
        f"Longest silence: <b>{quiet:.0f} days</b>",
        "", DIV, "",
        "🎯 <b>WINS AND LOSSES</b>",
        f"✅ Won: {all_['wins']}",
        f"❌ Lost: {all_['count'] - all_['wins']}",
        f"📊 Win rate: {all_['rate']:.0f}%",
        "", DIV, "",
        "⚠️ <b>THE BAD DAYS</b>",
        f"Most losses in a row: {all_['streak']}",
        f"Biggest fall from the top: {money(-all_['drop'])}",
        "", DIV, "",
        "🪙 <b>EACH COIN</b>",
    ]

    for symbol in engine.ASSET_ORDER:
        s = stats([t for t in trades if t["symbol"] == symbol])
        lines.append(
            f"{symbol}: {s['count']} trades, {s['rate']:.0f}% won, "
            f"{money(s['total'])}"
        )

    lines += [
        "", DIV, "",
        "📖 <b>SIMPLE WORDS</b>",
        f"<b>1R</b> = the money you risk on one trade (${RISK_MONEY} here).",
        "Fees are already taken out.",
        "This is the past. It does not promise the future.",
    ]

    return "\n".join(lines)


def compare_report(results, split):
    lines = [
        "🔬 <b>WHAT IF WE LOOSEN THE RULES?</b>",
        "Older = first two thirds. Newer = last third.",
        DIV,
    ]

    for name, trades in results.items():
        all_ = stats(trades)
        old = stats([t for t in trades if t["opened"] < split])["total"]
        new = stats([t for t in trades if t["opened"] >= split])["total"]
        lines += [
            "",
            f"<b>{name}</b>",
            f"📬 {all_['count']} signals, ✅ {all_['rate']:.0f}% won",
            f"🕰 Older {money(old)}  |  🆕 Newer {money(new)}",
            verdict(old, new, all_["count"]),
        ]

    lines += [
        "", DIV,
        "👉 Only change a rule if it passes in BOTH periods.",
    ]

    return "\n".join(lines)


def send_private(message):
    token = os.getenv("BOT_TOKEN", "").strip()
    chat = os.getenv("ADMIN_CHAT_ID", "").strip()

    if not token or not chat:
        raise RuntimeError("BOT_TOKEN or ADMIN_CHAT_ID is missing.")

    response = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat, "text": message, "parse_mode": "HTML"},
        timeout=20,
    )

    if not response.ok:
        raise RuntimeError(f"Telegram refused: {response.text[:300]}")


def run():
    end = int(time.time()) // HOUR * HOUR - HOUR
    start = end - DAYS * 24 * HOUR
    split = start + (end - start) * 2 // 3

    market = load_market(start, end)
    use_history(market)
    real_macd = engine.indicators.macd_histogram
    real_adx = engine.indicators.adx

    def adx_without_di(bars, period):
        return real_adx(bars, period)[0], Pass(), Pass()

    def no_macd(closes):
        return Pass()

    variants = {
        "1. Current rules": (real_macd, real_adx),
        "2. Without MACD": (no_macd, real_adx),
        "3. Without DI": (real_macd, adx_without_di),
        "4. Without MACD and DI": (no_macd, adx_without_di),
    }
    results = {}

    for name, (macd, adx) in variants.items():
        engine.indicators.macd_histogram = macd
        engine.indicators.adx = adx
        results[name] = simulate(market, start, end)
        print(name, stats(results[name]))

    reports = [
        main_report(results["1. Current rules"], start, end, split),
        compare_report(results, split),
    ]

    with open("engine_backtest_report.txt", "w", encoding="utf-8") as file:
        file.write("\n\n".join(reports))

    for report in reports:
        send_private(report)


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        send_private(
            "🚨 <b>BACKTEST FAILED</b>\n\n"
            f"{html.escape(str(exc)[:1500])}"
        )
        raise
