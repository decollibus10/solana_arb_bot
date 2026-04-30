"""
main.py — Entry point for the Solana DEX arbitrage bot.

Usage:
    python main.py                  # dry run (default)
    DRY_RUN=false python main.py    # live trading

Press Ctrl+C to stop.
"""

import asyncio
import logging
import os
import sys

from dotenv import load_dotenv

from arb_engine import ArbEngine
from config import BotConfig

# ── Logging setup ─────────────────────────────────────────────────────────────

def setup_logging() -> None:
    level = logging.DEBUG if os.getenv("DEBUG") else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)-7s] %(name)s — %(message)s",
        datefmt="%H:%M:%S",
        handlers=[
            logging.StreamHandler(sys.stdout),
        ],
    )
    # Suppress noisy library loggers
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


# ── Main ──────────────────────────────────────────────────────────────────────

async def main() -> None:
    load_dotenv()
    setup_logging()

    log = logging.getLogger("arb.main")

    config = BotConfig()

    try:
        config.validate()
    except ValueError as exc:
        log.error("Configuration error: %s", exc)
        sys.exit(1)

    if config.dry_run:
        log.info("=" * 60)
        log.info("  DRY RUN MODE — no transactions will be sent")
        log.info("  Set DRY_RUN=false in .env to enable live trading")
        log.info("=" * 60)
    else:
        log.warning("🔴 LIVE TRADING ENABLED — real funds at risk")

    engine = ArbEngine(config)

    try:
        await engine.run()
    except KeyboardInterrupt:
        log.info("Shutting down gracefully …")
    except Exception as exc:
        log.exception("Fatal error: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
