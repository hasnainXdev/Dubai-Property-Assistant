from telegram import Update
from telegram.ext import Application

from config import TELEGRAM_BOT_TOKEN
from agent.agent import run as run_agent
from formatters.telegram import TelegramFormatter


def create_telegram_application() -> Application:
    """Create and configure the Telegram bot application."""
    return Application.builder().token(TELEGRAM_BOT_TOKEN).build()


async def handle_telegram_message(update: Update, context) -> None:
    """
    Handle incoming Telegram messages.

    Extracts message text and chat id, calls the agent, and sends response.
    """
    chat_id = update.effective_chat.id
    message_text = update.message.text if update.message else ""

    print(f"[Telegram] Chat ID: {chat_id}")
    print(f"[Telegram] Message: {message_text}")

    # Call agent and send response
    await context.bot.send_chat_action(chat_id=chat_id, action="typing")
    response = await run_agent(message_text)
    print(f"[Agent] Response: {response}")
    formatted = TelegramFormatter().format(response)
    await context.bot.send_message(chat_id=chat_id, text=formatted, parse_mode="HTML")
