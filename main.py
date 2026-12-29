"""
JAY CRYPTO TREND - entry point.

The external cron triggers the workflow. This file routes the job.
"""

import os
import sys
import traceback

import breakout_bot
import crypto_hourly_engine as engine

# Any unknown name runs "auto", so a cron typo cannot silence the bot.
ACTIONS = {
    "news": "news",
    "news_brief": "news",
    "news_dispatch": "news",
    "market_brief": "news",
    "brief": "news",
    "diagnose": "diagnose",
    "diagnostics": "diagnose",
    "status": "diagnose",
    "health": "diagnose",
    "test": "test",
}


def get_action():
    if len(sys.argv) > 1:
        raw = sys.argv[1]
    else:
        raw = os.getenv("ACTION_TYPE", "auto")

    name = str(raw).strip().lower().replace("-", "_")
    return ACTIONS.get(name, "auto")


def main():
    action = get_action()

    print(f"{engine.BRAND} | action={action} | mode={engine.CRYPTO_MODE}")
    print("=" * 55)

    try:
        breakout_bot.run(action)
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
