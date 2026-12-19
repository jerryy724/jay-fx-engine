"""Live BTC/ETH market brief and recent crypto headlines."""
from datetime import datetime, timezone, timedelta
import html
import os
import requests
import feedparser
import config
import data_client
import image_generator

BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
CHANNEL_ID = (os.getenv("CRYPTO_CHANNEL_ID") or os.getenv("VIP_CHAT_ID") or os.getenv("CHAT_ID") or "").strip()
ADMIN_CHAT_ID = (os.getenv("ADMIN_CHAT_ID") or "").strip()
BRAND = "JAY CRYPTO TREND"
RSS_FEEDS = (
    "https://cointelegraph.com/rss",
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
)


def _telegram(method, chat_id, data, photo=None):
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is not configured")
    if not chat_id:
        raise RuntimeError("Telegram chat destination is not configured")
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    if photo is not None:
        photo.seek(0)
        response = requests.post(url, data=data, files={"photo": photo}, timeout=35)
    else:
        response = requests.post(url, json=data, timeout=25)
    try:
        body = response.json()
    except ValueError:
        body = {}
    if not response.ok or not body.get("ok"):
        raise RuntimeError(f"Telegram {method} failed: {body.get('description', response.text[:400])}")
    return body.get("result", {})


def _market_snapshot(symbol):
    quote = data_client.twelvedata_get("price", {"symbol": symbol}, timeout=20)
    if not isinstance(quote, dict) or "price" not in quote:
        raise RuntimeError(f"{symbol} live quote unavailable: {quote}")
    price = float(quote["price"])

    series = data_client.twelvedata_get(
        "time_series",
        {"symbol": symbol, "interval": "1h", "outputsize": 25,
         "order": "DESC", "timezone": "UTC", "format": "JSON"},
        timeout=30,
    )
    values = series.get("values", []) if isinstance(series, dict) else []
    change = None
    if len(values) >= 2:
        newest = float(values[0]["close"])
        oldest = float(values[min(23, len(values)-1)]["close"])
        if oldest:
            change = ((newest - oldest) / oldest) * 100.0
    return price, change


def _recent_headlines(limit=4):
    items = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=36)
    for feed_url in RSS_FEEDS:
        try:
            response = requests.get(feed_url, headers={"User-Agent": "JAY-CRYPTO-TREND/1.0"}, timeout=15)
            response.raise_for_status()
            feed = feedparser.parse(response.content)
            for entry in feed.entries:
                title = (entry.get("title") or "").strip()
                link = (entry.get("link") or "").strip()
                if not title or not link:
                    continue
                published = entry.get("published_parsed") or entry.get("updated_parsed")
                if published:
                    stamp = datetime(*published[:6], tzinfo=timezone.utc)
                    if stamp < cutoff:
                        continue
                item = (title, link)
                if item not in items:
                    items.append(item)
                if len(items) >= limit:
                    return items
        except Exception as exc:
            print(f"⚠️ RSS source unavailable ({feed_url}): {exc}")
    return items


def run_market_briefing():
    now = datetime.now(timezone.utc)
    lines = [f"📰 <b>{BRAND} | LIVE MARKET BRIEF</b>",
             f"🕒 {now:%d %b %Y · %H:%M UTC}", "━━━━━━━━━━━━━━━━━━━━"]
    errors = []
    for symbol, label in (("BTC/USD", "₿ Bitcoin"), ("ETH/USD", "◆ Ethereum")):
        try:
            price, change = _market_snapshot(symbol)
            move = "24H change unavailable" if change is None else f"24H change: <b>{change:+.2f}%</b>"
            lines.append(f"{label}: <code>${price:,.2f}</code>\n{move}")
        except Exception as exc:
            errors.append(f"{symbol}: {exc}")
            lines.append(f"⚠️ {label}: live quote unavailable")

    lines.append("━━━━━━━━━━━━━━━━━━━━")
    lines.append("🌍 <b>CRYPTO HEADLINES</b>")
    headlines = _recent_headlines()
    if headlines:
        for title, link in headlines:
            safe_title = html.escape(title[:180])
            safe_link = html.escape(link, quote=True)
            lines.append(f"• <a href=\"{safe_link}\">{safe_title}</a>")
    else:
        lines.append("• No fresh RSS headlines were available from the configured sources.")

    lines.append("━━━━━━━━━━━━━━━━━━━━")
    lines.append("🛡️ Market information only. Confirm your own risk and execution before trading.")
    caption = "\n\n".join(lines)
    card = image_generator.generate_market_brief_card()
    _telegram("sendPhoto", CHANNEL_ID,
              {"chat_id": CHANNEL_ID, "caption": caption[:1000], "parse_mode": "HTML"},
              photo=card)

    if errors and ADMIN_CHAT_ID and ADMIN_CHAT_ID != CHANNEL_ID:
        error_text = "🚨 <b>MARKET BRIEF DATA WARNING</b>\n" + "\n".join(f"• {html.escape(x)}" for x in errors)
        try:
            _telegram("sendMessage", ADMIN_CHAT_ID,
                      {"chat_id": ADMIN_CHAT_ID, "text": error_text, "parse_mode": "HTML"})
        except Exception as exc:
            print(f"Admin market-brief warning failed: {exc}")
    print("✅ Live market brief published to channel.")

# Backwards-compatible names used by older workflow variants.
run_news_briefing = run_market_briefing
run_news_dispatch = run_market_briefing
