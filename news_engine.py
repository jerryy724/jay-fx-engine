
"""
JAY CRYPTO TREND — NEWS AND LIVE MARKET BRIEF ENGINE

Responsibilities:
    1. Fetch recent BTC and ETH news from CryptoPanic.
    2. Detect potentially high-impact news.
    3. Provide a market-safety check for the trading engine.
    4. Generate a live BTC/ETH market briefing.
    5. Send market briefs to the configured signal channel.
    6. Send news warnings and operational errors privately
       to the admin chat.

Compatibility:
    fetch_high_impact_news()
    is_market_safe()
    send_news_alert()
    run_market_briefing()

No additional cron or scheduler is created here.
"""

import html
import os
import re
from datetime import datetime, timedelta, timezone

import requests

import config
import indicators


# ============================================================
# CONFIGURATION
# ============================================================

BRAND = "JAY CRYPTO TREND"

CRYPTOPANIC_TOKEN = (
    os.getenv("CRYPTOPANIC_TOKEN")
    or getattr(config, "CRYPTOPANIC_TOKEN", "")
    or ""
).strip()

BOT_TOKEN = (
    os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_BOT_TOKEN")
    or getattr(config, "BOT_TOKEN", "")
    or getattr(config, "TELEGRAM_BOT_TOKEN", "")
    or ""
).strip()

DEFAULT_CHAT_ID = (
    os.getenv("CHAT_ID")
    or getattr(config, "CHAT_ID", "")
    or ""
).strip()

CHANNEL_ID = (
    os.getenv("CRYPTO_CHANNEL_ID")
    or os.getenv("SIGNAL_CHAT_ID")
    or os.getenv("VIP_CHAT_ID")
    or getattr(config, "CRYPTO_CHANNEL_ID", "")
    or getattr(config, "SIGNAL_CHAT_ID", "")
    or DEFAULT_CHAT_ID
).strip()

ADMIN_CHAT_ID = (
    os.getenv("ADMIN_CHAT_ID")
    or getattr(config, "ADMIN_CHAT_ID", "")
    or ""
).strip()

CRYPTO_MODE = (
    os.getenv("CRYPTO_MODE")
    or getattr(config, "CRYPTO_MODE", "live")
    or "live"
).strip().lower()

NEWS_API_URL = "https://cryptopanic.com/api/v1/posts/"

NEWS_LOOKBACK_HOURS = 4
NEWS_REQUEST_TIMEOUT = 15
NEWS_MAX_HEADLINES = 5

MARKET_BRIEF_TIMEOUT = 20

ASSETS = {
    "BTC/USD": {
        "name": "BITCOIN",
        "ticker": "BTC",
    },
    "ETH/USD": {
        "name": "ETHEREUM",
        "ticker": "ETH",
    },
}

DIVIDER = "━━━━━━━━━━━━━━━━━━━━"

HIGH_IMPACT_KEYWORDS = [
    "crash",
    "hack",
    "hacked",
    "exploit",
    "security breach",
    "exchange breach",
    "collapse",
    "emergency",
    "regulation",
    "regulatory action",
    "lawsuit",
    "sec lawsuit",
    "sec investigation",
    "fraud",
    "delisting",
    "delisted",
    "shutdown",
    "network outage",
    "attack",
    "bankruptcy",
    "bankrupt",
    "insolvency",
    "sanction",
    "war",
    "military conflict",
    "rate hike",
    "interest rate decision",
    "federal reserve",
    "fed decision",
    "inflation report",
    "consumer price index",
    "cpi report",
    "etf rejection",
    "etf approval",
    "liquidation cascade",
]

# Exact word matching for short terms prevents accidental
# matches inside unrelated words.
HIGH_IMPACT_EXACT_WORDS = {
    "sec",
    "cpi",
    "fed",
}


# ============================================================
# TIME AND TEXT HELPERS
# ============================================================

def utc_now():
    return datetime.now(timezone.utc)


def parse_published_time(value):
    if not value:
        return None

    try:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )

        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)

        return parsed.astimezone(timezone.utc)

    except (TypeError, ValueError):
        return None


def clean_text(value, maximum=300):
    value = str(value or "").strip()

    value = re.sub(
        r"\s+",
        " ",
        value,
    )

    return value[:maximum]


def escape(value):
    return html.escape(str(value or ""), quote=True)


def is_high_impact(headline):
    text = clean_text(headline, 1000).lower()

    for keyword in HIGH_IMPACT_KEYWORDS:
        if keyword in HIGH_IMPACT_EXACT_WORDS:
            pattern = (
                r"(?<![a-z0-9])"
                + re.escape(keyword)
                + r"(?![a-z0-9])"
            )

            if re.search(pattern, text):
                return True

        elif keyword in text:
            return True

    return False


# ============================================================
# TELEGRAM DELIVERY
# ============================================================

def get_delivery_chat():
    """
    Shadow mode sends market briefs privately.
    Live mode sends market briefs to the configured channel.
    """

    if CRYPTO_MODE == "shadow":
        if not ADMIN_CHAT_ID:
            raise RuntimeError(
                "ADMIN_CHAT_ID is required for shadow mode."
            )

        if ADMIN_CHAT_ID == CHANNEL_ID:
            raise RuntimeError(
                "Shadow mode must use a private admin chat."
            )

        return ADMIN_CHAT_ID

    if not CHANNEL_ID:
        raise RuntimeError(
            "No market briefing channel is configured. "
            "Set CRYPTO_CHANNEL_ID or SIGNAL_CHAT_ID."
        )

    return CHANNEL_ID


def send_telegram_message(chat_id, message):
    if not BOT_TOKEN:
        raise RuntimeError(
            "Telegram bot token is missing."
        )

    if not chat_id:
        raise RuntimeError(
            "Telegram destination is missing."
        )

    response = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        json={
            "chat_id": chat_id,
            "text": str(message)[:3900],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=20,
    )

    try:
        body = response.json()
    except ValueError:
        body = {}

    if not response.ok or not body.get("ok"):
        raise RuntimeError(
            "Telegram delivery failed: "
            + str(
                body.get(
                    "description",
                    response.text[:500],
                )
            )
        )

    return body.get("result", {})


def notify_admin(message):
    """
    Private operational notifications only.

    This function never sends system errors to the public
    signal channel.
    """

    if not ADMIN_CHAT_ID:
        print("[ADMIN NOTICE] " + str(message))
        return False

    if not BOT_TOKEN:
        print(
            "[ADMIN NOTICE] Telegram token is missing: "
            + str(message)
        )
        return False

    formatted = (
        "🚨 <b>JAY CRYPTO TREND | NEWS ENGINE</b>\n"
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
            f"Could not send admin notification: {exc}"
        )

        return False


# ============================================================
# CRYPTOPANIC NEWS FETCHING
# ============================================================

def fetch_recent_news():
    """
    Fetch recent BTC and ETH news.

    Returns:
        list of normalized news dictionaries.

    An empty list means no usable news was returned.
    """

    if not CRYPTOPANIC_TOKEN:
        print(
            "CryptoPanic token is not configured. "
            "News headlines are unavailable."
        )

        return []

    params = {
        "auth_token": CRYPTOPANIC_TOKEN,
        "filter": "hot",
        "currencies": "BTC,ETH",
        "kind": "news",
    }

    response = requests.get(
        NEWS_API_URL,
        params=params,
        timeout=NEWS_REQUEST_TIMEOUT,
    )

    response.raise_for_status()

    payload = response.json()

    if not isinstance(payload, dict):
        raise RuntimeError(
            "CryptoPanic returned an unexpected response."
        )

    posts = payload.get("results", [])

    if not isinstance(posts, list):
        raise RuntimeError(
            "CryptoPanic news results are not a list."
        )

    cutoff = utc_now() - timedelta(
        hours=NEWS_LOOKBACK_HOURS
    )

    normalized = []

    for post in posts:
        if not isinstance(post, dict):
            continue

        title = clean_text(
            post.get("title"),
            500,
        )

        if not title:
            continue

        published_at = parse_published_time(
            post.get("published_at")
        )

        if published_at is None:
            continue

        if published_at < cutoff:
            continue

        source_data = post.get("source") or {}

        if isinstance(source_data, dict):
            source = source_data.get(
                "title",
                "Unknown source",
            )
        else:
            source = str(source_data)

        normalized.append({
            "headline": title,
            "title": title,
            "source": clean_text(source, 100),
            "url": clean_text(post.get("url"), 1000),
            "published_at": published_at.isoformat(),
            "time": published_at.strftime("%H:%M UTC"),
            "sentiment": (
                "NEGATIVE"
                if is_high_impact(title)
                else "GENERAL"
            ),
            "high_impact": is_high_impact(title),
        })

    normalized.sort(
        key=lambda item: item["published_at"],
        reverse=True,
    )

    return normalized


def fetch_high_impact_news():
    """
    Compatibility function used by crypto_hourly_engine.py.

    Returns:
        dict when high-impact news is found.
        None when no high-impact news is found.

    A fetch error does not silently become a news-based
    trading block. The admin is notified separately.
    """

    try:
        news = fetch_recent_news()

    except Exception as exc:
        print(
            f"CryptoPanic fetch error: {exc}"
        )

        notify_admin(
            "The news API could not be checked.\n"
            f"Error: {exc}\n"
            "The trading engine should apply its own "
            "technical and data-quality checks."
        )

        return None

    for item in news:
        if item.get("high_impact"):
            return item

    return None


# ============================================================
# NEWS SAFETY GATE
# ============================================================

def is_market_safe():
    """
    Returns False if recent high-impact news is detected.

    News warnings are private admin messages.
    No public-channel news alert is sent from this function.
    """

    news = fetch_high_impact_news()

    if not news:
        return True

    message = (
        "Potentially high-impact news detected.\n\n"
        f"Headline: {news['headline']}\n"
        f"Source: {news['source']}\n"
        f"Published: {news['time']}\n"
        f"Link: {news['url']}\n\n"
        "The news filter recommends pausing new entries "
        "until market conditions are reviewed."
    )

    notify_admin(message)

    print(
        "HIGH-IMPACT NEWS DETECTED. "
        "New signal generation should be paused."
    )

    return False


# ============================================================
# NEWS ALERT COMPATIBILITY
# ============================================================

def send_news_alert(news_data):
    """
    Compatibility function retained for older imports.

    Important: sends only to the admin chat.
    """

    if not isinstance(news_data, dict):
        return False

    headline = (
        news_data.get("headline")
        or news_data.get("title")
        or "High-impact market news detected."
    )

    source = news_data.get(
        "source",
        "Unknown source",
    )

    published = news_data.get(
        "time",
        "Time unavailable",
    )

    url = news_data.get("url", "")

    message = (
        "🚨 <b>HIGH-IMPACT MARKET NEWS</b>\n"
        f"{DIVIDER}\n"
        f"⚠️ <b>{escape(headline)}</b>\n"
        f"📰 Source: {escape(source)}\n"
        f"⏰ Time: {escape(published)}\n"
        f"{DIVIDER}\n"
        "🛑 New trade entries should be reviewed."
    )

    if url:
        message += (
            "\n🔗 <a href=\""
            + escape(url)
            + "\">Read full story</a>"
        )

    return notify_admin(
        message
    )


# ============================================================
# LIVE MARKET DATA
# ============================================================

def fetch_live_market_price(symbol):
    """
    Uses the unified data client through indicators.

    The engine's data_client implementation provides the
    primary market data source and fallback handling.
    """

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

    interval_hours = {
        "1h": 1,
        "4h": 4,
        "1d": 24,
    }[interval]

    closed = indicators.closed_bars(
        raw,
        interval_hours,
        now,
    )

    if not closed:
        raise RuntimeError(
            f"{symbol}: no closed {interval} candles available."
        )

    return closed


def calculate_market_snapshot(symbol, now):
    """
    Builds an independent live market snapshot.

    A failure for BTC does not prevent ETH from being reported.
    """

    daily = fetch_closed_bars(
        symbol,
        "1d",
        220,
        now,
    )

    four_hour = fetch_closed_bars(
        symbol,
        "4h",
        220,
        now,
    )

    hourly = fetch_closed_bars(
        symbol,
        "1h",
        100,
        now,
    )

    if len(daily) < 200:
        raise RuntimeError(
            f"{symbol}: insufficient daily history "
            f"({len(daily)} candles; need 200)."
        )

    if len(four_hour) < 200:
        raise RuntimeError(
            f"{symbol}: insufficient 4H history "
            f"({len(four_hour)} candles; need 200)."
        )

    if len(hourly) < 35:
        raise RuntimeError(
            f"{symbol}: insufficient 1H history."
        )

    daily_closes = [
        float(bar["close"])
        for bar in daily
    ]

    four_hour_closes = [
        float(bar["close"])
        for bar in four_hour
    ]

    hourly_closes = [
        float(bar["close"])
        for bar in hourly
    ]

    price = fetch_live_market_price(symbol)

    daily_ema50 = indicators.ema(
        daily_closes,
        50,
    )

    daily_ema200 = indicators.ema(
        daily_closes,
        200,
    )

    four_hour_ema50 = indicators.ema(
        four_hour_closes,
        50,
    )

    four_hour_ema200 = indicators.ema(
        four_hour_closes,
        200,
    )

    rsi_value = indicators.rsi(
        hourly_closes,
        14,
    )

    adx_value, plus_di, minus_di = indicators.adx(
        hourly,
        14,
    )

    # Compare the latest completed daily close with the
    # previous daily close for a simple 24-hour reference.
    previous_daily_close = daily_closes[-2]
    latest_daily_close = daily_closes[-1]

    if previous_daily_close:
        change_24h = (
            (latest_daily_close - previous_daily_close)
            / previous_daily_close
        ) * 100.0
    else:
        change_24h = 0.0

    if (
        latest_daily_close > daily_ema200
        and daily_ema50 > daily_ema200
    ):
        daily_trend = "BULLISH"

    elif (
        latest_daily_close < daily_ema200
        and daily_ema50 < daily_ema200
    ):
        daily_trend = "BEARISH"

    else:
        daily_trend = "NEUTRAL"

    if (
        four_hour_closes[-1] > four_hour_ema200
        and four_hour_ema50 > four_hour_ema200
    ):
        four_hour_trend = "BULLISH"

    elif (
        four_hour_closes[-1] < four_hour_ema200
        and four_hour_ema50 < four_hour_ema200
    ):
        four_hour_trend = "BEARISH"

    else:
        four_hour_trend = "NEUTRAL"

    if rsi_value >= 55:
        momentum = "BULLISH"

    elif rsi_value <= 45:
        momentum = "BEARISH"

    else:
        momentum = "MIXED"

    return {
        "symbol": symbol,
        "name": ASSETS[symbol]["name"],
        "price": price,
        "change_24h": change_24h,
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
# MARKET BRIEF FORMATTING
# ============================================================

def format_change(value):
    value = float(value)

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


def build_market_brief(snapshots, headlines, now):
    lines = [
        f"👑 <b>{BRAND}</b>",
        "📡 <b>LIVE CRYPTO MARKET BRIEF</b>",
        DIVIDER,
        f"🕒 {now:%d %b %Y · %H:%M UTC}",
        "",
    ]

    for symbol in ("BTC/USD", "ETH/USD"):
        snapshot = snapshots.get(symbol)

        if not snapshot:
            lines.extend([
                f"⚠️ <b>{symbol}</b>",
                "Market data temporarily unavailable.",
                "",
            ])

            continue

        lines.extend([
            (
                f"₿ <b>{snapshot['name']} "
                f"({symbol})</b>"
            ),
            (
                f"💰 Price: "
                f"<code>${snapshot['price']:,.2f}</code>"
            ),
            (
                f"📊 24H reference change: "
                f"{format_change(snapshot['change_24h'])}"
            ),
            (
                f"📅 Daily trend: "
                f"{trend_icon(snapshot['daily_trend'])} "
                f"{snapshot['daily_trend']}"
            ),
            (
                f"⏱ 4H trend: "
                f"{trend_icon(snapshot['four_hour_trend'])} "
                f"{snapshot['four_hour_trend']}"
            ),
            (
                f"⚡ 1H momentum: "
                f"{trend_icon(snapshot['momentum'])} "
                f"{snapshot['momentum']}"
            ),
            (
                f"RSI: {snapshot['rsi']:.1f} "
                f"· ADX: {snapshot['adx']:.1f}"
            ),
            "",
        ])

    lines.append(DIVIDER)
    lines.append("📰 <b>RECENT BTC / ETH NEWS</b>")

    if headlines:
        for index, item in enumerate(
            headlines[:NEWS_MAX_HEADLINES],
            start=1,
        ):
            title = escape(
                clean_text(item["headline"], 180)
            )

            source = escape(
                clean_text(item["source"], 70)
            )

            link = item.get("url", "")

            if link:
                lines.append(
                    f"{index}. <a href=\"{escape(link)}\">"
                    f"{title}</a>"
                )
            else:
                lines.append(
                    f"{index}. {title}"
                )

            lines.append(
                f"   <i>{source} · {item['time']}</i>"
            )

    else:
        if CRYPTOPANIC_TOKEN:
            lines.append(
                "No recent BTC/ETH headlines were returned."
            )
        else:
            lines.append(
                "News feed unavailable: CryptoPanic token "
                "is not configured."
            )

    lines.extend([
        "",
        DIVIDER,
        "📌 <b>Market interpretation</b>",
        (
            "This briefing reports market conditions; "
            "it is not a trade entry signal."
        ),
        (
            "The signal engine requires Daily trend, "
            "4H structure and 1H entry confirmation "
            "before publishing a trade."
        ),
        "",
        "<i>JAY CRYPTO TREND · Market intelligence</i>",
    ])

    return "\n".join(lines)


# ============================================================
# LIVE MARKET BRIEF JOB
# ============================================================

def run_market_briefing():
    """
    Fetch live BTC/ETH prices, trend indicators and recent news.

    The brief is sent to the signal channel in live mode,
    or the admin chat in shadow mode.

    Individual market-data errors are reported without
    preventing the other asset from being displayed.
    """

    now = utc_now()

    print(
        f"Starting live market briefing: "
        f"{now.isoformat()}"
    )

    snapshots = {}
    errors = []

    for symbol in ASSETS:
        try:
            snapshots[symbol] = calculate_market_snapshot(
                symbol,
                now,
            )

            print(
                f"{symbol}: live market snapshot ready."
            )

        except Exception as exc:
            errors.append(
                f"{symbol}: {exc}"
            )

            print(
                f"{symbol}: market data error: {exc}"
            )

    if not snapshots:
        message = (
            "The live market brief could not be generated. "
            "Both BTC and ETH data requests failed.\n\n"
            + "\n".join(errors)
        )

        notify_admin(message)

        raise RuntimeError(message)

    try:
        headlines = fetch_recent_news()

    except Exception as exc:
        headlines = []

        errors.append(
            f"News feed: {exc}"
        )

        notify_admin(
            "The live market brief was generated, "
            "but the news feed failed.\n"
            f"Error: {exc}"
        )

    message = build_market_brief(
        snapshots,
        headlines,
        now,
    )

    chat_id = get_delivery_chat()

    send_telegram_message(
        chat_id,
        message,
    )

    print(
        "Live market briefing successfully delivered."
    )

    if errors:
        notify_admin(
            "The market brief was delivered with "
            "some unavailable data.\n\n"
            + "\n".join(errors)
        )

    return {
        "sent": True,
        "snapshots": snapshots,
        "headlines": headlines,
        "errors": errors,
    }


# ============================================================
# COMMAND-LINE SUPPORT
# ============================================================

if __name__ == "__main__":
    import sys

    action = (
        sys.argv[1]
        if len(sys.argv) > 1
        else "market_brief"
    )

    action = action.strip().lower()

    if action in {
        "market_brief",
        "brief",
        "news_brief",
    }:
        run_market_briefing()

    elif action in {
        "news",
        "check_news",
        "safety",
    }:
        safe = is_market_safe()

        print(
            "MARKET STATUS: "
            + ("SAFE" if safe else "HIGH-IMPACT NEWS DETECTED")
        )

    else:
        raise ValueError(
            f"Unknown news engine action: {action}"
        )
