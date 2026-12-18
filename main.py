
"""
JAY CRYPTO SIGNAL ENGINE - Action dispatcher.

External cron calls:
  prealert at every hour :00
  signal   at every hour :05
  tracker  every 15 minutes
  diagnose manually when troubleshooting
"""

import os
import sys

import crypto_hourly_engine as engine

RETIRED_ACTIONS = {
    "news", "market_news", "rotation_alert", "friday_alert",
    "sunday_alert", "sunday_rotation", "close_channel", "channel_close",
    "resume_channel", "channel_resume", "scheduled_reports",
    "report_daily", "daily_report", "report_weekly", "weekly_report",
    "report_monthly", "monthly_report", "report_annual", "annual_report",
}


def main():
    action = (
        sys.argv[1].strip().lower()
        if len(sys.argv) > 1 and sys.argv[1].strip()
        else os.getenv("ACTION_TYPE", "diagnose").strip().lower()
    )

    print(
        f"JAY CRYPTO HOURLY ENGINE | "
        f"action={action} | mode={engine.CRYPTO_MODE}"
    )

    if action in RETIRED_ACTIONS:
        print(
            f"Action '{action}' belongs to the retired "
            "FX/daily system. No action taken."
        )
        return

    engine.run(action)


if __name__ == "__main__":
    main()
