
"""
JAY CRYPTO TREND
Premium Telegram pre-alert message system.
"""

from datetime import datetime, timezone
from html import escape


BRAND = "JAY CRYPTO TREND"

PREALERT_TEMPLATES = [
    "📈 Market momentum is building. We're watching for a possible continuation.",
    "🔥 A potential trend opportunity is developing. Confirmation is next.",
    "🎯 Price action is approaching an area of interest. Stay alert.",
    "⚡ Momentum is attracting attention. The system is checking for a valid setup.",
    "🧭 The market is showing directional potential. Trend alignment is being assessed.",
    "👀 A developing move is under observation. No entry is confirmed yet.",
    "🚀 Trend conditions are being monitored for a possible continuation trade.",
    "📊 Market structure is under review. Waiting for the final validation.",
    "💹 A possible opportunity is taking shape. Risk conditions are being checked.",
    "⏳ The market is approaching a decision point. Confirmation is still required.",
    "🔍 Scanning price action for a quality trend-following entry.",
    "⚙️ Momentum and timeframe alignment are being evaluated.",
    "📡 Market activity has triggered a closer review. Stand by.",
    "🎯 A potential setup is on the radar. Final checks are underway.",
    "📈 The current trend is being assessed for a suitable entry opportunity.",
    "🔥 Price movement is gaining attention. Waiting for confirmation.",
    "🛡️ Trend direction and risk conditions are being checked before publication.",
    "⚡ A possible continuation setup is under review. Stay tuned.",
    "🧠 The system is evaluating market structure and momentum.",
    "🌐 Market conditions are being monitored for a valid trend trade.",
    "📍 An area of interest has been identified. Entry confirmation is pending.",
    "🔔 A potential market setup is developing. Watch for the confirmation update.",
    "📊 Higher-timeframe direction and lower-timeframe momentum are under review.",
    "🚨 Market activity detected. The system is checking whether a valid setup exists.",
]


def _normalise_pair(pair: str) -> str:
    value = str(pair or "").strip().upper()

    if value.endswith("USDT"):
        return f"{value[:-4]}/USDT"

    if "/" not in value and value.endswith("USD"):
        return f"{value[:-3]}/USD"

    return value or "CRYPTO MARKET"


def get_prealert_message(pair: str, hour: int) -> str:
    """
    Build a visually styled pre-alert.
    This is an observation notice, not a confirmed trade signal.
    """
    try:
        hour_index = int(hour)
    except (TypeError, ValueError):
        hour_index = datetime.now(timezone.utc).hour

    template = PREALERT_TEMPLATES[hour_index % len(PREALERT_TEMPLATES)]
    safe_pair = escape(_normalise_pair(pair))

    return (
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"⚡ <b>{BRAND}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "🟡 <b>MARKET PRE-ALERT</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"💎 <b>ASSET:</b> {safe_pair}\n"
        "📌 <b>STRATEGY:</b> TREND TRADE\n"
        "🔎 <b>STATUS:</b> SETUP UNDER REVIEW\n\n"
        f"{escape(template)}\n\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "⏳ <b>WHAT HAPPENS NEXT?</b>\n\n"
        "The system is checking trend direction, momentum, "
        "entry conditions and risk alignment.\n\n"
        "✅ A confirmed setup may produce a BUY or SELL signal.\n"
        "❌ If the conditions fail, no signal will be published.\n\n"
        "⚠️ <i>This is a pre-alert, not an entry instruction. "
        "Wait for the official confirmation.</i>\n"
        "━━━━━━━━━━━━━━━━━━━━"
    )


def format_prealert_message(pair: str, hour: int = None) -> str:
    """Convenience wrapper for callers without an hour value."""
    if hour is None:
        hour = datetime.now(timezone.utc).hour

    return get_prealert_message(pair, hour)
