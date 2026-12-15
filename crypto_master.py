"""
JAY CRYPTO MASTER - Signal Engine v1.1
- Gladiator Rule: Scans BTC & ETH, only drops the absolute strongest setup.
- News Filter: Automatically blocks trades if a macro news event causes a massive volatility spike.
- Staggered Timing: Drops the official card at XX:05.
"""

import time
from datetime import datetime, timezone, timedelta

from common import (
    send_photo,
    send_text,
    load_json,
    save_json,
    DATA_DIR,
    OPEN_TRADES_FILE,
    STATE_FILE,
)
from indicators import (
    parse_bar_time,
    fetch_bars,
    closed_bars,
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
DIVIDER = "━━━━━━━━━━━━━━━"
STRATEGY_VERSION = "crypto_v1.1"
ENTRY_ZONE_ATR = 0.20 
SL_ATR = 2.0 # Wider stops for crypto breathing room
TP_MULT = (2.0, 4.0, 6.0)
TP_WEIGHTS = (0.40, 0.30, 0.30)

PARAMS = {
    "trend_mode": "STRUCTURE",
    "rsi_buy": 52,
    "rsi_sell": 48,
    "adx_min": 15.0, 
    "momentum_min": 3,
}

MAX_OPEN_TRADES = 2 # Max 2 total crypto trades open across both assets
MAX_DATA_AGE_HOURS = 1.5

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
    h = now.hour
    day = now.weekday() 
    if (day == 5 and h >= 14) or (day == 6 and h < 18):
        return "🔴 Weekend Chop — Low Liquidity"
    if 13 <= h < 16: return "🟢 NY / US Open — High Volume"
    if 0 <= h < 3: return "🟢 Asian Open — Early Momentum"
    if 7 <= h < 10: return "🟡 London Overlap — Building Trend"
    return "⚪ Standard Session"

def is_high_volume_session(now):
    return "🔴" not in killzone_tag(now)

# ============================================================
# MAIN CANDIDATE ANALYSIS (The Engine)
# ============================================================
def get_signal(symbol, label, now=None):
    now = now or datetime.now(timezone.utc)

    bars_1h = closed_bars(fetch_bars(symbol, "1h", 220), 1, now)
    bars_4h = closed_bars(fetch_bars(symbol, "4h", 220), 4, now)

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

    ema50_4h = ema(closes_4h, 50)
    ema200_4h = ema(closes_4h, 200) if len(closes_4h) >= 200 else None
    rsi_1h = rsi(closes_1h, 14)
    atr_1h = atr(bars_1h, 14)
    adx_1h, plus_di, minus_di = adx(bars_1h, 14)
    macd_hist = macd_histogram(closes_1h)

    # 1. NEWS MARKET VOLATILITY FILTER (The Automated News Protector)
    # Calculates the average ATR of the last 50 closed candles.
    if len(bars_1h) >= 64:
        historical_atrs = [atr(bars_1h[i:i+15], 14) for i in range(len(bars_1h)-50, len(bars_1h)-14)]
        avg_atr = sum(historical_atrs) / len(historical_atrs) if historical_atrs else atr_1h
        # If current candle is 2.5x larger than normal, a major news event just dropped.
        if atr_1h > (avg_atr * 2.5):
            note("NEWS_SPIKE", f"Massive volatility spike detected ({symbol}). News event. Skipping to avoid slippage.")
            return None

    # 2. 4H Trend Filter
    if ema200_4h is not None and PARAMS["trend_mode"] == "STRUCTURE":
        bullish_trend = ema50_4h > ema200_4h
        bearish_trend = ema50_4h < ema200_4h
    else:
        bullish_trend = trend_price > ema50_4h
        bearish_trend = trend_price < ema50_4h

    # 3. 1H Momentum Confirmation
    need = PARAMS["momentum_min"]
    buy_votes = sum([rsi_1h >= PARAMS["rsi_buy"], macd_hist > 0, plus_di > minus_di])
    sell_votes = sum([rsi_1h <= PARAMS["rsi_sell"], macd_hist < 0, minus_di > plus_di])

    if bullish_trend and buy_votes >= need: direction = "BUY"
    elif bearish_trend and sell_votes >= need: direction = "SELL"
    else:
        note("WAIT", f"{symbol}: Setup incomplete. Trend or momentum not aligned.")
        return None

    # 4. Chop Filter
    if adx_1h < PARAMS["adx_min"]:
        note("CHOP", f"{symbol}: ADX {adx_1h:.1f} too low. Market is chopping sideways.")
        return None

    # 5. Session Filter
    if not is_high_volume_session(now):
        note("WEEKEND", f"{symbol}: Setup rejected due to weekend low liquidity.")
        return None

    # 6. Extreme Momentum Filter
    if direction == "BUY" and rsi_1h >= 75: return None
    if direction == "SELL" and rsi_1h <= 25: return None

    # Trade Levels
    sign = 1 if direction == "BUY" else -1
    sl = price - sign * SL_ATR * atr_1h
    tps = [price + sign * multiple * atr_1h for multiple in TP_MULT]
    zone_buffer = ENTRY_ZONE_ATR * atr_1h
    rr = TP_MULT[-1] / SL_ATR

    note("SIGNAL", f"{direction} setup qualified for {symbol}.")

    return {
        "symbol": symbol,
        "label": label,
        "direction": direction,
        "price": price,
        "sl": sl,
        "tps": tps,
        "zone_low": price - zone_buffer,
        "zone_high": price + zone_buffer,
        "rr": rr,
        "killzone": killzone_tag(now),
        "adx_strength": adx_1h,
        "analysis": {
            "last_closed_1h": bars_1h[-1]["datetime"],
            "price": round(price, 2),
            "atr14_1h": round(atr_1h, 2),
            "rsi14_1h": round(rsi_1h, 1),
            "adx14_1h": round(adx_1h, 1),
        },
    }

# ============================================================
# TELEGRAM CAPTION
# ============================================================
def caption(signal, now, signal_no):
    direction = signal["direction"]
    emoji = "🟢" if direction == "BUY" else "🔴"
    lines = [
        "JAY CRYPTO MASTER",
        DIVIDER,
        f"{emoji} {direction} — {signal['label']}",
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
# MAIN EXECUTION (The Gladiator Arena)
# ============================================================
def main():
    now = datetime.now(timezone.utc)
    
    trades = load_json(OPEN_TRADES_FILE, [])
    open_count = sum(1 for t in trades if t.get("symbol") in ["BTC/USD", "ETH/USD"])
    
    if open_count >= MAX_OPEN_TRADES:
        print(f"Max {MAX_OPEN_TRADES} crypto trades open. Skipping scan.")
        return

    ASSETS_TO_SCAN = [
        {"symbol": "BTC/USD", "label": "BITCOIN (BTC/USD)"},
        {"symbol": "ETH/USD", "label": "ETHEREUM (ETH/USD)"}
    ]
    
    candidates = []
    
    for asset in ASSETS_TO_SCAN:
        if any(t.get("symbol") == asset["symbol"] for t in trades):
            print(f"{asset['symbol']} already has an open trade. Skipping.")
            continue

        try:
            signal = get_signal(asset["symbol"], asset["label"], now)
            if signal:
                candidates.append(signal)
                print(f"✅ {asset['symbol']} has a valid setup! ADX: {signal['adx_strength']:.1f}")
            else:
                print(f"❌ {asset['symbol']} setup invalid. Skipping.")
        except Exception as e:
            print(f"Engine failed for {asset['symbol']}: {e}")

    if not candidates:
        print("No publishable candidates for BTC or ETH this hour.")
        return

    # Sort candidates by ADX (Trend Strength) descending. Pick the strongest.
    candidates.sort(key=lambda x: x["adx_strength"], reverse=True)
    winner = candidates[0]
    print(f"🏆 WINNER: {winner['symbol']} (Strongest Momentum)")

    signal_number = 1
    state = load_json(STATE_FILE, {})
    state["crypto_signal_count"] = state.get("crypto_signal_count", 0) + 1
    signal_number = state["crypto_signal_count"]
    save_json(STATE_FILE, state)

    card_path = f"/tmp/{winner['symbol'].replace('/', '_')}_card.png"
    try:
        make_signal_card(winner["direction"], winner["label"], card_path)
        send_photo(card_path, caption(winner, now, signal_number))
    except Exception as e:
        notify(f"Card generation failed, sending text only: {e}")
        send_text(caption(winner, now, signal_number))

    trades.append({
        "id": f"crypto-{int(now.timestamp())}",
        "signal_no": signal_number,
        "symbol": winner["symbol"],
        "direction": winner["direction"],
        "entry": winner["price"],
        "sl": winner["sl"],
        "tps": winner["tps"],
        "weights": list(TP_WEIGHTS),
        "tp_hit": [False] * len(TP_MULT),
        "opened_at": now.isoformat(),
    })
    save_json(OPEN_TRADES_FILE, trades)
    
    notify(f"📡 Crypto Signal #{signal_number} published: {winner['direction']} {winner['symbol']} at {winner['price']:.2f}")

if __name__ == "__main__":
    main()
