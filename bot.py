"""Safety entry point for Daily Current Affairs By Ph.

Automatic publishing through this legacy entry point is intentionally disabled.
Run admin_bot.py on an always-on host and publish only after /approve.
"""
import logging


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    raise SystemExit(
        "Automatic publishing is disabled. Deploy admin_bot.py with generator.py "
        "on an always-on host. Use /generate, /preview, then /approve."
    )


if __name__ == "__main__":
    main()
