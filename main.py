"""Command router for JAY CRYPTO TREND."""
import os
import sys
import html
import crypto_hourly_engine as engine


def main():
    action = (sys.argv[1] if len(sys.argv) > 1 else
              os.getenv("ACTION_TYPE", "diagnose")).strip().lower()
    print(f"{engine.BRAND} | action={action} | mode={engine.CRYPTO_MODE}")

    try:
        if action in {"market_brief", "news_brief", "brief"}:
            import news_engine
            news_engine.run_market_briefing()
        else:
            engine.run(action)
    except Exception as exc:
        print(f"❌ JOB FAILED [{action}]: {exc}")
        engine.notify_admin(
            f"🚨 <b>JOB FAILED</b>\n"
            f"🧩 Action: <code>{html.escape(action)}</code>\n"
            f"⚠️ Error: <code>{html.escape(str(exc)[:2500])}</code>"
        )
        raise


if __name__ == "__main__":
    main()
