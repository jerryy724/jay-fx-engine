"""
JAY CRYPTO MASTER - Signal Engine v1.0

- Active swing/day trading for BTC/USD.
- Three take-profit ladder: TP1 2R, TP2 4R, TP3 6R (R = 2.0 ATR).
- Wider ATR multipliers than Gold to survive Crypto volatility without fake stop-outs.
- Rejects setups during the dead weekend hours (Saturday afternoon to Sunday morning).
"""

import time
from datetime import datetime, timezone, timedelta

# We reuse the exact same helper files from your Gold repo.
# Make sure these files exist in your repo.
from common import (
    send_photo,
    load_json,
    save_json,
    DATA_DIR,
    OPEN_TRADES_FILE,
    STATE_FILE,
    is_market_open,
)

from indicators import (
    SYMBOL,
    parse_bar_time,
    fetch_bars,
    closed_bars,
    ema_series,
    ema,
    rsi,
    atr,
    adx,
    macd_histogram,
)

from cards import make_signal_card
from admin import notify

# ============================================================
# CONFIGURATION
# ============================================================

# Change this to "ETH/USD" if you want an Ethereum bot
CRYPTO_SYMBOL = "BTC/USD" 
LABEL = "BITCOIN (BTC/USD)"

DIVIDER = "━━━━━━━━━━━━━━━"
STRATEGY_VERSION = "crypto_v1"

ENTRY_ZONE_ATR = 0.20 # Slightly wider entry buffer for crypto spreads

# Risk Management (Wider than Gold to avoid fake stop-outs)
# R (one unit of risk) = 2.0 x ATR.
SL_ATR = 2.0

# Targets in ATR multiples: 1R, 2R, 3R
TP_MULT = (2.0, 4.0, 6.0)

# Share of the position closed at each target.
TP_WEIGHTS = (0.40, 0.30, 0.30)

# Entry rules tuned for Crypto momentum
PARAMS = {
    "trend_mode": "STRUCTURE",
    "rsi_buy": 52,
    "rsi_sell": 48,
    "adx_min": 15.0, # Higher than gold to filter out crypto chop
    "momentum_min": 3,
}

# Risk Cap: Maximum 3 concurrent crypto trades
MAX_OPEN_TRADES = 3
MAX_DATA_AGE_HOURS = 1.5
HEARTBEAT_HOURS = 4

DECISION = {"code": "", "text": ""}

def note(code, text):
    DECISION["code"] = code
    DECISION["text"] = text
    print(text)

class StaleDataError(ValueError):
    pass

# ============================================================
# CRYPTO SESSION & LIQUIDITY FILTERS
# ============================================================

def killzone_tag(now):
    """Identifies high liquidity windows and blocks weekend chop."""
    h = now.hour
    day = now.weekday() # 0=Monday, 5=Saturday, 6=Sunday
    
    # Weekend Chop Filter (Saturday 14:00 UTC to Sunday 18:00 UTC)
    if (day == 5 and h >= 14) or (day == 6 and h < 18):
        return "🔴 Weekend Chop — Low Liquidity"
        
    if 13 <= h < 16: return "🟢 NY / US Open — High Volume"
    if 0 <= h < 3: return "🟢 Asian Open — Early Momentum"
    if 7 <= h < 10: return "🟡 London Overlap — Building Trend"
    return "⚪ Standard Session"

def is_high_volume_session(now):
    tag = killzone_tag(now)
    if "🔴" in tag:
        return False
    return True

# ============================================================
# MAIN CANDIDATE ANALYSIS
# ============================================================

def get_signal(now=None):
    now = now or datetime.now(timezone.utc)

    # Fetch 220 candles of 1H and 4H data
    bars_1h = closed_bars(fetch_bars("1h", 220), 1, now)
    bars_4h = closed_bars(fetch_bars("4h", 220), 4, now)

    if len(bars_1h) < 60 or len(bars_4h) < 60:
        raise ValueError("Insufficient closed candles")

    last_bar_time = parse_bar_time(bars_1h[-1]["datetime"])
    data_age_hours = (now - (last_bar_time + timedelta(hours=1))).total_seconds() / 3600
    if data_age_hours > MAX_DATA_AGE_HOURS:
        raise StaleDataError(f"Data stale ({data_age_hours:.1f}h)")

    closes_1h = [bar["close"] for bar in bars_1h]
    closes_4h = [bar["close"] for bar in bars_4h]

    price = closes_1h[-1]
    trend_price = closes_4h[-1]

    # Indicators
    ema50_4h = ema(closes_4h, 50)
    ema200_4h = ema(closes_4h, 200) if len(closes_4h) >= 200 else None
    rsi_1h = rsi(closes_1h, 14)
    atr_1h = atr(bars_1h, 14)
    adx_1h, plus_di, minus_di = adx(bars_1h, 14)
    macd_hist = macd_histogram(closes_1h)

    # 1. 4H Trend Filter
    if ema200_4h is not None and PARAMS["trend_mode"] == "STRUCTURE":
        bullish_trend = ema50_4h > ema200_4h
        bearish_trend = ema50_4h < ema200_4h
    else:
        bullish_trend = trend_price > ema50_4h
        bearish_trend = trend_price < ema50_4h

    # 2. 1H Momentum Confirmation
    need = PARAMS["momentum_min"]
    buy_votes = sum([rsi_1h >= PARAMS["rsi_buy"], macd_hist > 0, plus_di > minus_di])
    sell_votes = sum([rsi_1h <= PARAMS["rsi_sell"], macd_hist < 0, minus_di > plus_di])

    if bullish_trend and buy_votes >= need:
        direction = "BUY"
    elif bearish_trend and sell_votes >= need:
        direction = "SELL"
    else:
        note("WAIT", f"Setup incomplete. Trend or momentum not aligned.")
        return None

    # 3. Volatility Filter (Crypto chop filter)
    if adx_1h < PARAMS["adx_min"]:
        note("CHOP", f"ADX {adx_1h:.1f} too low. Market is chopping sideways.")
        return None

    # 4. Session Filter (Block weekend chop)
    if not is_high_volume_session(now):
        note("WEEKEND", "Setup rejected due to weekend low liquidity.")
        return None

    # 5. Extreme Momentum Filter
    if direction == "BUY" and rsi_1h >= 75: return None
    if direction == "SELL" and rsi_1h <= 25: return None

    # Trade Levels (The Cash Register Math)
    sign = 1 if direction == "BUY" else -1
    sl = price - sign * SL_ATR * atr_1h
    tps = [price + sign * multiple * atr_1h for multiple in TP_MULT]
    
    zone_buffer = ENTRY_ZONE_ATR * atr_1h
    rr = TP_MULT[-1] / SL_ATR

    note("SIGNAL", f"{direction} setup qualified for {CRYPTO_SYMBOL}.")

    return {
        "direction": direction,
        "price": price,
        "sl": sl,
        "tps": tps,
        "zone_low": price - zone_buffer,
        "zone_high": price + zone_buffer,
        "rr": rr,
        "killzone": killzone_tag(now),
        "analysis": {
            "last_closed_1h": bars_1h[-1]["datetime"],
            "price": round(price, 2),
            "atr14_1h": round(atr_1h, 2),
            "rsi14_1h": round(rsi_1h, 1),
            "adx14_1h": round(adx_1h, 1),
        },
    }

# ============================================================
# TELEGRAM CAPTION (The Visual Output)
# ============================================================

def caption(signal, now, signal_no):
    direction = signal["direction"]
    emoji = "🟢" if direction == "BUY" else "🔴"
    
    lines = [
        "JAY CRYPTO MASTER",
        DIVIDER,
        f"{emoji} {direction} — {LABEL}",
        f"Signal #{signal_no:03d} | {signal['killzone']}",
        DIVIDER,
        "",
        f"Entry Zone: `{signal['zone_low']:.2f}` - `{signal['zone_high']:.2f}`",
        "",
    ]

    for index, target in enumerate(signal["tps"], 1):
        share = int(round(TP_WEIGHTS[index - 1] * 100))
        lines.append(f"🎯 TP{index}: `{target:.2f}`  ({share}% of position)")

    lines += [
        "",
        f"🛑 SL: `{signal['sl']:.2f}`",
        f"⚖️ Risk:Reward — 1:{signal['rr']:.1f} to TP3",
        "🛡️ Move SL to entry after TP1 hits.",
        "",
        "⚠️ Trade responsibly. Size small.",
    ]
    return "\n".join(lines)

# ============================================================
# MAIN EXECUTION
# ============================================================

def main():
    now = datetime.now(timezone.utc)
    
    # Check open trade limit
    trades = load_json(OPEN_TRADES_FILE, [])
    open_count = sum(1 for t in trades if t.get("symbol") == CRYPTO_SYMBOL)
    
    if open_count >= MAX_OPEN_TRADES:
        print(f"Max {MAX_OPEN_TRADES} trades open. Skipping scan.")
        return

    try:
        signal = get_signal(now)
    except Exception as e:
        notify(f"❌ Crypto Engine Failed: {e}")
        return

    if signal is None:
        print("No publishable candidate this run.")
        return

    signal_number = 1
    state = load_json(STATE_FILE, {})
    state["crypto_signal_count"] = state.get("crypto_signal_count", 0) + 1
    signal_number = state["crypto_signal_count"]
    save_json(STATE_FILE, state)

    # Generate Card and Send
    # Assuming make_signal_card is in your cards.py
    card_path = "/tmp/crypto_card.png"
    try:
        make_signal_card(signal["direction"], LABEL, card_path)
        send_photo(card_path, caption(signal, now, signal_number))
    except Exception as e:
        notify(f"Card generation failed, sending text only: {e}")
        # Fallback to text if PIL fails
        from common import send_text
        send_text(caption(signal, now, signal_number))

    # Save trade to tracker
    trades.append({
        "id": f"crypto-{int(now.timestamp())}",
        "signal_no": signal_number,
        "symbol": CRYPTO_SYMBOL,
        "direction": signal["direction"],
        "entry": signal["price"],
        "sl": signal["sl"],
        "tps": signal["tps"],
        "weights": list(TP_WEIGHTS),
        "tp_hit": [False] * len(TP_MULT),
        "opened_at": now.isoformat(),
    })
    save_json(OPEN_TRADES_FILE, trades)
    
    notify(f"📡 Crypto Signal #{signal_number} published: {signal['direction']} at {signal['price']:.2f}")

if __name__ == "__main__":
    main()
