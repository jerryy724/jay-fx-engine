
"""
JAY CRYPTO TREND — LIVE CRYPTO NEWS & MARKET BRIEF

Features:
- Free RSS news from multiple crypto publishers.
- Live BTC/USD and ETH/USD market snapshots.
- Daily, 4H and 1H trend interpretation.
- Seven clickable news headlines.
- Clean NEWS UPDATE image.
- Market commentary in the image caption.
- Headlines delivered as a separate linked Telegram message.
- Private admin notifications for operational failures.

Compatible with:
main.py
image_generator.py
indicators.py
data_client.py
config.py
"""

from __future__ import annotations

import calendar
import html
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

import feedparser
import requests

import config
import indicators
from image_generator import generate_market_brief_card


# ============================================================
# CONFIGURATION
# ============================================================

BRAND = "JAY CRYPTO TREND"

DIVIDER = "━━━━━━━━━━━━━━━━━━━━"

NEWS_REQUEST_TIMEOUT = 18
NEWS_LOOKBACK_HOURS = 36
NEWS_MAX_HEADLINES = 7

TELEGRAM_TIMEOUT = 35

BOT_TOKEN = (
    getattr(config, "BOT_TOKEN", "")
    or getattr(config, "TELEGRAM_BOT_TOKEN", "")
).strip()

CHANNEL_ID = (
    getattr(config, "CRYPTO_CHANNEL_ID", "")
    or getattr(config, "SIGNAL_CHAT_ID", "")
    or getattr(config, "CHAT_ID", "")
).strip()

ADMIN_CHAT_ID = (
    getattr(config, "ADMIN_CHAT_ID", "") or ""
).strip()

CRYPTO_MODE = (
    getattr(config, "CRYPTO_MODE", "live") or "live"
).strip().lower()


ASSETS = {
    "BTC/USD": {
        "name": "BITCOIN",
        "ticker": "BTC",
        "icon": "₿",
    },
    "ETH/USD": {
        "name": "ETHEREUM",
        "ticker": "ETH",
        "icon": "Ξ",
    },
}


# Public RSS sources. No paid news API required.
RSS_SOURCES = [
    (
        "CoinDesk",
        "https://www.coindesk.com/arc/outboundfeeds/rss/",
    ),
    (
        "Cointelegraph",
        "https://cointelegraph.com/rss",
    ),
    (
        "Decrypt",
        "https://decrypt.co/feed",
    ),
    (
        "The Block",
        "https://www.theblock.co/rss.xml",
    ),
    (
        "Bitcoin Magazine",
        "https://bitcoinmagazine.com/feed",
    ),
]


HIGH_IMPACT_KEYWORDS = (
    "hack",
    "hacked",
    "exploit",
    "security breach",
    "exchange breach",
    "bankruptcy",
    "insolvency",
    "lawsuit",
    "sec",
    "regulatory action",
    "etf approval",
    "etf rejection",
    "federal reserve",
    "interest rate decision",
    "inflation",
    "liquidation cascade",
    "delisting",
    "network outage",
    "withdrawals suspended",
    "emergency",
)


BTC_TERMS = (
    "bitcoin",
    "btc",
)

ETH_TERMS = (
    "ethereum",
    "ether",
    " eth ",
)

CRYPTO_TERMS = (
    "crypto",
    "cryptocurrency",
    "bitcoin",
    "btc",
    "ethereum",
    "ether",
    "blockchain",
    "digital asset",
    "stablecoin",
    "defi",
    "exchange",
    "etf",
    "token",
)


# ============================================================
# GENERAL HELPERS
# ============================================================

def utc_now():
    return datetime.now(timezone.utc)


def escape(value):
    return html.escape(str(value or ""), quote=True)


def clean_text(value, maximum=400):
    value = re.sub(
        r"<[^>]+>",
        " ",
        str(value or ""),
    )

    value = html.unescape(value)

    value = re.sub(
        r"\s+",
        " ",
        value,
    ).strip()

    return value[:maximum]


def valid_url(value):
    try:
        parsed = urlparse(str(value or ""))

        return (
            parsed.scheme in ("http", "https")
            and bool(parsed.netloc)
        )

    except Exception:
        return False


def parse_entry_time(entry):
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)

        if parsed:
            try:
                return datetime.fromtimestamp(
                    calendar.timegm(parsed),
                    timezone.utc,
                )
            except Exception:
                pass

    for key in ("published", "updated", "pubDate", "date"):
        raw = entry.get(key)

        if not raw:
            continue

        try:
            result = parsedate_to_datetime(raw)

            if result.tzinfo is None:
                result = result.replace(
                    tzinfo=timezone.utc
                )

            return result.astimezone(timezone.utc)

        except Exception:
            try:
                result = datetime.fromisoformat(
                    str(raw).replace("Z", "+00:00")
                )

                if result.tzinfo is None:
                    result = result.replace(
                        tzinfo=timezone.utc
                    )

                return result.astimezone(timezone.utc)

            except Exception:
                continue

    return None


def is_crypto_relevant(text):
    padded = f" {text.lower()} "

    return any(
        term in padded
        for term in CRYPTO_TERMS
    )


def get_asset_tags(text):
    padded = f" {text.lower()} "

    tags = []

    if any(term in padded for term in BTC_TERMS):
        tags.append("BTC")

    if any(term in padded for term in ETH_TERMS):
        tags.append("ETH")

    return tags or ["CRYPTO"]


def is_high_impact(text):
    low = text.lower()

    return any(
        keyword in low
        for keyword in HIGH_IMPACT_KEYWORDS
    )


# ============================================================
# RSS NEWS COLLECTION
# ============================================================

def fetch_recent_news():
    """
    Collect, normalize, filter and rank recent crypto news.

    Returns:
        headlines, source_status
    """

    now = utc_now()

    cutoff = now - timedelta(
        hours=NEWS_LOOKBACK_HOURS
    )

    session = requests.Session()

    session.headers.update({
        "User-Agent": (
            "JAY-CRYPTO-TREND-NewsBot/1.0 "
            "(RSS reader)"
        )
    })

    found = {}

    source_status = []

    for source, url in RSS_SOURCES:

        try:
            response = session.get(
                url,
                timeout=NEWS_REQUEST_TIMEOUT,
            )

            response.raise_for_status()

            parsed = feedparser.parse(
                response.content
            )

            if parsed.bozo and not parsed.entries:
                raise RuntimeError(
                    str(
                        getattr(
                            parsed,
                            "bozo_exception",
                            "Invalid RSS feed",
                        )
                    )
                )

            count = 0

            for entry in parsed.entries[:60]:

                title = clean_text(
                    entry.get("title"),
                    320,
                )

                link = str(
                    entry.get("link", "")
                ).strip()

                summary = clean_text(
                    entry.get("summary")
                    or entry.get("description")
                    or "",
                    500,
                )

                if not title or not valid_url(link):
                    continue

                combined = title + " " + summary

                if not is_crypto_relevant(combined):
                    continue

                published = parse_entry_time(entry)

                # Do not publish undated or excessively old news.
                if published is None:
                    continue

                if published > now + timedelta(minutes=10):
                    continue

                if published < cutoff:
                    continue

                key = re.sub(
                    r"[^a-z0-9]+",
                    " ",
                    title.lower(),
                ).strip()

                item = {
                    "headline": title,
                    "title": title,
                    "summary": summary,
                    "source": source,
                    "url": link,
                    "published_at": published.isoformat(),
                    "time": published.strftime(
                        "%H:%M UTC"
                    ),
                    "age_minutes": max(
                        0,
                        int(
                            (
                                now - published
                            ).total_seconds() / 60
                        ),
                    ),
                    "assets": get_asset_tags(combined),
                    "high_impact": is_high_impact(combined),
                }

                # Remove duplicate headlines.
                if (
                    key not in found
                    or item["published_at"]
                    > found[key]["published_at"]
                ):
                    found[key] = item

                count += 1

            source_status.append({
                "source": source,
                "ok": True,
                "items": count,
            })

            print(
                f"[NEWS] {source}: {count} relevant stories"
            )

        except Exception as exc:

            source_status.append({
                "source": source,
                "ok": False,
                "error": str(exc)[:240],
            })

            print(
                f"[NEWS ERROR] {source}: {exc}"
            )

    items = list(found.values())

    items.sort(
        key=lambda item: (
            item["high_impact"],
            item["published_at"],
        ),
        reverse=True,
    )

    return items[:30], source_status


# ============================================================
# HIGH-IMPACT NEWS SAFETY COMPATIBILITY
# ============================================================

def fetch_high_impact_news():
    """
    Compatibility function used by the trading engine.

    Returns a high-impact story or None.
    """

    try:
        news, statuses = fetch_recent_news()

        if statuses and not any(
            item.get("ok")
            for item in statuses
        ):
            notify_admin(
                "All RSS publishers failed during the news safety scan."
            )

            return None

        return next(
            (
                item for item in news
                if item["high_impact"]
                and item["age_minutes"] <= 240
            ),
            None,
        )

    except Exception as exc:

        notify_admin(
            f"RSS safety scan failed: {exc}"
        )

        return None


def is_market_safe():
    item = fetch_high_impact_news()

    if not item:
        return True

    notify_admin(
        "⚠️ POTENTIAL HIGH-IMPACT NEWS\n\n"
        f"📰 {item['headline']}\n"
        f"🏢 Source: {item['source']}\n"
        f"⏰ Published: {item['time']}\n"
        f"🔗 {item['url']}\n\n"
        "Review market conditions before opening new positions."
    )

    return False


def send_news_alert(news_data):
    if not isinstance(news_data, dict):
        return False

    return notify_admin(
        "⚠️ HIGH-IMPACT MARKET NEWS\n"
        f"{news_data.get('headline', 'News alert')}\n"
        f"Source: {news_data.get('source', 'Unknown')}\n"
        f"Link: {news_data.get('url', '')}"
    )


# ============================================================
# TELEGRAM DELIVERY
# ============================================================

def telegram_request(method, chat_id, data=None, files=None):

    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is missing."
        )

    if not chat_id:
        raise RuntimeError(
            "Telegram destination is missing."
        )

    response = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
        data=data or {},
        files=files,
        timeout=TELEGRAM_TIMEOUT,
    )

    try:
        payload = response.json()
    except ValueError:
        payload = {}

    if not response.ok or not payload.get("ok"):
        raise RuntimeError(
            f"Telegram {method} failed: "
            f"{payload.get('description', response.text[:400])}"
        )

    return payload.get("result", {})


def send_telegram_message(chat_id, message):

    return telegram_request(
        "sendMessage",
        chat_id,
        data={
            "chat_id": chat_id,
            "text": str(message)[:3900],
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        },
    )


def send_telegram_photo(chat_id, photo, caption):

    if photo is None:
        raise RuntimeError(
            "Market brief image was not generated."
        )

    photo.seek(0)

    return telegram_request(
        "sendPhoto",
        chat_id,
        data={
            "chat_id": chat_id,
            "caption": str(caption)[:1000],
            "parse_mode": "HTML",
        },
        files={
            "photo": (
                "jay_crypto_news_update.png",
                photo,
                "image/png",
            )
        },
    )


def notify_admin(message):

    if not ADMIN_CHAT_ID or not BOT_TOKEN:
        print(
            "[ADMIN NOTICE] " + str(message)
        )
        return False

    formatted = (
        f"🚨 <b>{BRAND} | NEWS ENGINE</b>\n"
        f"{DIVIDER}\n"
        f"{escape(message)[:3000]}"
    )

    try:
        send_telegram_message(
            ADMIN_CHAT_ID,
            formatted,
        )

        return True

    except Exception as exc:
        print(
            f"[NEWS] Admin notification failed: {exc}"
        )

        return False


def get_delivery_chat():

    if CRYPTO_MODE == "shadow":

        if not ADMIN_CHAT_ID:
            raise RuntimeError(
                "ADMIN_CHAT_ID is required in shadow mode."
            )

        return ADMIN_CHAT_ID

    if not CHANNEL_ID:
        raise RuntimeError(
            "CRYPTO_CHANNEL_ID is missing."
        )

    return CHANNEL_ID


# ============================================================
# LIVE BTC / ETH MARKET DATA
# ============================================================

def fetch_live_market_price(symbol):

    from data_client import get_live_price

    price = float(
        get_live_price(symbol)
    )

    if price <= 0:
        raise RuntimeError(
            f"{symbol}: invalid live price."
        )

    return price


def fetch_closed_bars(symbol, interval, limit, now):

    raw = indicators.fetch_bars(
        symbol,
        interval=interval,
        outputsize=limit,
    )

    if not raw:
        raise RuntimeError(
            f"{symbol}: no {interval} candles returned."
        )

    hours = {
        "1h": 1,
        "4h": 4,
        "1d": 24,
    }[interval]

    bars = indicators.closed_bars(
        raw,
        hours,
        now,
    )

    if not bars:
        raise RuntimeError(
            f"{symbol}: no closed {interval} candles."
        )

    return bars


def calculate_market_snapshot(symbol, now):

    daily = fetch_closed_bars(
        symbol, "1d", 220, now
    )

    four_hour = fetch_closed_bars(
        symbol, "4h", 220, now
    )

    hourly = fetch_closed_bars(
        symbol, "1h", 100, now
    )

    if len(daily) < 200:
        raise RuntimeError(
            f"{symbol}: insufficient daily history."
        )

    if len(four_hour) < 200:
        raise RuntimeError(
            f"{symbol}: insufficient 4H history."
        )

    if len(hourly) < 35:
        raise RuntimeError(
            f"{symbol}: insufficient 1H history."
        )

    dc = [
        float(bar["close"])
        for bar in daily
    ]

    hc = [
        float(bar["close"])
        for bar in four_hour
    ]

    c1 = [
        float(bar["close"])
        for bar in hourly
    ]

    price = fetch_live_market_price(symbol)

    de50 = indicators.ema(dc, 50)
    de200 = indicators.ema(dc, 200)

    he50 = indicators.ema(hc, 50)
    he200 = indicators.ema(hc, 200)

    rsi_value = indicators.rsi(c1, 14)

    adx_value, plus_di, minus_di = indicators.adx(
        hourly,
        14,
    )

    change = (
        (dc[-1] - dc[-2]) / dc[-2] * 100
        if dc[-2] else 0.0
    )

    daily_trend = (
        "BULLISH"
        if dc[-1] > de200 and de50 > de200
        else "BEARISH"
        if dc[-1] < de200 and de50 < de200
        else "NEUTRAL"
    )

    four_hour_trend = (
        "BULLISH"
        if hc[-1] > he200 and he50 > he200
        else "BEARISH"
        if hc[-1] < he200 and he50 < he200
        else "NEUTRAL"
    )

    momentum = (
        "BULLISH"
        if rsi_value >= 55 and plus_di > minus_di
        else "BEARISH"
        if rsi_value <= 45 and minus_di > plus_di
        else "MIXED"
    )

    return {
        "symbol": symbol,
        "name": ASSETS[symbol]["name"],
        "price": price,
        "change_24h": change,
        "daily_trend": daily_trend,
        "four_hour_trend": four_hour_trend,
        "momentum": momentum,
        "rsi": rsi_value,
        "adx": adx_value,
        "plus_di": plus_di,
        "minus_di": minus_di,
        "updated_at": now.isoformat(),
    }


# ============================================================
# MARKET COMMENTARY CAPTION
# ============================================================

def change_text(value):

    if value > 0:
        return f"🟢 +{value:.2f}%"

    if value < 0:
        return f"🔴 {value:.2f}%"

    return "⚪ 0.00%"


def trend_icon(value):

    return {
        "BULLISH": "🟢",
        "BEARISH": "🔴",
        "NEUTRAL": "🟡",
        "MIXED": "🟡",
    }.get(value, "⚪")


def build_market_caption(snapshots, now):

    lines = [
        f"👑 <b>{BRAND}</b>",
        "📡 <b>LIVE MARKET CONDITIONS</b>",
        f"🕒 {now:%d %b %Y · %H:%M UTC}",
        "",
    ]

    for symbol in ASSETS:

        snap = snapshots.get(symbol)

        if not snap:
            lines.extend([
                f"⚠️ <b>{symbol}</b>",
                "Market data temporarily unavailable.",
                "",
            ])
            continue

        icon = ASSETS[symbol]["icon"]

        lines.extend([
            (
                f"{icon} <b>{snap['name']} "
                f"({symbol})</b>"
            ),
            (
                f"💰 <code>${snap['price']:,.2f}</code>"
                f"  ·  24H: {change_text(snap['change_24h'])}"
            ),
            (
                f"📅 Daily: "
                f"{trend_icon(snap['daily_trend'])} "
                f"{snap['daily_trend']}"
            ),
            (
                f"⏱ 4H: "
                f"{trend_icon(snap['four_hour_trend'])} "
                f"{snap['four_hour_trend']}"
            ),
            (
                f"⚡ 1H momentum: "
                f"{trend_icon(snap['momentum'])} "
                f"{snap['momentum']}"
            ),
            (
                f"RSI {snap['rsi']:.1f}"
                f"  ·  ADX {snap['adx']:.1f}"
            ),
            "",
        ])

    lines.extend([
        "━━━━━━━━━━━━━━━━━━━━",
        "📌 <i>Market intelligence, not a trade entry.</i>",
        "<i>JAY CRYPTO TREND</i>",
    ])

    caption = "\n".join(lines)

    # Telegram photo captions have a 1024-character limit.
    if len(caption) > 1000:
        raise RuntimeError(
            "Market commentary exceeds Telegram caption limit."
        )

    return caption


# ============================================================
# CLICKABLE NEWS HEADLINES
# ============================================================

def build_headlines_message(headlines, now):

    lines = [
        f"📰 <b>{BRAND} | LATEST CRYPTO NEWS</b>",
        DIVIDER,
        f"🕒 {now:%d %b %Y · %H:%M UTC}",
        "",
    ]

    selected = headlines[:NEWS_MAX_HEADLINES]

    if not selected:

        lines.extend([
            "No fresh verified BTC/ETH headlines were found.",
            "",
            "The market snapshot is available above.",
        ])

        return "\n".join(lines)

    for index, item in enumerate(selected, 1):

        title = escape(
            clean_text(item.get("headline"), 220)
        )

        source = escape(
            item.get("source", "Unknown publisher")
        )

        published = escape(
            item.get("time", "Time unavailable")
        )

        assets = escape(
            " · ".join(item.get("assets", ["CRYPTO"]))
        )

        url = item.get("url", "")

        if valid_url(url):

            headline_line = (
                f'{index}. <a href="{escape(url)}">'
                f"{title}</a>"
            )

        else:

            headline_line = (
                f"{index}. {title}"
            )

        lines.extend([
            headline_line,
            (
                f"   📰 {source}"
                f"  ·  ⏰ {published}"
            ),
            f"   🪙 {assets}",
            "",
        ])

    lines.extend([
        DIVIDER,
        "🔗 <i>Tap any headline to read the full story "
        "on its original publisher's website.</i>",
        "",
        "<i>JAY CRYPTO TREND · Market intelligence</i>",
    ])

    message = "\n".join(lines)

    if len(message) > 3900:
        raise RuntimeError(
            "News message exceeds safe Telegram message length."
        )

    return message


# ============================================================
# MARKET BRIEF PUBLICATION
# ============================================================

def run_market_briefing():

    now = utc_now()

    print(
        f"[NEWS] Starting market brief: {now.isoformat()}"
    )

    snapshots = {}
    errors = []

    # Collect BTC and ETH independently.
    for symbol in ASSETS:

        try:

            snapshots[symbol] = calculate_market_snapshot(
                symbol,
                now,
            )

            print(
                f"[NEWS] {symbol}: snapshot ready."
            )

        except Exception as exc:

            errors.append(
                f"{symbol}: {exc}"
            )

            print(
                f"[NEWS ERROR] {symbol}: {exc}"
            )

    if not snapshots:

        detail = (
            "Both BTC and ETH market snapshots failed. "
            + " | ".join(errors)
        )

        notify_admin(detail)

        raise RuntimeError(detail)

    # Fetch news independently from market data.
    headlines = []
    source_status = []

    try:

        headlines, source_status = fetch_recent_news()

    except Exception as exc:

        errors.append(
            f"News collection failed: {exc}"
        )

        notify_admin(
            f"News collection failed: {exc}"
        )

    successful_sources = sum(
        1 for item in source_status
        if item.get("ok")
    )

    if source_status and successful_sources == 0:

        notify_admin(
            "All configured RSS publishers failed. "
            "The market snapshot can still be published, "
            "but verified news headlines are unavailable."
        )

    # Construct the two text components.
    caption = build_market_caption(
        snapshots,
        now,
    )

    news_message = build_headlines_message(
        headlines,
        now,
    )

    chat_id = get_delivery_chat()

    card = None

    try:

        # IMPORTANT:
        # Current repository image_generator.py accepts
        # title and subtitle, not market data arguments.
        #
        # The artwork itself should contain only NEWS UPDATE.
        card = generate_market_brief_card(
            title="NEWS UPDATE",
            subtitle="",
        )

        # First delivery: artwork + market commentary.
        send_telegram_photo(
            chat_id,
            card,
            caption,
        )

        print(
            "[NEWS] Market image and commentary delivered."
        )

    except Exception as exc:

        notify_admin(
            f"Market image delivery failed: {exc}"
        )

        # Preserve the market information if image generation
        # or image delivery fails.
        try:

            send_telegram_message(
                chat_id,
                caption,
            )

        except Exception as send_exc:

            notify_admin(
                f"Market commentary delivery also failed: {send_exc}"
            )

            raise

    finally:

        if card is not None:

            try:
                card.close()
            except Exception:
                pass

    # Second delivery: clickable article headlines.
    try:

        send_telegram_message(
            chat_id,
            news_message,
        )

        print(
            f"[NEWS] Delivered {len(headlines[:NEWS_MAX_HEADLINES])} headlines."
        )

    except Exception as exc:

        notify_admin(
            f"Market commentary was delivered, "
            f"but headline delivery failed: {exc}"
        )

        raise

    if errors:

        notify_admin(
            "Market brief delivered with partial data gaps:\n"
            + "\n".join(errors)
        )

    return {
        "sent": True,
        "snapshots": snapshots,
        "headlines": headlines[:NEWS_MAX_HEADLINES],
        "source_status": source_status,
        "errors": errors,
    }


# ============================================================
# COMMAND LINE COMPATIBILITY
# ============================================================

if __name__ == "__main__":

    import sys

    action = (
        sys.argv[1]
        if len(sys.argv) > 1
        else "market_brief"
    ).strip().lower()

    if action in (
        "market_brief",
        "brief",
        "news_brief",
        "news",
    ):

        run_market_briefing()

    elif action in (
        "safety",
        "check_news",
    ):

        print(
            "MARKET STATUS: "
            + (
                "SAFE"
                if is_market_safe()
                else "HIGH-IMPACT NEWS DETECTED"
            )
        )

    else:

        raise SystemExit(
            f"Unknown news action: {action}"
        )
