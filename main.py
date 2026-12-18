
"""Entry point for JAY CRYPTO TREND hourly crypto engine."""
import os
import sys
import crypto_hourly_engine as engine


def main():
    action = (
        sys.argv[1]
        if len(sys.argv) > 1
        else os.getenv("ACTION_TYPE", "diagnose")
    )

    action = action.strip().lower()

    print(
        f"{engine.BRAND} | "
        f"action={action} | "
        f"mode={engine.CRYPTO_MODE}"
    )

    try:
        engine.run(action)

    except Exception as exc:
        print(f"JOB FAILED: {exc}")
        engine.notify_admin(
            f"Action '{action}' failed: {exc}"
        )
        raise


if __name__ == "__main__":
    main()
