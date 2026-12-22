"""
Crypto Hourly Engine for JAY FX Engine
Scans BTC and ETH on 1H and 4H timeframes for high-probability trend setups.
"""
import time
import math
from data_client import get_klines
from indicators import calculate_ema, calculate_rsi, calculate_atr, calculate_adx
from config import ADMIN_CHAT_ID, SIGNAL_CHAT_ID, MAX_DATA_AGE_HOURS
from prealerts import get_prealert_message
import requests

# --- PROFESSIONAL TRADING PARAMETERS (Relaxed for Real-World Crypto) ---
RSI_BUY = 55.0       # Moved from 51.0 to avoid noise
RSI_SELL = 45.0      # Moved from 49.0 to avoid noise
ADX_MIN = 12.0       # Moved from 16.0 (1H ADX is naturally lower)
ATR_SL_MULTIPLIER = 1.5
LIVE_GAP_ATR_MAX = 1.5  # Moved from 0.75 to allow normal volatility spikes

def send_telegram_message(chat_id, text):
    """Helper to send messages to Telegram"""
    url = f"https://api.telegram.org/bot{requests.utils.quote('TELEGRAM_BOT_TOKEN')}/sendMessage" # Replace with actual token logic from config
    # Note: Ensure you import TELEGRAM_BOT_TOKEN from config properly
    from config import TELEGRAM_BOT_TOKEN
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    try:
        requests.post(url, json=payload, timeout=5)
    except Exception as e:
        print(f"Telegram send failed: {e}")

def analyse_asset(pair: str, state: dict):
    """Analyzes a single crypto asset for a valid setup"""
    print(f"🔍 Analyzing {pair}...")
    
    # 1. Fetch Data
    data_1h = get_klines(pair, "1h", limit=50)
    data_4h = get_klines(pair, "4h", limit=100)
    
    if not data_1h or not data_4h:
        print(f"❌ {pair}: Failed to fetch data.")
        return None
        
    closes_1h = data_1h["closes"]
    highs_1h = data_1h["highs"]
    lows_1h = data_1h["lows"]
    timestamps_1h = data_1h["timestamps"]
    
    closes_4h = data_4h["closes"]
    highs_4h = data_4h["highs"]
    lows_4h = data_4h["lows"]

    # 2. Data Freshness Check
    current_time = int(time.time())
    last_candle_time = timestamps_1h[-1]
    age_hours = (current_time - last_candle_time) / 3600
    
    if age_hours > MAX_DATA_AGE_HOURS:
        print(f"⚠️ {pair}: Data too old ({age_hours:.2f}h). Aborting.")
        return None

    # 3. Calculate Indicators
    ema50_4h = calculate_ema(closes_4h, 50)[-1]
    ema200_4h = calculate_ema(closes_4h, 200)[-1]
    
    rsi_1h = calculate_rsi(closes_1h, 14)[-1]
    atr_1h = calculate_atr(highs_1h, lows_1h, closes_1h, 14)[-1]
    adx_1h = calculate_adx(highs_1h, lows_1h, closes_1h, 14)[-1]

    # 4. FIX: Relaxed 4H Trend Filter (Allows healthy pullbacks to EMA50)
    bullish_trend = (closes_4h[-1] > ema200_4h) and (ema50_4h > ema200_4h)
    bearish_trend = (closes_4h[-1] < ema200_4h) and (ema50_4h < ema200_4h)

    if not bullish_trend and not bearish_trend:
        print(f"⏸️ {pair}: No clear 4H trend. Aborting.")
        return None

    # 5. FIX: Relaxed ADX Filter
    if adx_1h < ADX_MIN:
        print(f"⏸️ {pair}: ADX too low ({adx_1h:.1f} < {ADX_MIN}). Aborting.")
        return None

    # 6. Determine Signal Direction
    signal_type = None
    if bullish_trend and rsi_1h > RSI_BUY and rsi_1h < 72.0: # FIX: Allow strong trends (RSI < 72)
        signal_type = "BUY"
    elif bearish_trend and rsi_1h < RSI_SELL and rsi_1h > 28.0:
        signal_type = "SELL"
        
    if not signal_type:
        print(f"⏸️ {pair}: RSI conditions not met (RSI: {rsi_1h:.1f}). Aborting.")
        return None

    # 7. FIX: Relaxed Live Price Gap Check
    # Fetch current live price to ensure we aren't chasing a massive spike
    try:
        from data_client import fetch_binance_klines
        live_data = fetch_binance_klines(pair, "1m", limit=1)
        if live_data:
            live_price = live_data["closes"][-1]
            last_close = closes_1h[-1]
            gap = abs(live_price - last_close)
            live_gap_atr = gap / atr_1h if atr_1h > 0 else 0
            
            if live_gap_atr > LIVE_GAP_ATR_MAX:
                print(f"⚠️ {pair}: Live price moved {live_gap_atr:.2f} ATR from close. Waiting for stabilization.")
                return None
    except Exception as e:
        print(f"⚠️ {pair}: Could not verify live price gap. Proceeding with caution.")

    # 8. Calculate Entry, SL, and TP
    current_price = closes_1h[-1] # Use last closed 1H candle as baseline
    
    if signal_type == "BUY":
        sl_price = current_price - (ATR_SL_MULTIPLIER * atr_1h)
        tp1_price = current_price + (ATR_SL_MULTIPLIER * atr_1h) # 1:1 RR for TP1
        tp2_price = current_price + (2.5 * atr_1h)
        tp3_price = current_price + (4.0 * atr_1h)
    else:
        sl_price = current_price + (ATR_SL_MULTIPLIER * atr_1h)
        tp1_price = current_price - (ATR_SL_MULTIPLIER * atr_1h)
        tp2_price = current_price - (2.5 * atr_1h)
        tp3_price = current_price - (4.0 * atr_1h)

    return {
        "pair": pair,
        "type": signal_type,
        "entry": current_price,
        "sl": sl_price,
        "tp1": tp1_price,
        "tp2": tp2_price,
        "tp3": tp3_price,
        "rsi": rsi_1h,
        "adx": adx_1h,
        "atr": atr_1h
    }

def job_signal(state: dict):
    """Main job executed at minute 5-12 of every hour"""
    print("🚀 Starting Crypto Hourly Signal Scan...")
    pairs_to_scan = ["BTC/USD", "ETH/USD"]
    valid_setups = []
    
    for pair in pairs_to_scan:
        # FIX: Decouple pre-alert dependency. Scan regardless of pre-alert status.
        key = pair.replace("/", "")
        prealert = state["prealerts"].get(key, {})
        if not prealert.get("sent"):
            print(f"⚠️ WARNING: No pre-alert was sent for {pair}, but proceeding with final scan.")
        
        setup = analyse_asset(pair, state)
        if setup:
            valid_setups.append(setup)
            
    if not valid_setups:
        print("✅ Scan complete. No high-probability setups found. Capital preserved.")
        return

    # Gladiator Rule: Pick the setup with the highest ADX (strongest trend)
    best_setup = max(valid_setups, key=lambda x: x["adx"])
    
    # Format Signal Message
    emoji = "🟢" if best_setup["type"] == "BUY" else "🔴"
    direction = "LONG" if best_setup["type"] == "BUY" else "SHORT"
    
    message = f"""
👑 <b>JAY CRYPTO TREND | OFFICIAL SIGNAL</b> 👑

{emoji} <b>Pair:</b> {best_setup["pair"]}
{emoji} <b>Direction:</b> {direction}
💰 <b>Entry:</b> {best_setup["entry"]:.2f}

🛡️ <b>Stop Loss:</b> {best_setup["sl"]:.2f}

🎯 <b>Take Profits:</b>
   TP1: {best_setup["tp1"]:.2f} (Close 40%, Move SL to Entry)
   TP2: {best_setup["tp2"]:.2f} (Close 30%)
   TP3: {best_setup["tp3"]:.2f} (Close 30%, Let it run)

📊 <b>Market Context:</b>
   • RSI (1H): {best_setup["rsi"]:.1f}
   • ADX (1H): {best_setup["adx"]:.1f} (Trend Strength)
   • ATR (1H): {best_setup["atr"]:.2f}

⚠️ <i>Risk Management: Never risk more than 1-2% of your capital on a single trade. Trade only with money you can afford to lose.</i>

#JAYEMPIRE #CryptoSignals #{best_setup["pair"].replace("/", "")}
"""
    
    # Send to Signal Channel
    send_telegram_message(SIGNAL_CHAT_ID, message)
    print(f"✅ Signal sent for {best_setup["pair"]}")
    
    # Notify Admin
    send_telegram_message(ADMIN_CHAT_ID, f"✅ Signal Executed: {best_setup["pair"]} {best_setup["type"]} @ {best_setup["entry"]:.2f}")
