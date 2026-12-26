
"""
JAY CRYPTO TREND
Main application entry point.

Routes scheduled and manually triggered actions
to the correct engine.

Supported actions:
    prealert
    signal
    tracker
    market_brief
    diagnose

The external cron remains responsible for scheduling.
"""

import html
import os
import sys
import traceback

import crypto_hourly_engine as engine


ACTION_ALIASES = {
    "prealert": "prealert",
    "pre_alert": "prealert",
    "free_alert": "prealert",

    "signal": "signal",
    "engine": "signal",
    "engine_trigger": "signal",

    "tracker": "tracker",
    "watch": "tracker",
    "order_tracker": "tracker",

    "market_brief": "market_brief",
    "news_brief": "market_brief",
    "brief": "market_brief",

    "diagnose": "diagnose",
    "diagnostics": "diagnose",
    "health": "diagnose",
}


def get_action():
    """Resolve and normalize the requested action."""

    if len(sys.argv) > 1:
        action = sys.argv[1]
    else:
        action = os.getenv("ACTION_TYPE", "diagnose")

    normalized = (
        str(action)
        .strip()
        .lower()
        .replace("-", "_")
    )

    return ACTION_ALIASES.get(
        normalized,
        normalized
    )


def run_market_brief():
    """Run the existing market briefing function."""

    import news_engine

    briefing = getattr(
        news_engine,
        "run_market_briefing",
        None
    )

    if not callable(briefing):
        raise RuntimeError(
            "news_engine.py does not expose "
            "run_market_briefing()."
        )

    briefing()


def main():

    action = get_action()

    print(
        f"{engine.BRAND} | "
        f"action={action} | "
        f"mode={engine.CRYPTO_MODE}"
    )

    print("=" * 55)

    try:

        if action == "market_brief":
            run_market_brief()

        else:
            engine.run(action)

        print("=" * 55)
        print(f"JOB COMPLETED: {action}")

    except Exception as exc:

        print("=" * 55)
        print(
            f"JOB FAILED [{action}]: {exc}"
        )

        # Full traceback remains available in GitHub Actions.
        traceback.print_exc()

        # Operational failures go to your private Telegram.
        try:

            engine.notify_admin(
                "🚨 <b>JAY CRYPTO TREND — JOB FAILED</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"⚙️ Action: <code>{html.escape(action)}</code>\n"
                f"❌ Error: <code>{html.escape(str(exc)[:2500])}</code>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "🔍 Check GitHub Actions for the full traceback."
            )

        except Exception as notify_error:

            print(
                "Admin notification also failed: "
                f"{notify_error}"
            )

        # Keep failed jobs visibly failed.
        raise


if __name__ == "__main__":
    main()
