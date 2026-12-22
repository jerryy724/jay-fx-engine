import os

# API Keys
TWELVEDATA_API_KEY = os.getenv("TWELVEDATA_API_KEY", "your_twelvedata_key_here")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "your_bot_token_here")
CRYPTOPANIC_TOKEN = os.getenv("CRYPTOPANIC_TOKEN", "")

# Chat IDs
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID", "your_admin_chat_id")
SIGNAL_CHAT_ID = os.getenv("SIGNAL_CHAT_ID", "your_signal_chat_id")

# API Endpoints
BINANCE_BASE_URL = "https://api.binance.com/api/v3"

# Engine Settings
MAX_DATA_AGE_HOURS = 0.25  # 15 minutes (strict but necessary for hourly signals)
