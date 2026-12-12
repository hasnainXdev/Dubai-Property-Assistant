"""FastAPI application.

Endpoints:

``POST /webhook/whatsapp``  WhatsApp Cloud API webhook (acknowledged fast,
    processed in the background).
``GET  /webhook/whatsapp``  Meta webhook verification.
``POST /webhook/telegram``  Telegram webhook (channel is built but unused).
``GET  /health``            Health check.
``GET  /capabilities``      Which integrations are actually configured.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Request
from telegram import Update

from channels.telegram import create_telegram_application
from channels.whatsapp import extract_incoming_message, process_whatsapp_message
from config import VERIFY_TOKEN, get_settings
from services.conversation_store import get_store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(title="Dubai Property Assistant", version="1.0.0")

settings = get_settings()

# Initialize Telegram application
telegram_app = create_telegram_application()


@app.post("/webhook/whatsapp")
async def whatsapp_webhook(request: Request, background_tasks: BackgroundTasks) -> dict[str, Any]:
    """Accept a WhatsApp message, acknowledge it, then handle it in the background."""
    body = await request.json()

    try:
        sender, message_id, text = extract_incoming_message(body)
    except ValueError as exc:
        logger.info("Ignoring WhatsApp payload: %s", exc)
        return {"status": "ignored", "reason": str(exc)}

    if not text.strip():
        return {"status": "ignored", "reason": "empty message"}

    store = get_store()
    if not store.claim_message(message_id, sender):
        logger.info("Dropping duplicate WhatsApp delivery %s", message_id)
        return {"status": "duplicate", "message_id": message_id}

    logger.info("Accepted WhatsApp message %s from %s", message_id or "-", sender)
    background_tasks.add_task(
        _process_whatsapp_message, sender, text, message_id, settings, store
    )
    return {"status": "accepted", "message_id": message_id}


async def _process_whatsapp_message(sender, text, message_id, settings, store) -> None:
    """Background worker: run the agent and send the reply."""
    try:
        await process_whatsapp_message(
            sender=sender,
            text=text,
            message_id=message_id,
            settings=settings,
            store=store,
        )
    except Exception:  # noqa: BLE001 - a failed turn must not kill the worker
        logger.exception("Failed to handle WhatsApp message from %s", sender)


@app.get("/webhook/whatsapp")
async def verify_whatsapp(request: Request):
    """Meta webhook verification handshake."""
    params = request.query_params

    mode = params.get("hub.mode")
    token = params.get("hub.verify_token")
    challenge = params.get("hub.challenge")

    logger.info("[VERIFY] mode=%s", mode)

    if mode == "subscribe" and token == VERIFY_TOKEN:
        logger.info("[VERIFY] success")
        return int(challenge)

    logger.warning("[VERIFY] failed")
    return {"error": "verification failed"}


@app.post("/webhook/telegram")
async def telegram_webhook(request: Request):
    """Telegram webhook endpoint (channel built, currently unused)."""
    if telegram_app is None:
        return {"status": "ok", "message": "telegram is not configured"}

    body = await request.body()
    logger.info("[Webhook] Telegram payload received (%s bytes)", len(body))

    if not body:
        return {"status": "ok", "message": "empty payload"}

    data = await request.json()
    update = Update.de_json(data, telegram_app.bot)

    from channels.telegram import handle_telegram_message

    await handle_telegram_message(update, telegram_app)

    return {"status": "ok"}


@app.get("/health")
async def health_check():
    """Health check endpoint for deployment monitoring."""
    # Quick LLM connectivity test
    llm_reachable = False
    try:
        import httpx
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{settings.llm.base_url}/models")
            llm_reachable = resp.status_code in (200, 401)  # 401 = reachable but needs auth
    except Exception:
        pass
    
    return {
        "status": "healthy",
        "llm_reachable": llm_reachable,
        "llm_base_url": settings.llm.base_url,
        "llm_model": settings.llm.model,
    }


@app.get("/capabilities")
async def capabilities():
    """Report which integrations are configured on this deployment."""
    return {
        "status": "ok",
        "integrations": settings.availability_report(),
        "search_provider": settings.search.configured_provider,
        "model": settings.llm.model,
        "business": {
            "name": settings.business.name,
            "location": settings.business.location,
            "timezone": settings.business.timezone,
            "currency": settings.business.currency,
        },
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
