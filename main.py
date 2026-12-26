"""
JAY CRYPTO TREND - entry point.

The external cron schedules the jobs. This file routes them.
"""

import os
import sys
import traceback

import best_setup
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
    if len(sys.argv) > 1:
        action = sys.argv[1]
    else:
        action = os.getenv("ACTION_TYPE", "diagnose")

    normalized = str(action).strip().lower().replace("-", "_")
    return ACTION_ALIASES.get(normalized, normalized)


def run_market_brief():
    import news_engine

    briefing = getattr(news_engine, "run_market_briefing", None)

    if not callable(briefing):
        raise RuntimeError(
            "news_engine.py does not expose run_market_briefing()."
        )

    briefing()


def main():
    action = get_action()

    print(f"{engine.BRAND} | action={action} | mode={engine.CRYPTO_MODE}")
    print("=" * 55)

    try:
        if action == "market_brief":
            run_market_brief()
        elif action == "prealert":
            best_setup.job_prealert()
        elif action == "signal":
            best_setup.job_signal()
        else:
            engine.run(action)

        print("=" * 55)
        print(f"JOB COMPLETED: {action}")

    except Exception as exc:
        print("=" * 55)
        print(f"JOB FAILED [{action}]: {exc}")
        traceback.print_exc()

        try:
            engine.notify_admin(
                f"JOB FAILED: {action}\n"
                f"Error: {str(exc)[:2500]}\n"
                "Check GitHub Actions for the full traceback."
            )
        except Exception as notify_error:
            print(f"Admin notification also failed: {notify_error}")

        raise


if __name__ == "__main__":
    main()
