"""
Standalone entrypoint for the Telegram bot. Run this as its own process,
separate from `uvicorn app.main:app` — see the README for why (mainly:
python-telegram-bot's polling loop and uvicorn's server loop both want to
own the process's asyncio event loop, and running them as two processes
sidesteps that entirely rather than fighting over it).

    python -m app.bot.main
"""
from __future__ import annotations

import logging

from telegram.ext import Application, CommandHandler, MessageHandler, filters

from .. import db
from ..config import settings
from ..services.scheduler import build_scheduler
from .handlers import (
    categories_handler,
    deal_command_handler,
    deals_handler,
    free_text_handler,
    help_handler,
    hotdeals_handler,
    search_command_handler,
    start_handler,
    subscribe_handler,
    unsubscribe_handler,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("dealfinder.bot")


async def _post_init(application: Application) -> None:
    """Runs once the bot's asyncio loop is up.
    Only start scheduler if explicitly enabled in this process (delegated to dedicated worker by default).
    """
    if settings.is_scheduler_enabled:
        scheduler = build_scheduler(application.bot)
        scheduler.start()
        application.bot_data["scheduler"] = scheduler
        logger.info(
            "Deal scan scheduled for %d-minute intervals (%s)",
            settings.deal_scan_interval_minutes, settings.scheduler_timezone,
        )
    else:
        logger.info("DealFinder bot running in dedicated polling mode (scheduler managed by worker process).")


def build_application() -> Application:
    if not settings.telegram_bot_token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is not set. Copy backend/.env.example to backend/.env and fill it in."
        )

    application = Application.builder().token(settings.telegram_bot_token).post_init(_post_init).build()

    application.add_handler(CommandHandler("start", start_handler))
    application.add_handler(CommandHandler("help", help_handler))
    application.add_handler(CommandHandler("search", search_command_handler))
    application.add_handler(CommandHandler("deal", deal_command_handler))
    application.add_handler(CommandHandler("categories", categories_handler))
    application.add_handler(CommandHandler("deals", deals_handler))
    application.add_handler(CommandHandler("hotdeals", hotdeals_handler))
    application.add_handler(CommandHandler("subscribe", subscribe_handler))
    application.add_handler(CommandHandler("unsubscribe", unsubscribe_handler))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, free_text_handler))

    return application


def main() -> None:
    db.init_db()
    application = build_application()
    logger.info("DealFinder bot starting (polling mode)...")
    application.run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
