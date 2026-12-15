"""
JAY CRYPTO RADAR - Pre-Alert System

Runs every 1 to 5 minutes.
It checks if a trade is CURRENTLY forming inside the entry zone before the 1H candle closes.
If it is, it sends a "PRE-ALERT" to wake up the channel.
"""

from datetime import datetime, timezone, timedelta
from crypto_master import get_signal, CRYPTO_SYMBOL, LABEL, DIVIDER
from common import send_text, load_json, save_json, STATE_FILE

def main():
    now = datetime.now(timezone.utc)
    
    # Only allow pre-alerts near the close of the hour (e.g. XX:50 to XX:59)
    # This prevents spamming the channel with fakeouts early in the hour.
    if now.minute < 50:
        return

    state = load_json(STATE_FILE, {})
    
    # Don't spam the same pre-alert for the same hour
    last_prealert_hour = state.get(f"last_prealert_{CRYPTO_SYMBOL}")
    if last_prealert_hour == now.strftime("%Y-%m-%d-%H"):
        return

    try:
        # We run the exact same logic as the master engine
        signal = get_signal(now)
    except Exception:
        return

    if signal is None:
        return

    # If we have a signal forming, fire the pre-alert
    direction = signal["direction"]
    emoji = "🟢" if direction == "BUY" else "🔴"
    
    text = (
        f"⚠️ <b>JAY CRYPTO RADAR - PRE-ALERT</b>\n"
        f"{DIVIDER}\n"
        f"{emoji} <b>{direction} setup forming for {LABEL}</b>\n\n"
        f"The current 1-Hour candle is closing soon and momentum is aligning.\n"
        f"👀 <b>Watch the channel.</b> The official signal card with Entry, SL, and TP levels will drop in less than {60 - now.minute} minutes if the candle closes successfully.\n"
        f"{DIVIDER}\n"
        f"<i>No action needed yet. Wait for the official green/red card.</i>"
    )
    
    send_text(text)
    
    # Save state so we don't send this again for this hour
    state[f"last_prealert_{CRYPTO_SYMBOL}"] = now.strftime("%Y-%m-%d-%H")
    save_json(STATE_FILE, state)
    
    print(f"Pre-alert fired for {CRYPTO_SYMBOL}")

if __name__ == "__main__":
    main()
