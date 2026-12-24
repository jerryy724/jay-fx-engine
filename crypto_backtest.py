
"""
JAY CRYPTO TREND — HISTORICAL BACKTESTER

Strategy:
    Daily: EMA 50 / EMA 200 directional bias
    4H: EMA 50 / EMA 200 trend confirmation
    1H: EMA 20 / EMA 50 + RSI + ADX + DI + MACD

Execution:
    Signal evaluated after a completed 1H candle.
    Entry at the next 1H candle open.
    Stop loss: 1.5 ATR.
    Targets: 1R, 2R, 3R.
    Allocation: 40%, 30%, 30%.

Safety:
    - No look-ahead candle access.
    - Conservative stop-first handling for ambiguous candles.
    - One open trade per asset.
    - No global open-trade limit.
    - Maximum one new signal per hourly cycle.
    - BTC/ETH rotation with fallback.
    - Fees and slippage included.
    - Does not modify live trade state or history.

Run:
    python backtest.py

Optional:
    python backtest.py --limit 1000
"""

import argparse
import csv
import json
import math
import sys

from datetime import datetime, timezone, timedelta
from pathlib import Path

import data_client


# ============================================================
# CONFIGURATION
# ============================================================

BRAND = "JAY CRYPTO TREND"

ASSETS = ("BTC/USD", "ETH/USD")

ASSET_ORDER = ("BTC/USD", "ETH/USD")

DATA_DIR = Path("backtest_results")

TIMEFRAMES = {
    "1h": 1,
    "4h": 4,
    "1d": 24,
}

DAILY_FAST = 50
DAILY_SLOW = 200

FOUR_HOUR_FAST = 50
FOUR_HOUR_SLOW = 200

HOURLY_FAST = 20
HOURLY_SLOW = 50

RSI_PERIOD = 14
ATR_PERIOD = 14
ADX_PERIOD = 14

ADX_MIN = 14.0

RSI_BUY_MIN = 52.0
RSI_SELL_MAX = 48.0

RSI_OVERBOUGHT = 78.0
RSI_OVERSOLD = 22.0

SL_ATR = 1.5

TP_R_MULTIPLES = (1.0, 2.0, 3.0)
TP_WEIGHTS = (0.40, 0.30, 0.30)

MAX_HOLD_HOURS = 120
LIVE_GAP_ATR_MAX = 2.0

FEE_RATE = 0.0006
SLIPPAGE_RATE = 0.0002

RISK_PER_TRADE = 0.01
INITIAL_BALANCE = 10_000.0


# ============================================================
# GENERAL HELPERS
# ============================================================

def utc_datetime(value):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)

        return value.astimezone(timezone.utc)

    if isinstance(value, (int, float)):
        if value > 10_000_000_000:
            value = value / 1000

        return datetime.fromtimestamp(
            value,
            tz=timezone.utc,
        )

    text = str(value).strip()

    # Support numeric timestamps supplied as strings.
    try:
        numeric = float(text)

        if numeric > 10_000_000_000:
            numeric /= 1000

        if numeric > 1_000_000_000:
            return datetime.fromtimestamp(
                numeric,
                tz=timezone.utc,
            )
    except (ValueError, TypeError):
        pass

    if text.endswith("Z"):
        text = text[:-1] + "+00:00"

    result = datetime.fromisoformat(text)

    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)

    return result.astimezone(timezone.utc)


def bar_time(bar):
    value = (
        bar.get("datetime")
        or bar.get("timestamp")
        or bar.get("time")
        or bar.get("date")
    )

    if value is None:
        raise ValueError("Candle has no timestamp.")

    return utc_datetime(value)


def number(value):
    result = float(value)

    if not math.isfinite(result):
        raise ValueError("Non-finite market data.")

    return result


def normalize_bars(raw, interval):
    if not raw:
        raise RuntimeError(
            f"No historical {interval} candles returned."
        )

    result = []

    for bar in raw:
        try:
            candle = {
                "datetime": bar_time(bar),
                "open": number(bar["open"]),
                "high": number(bar["high"]),
                "low": number(bar["low"]),
                "close": number(bar["close"]),
                "volume": number(bar.get("volume", 0)),
            }

            if (
                candle["high"] < candle["low"]
                or candle["high"] < max(
                    candle["open"],
                    candle["close"],
                )
                or candle["low"] > min(
                    candle["open"],
                    candle["close"],
                )
            ):
                continue

            result.append(candle)

        except (ValueError, TypeError, KeyError):
            continue

    unique = {
        candle["datetime"]: candle
        for candle in result
    }

    result = sorted(
        unique.values(),
        key=lambda item: item["datetime"],
    )

    if len(result) < 10:
        raise RuntimeError(
            f"Insufficient valid {interval} candles."
        )

    return result


def fetch_history(symbol, interval, limit):
    print(
        f"Downloading {symbol} {interval} "
        f"history (up to {limit} candles)..."
    )

    raw = data_client.fetch_bars(
        symbol,
        interval=interval,
        limit=limit,
    )

    bars = normalize_bars(raw, interval)

    print(
        f"Received {len(bars)} valid {interval} candles."
    )

    return bars


# ============================================================
# INDICATORS
# ============================================================

def ema_series(values, period):
    output = [None] * len(values)

    if len(values) < period:
        return output

    multiplier = 2 / (period + 1)

    current = sum(values[:period]) / period

    output[period - 1] = current

    for index in range(period, len(values)):
        current = (
            values[index] * multiplier
            + current * (1 - multiplier)
        )

        output[index] = current

    return output


def ema(values, period):
    series = ema_series(values, period)

    return series[-1] if series else None


def rsi(values, period=14):
    if len(values) < period + 1:
        return None

    gains = []
    losses = []

    for index in range(1, len(values)):
        change = values[index] - values[index - 1]

        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    average_gain = sum(gains[:period]) / period
    average_loss = sum(losses[:period]) / period

    for index in range(period, len(gains)):
        average_gain = (
            average_gain * (period - 1)
            + gains[index]
        ) / period

        average_loss = (
            average_loss * (period - 1)
            + losses[index]
        ) / period

    if average_loss == 0:
        return 100.0

    relative_strength = average_gain / average_loss

    return 100 - (
        100 / (1 + relative_strength)
    )


def true_range_values(bars):
    ranges = []

    for index in range(1, len(bars)):
        current = bars[index]
        previous = bars[index - 1]

        ranges.append(
            max(
                current["high"] - current["low"],
                abs(
                    current["high"] - previous["close"]
                ),
                abs(
                    current["low"] - previous["close"]
                ),
            )
        )

    return ranges


def atr(bars, period=14):
    if len(bars) < period + 1:
        return None

    ranges = true_range_values(bars)

    value = sum(ranges[:period]) / period

    for current in ranges[period:]:
        value = (
            value * (period - 1) + current
        ) / period

    return value


def adx(bars, period=14):
    if len(bars) < (period * 2 + 1):
        return None

    plus_dm = []
    minus_dm = []
    true_ranges = []

    for index in range(1, len(bars)):
        current = bars[index]
        previous = bars[index - 1]

        upward = (
            current["high"] - previous["high"]
        )

        downward = (
            previous["low"] - current["low"]
        )

        plus_dm.append(
            upward
            if upward > downward and upward > 0
            else 0.0
        )

        minus_dm.append(
            downward
            if downward > upward and downward > 0
            else 0.0
        )

        true_ranges.append(
            max(
                current["high"] - current["low"],
                abs(
                    current["high"] - previous["close"]
                ),
                abs(
                    current["low"] - previous["close"]
                ),
            )
        )

    smooth_tr = sum(true_ranges[:period])
    smooth_plus = sum(plus_dm[:period])
    smooth_minus = sum(minus_dm[:period])

    dx_values = []

    for index in range(period, len(true_ranges)):
        if index > period:
            smooth_tr = (
                smooth_tr
                - smooth_tr / period
                + true_ranges[index]
            )

            smooth_plus = (
                smooth_plus
                - smooth_plus / period
                + plus_dm[index]
            )

            smooth_minus = (
                smooth_minus
                - smooth_minus / period
                + minus_dm[index]
            )

        if smooth_tr <= 0:
            continue

        plus_di = 100 * smooth_plus / smooth_tr
        minus_di = 100 * smooth_minus / smooth_tr

        denominator = plus_di + minus_di

        if denominator <= 0:
            dx_values.append(0.0)
        else:
            dx_values.append(
                100
                * abs(plus_di - minus_di)
                / denominator
            )

    if len(dx_values) < period:
        return None

    value = sum(dx_values[:period]) / period

    for current in dx_values[period:]:
        value = (
            value * (period - 1) + current
        ) / period

    if smooth_tr <= 0:
        return None

    plus_di = 100 * smooth_plus / smooth_tr
    minus_di = 100 * smooth_minus / smooth_tr

    return value, plus_di, minus_di


def macd_histogram(values):
    if len(values) < 35:
        return None

    fast = ema_series(values, 12)
    slow = ema_series(values, 26)

    macd_values = []

    for index in range(len(values)):
        if fast[index] is None or slow[index] is None:
            macd_values.append(None)
        else:
            macd_values.append(
                fast[index] - slow[index]
            )

    valid = [
        value
        for value in macd_values
        if value is not None
    ]

    signal_values = ema_series(valid, 9)

    if not signal_values or signal_values[-1] is None:
        return None

    return valid[-1] - signal_values[-1]


# ============================================================
# MULTI-TIMEFRAME ALIGNMENT
# ============================================================

def completed_before(bars, decision_time, interval):
    """
    Only include candles whose closing time is at or
    before the decision timestamp.
    """

    duration = TIMEFRAMES[interval]

    return [
        bar
        for bar in bars
        if (
            bar["datetime"]
            + timedelta(hours=duration)
        ) <= decision_time
    ]


# ============================================================
# STRATEGY ANALYSIS
# ============================================================

def analyse_setup(
    daily_bars,
    four_hour_bars,
    hourly_bars,
    decision_time,
):
    daily = completed_before(
        daily_bars,
        decision_time,
        "1d",
    )

    four_hour = completed_before(
        four_hour_bars,
        decision_time,
        "4h",
    )

    hourly = completed_before(
        hourly_bars,
        decision_time,
        "1h",
    )

    if len(daily) < DAILY_SLOW:
        return None

    if len(four_hour) < FOUR_HOUR_SLOW:
        return None

    if len(hourly) < 80:
        return None

    daily_closes = [
        bar["close"] for bar in daily
    ]

    four_hour_closes = [
        bar["close"] for bar in four_hour
    ]

    hourly_closes = [
        bar["close"] for bar in hourly
    ]

    # DAILY DIRECTIONAL BIAS

    daily_fast = ema(
        daily_closes,
        DAILY_FAST,
    )

    daily_slow = ema(
        daily_closes,
        DAILY_SLOW,
    )

    last_daily = daily_closes[-1]

    if daily_fast is None or daily_slow is None:
        return None

    if (
        last_daily > daily_slow
        and daily_fast > daily_slow
    ):
        direction = "BUY"

    elif (
        last_daily < daily_slow
        and daily_fast < daily_slow
    ):
        direction = "SELL"

    else:
        return None

    # FOUR-HOUR STRUCTURE

    fast_4h = ema(
        four_hour_closes,
        FOUR_HOUR_FAST,
    )

    slow_4h = ema(
        four_hour_closes,
        FOUR_HOUR_SLOW,
    )

    if fast_4h is None or slow_4h is None:
        return None

    close_4h = four_hour_closes[-1]

    if direction == "BUY":
        aligned_4h = (
            close_4h > slow_4h
            and fast_4h > slow_4h
        )
    else:
        aligned_4h = (
            close_4h < slow_4h
            and fast_4h < slow_4h
        )

    if not aligned_4h:
        return None

    # ONE-HOUR ENTRY STRUCTURE

    fast_1h = ema(
        hourly_closes,
        HOURLY_FAST,
    )

    slow_1h = ema(
        hourly_closes,
        HOURLY_SLOW,
    )

    if fast_1h is None or slow_1h is None:
        return None

    close_1h = hourly_closes[-1]

    rsi_value = rsi(
        hourly_closes,
        RSI_PERIOD,
    )

    atr_value = atr(
        hourly,
        ATR_PERIOD,
    )

    adx_result = adx(
        hourly,
        ADX_PERIOD,
    )

    macd_value = macd_histogram(
        hourly_closes,
    )

    if (
        rsi_value is None
        or atr_value is None
        or adx_result is None
        or macd_value is None
        or atr_value <= 0
    ):
        return None

    adx_value, plus_di, minus_di = adx_result

    if direction == "BUY":
        structure = (
            close_1h > fast_1h
            and fast_1h > slow_1h
        )

        momentum = (
            rsi_value >= RSI_BUY_MIN
            and plus_di > minus_di
            and macd_value > 0
        )

        if rsi_value >= RSI_OVERBOUGHT:
            return None

    else:
        structure = (
            close_1h < fast_1h
            and fast_1h < slow_1h
        )

        momentum = (
            rsi_value <= RSI_SELL_MAX
            and minus_di > plus_di
            and macd_value < 0
        )

        if rsi_value <= RSI_OVERSOLD:
            return None

    if not structure or not momentum:
        return None

    if adx_value < ADX_MIN:
        return None

    return {
        "direction": direction,
        "atr": atr_value,
        "adx": adx_value,
        "rsi": rsi_value,
        "last_closed_1h": hourly[-1]["datetime"],
    }


# ============================================================
# EXECUTION SIMULATION
# ============================================================

def adverse_entry(price, direction):
    if direction == "BUY":
        return price * (1 + SLIPPAGE_RATE)

    return price * (1 - SLIPPAGE_RATE)


def adverse_exit(price, direction):
    if direction == "BUY":
        return price * (1 - SLIPPAGE_RATE)

    return price * (1 + SLIPPAGE_RATE)


def net_r_for_exit(
    entry,
    exit_price,
    direction,
    initial_risk,
):
    """
    Calculate net R for a fraction of the original position.

    Entry and exit fees are charged proportionally to
    the fraction being closed.
    """

    sign = 1 if direction == "BUY" else -1

    gross_r = (
        sign * (exit_price - entry)
        / initial_risk
    )

    fee_r = (
        FEE_RATE
        * (entry + exit_price)
        / initial_risk
    )

    return gross_r - fee_r


def create_trade(
    symbol,
    setup,
    next_bar,
    signal_time,
):
    direction = setup["direction"]

    raw_entry = next_bar["open"]

    entry = adverse_entry(
        raw_entry,
        direction,
    )

    risk_distance = SL_ATR * setup["atr"]

    if risk_distance <= 0:
        return None

    sign = 1 if direction == "BUY" else -1

    stop = entry - sign * risk_distance

    targets = [
        entry + (
            sign * multiple * risk_distance
        )
        for multiple in TP_R_MULTIPLES
    ]

    return {
        "symbol": symbol,
        "direction": direction,
        "signal_time": signal_time.isoformat(),
        "entry_time": next_bar["datetime"].isoformat(),
        "entry": entry,
        "stop": stop,
        "initial_risk": risk_distance,
        "targets": targets,
        "tp_hit": [False, False, False],
        "remaining": 1.0,
        "realized_r": 0.0,
        "adx": setup["adx"],
        "rsi": setup["rsi"],
        "status": "OPEN",
    }


def close_position(
    trade,
    raw_exit,
    exit_time,
    reason,
):
    direction = trade["direction"]

    exit_price = adverse_exit(
        raw_exit,
        direction,
    )

    remaining = trade["remaining"]

    if remaining > 0:
        trade["realized_r"] += (
            remaining
            * net_r_for_exit(
                trade["entry"],
                exit_price,
                direction,
                trade["initial_risk"],
            )
        )

    trade["remaining"] = 0.0
    trade["status"] = "CLOSED"
    trade["exit_time"] = exit_time.isoformat()
    trade["exit_price"] = exit_price
    trade["exit_reason"] = reason

    return trade


def stop_execution_price(trade, candle):
    """
    If a candle opens beyond the stop, use its opening
    price rather than pretending the stop filled at a
    better price.
    """

    stop = trade["stop"]

    if trade["direction"] == "BUY":
        if candle["open"] < stop:
            return candle["open"]

    else:
        if candle["open"] > stop:
            return candle["open"]

    return stop


def process_trade_candle(trade, candle):
    """
    Conservative intrabar execution.

    If a stop and target are both touched, the stop
    is assumed to have occurred first.

    Partial target profits are accounted for separately.
    """

    direction = trade["direction"]
    stop = trade["stop"]

    if direction == "BUY":
        stop_hit = candle["low"] <= stop
    else:
        stop_hit = candle["high"] >= stop

    targets_hit = []

    for index, target in enumerate(trade["targets"]):
        if trade["tp_hit"][index]:
            continue

        if direction == "BUY":
            reached = candle["high"] >= target
        else:
            reached = candle["low"] <= target

        targets_hit.append(
            (index, target, reached)
        )

    any_target_hit = any(
        item[2] for item in targets_hit
    )

    # STOP FIRST WHEN THE ORDER IS AMBIGUOUS.

    if stop_hit and any_target_hit:
        close_position(
            trade,
            stop_execution_price(trade, candle),
            candle["datetime"] + timedelta(hours=1),
            "STOP_FIRST_AMBIGUOUS_CANDLE",
        )

        return True

    if stop_hit:
        close_position(
            trade,
            stop_execution_price(trade, candle),
            candle["datetime"] + timedelta(hours=1),
            "STOP_LOSS",
        )

        return True

    # PROCESS TARGETS IN ORDER.

    for index, target, reached in targets_hit:
        if not reached:
            break

        if trade["tp_hit"][index]:
            continue

        trade["tp_hit"][index] = True

        weight = TP_WEIGHTS[index]

        trade["realized_r"] += (
            weight
            * net_r_for_exit(
                trade["entry"],
                target,
                direction,
                trade["initial_risk"],
            )
        )

        trade["remaining"] = max(
            0.0,
            trade["remaining"] - weight,
        )

        # Move stop to breakeven after TP1 and TP2.
        if index in (0, 1):
            trade["stop"] = trade["entry"]

        # TP3 closes the remaining position.
        if index == 2:
            trade["status"] = "CLOSED"
            trade["exit_time"] = (
                candle["datetime"]
                + timedelta(hours=1)
            ).isoformat()
            trade["exit_price"] = target
            trade["exit_reason"] = "TP3"
            trade["remaining"] = 0.0

            return True

    if trade["remaining"] > 0:
        # If breakeven was activated during this candle
        # and price also returned to entry, conservatively
        # close the remaining position at breakeven.
        breakeven = trade["entry"]

        if direction == "BUY":
            breakeven_touched = (
                candle["low"] <= breakeven
            )
        else:
            breakeven_touched = (
                candle["high"] >= breakeven
            )

        if (
            any(trade["tp_hit"])
            and breakeven_touched
        ):
            close_position(
                trade,
                breakeven,
                candle["datetime"] + timedelta(hours=1),
                "BREAKEVEN_AFTER_PARTIAL_TP",
            )

            return True

    return trade["status"] != "OPEN"


# ============================================================
# PERFORMANCE METRICS
# ============================================================

def calculate_metrics(trades):
    results = [
        float(trade["realized_r"])
        for trade in trades
    ]

    wins = [
        value for value in results
        if value > 0
    ]

    losses = [
        value for value in results
        if value < 0
    ]

    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))

    if gross_loss > 0:
        profit_factor = gross_profit / gross_loss
    elif gross_profit > 0:
        profit_factor = None
    else:
        profit_factor = 0.0

    equity = INITIAL_BALANCE
    peak = equity
    max_drawdown = 0.0

    ordered = sorted(
        trades,
        key=lambda trade: trade.get(
            "exit_time",
            trade["entry_time"],
        ),
    )

    for trade in ordered:
        result = float(trade["realized_r"])

        equity += (
            equity
            * RISK_PER_TRADE
            * result
        )

        peak = max(peak, equity)

        if peak > 0:
            drawdown = (
                (peak - equity) / peak
            ) * 100

            max_drawdown = max(
                max_drawdown,
                drawdown,
            )

    count = len(results)

    return {
        "total_trades": count,
        "winning_trades": len(wins),
        "losing_trades": len(losses),
        "breakeven_trades": (
            count - len(wins) - len(losses)
        ),
        "win_rate": (
            len(wins) / count * 100
            if count else 0.0
        ),
        "profit_factor": profit_factor,
        "gross_profit_r": gross_profit,
        "gross_loss_r": gross_loss,
        "net_r": sum(results),
        "average_r": (
            sum(results) / count
            if count else 0.0
        ),
        "max_drawdown_percent": max_drawdown,
        "initial_balance": INITIAL_BALANCE,
        "final_balance": equity,
        "net_return_percent": (
            (equity / INITIAL_BALANCE) - 1
        ) * 100,
    }


def asset_metrics(trades):
    return {
        symbol: calculate_metrics(
            [
                trade for trade in trades
                if trade["symbol"] == symbol
            ]
        )
        for symbol in ASSETS
    }


def monthly_metrics(trades):
    groups = {}

    for trade in trades:
        month = trade["entry_time"][:7]

        groups.setdefault(month, []).append(
            trade
        )

    return {
        month: calculate_metrics(items)
        for month, items in sorted(groups.items())
    }


# ============================================================
# PORTFOLIO BACKTEST
# ============================================================

def run_portfolio_backtest(limit):
    """
    Runs BTC and ETH together.

    This is important because the strategy allows only
    one newly opened trade per hourly cycle globally.

    Existing trades on either asset are managed
    independently.
    """

    histories = {}

    for symbol in ASSETS:
        print()
        print(f"LOADING {symbol}")

        histories[symbol] = {
            "1d": fetch_history(
                symbol,
                "1d",
                limit,
            ),
            "4h": fetch_history(
                symbol,
                "4h",
                limit,
            ),
            "1h": fetch_history(
                symbol,
                "1h",
                limit,
            ),
        }

    hourly_maps = {}
    all_times = set()

    for symbol in ASSETS:
        hourly = histories[symbol]["1h"]

        hourly_maps[symbol] = {
            bar["datetime"]: index
            for index, bar in enumerate(hourly)
        }

        all_times.update(
            bar["datetime"]
            for bar in hourly
        )

    timeline = sorted(all_times)

    active_trades = {}
    completed_trades = []

    rotation_index = 0
    last_signal_hour = None

    print()
    print("=" * 58)
    print("STARTING COMBINED BTC / ETH BACKTEST")
    print("=" * 58)

    for candle_time in timeline:
        decision_time = (
            candle_time + timedelta(hours=1)
        )

        current_candles = {}
        current_indices = {}

        # ----------------------------------------------------
        # 1. PROCESS EXISTING TRADES FIRST
        # ----------------------------------------------------

        for symbol in ASSETS:
            index = hourly_maps[symbol].get(
                candle_time
            )

            if index is None:
                continue

            hourly = histories[symbol]["1h"]

            candle = hourly[index]

            current_candles[symbol] = candle
            current_indices[symbol] = index

            trade = active_trades.get(symbol)

            if trade is None:
                continue

            # Do not process the candle containing the
            # original entry as a candle after entry.
            entry_time = utc_datetime(
                trade["entry_time"]
            )

            candle_close_time = (
                candle["datetime"]
                + timedelta(hours=1)
            )

            if candle_close_time <= entry_time:
                continue

            finished = process_trade_candle(
                trade,
                candle,
            )

            if finished:
                completed_trades.append(trade)
                del active_trades[symbol]

                print(
                    f"CLOSED {symbol} "
                    f"{trade['direction']} | "
                    f"{trade['exit_reason']} | "
                    f"{trade['realized_r']:+.2f}R"
                )

                continue

            held_hours = (
                decision_time - entry_time
            ).total_seconds() / 3600

            if held_hours >= MAX_HOLD_HOURS:
                close_position(
                    trade,
                    candle["close"],
                    candle_close_time,
                    "MAX_HOLD",
                )

                completed_trades.append(trade)
                del active_trades[symbol]

                print(
                    f"CLOSED {symbol} | "
                    f"MAX HOLD | "
                    f"{trade['realized_r']:+.2f}R"
                )

        # ----------------------------------------------------
        # 2. ENFORCE ONE SIGNAL PER HOURLY CYCLE
        # ----------------------------------------------------

        current_hour = decision_time.strftime(
            "%Y-%m-%d-%H"
        )

        if current_hour == last_signal_hour:
            continue

        # ----------------------------------------------------
        # 3. FIND VALID SETUPS ON BOTH ASSETS
        # ----------------------------------------------------

        candidates = []

        for symbol in ASSETS:
            if symbol in active_trades:
                continue

            index = current_indices.get(symbol)

            if index is None:
                continue

            hourly = histories[symbol]["1h"]

            # A following candle is required for entry.
            if index + 1 >= len(hourly):
                continue

            candle = hourly[index]
            next_bar = hourly[index + 1]

            # Do not enter across a large data gap.
            gap = (
                next_bar["datetime"]
                - candle["datetime"]
            ).total_seconds() / 3600

            if gap > 1.5 or gap <= 0:
                continue

            setup = analyse_setup(
                histories[symbol]["1d"],
                histories[symbol]["4h"],
                hourly[:index + 1],
                decision_time,
            )

            if setup is None:
                continue

            live_gap_atr = (
                abs(
                    next_bar["open"]
                    - candle["close"]
                )
                / setup["atr"]
            )

            if live_gap_atr > LIVE_GAP_ATR_MAX:
                continue

            candidates.append({
                "symbol": symbol,
                "setup": setup,
                "next_bar": next_bar,
            })

        if not candidates:
            continue

        # ----------------------------------------------------
        # 4. APPLY ROTATION PREFERENCE
        # ----------------------------------------------------

        preferred_symbol = ASSET_ORDER[
            rotation_index % len(ASSET_ORDER)
        ]

        candidates.sort(
            key=lambda item: (
                0 if item["symbol"] == preferred_symbol else 1,
                -item["setup"]["adx"],
            )
        )

        selected = candidates[0]

        symbol = selected["symbol"]

        trade = create_trade(
            symbol,
            selected["setup"],
            selected["next_bar"],
            decision_time,
        )

        if trade is None:
            continue

        # ----------------------------------------------------
        # 5. REGISTER SUCCESSFUL SIMULATED ENTRY
        # ----------------------------------------------------

        active_trades[symbol] = trade

        last_signal_hour = current_hour

        # Rotation advances only after successful entry.
        rotation_index = (
            ASSET_ORDER.index(symbol) + 1
        ) % len(ASSET_ORDER)

        print(
            f"OPENED {symbol} "
            f"{trade['direction']} | "
            f"Entry: {trade['entry']:.4f} | "
            f"Stop: {trade['stop']:.4f} | "
            f"Time: {trade['entry_time']}"
        )

    # --------------------------------------------------------
    # 6. CLOSE POSITIONS STILL OPEN AT END OF DATA
    # --------------------------------------------------------

    for symbol, trade in list(active_trades.items()):
        hourly = histories[symbol]["1h"]

        last = hourly[-1]

        close_position(
            trade,
            last["close"],
            last["datetime"] + timedelta(hours=1),
            "END_OF_DATA",
        )

        completed_trades.append(trade)

        print(
            f"CLOSED {symbol} | "
            f"END OF DATA | "
            f"{trade['realized_r']:+.2f}R"
        )

    completed_trades.sort(
        key=lambda trade: trade["entry_time"]
    )

    return completed_trades, histories


# ============================================================
# REPORT GENERATION
# ============================================================

def save_results(
    trades,
    metrics,
    per_asset,
    monthly,
    histories,
):
    DATA_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    timestamp = datetime.now(
        timezone.utc
    ).strftime("%Y%m%d_%H%M%S")

    json_path = DATA_DIR / (
        f"backtest_{timestamp}.json"
    )

    csv_path = DATA_DIR / (
        f"backtest_trades_{timestamp}.csv"
    )

    history_summary = {}

    for symbol, frames in histories.items():
        history_summary[symbol] = {}

        for interval, bars in frames.items():
            history_summary[symbol][interval] = {
                "candles": len(bars),
                "first_candle": (
                    bars[0]["datetime"].isoformat()
                ),
                "last_candle": (
                    bars[-1]["datetime"].isoformat()
                ),
            }

    report = {
        "brand": BRAND,
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "strategy": {
            "daily": "EMA 50 / EMA 200",
            "4h": "EMA 50 / EMA 200",
            "1h": (
                "EMA 20 / EMA 50, RSI, ADX, DI, MACD"
            ),
            "stop_loss": "1.5 ATR",
            "targets": ["1R", "2R", "3R"],
            "target_weights": [0.40, 0.30, 0.30],
            "maximum_hold_hours": MAX_HOLD_HOURS,
            "fee_rate_per_side": FEE_RATE,
            "slippage_per_side": SLIPPAGE_RATE,
            "risk_per_trade": RISK_PER_TRADE,
            "initial_balance": INITIAL_BALANCE,
            "maximum_new_signals_per_hour": 1,
            "rotation": list(ASSET_ORDER),
        },
        "historical_data": history_summary,
        "overall": metrics,
        "per_asset": per_asset,
        "monthly": monthly,
        "trades": trades,
    }

    with json_path.open(
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            report,
            file,
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        )

    fieldnames = [
        "symbol",
        "direction",
        "signal_time",
        "entry_time",
        "entry",
        "stop",
        "initial_risk",
        "targets",
        "tp_hit",
        "remaining",
        "realized_r",
        "adx",
        "rsi",
        "status",
        "exit_time",
        "exit_price",
        "exit_reason",
    ]

    with csv_path.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=fieldnames,
            extrasaction="ignore",
        )

        writer.writeheader()

        for trade in trades:
            row = dict(trade)

            row["targets"] = json.dumps(
                row.get("targets", [])
            )

            row["tp_hit"] = json.dumps(
                row.get("tp_hit", [])
            )

            writer.writerow(row)

    return json_path, csv_path


def print_metrics(title, metrics):
    print()
    print("=" * 58)
    print(title)
    print("=" * 58)

    print(
        f"Total trades:          "
        f"{metrics['total_trades']}"
    )

    print(
        f"Winning trades:        "
        f"{metrics['winning_trades']}"
    )

    print(
        f"Losing trades:         "
        f"{metrics['losing_trades']}"
    )

    print(
        f"Breakeven trades:      "
        f"{metrics['breakeven_trades']}"
    )

    print(
        f"Win rate:              "
        f"{metrics['win_rate']:.2f}%"
    )

    pf = metrics["profit_factor"]

    if pf is None:
        pf_text = "No losing trades"
    else:
        pf_text = f"{pf:.2f}"

    print(
        f"Profit factor:         {pf_text}"
    )

    print(
        f"Net result:            "
        f"{metrics['net_r']:+.2f}R"
    )

    print(
        f"Average result:        "
        f"{metrics['average_r']:+.3f}R"
    )

    print(
        f"Maximum drawdown:      "
        f"{metrics['max_drawdown_percent']:.2f}%"
    )

    print(
        f"Initial balance:       "
        f"${metrics['initial_balance']:,.2f}"
    )

    print(
        f"Final balance:         "
        f"${metrics['final_balance']:,.2f}"
    )

    print(
        f"Net return:            "
        f"{metrics['net_return_percent']:+.2f}%"
    )


# ============================================================
# MAIN
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description=(
            "JAY CRYPTO TREND historical backtester"
        )
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=1000,
        help=(
            "Maximum historical candles requested "
            "per asset and timeframe."
        ),
    )

    args = parser.parse_args()

    if args.limit < 300:
        parser.error(
            "Use at least 300 candles per timeframe "
            "for the EMA 200 strategy."
        )

    print()
    print("=" * 58)
    print(f"{BRAND} — HISTORICAL BACKTEST")
    print("=" * 58)

    print(
        "Strategy: Daily / 4H / 1H trend confirmation"
    )

    print(
        f"Requested candle limit: {args.limit}"
    )

    print(
        f"Assets: {', '.join(ASSETS)}"
    )

    print(
        f"Initial balance: ${INITIAL_BALANCE:,.2f}"
    )

    print(
        f"Risk per trade: {RISK_PER_TRADE * 100:.2f}%"
    )

    print(
        f"Fee per side: {FEE_RATE * 100:.3f}%"
    )

    print(
        f"Slippage per side: {SLIPPAGE_RATE * 100:.3f}%"
    )

    try:
        all_trades, histories = run_portfolio_backtest(
            args.limit
        )

    except KeyboardInterrupt:
        print()
        print("Backtest interrupted by user.")
        sys.exit(130)

    except Exception as exc:
        print()
        print(f"BACKTEST FAILED: {exc}")
        sys.exit(1)

    overall = calculate_metrics(all_trades)

    per_asset = asset_metrics(all_trades)

    monthly = monthly_metrics(all_trades)

    print_metrics(
        "OVERALL PORTFOLIO PERFORMANCE",
        overall,
    )

    for symbol, metrics in per_asset.items():
        print_metrics(
            f"{symbol} PERFORMANCE",
            metrics,
        )

    try:
        json_path, csv_path = save_results(
            all_trades,
            overall,
            per_asset,
            monthly,
            histories,
        )

    except Exception as exc:
        print()
        print(f"REPORT GENERATION FAILED: {exc}")
        sys.exit(1)

    print()
    print("=" * 58)
    print("BACKTEST REPORTS SAVED")
    print("=" * 58)

    print(f"JSON: {json_path}")
    print(f"CSV:  {csv_path}")

    print()

    if not all_trades:
        print(
            "No qualifying historical trades were found."
        )
    else:
        print(
            f"Completed historical trades: {len(all_trades)}"
        )

    print()
    print(
        "IMPORTANT: Historical performance does not "
        "guarantee future results."
    )

    print(
        "Use these results to evaluate the strategy. "
        "This file does not generate live trading signals."
    )


if __name__ == "__main__":
    main()
