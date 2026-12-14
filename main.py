"""
main.py - entry point for JAY CRYPTO TREND.

Your existing cron-job.org jobs keep running exactly as they are. They call
this file with the same action names as before. The old FX actions are now
retired (they do nothing), and the crypto jobs pick up the rest:

  signal, engine, engine_trigger  ->  daily trend engine (runs once per day)
  prealert, pre-alert             ->  pre-alert, only when a signal is forming
  tracker, watch, order_tracker   ->  stop-zone watch
  scheduled_reports, report_*     ->  weekly and monthly recaps
  everything else (news, close_channel, resume_channel, rotation alerts)
                                  ->  retired, do nothing
"""

import os
import sys

import crypto_core as core

SIGNAL = {"signal", "engine", "engine_trigger", "report_daily", "daily_report"}
PREALERT = {"prealert", "pre-alert"}
TRACKER = {"tracker", "watch", "order_tracker"}
REPORTS = {
    "scheduled_reports",
    "report_weekly",
    "weekly_report",
    "report_monthly",
    "monthly_report",
    "report_annual",
    "annual_report",
}
RETIRED = {
    "news",
    "market_news",
    "rotation_alert",
    "friday_alert",
    "sunday_alert",
    "sunday_rotation",
    "close_channel",
    "channel_close",
    "resume_channel",
    "channel_resume",
}


def main():
    if core.MODE not in ("live", "shadow"):
        raise RuntimeError("CRYPTO_MODE must be 'live' or 'shadow'.")

    action = ""

    if len(sys.argv) > 1 and sys.argv[1].strip():
        action = sys.argv[1].lower().strip()
    else:
        action = os.getenv("ACTION_TYPE", "").lower().strip()

    print(f"Executing action: '{action}' (mode {core.MODE})")

    if action in RETIRED:
        print(f"'{action}' belonged to the old FX system. Retired, doing nothing.")
        return

    if action in SIGNAL:
        job = core.job_signal
    elif action in PREALERT:
        job = core.job_prealert
    elif action in TRACKER:
        job = core.job_tracker
    elif action in REPORTS:
        job = core.job_reports
    else:
        print(f"Unknown action '{action}'. Doing nothing.")
        return

    try:
        job()
    except Exception as error:
        print(f"Job error: {error}")

        if job is core.job_signal:
            # The daily run must never fail silently.
            core.notify_admin(f"❌ {core.BRAND} daily run FAILED: {error}")
            raise

        if job is not core.job_tracker:
            core.notify_admin(f"⚠️ {core.BRAND} {action} job error: {error}")

        # Helper jobs finish cleanly so cron and GitHub do not send failure emails.


if __name__ == "__main__":
    main()
