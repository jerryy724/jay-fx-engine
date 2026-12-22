"""
JAY NEWS ENGINE (Smart Gatekeeper Edition)
Functions:
1. is_market_safe(): Returns False if high-impact negative news is detected.
2. send_news_alert(): Sends a stylish alert card matching JAY CRYPTO TREND branding.
3. fetch_headlines(): Uses CryptoPanic API for real-time data.
"""
import os
import requests
import html
import io
from datetime import datetime, timedelta, timezone

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception:
    Image = ImageDraw = ImageFont = None

# Configuration
CRYPTOPANIC_TOKEN = os.getenv("CRYPTOPANIC_TOKEN", "")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
CHANNEL_ID = os.getenv("CRYPTO_CHANNEL_ID") or os.getenv("VIP_CHAT_ID") or os.getenv("CHAT_ID")
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID", "")
BRAND = "JAY CRYPTO TREND"

# Keywords that trigger a "STOP TRADING" alert
HIGH_IMPACT_KEYWORDS = [
    "crash", "hack", "ban", "sec", "lawsuit", "collapse", "emergency", 
    "regulation", "fraud", "delist", "shutdown", "attack", "exploit",
    "fed", "cpi", "inflation", "rate hike", "war", "sanction", "bankrupt"
]

def fetch_high_impact_news():
    """Fetches recent hot news from CryptoPanic and checks for dangerous keywords."""
    if not CRYPTOPANIC_TOKEN:
        return None  # No token = assume safe (fallback)
    
    try:
        url = "https://cryptopanic.com/api/v1/posts/"
        params = {
            "auth_token": CRYPTOPANIC_TOKEN,
            "filter": "hot",
            "currencies": "BTC,ETH",
            "kind": "news"
        }
        resp = requests.get(url, params=params, timeout=10)
        if resp.status_code == 200:
            data = resp.json().get('results', [])
            cutoff_time = datetime.now(timezone.utc) - timedelta(hours=4)
            
            for post in data:
                published_at = datetime.fromisoformat(post['published_at'].replace('Z', '+00:00'))
                if published_at > cutoff_time:
                    title = post['title'].lower()
                    source = post['source']['title'] if post.get('source') else "Unknown"
                    
                    # Check for dangerous keywords
                    if any(word in title for word in HIGH_IMPACT_KEYWORDS):
                        return {
                            "title": post['title'],
                            "source": source,
                            "url": post['url'],
                            "time": published_at.strftime("%H:%M UTC"),
                            "sentiment": "NEGATIVE"
                        }
            return None # No bad news found
    except Exception as e:
        print(f"⚠️ News fetch error: {e}")
        return None
    return None

def is_market_safe():
    """
    Main entry point for crypto_hourly_engine.
    Returns True if safe to trade.
    Returns False and sends an alert if dangerous news is found.
    """
    news = fetch_high_impact_news()
    
    if news:
        # Dangerous news found -> Send Alert & Block Trading
        send_news_alert(news)
        return False
    
    return True

def create_news_card(headline, source, sentiment="NEGATIVE"):
    """Generates a stylish News Alert Card matching the Signal Card design."""
    if Image is None:
        return None
    
    width, height = 1200, 675
    # Dark Blue Background (Matches Signal Card)
    image = Image.new("RGB", (width, height), "#07172B")
    draw = ImageDraw.Draw(image)

    def load_font(size, bold=False):
        candidates = (
            ["DejaVuSerif-Bold.ttf", "LiberationSerif-Bold.ttf"]
            if bold else ["DejaVuSerif.ttf", "LiberationSerif-Regular.ttf"]
        )
        for candidate in candidates:
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                continue
        return ImageFont.load_default()

    # Colors (Gold & Red for Danger)
    gold = "#D8B65C"
    red = "#FF4444"
    white = "#FFFFFF"
    dark_red = "#590000"

    # Draw Border (Matches Signal Card Style)
    draw.rounded_rectangle((18, 18, width - 18, height - 18), radius=34, outline=red, width=6)
    draw.rounded_rectangle((31, 31, width - 31, height - 31), radius=27, outline="#330000", width=2)

    # Header
    header = "⚠️ MARKET ALERT"
    f_header = load_font(40, True)
    box = draw.textbbox((0, 0), header, font=f_header)
    draw.text(((width - (box[2] - box[0])) / 2, 70), header, font=f_header, fill=red)
    draw.line((260, 132, 940, 132), fill=dark_red, width=3)

    # Headline (Wrapped text logic simplified)
    f_main = load_font(32, True)
    display_text = headline if len(headline) < 50 else headline[:47] + "..."
    box = draw.textbbox((0, 0), display_text, font=f_main)
    draw.text(((width - (box[2] - box[0])) / 2, 180), display_text, font=f_main, fill=white)

    # Source & Sentiment
    f_sub = load_font(24, False)
    source_text = f"Source: {source} | Impact: HIGH"
    box = draw.textbbox((0, 0), source_text, font=f_sub)
    draw.text(((width - (box[2] - box[0])) / 2, 280), source_text, font=f_sub, fill=gold)

    # Watermark (Matches Signal Card)
    watermark = "JAY CRYPTO TREND"
    f_watermark = load_font(27, True)
    draw.text((65, 570), watermark, font=f_watermark, fill="#34445A")
    draw.text((width - 350, 570), watermark, font=f_watermark, fill="#34445A")

    bio = io.BytesIO()
    bio.name = "jay_news_alert.png"
    image.save(bio, format="PNG", optimize=True)
    bio.seek(0)
    return bio

def send_news_alert(news_data):
    """Sends the news alert to Telegram with the stylish card."""
    if not BOT_TOKEN or not CHANNEL_ID:
        print("⚠️ Telegram credentials missing for news alert.")
        return

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    card = create_news_card(news_data["headline"], news_data["source"])
    
    caption = (
        f"🚨 <b>HIGH IMPACT NEWS DETECTED</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ <b>{news_data['headline']}</b>\n"
        f"📰 Source: {news_data['source']}\n"
        f"⏰ Time: {news_data['time']}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🛑 <i>Trading signals paused due to market volatility.</i>\n"
        f"🔗 <a href='{news_data['url']}'>Read Full Story</a>"
    )
    
    payload = {
        "chat_id": CHANNEL_ID,
        "caption": caption,
        "parse_mode": "HTML"
    }
    
    try:
        if card:
            files = {"photo": card}
            requests.post(url, data=payload, files=files, timeout=20)
        else:
            requests.post(url, json=payload, timeout=20)
        print("✅ News Alert sent successfully.")
    except Exception as e:
        print(f"❌ Failed to send news alert: {e}")

def run_market_briefing():
    """Legacy function kept for backwards compatibility with external cron jobs."""
    # If triggered manually, it just checks safety and alerts if needed
    if not is_market_safe():
        print("Market briefing: Unsafe conditions detected.")
    else:
        print("Market briefing: Market is safe.")
