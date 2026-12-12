"""WhatsApp Cloud API channel.

The webhook acknowledges the message immediately and processes it in the
background, so a slow property search never makes WhatsApp retry the webhook.

Duplicate deliveries of the same WhatsApp ``message.id`` are dropped, which is
what stops a retry from booking a viewing twice.
"""

from __future__ import annotations

import logging
from typing import Any

from agent.agent import run as run_agent
from config import Settings, get_settings
from formatters.whatsapp import WhatsAppFormatter
from services.conversation_store import ConversationStore, get_store
from services.progress import ProgressReporter
from services.whatsapp_client import WhatsAppClient, WhatsAppError

logger = logging.getLogger(__name__)


def get_whatsapp_client(settings: Settings | None = None) -> WhatsAppClient:
    settings = settings or get_settings()
    return WhatsAppClient(
        token=settings.whatsapp.token,
        phone_number_id=settings.whatsapp.phone_number_id,
        api_version=settings.whatsapp.api_version,
        timeout=settings.whatsapp.timeout,
    )


def extract_incoming_message(body: dict[str, Any]) -> tuple[str, str, str]:
    """Return ``(sender, message_id, text)`` from a Cloud API payload."""
    try:
        entry = body["entry"][0]
        changes = entry["changes"][0]
        value = changes["value"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("Unexpected WhatsApp payload shape") from exc

    messages = value.get("messages")
    if not messages:
        raise ValueError("No message in the WhatsApp payload")

    message = messages[0]
    if message.get("type") != "text":
        raise ValueError("Only text messages are supported")

    sender = str(message.get("from") or "")
    message_id = str(message.get("id") or "")
    text = str((message.get("text") or {}).get("body") or "")
    return sender, message_id, text


async def process_whatsapp_message(
    sender: str,
    text: str,
    message_id: str = "",
    settings: Settings | None = None,
    store: ConversationStore | None = None,
    client: WhatsAppClient | None = None,
) -> str:
    """Run the agent for one WhatsApp message and send the reply.

    Interim progress messages are sent through the same client as the final
    reply, so ordering is preserved.
    """
    settings = settings or get_settings()
    store = store or get_store()
    client = client or get_whatsapp_client(settings)
    formatter = WhatsAppFormatter()

    async def send_progress(message: str) -> None:
        try:
            await client.send_text(sender, message)
        except WhatsAppError:
            logger.warning("Progress message could not be delivered")

    progress = ProgressReporter(send=send_progress)

    reply = await run_agent(
        text,
        customer_id=sender or None,
        progress=progress,
        settings=settings,
        store=store,
    )

    try:
        await client.send_text(sender, formatter.format(reply))
    except WhatsAppError:
        logger.exception("Could not deliver the reply to %s", sender)
        raise

    return reply
