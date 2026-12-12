"""Telegram channel.

The channel is built and working but is not the active channel for this
deployment.  It is kept so the base code can be reused for a client who
prefers Telegram.
"""

from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import Application

from agent.agent import run as run_agent
from config import TELEGRAM_BOT_TOKEN
from formatters.telegram import TelegramFormatter

logger = logging.getLogger(__name__)


def create_telegram_application() -> Application | None:
    """Create the Telegram bot application, or ``None`` when it is not configured."""
    if not TELEGRAM_BOT_TOKEN.strip():
        logger.info("Telegram is not configured; the Telegram channel stays inactive")
        return None
    return Application.builder().token(TELEGRAM_BOT_TOKEN).build()


async def handle_telegram_message(update: Update, context) -> None:
    """Handle an incoming Telegram message."""
    chat_id = update.effective_chat.id
    message_text = update.message.text if update.message else ""

    logger.info("[Telegram] chat=%s message=%s", chat_id, message_text)

    await context.bot.send_chat_action(chat_id=chat_id, action="typing")
    response = await run_agent(message_text, customer_id=f"telegram:{chat_id}")
    logger.info("[Agent] Response: %s", response)
    formatted = TelegramFormatter().format(response)
    await context.bot.send_message(chat_id=chat_id, text=formatted, parse_mode="HTML")
