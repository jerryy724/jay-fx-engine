"""Short rotating pre-alert copy for JAY CRYPTO TREND."""

PREALERT_TEMPLATES = [
    "⚡ <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n🚀 {pair} setup is ready for final review. Official signal in 5 minutes.",
    "🎯 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n👀 A fresh {pair} opportunity is forming. Watch for the confirmed signal in 5 minutes.",
    "🔥 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n📊 {pair} is on our radar. Final confirmation is due in 5 minutes.",
    "🟡 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n⏳ The next {pair} setup is being checked. Signal update in 5 minutes, if confirmed.",
    "🚨 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n💹 {pair} has entered our watchlist. Stay alert for the final trade decision.",
    "👑 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n⚡ {pair} setup is approaching its confirmation window. Official update in 5 minutes.",
    "📡 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n🔎 We are reviewing a {pair} trend opportunity. Confirmation follows in 5 minutes.",
    "💎 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n🚦 {pair} is lined up for a final check. Watch this channel for the signal.",
    "🧭 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n📈 A potential {pair} trend setup is under review. Final decision in 5 minutes.",
    "⚙️ <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n🔔 {pair} has triggered our setup watch. The confirmed plan is coming shortly.",
    "🌐 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n🚀 {pair} is being checked for a trend continuation. Stay tuned for confirmation.",
    "🏁 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n🎯 Our next {pair} decision is due in 5 minutes. Trade only after confirmation.",
    "🔔 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n📊 {pair} is on the signal desk. Final confirmation is coming shortly.",
    "🛡️ <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n⏱️ {pair} setup review is underway. We will publish only if conditions remain valid.",
    "✨ <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n💹 A possible {pair} opportunity is developing. Watch for the final update.",
    "📍 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n⚡ {pair} is approaching its scheduled review. Signal decision in 5 minutes.",
    "🚀 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n🧭 Trend conditions on {pair} are being checked. Stay ready for confirmation.",
    "💠 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n🎯 {pair} has caught our attention. The final trade check follows shortly.",
    "📈 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n⏳ A {pair} setup is in review. No entry until the official signal is posted.",
    "⚡ <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n🔎 Our system is validating a {pair} opportunity. Watch for the decision in 5 minutes.",
    "👀 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n💎 {pair} is on watch. The confirmed signal, if valid, follows in 5 minutes.",
    "🟢 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n📡 {pair} is undergoing its final trend check. Stay tuned.",
    "🔴 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n📡 {pair} is undergoing its final trend check. Stay tuned.",
    "🏆 <b>JAY CRYPTO TREND | PRE-ALERT</b>\n\n🚦 Next up: {pair}. Final confirmation is expected in 5 minutes.",
]

def get_prealert_message(pair: str, hour: int) -> str:
    """Select a repeatable but rotating template for each UTC hour."""
    template = PREALERT_TEMPLATES[hour % len(PREALERT_TEMPLATES)]
    return template.format(pair=pair)
