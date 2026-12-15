"""
JAY CRYPTO TRACKER - Trade Management System

Runs every 15 minutes via external cron.
Checks live BTC/USD price against open trades.
Fires Telegram updates when TP1, TP2, TP3, or Stop Loss is hit.
Automatically moves Stop Loss to Entry after TP1 hits.
"""

from datetime import datetime, timezone
from common import (
    send_text,
    load_json,
    save_json,
    DATA_DIR,
    OPEN_TRADES_FILE,
)
from indicators import fetch_price # Assuming you have a simple price fetcher in indicators.py
from admin import notify

CRYPTO_SYMBOL = "BTC/USD"
LABEL = "BITCOIN (BTC/USD)"
DIVIDER = "━━━━━━━━━━━━━━━"

def get_live_price():
    """Fetches current BTC/USD price from 12data."""
    try:
        # Use your existing data client or a direct API call here
        # If your indicators.py has a fetch_price function, use it.
        # Otherwise, implement the 12data /price endpoint call here.
        return fetch_price(CRYPTO_SYMBOL) 
    except Exception as e:
        print(f"Failed to fetch live price: {e}")
        return None

def send_update(message):
    """Sends the trade update to the Telegram channel."""
    send_text(message)

def main():
    trades = load_json(OPEN_TRADES_FILE, [])
    if not trades:
        print("No open crypto trades to track.")
        return

    live_price = get_live_price()
    if live_price is None:
        return

    active_trades = []
    updated = False

    for trade in trades:
        # Only process crypto trades
        if trade.get("symbol") != CRYPTO_SYMBOL:
            active_trades.append(trade)
            continue

        direction = trade["direction"]
        entry = trade["entry"]
        sl = trade["sl"]
        tps = trade["tps"] # [TP1, TP2, TP3]
        tp_hit = trade.get("tp_hit", [False, False, False])
        signal_no = trade.get("signal_no", 0)
        
        trade_status = "OPEN"

        # 1. CHECK STOP LOSS
        # If BUY: SL is hit if price <= sl. If SELL: SL is hit if price >= sl
        sl_hit = (direction == "BUY" and live_price <= sl) or (direction == "SELL" and live_price >= sl)
        
        if sl_hit:
            pnl = "Breakeven" if sl == entry else "Loss"
            msg = (
                f"🛑 <b>STOP LOSS HIT</b> | {LABEL}\n{DIVIDER}\n"
                f"Signal #{signal_no:03d} closed at <b>${live_price:,.2f}</b>.\n"
                f"Result: {pnl}. Capital protected. 🛡️"
            )
            send_update(msg)
            trade_status = "CLOSED"
            updated = True

        # 2. CHECK TAKE PROFITS (Ladder)
        else:
            for i, tp in enumerate(tps):
                if not tp_hit[i]:
                    # Check if TP is hit
                    tp_reached = (direction == "BUY" and live_price >= tp) or (direction == "SELL" and live_price <= tp)
                    
                    if tp_reached:
                        tp_hit[i] = True
                        updated = True
                        
                        share = trade["weights"][i] * 100
                        
                        if i == 0: # TP1 Hit
                            msg = (
                                f"🎯 <b>TAKE PROFIT 1 HIT</b> | {LABEL}\n{DIVIDER}\n"
                                f"Signal #{signal_no:03d} reached <b>${tp:,.2f}</b>.\n\n"
                                f"✅ Close <b>{share:.0f}%</b> of your position.\n"
                                f"🛡️ <b>Move Stop Loss to Entry (${entry:,.2f})</b>. This is now a risk-free trade."
                            )
                            # Move SL to Entry for remaining position
                            trade["sl"] = entry 
                            
                        elif i == 1: # TP2 Hit
                            msg = (
                                f"🎯 <b>TAKE PROFIT 2 HIT</b> | {LABEL}\n{DIVIDER}\n"
                                f"Signal #{signal_no:03d} reached <b>${tp:,.2f}</b>.\n\n"
                                f"✅ Close <b>{share:.0f}%</b> of your position.\n"
                                f"Let the final 30% run to TP3."
                            )
                            
                        else: # TP3 Hit (Final Target)
                            msg = (
                                f"🎯 <b>TAKE PROFIT 3 HIT (FINAL)</b> | {LABEL}\n{DIVIDER}\n"
                                f"Signal #{signal_no:03d} reached <b>${tp:,.2f}</b>.\n\n"
                                f"✅ Close the remaining <b>{share:.0f}%</b>.\n"
                                f"Trade fully closed. Excellent execution. 🏆"
                            )
                            trade_status = "CLOSED"
                            
                        send_update(msg)
                        break # Only process one TP per 15-min cycle to avoid spam

        # Save trade state
        trade["tp_hit"] = tp_hit
        
        if trade_status == "OPEN":
            active_trades.append(trade)

    if updated:
        save_json(OPEN_TRADES_FILE, active_trades)
        print(f"Tracker updated. {len(active_trades)} crypto trades still open.")
    else:
        print(f"No TPs or SLs hit. {len(active_trades)} crypto trades still open.")

if __name__ == "__main__":
    main()
