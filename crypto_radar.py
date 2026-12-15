"""
JAY CRYPTO RADAR - Pre-Alert System
Runs at XX:00. Checks the just-closed 1H candle.
If a setup is valid, it alerts the channel that the official card drops in 5 minutes.
"""

from datetime import datetime, timezone
from crypto_master import get_signal, DIVIDER
from common import send_text, load_json, save_json, STATE_FILE

def main():
    now = datetime.now(timezone.utc)
    
    # Safety window: Only allow pre-alerts in the first 4 minutes of the hour.
    # The Master Engine takes over at XX:05.
    if now.minute > 4:
        return

    state = load_json(STATE_FILE, {})
    last_prealert_hour = state.get("last_crypto_prealert_hour")
    
    # Prevent spamming if the cron job runs multiple times in the same hour
    if last_prealert_hour == now.strftime("%Y-%m-%d-%H"):
        return

    ASSETS_TO_SCAN = [
        {"symbol": "BTC/USD", "label": "BITCOIN (BTC/USD)"},
        {"symbol": "ETH/USD", "label": "ETHEREUM (ETH/USD)"}
    ]
    
    candidates = []
    for asset in ASSETS_TO_SCAN:
        try:
            signal = get_signal(asset["symbol"], asset["label"], now)
            if signal:
                candidates.append(signal)
        except Exception:
            continue

    if not candidates:
        print("No pre-alert setups found at the top of the hour.")
        return

    # Pick the strongest setup to tease
    candidates.sort(key=lambda x: x["adx_strength"], reverse=True)
    winner = candidates[0]
    
    direction = winner["direction"]
    emoji = "🟢" if direction == "BUY" else "🔴"
    
    text = (
        f"⚠️ <b>JAY CRYPTO RADAR - PRE-ALERT</b>\n"
        f"{DIVIDER}\n"
        f"{emoji} <b>{direction} setup confirmed for {winner['label']}</b>\n\n"
        f"The 1-Hour candle has officially closed and momentum is aligned.\n"
        f"👀 <b>Watch the channel.</b> The official signal card with Entry, SL, and TP levels will drop in less than <b>5 minutes</b>.\n"
        f"{DIVIDER}\n"
        f"<i>Prepare your risk management. Wait for the official green/red card.</i>"
    )
    
    send_text(text)
    
    state["last_crypto_prealert_hour"] = now.strftime("%Y-%m-%d-%H")
    save_json(STATE_FILE, state)
    print(f"Pre-alert fired for {winner['symbol']}")

if __name__ == "__main__":
    main()
