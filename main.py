```python
"""
JAY CRYPTO TREND
Main application entry point.

Routes scheduled and manually triggered actions
to the correct engine.

Supported canonical actions:
    prealert     (aliases: pre-alert, pre_alert, free_alert)
    signal       (aliases: engine, engine_trigger)
    tracker      (aliases: watch, order_tracker)
    market_brief (aliases: news_brief, brief)
    diagnose     (aliases: diagnostics, health)

The external cron remains responsible for scheduling.
This file does not create or schedule additional jobs.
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
    """Resolve and normalize the action supplied by GitHub Actions or CLI."""

    if len(sys.argv) > 1:
        action = sys.argv[1]
    else:
        action = os.getenv("ACTION_TYPE", "diagnose")

    normalized = str(action).strip().lower().replace("-", "_")
    return ACTION_ALIASES.get(normalized, normalized)


def run_market_brief():
    """
    Run the existing market briefing function.

    Keep this route available for existing external
    cron triggers and manual workflow dispatches.
    """

    import news_engine

    briefing = getattr(
        news_engine,
        "run_market_briefing",
        None,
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
        print(
            f"JOB COMPLETED: {action}"
        )

    except Exception as exc:
        print("=" * 55)
        print(
            f"JOB FAILED [{action}]: {exc}"
        )

        # Keep the full traceback in GitHub Actions logs.
        traceback.print_exc()

        # Send the operational failure privately.
        try:
            engine.notify_admin(
                "🚨 <b>JAY CRYPTO TREND — JOB FAILED</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"Action: <code>{html.escape(action)}</code>\n"
                f"Error: <code>{html.escape(str(exc)[:2500])}</code>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "Check the GitHub Actions execution logs "
                "for the full traceback."
            )

        except Exception as notify_error:
            print(
                "Admin notification also failed: "
                f"{notify_error}"
            )

        # A failed job must remain a failed GitHub Actions run.
        raise


if __name__ == "__main__":
    main()
```
