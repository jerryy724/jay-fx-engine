"""
JAY CRYPTO - Trend-following test (Bitcoin and Ethereum, daily candles)

Why this test: published research (Zarattini, Pagani, Barbon, 2025) and many
practitioner studies find that crypto's edge shows up in DAILY trend
following (Donchian channel breakouts with trailing stops), not in hourly
trading. Win rates are below 50%, a few large winners carry the result, and
costs must stay low, which is why trades are rare.

The rules below are FIXED IN ADVANCE from that literature, not tuned on our
data:
- Lookbacks (days): 5, 10, 20, 30, 60, 90, 150, 250, 360.
- Enter long when the daily close is above the highest close of the last N days.
- Trailing stop = the higher of yesterday's stop and the midpoint between the
  highest and lowest close of the last N days. Exit when the close falls below it.
- ENSEMBLE: every lookback votes, exposure = share of lookbacks that are long.
- Size to 25% annual volatility (90 day), capped at 1.0x (spot) and 2.0x.
- Costs of 0.10%, 0.25% and 0.50% per trade side (retail costs vary a lot).

Part 2 tests the same idea as single trades measured in R (what a signal
channel would post): entry, initial stop, trailing stop, no fixed target.

Needs fx_backtest.py (the single-file version) in the same folder.
"""

import math
from collections import defaultdict
from datetime import timedelta

import fx_backtest as fb

# We only borrow the tools inside fx_backtest.py, not its main().
fb._RAN["main"] = True

ASSETS = ["BTC/USD", "ETH/USD"]

LOOKBACKS = (5, 10, 20, 30, 60, 90, 150, 250, 360)
TARGET_VOL = 0.25
VOL_WINDOW = 90
COSTS = (0.0010, 0.0025, 0.0050)
CAPS = (1.0, 2.0)
REBALANCE_THRESHOLD = 0.10
MAIN_COST = 0.0025

SPLIT_FRACTION = 0.60
MIN_SHARPE = 0.5

TRADE_LOOKBACKS = (20, 50, 100)

RULE = fb.RULE


# ============================================================
# 1. THE ENSEMBLE (daily)
# ============================================================

def ensemble_exposure(closes):
    """Share of lookbacks that are long on each day (0 to 1)."""

    n = len(closes)
    exposure = [0.0] * n
    weight = 1.0 / len(LOOKBACKS)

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

            if in_position:
                exposure[t] += weight

    return exposure


def daily_returns(closes):
    return [0.0] + [closes[t] / closes[t - 1] - 1.0 for t in range(1, len(closes))]


def stdev(values):
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))


def run_ensemble(closes, cap, cost):
    """Returns daily strategy returns and the exposure used each day."""

    n = len(closes)
    rets = daily_returns(closes)
    base = ensemble_exposure(closes)

    daily = [0.0] * n
    used = [0.0] * n
    previous = 0.0

    for t in range(n - 1):
        if t >= VOL_WINDOW:
            vol = stdev(rets[t - VOL_WINDOW + 1:t + 1]) * math.sqrt(365)
            scalar = min(cap, TARGET_VOL / vol) if vol > 0 else cap
        else:
            scalar = 0.0

        target = base[t] * scalar

        if target == 0.0 or abs(target - previous) > REBALANCE_THRESHOLD:
            current = target
        else:
            current = previous

        traded = abs(current - previous)
        daily[t + 1] = current * rets[t + 1] - cost * traded

        used[t] = current
        previous = current

    return daily, used


def metrics(daily):
    if len(daily) < 30:
        return None

    equity = 1.0
    peak = 1.0
    drawdown = 0.0

    for x in daily:
        equity *= 1.0 + x
        peak = max(peak, equity)
        drawdown = max(drawdown, 1.0 - equity / peak)

    years = len(daily) / 365.0
    cagr = equity ** (1.0 / years) - 1.0 if equity > 0 else -1.0

    sd = stdev(daily)
    sharpe = (sum(daily) / len(daily)) / sd * math.sqrt(365) if sd > 0 else 0.0

    return {"cagr": cagr, "sharpe": sharpe, "dd": drawdown, "mult": equity}


def by_year(dates, daily, hold):
    years = defaultdict(lambda: [1.0, 1.0])

    for date, s, h in zip(dates, daily, hold):
        years[date.year][0] *= 1.0 + s
        years[date.year][1] *= 1.0 + h

    return {year: (v[0] - 1.0, v[1] - 1.0) for year, v in years.items()}


# ============================================================
# 2. SINGLE TRADES IN R (what a channel would post)
# ============================================================

def trade_system(asset, closes, dates, lookback, shorts, cost):
    trades = []
    position = 0
    entry = stop = 0.0
    risk = 0.0
    entry_date = None

    for t in range(lookback, len(closes)):
        window = closes[t - lookback:t + 1]
        previous_high = max(closes[t - lookback:t])
        previous_low = min(closes[t - lookback:t])
        midpoint = (max(window) + min(window)) / 2.0

        if position == 1:
            stop = max(stop, midpoint)

            if closes[t] < stop:
                trades.append(close_trade(asset, 1, entry, closes[t], risk, cost, dates[t]))
                position = 0

        elif position == -1:
            stop = min(stop, midpoint)

            if closes[t] > stop:
                trades.append(close_trade(asset, -1, entry, closes[t], risk, cost, dates[t]))
                position = 0

        if position == 0:
            if closes[t] > previous_high:
                risk = closes[t] - midpoint

                if risk / closes[t] > 0.005:
                    position, entry, stop, entry_date = 1, closes[t], midpoint, dates[t]

            elif shorts and closes[t] < previous_low:
                risk = midpoint - closes[t]

                if risk / closes[t] > 0.005:
                    position, entry, stop, entry_date = -1, closes[t], midpoint, dates[t]

    return trades


def close_trade(asset, sign, entry, exit_price, risk, cost, exit_date):
    pnl = sign * (exit_price - entry) - cost * (entry + exit_price)

    return {
        "pair": asset,
        "r": pnl / risk,
        "exit_time": exit_date,
        "entry_time": exit_date,
    }


# ============================================================
# 3. REPORT
# ============================================================

def pct(x):
    return f"{100 * x:+.0f}%"


def build_sections(data):
    sections = []
    verdicts = []

    first = min(d["dates"][0] for d in data.values())
    last = max(d["dates"][-1] for d in data.values())

    sections.append(
        "📈 <b>JAY CRYPTO TREND-FOLLOWING TEST</b>  🔒 private\n"
        f"{RULE}\n"
        f"🗓 Daily candles, {first:%Y-%m-%d} → {last:%Y-%m-%d}\n"
        "Rules fixed in advance from published research, not tuned on this data.\n"
        f"Lookbacks {', '.join(str(x) for x in LOOKBACKS)} days · "
        f"target volatility {int(100 * TARGET_VOL)}% · costs "
        f"{', '.join(f'{100 * c:.2f}%' for c in COSTS)} per trade side\n"
        "✅ pass = net Sharpe above 0.5 in BOTH halves and a smaller worst "
        "drawdown than buy-and-hold"
    )

    for asset, d in data.items():
        closes = d["closes"]
        dates = d["dates"]
        n = len(closes)

        start = max(LOOKBACKS) + VOL_WINDOW
        split = start + int((n - start) * SPLIT_FRACTION)

        rets = daily_returns(closes)

        hold_all = metrics(rets[start:])
        hold_a = metrics(rets[start:split])
        hold_b = metrics(rets[split:])

        rows = [
            f"<b>Buy and hold</b>: {pct(hold_all['cagr'])}/yr · Sharpe "
            f"{hold_all['sharpe']:.2f} · worst drop -{100 * hold_all['dd']:.0f}%"
        ]

        passed = False

        for cap in CAPS:
            for cost in COSTS:
                daily, used = run_ensemble(closes, cap, cost)

                m_all = metrics(daily[start:])
                m_a = metrics(daily[start:split])
                m_b = metrics(daily[split:])

                ok = (
                    m_a["sharpe"] > MIN_SHARPE
                    and m_b["sharpe"] > MIN_SHARPE
                    and m_all["dd"] < hold_all["dd"]
                )

                if ok and cap == 1.0 and cost == MAIN_COST:
                    passed = True

                invested = 100 * sum(1 for x in used[start:] if x > 0) / max(1, n - start)

                rows.append(
                    f"{'✅' if ok else '⚠️'} Ensemble cap {cap:.0f}x, cost {100 * cost:.2f}%: "
                    f"{pct(m_all['cagr'])}/yr · Sharpe {m_all['sharpe']:.2f} "
                    f"(early {m_a['sharpe']:.2f}, late {m_b['sharpe']:.2f}) · "
                    f"worst drop -{100 * m_all['dd']:.0f}% · invested {invested:.0f}% of days"
                )

        verdicts.append((asset, passed))

        daily_main, _ = run_ensemble(closes, 1.0, MAIN_COST)
        yearly = by_year(dates[start:], daily_main[start:], rets[start:])

        year_rows = [
            f"{year}: strategy {pct(s)} · hold {pct(h)}"
            for year, (s, h) in sorted(yearly.items())
        ]

        sections.append(
            f"🪙 <b>{asset}: ENSEMBLE (daily)</b>\n{RULE}\n"
            + "\n".join(rows)
            + f"\n\nBy year (cap 1x, cost {100 * MAIN_COST:.2f}%):\n"
            + "\n".join(year_rows)
        )

    # ---- single trades in R ------------------------------------------------
    trade_rows = []

    for asset, d in data.items():
        closes = d["closes"]
        dates = d["dates"]

        for lookback in TRADE_LOOKBACKS:
            for shorts in (False, True):
                trades = trade_system(asset, closes, dates, lookback, shorts, MAIN_COST)
                s = fb.stats(trades)

                if not s:
                    continue

                wins = [t["r"] for t in trades if t["r"] > 0]
                losses = [t["r"] for t in trades if t["r"] <= 0]
                avg_win = sum(wins) / len(wins) if wins else 0.0
                avg_loss = sum(losses) / len(losses) if losses else 0.0

                trade_rows.append(
                    f"{'🟢' if s['avg'] > 0 else '🔴'} <b>{asset} {lookback}-day "
                    f"{'long+short' if shorts else 'long only'}</b>: {s['n']} trades · "
                    f"win {100 * len(wins) / s['n']:.0f}% · avg win {avg_win:+.1f}R · "
                    f"avg loss {avg_loss:+.1f}R · expectancy {s['avg']:+.2f}R · "
                    f"PF {s['pf']:.2f}"
                )

    sections.append(
        "🎯 <b>SINGLE TRADES IN R (entry, stop, trailing stop, no target)</b>\n"
        f"Cost {100 * MAIN_COST:.2f}% per side.\n{RULE}\n" + "\n".join(trade_rows)
    )

    # ---- verdict ---------------------------------------------------------------
    notes = []

    good = [a for a, ok in verdicts if ok]
    weak = [a for a, ok in verdicts if not ok]

    if good:
        notes.append(
            "✅ The daily ensemble passed for: " + ", ".join(good)
            + " (spot, 1x, 0.25% cost). That is a real, published style of "
            "edge: lower drawdowns than holding, many small losses, a few "
            "big winners."
        )

    if weak:
        notes.append("⚠️ Did not pass: " + ", ".join(weak))

    notes.append(
        "📌 What a channel built on this looks like: a daily trend score and "
        "exposure update after the 00:00 UTC close, trailing-stop alerts, "
        "and exits. Few trades a month, so the channel stays active with "
        "updates and stop alerts, not constant entries."
    )
    notes.append(
        "⚠️ The sample has few independent trends, and these results do not "
        "include shorting costs or your exchange fees beyond the cost rows. "
        "Run privately for 4 weeks before going public."
    )

    sections.append("✅ <b>VERDICT</b>\n" + f"{RULE}\n" + "\n\n".join(notes))

    return sections


def main():
    fb.notify(
        "⏳ Crypto trend-following test started (BTC and ETH daily history). "
        "About 2 to 3 minutes."
    )

    data = {}

    for asset in ASSETS:
        print(f"Downloading {asset} daily...")

        bars = fb.load_history(asset, "1day", 1)

        if len(bars) < 900:
            fb.notify(f"⚠️ Not enough daily history for {asset}: {len(bars)} candles")
            continue

        data[asset] = {
            "closes": [b["close"] for b in bars],
            "dates": [fb.parse_bar_time(b["datetime"]) for b in bars],
        }

    if not data:
        fb.notify("❌ Trend test stopped: no asset returned history.")
        raise RuntimeError("No asset returned enough history.")

    sections = build_sections(data)

    plain = "\n\n".join(fb.strip_tags(section) for section in sections)

    print(plain)

    with open("crypto_trend_report.txt", "w") as handle:
        handle.write(plain)

    for part in fb.pack_messages(sections):
        fb.notify(part, html_mode=True)


if __name__ == "__main__":
    main()
