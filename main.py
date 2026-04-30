from fastapi import FastAPI, Request, logger
from telegram import Update

from channels.telegram import create_telegram_application, handle_telegram_message
from channels.whatsapp import handle_whatsapp_webhook
from config import VERIFY_TOKEN

app = FastAPI()

# Initialize Telegram application
telegram_app = create_telegram_application()


@app.post("/webhook/telegram")
async def telegram_webhook(request: Request):
    """
    Telegram webhook endpoint.
    Receives updates from Telegram and passes them to the handler.
    """
    body = await request.body()
    print(f"[Webhook] Raw payload: {body.decode()}")

    if not body:
        print("[Webhook] Empty payload received")
        return {"status": "ok", "message": "empty payload"}

    data = await request.json()
    update = Update.de_json(data, telegram_app.bot)

    await handle_telegram_message(update, telegram_app)

    return {"status": "ok"}


# ✅ WhatsApp verification (GET)
@app.get("/webhook/whatsapp")
async def verify(request: Request):
    params = request.query_params

    mode = params.get("hub.mode")
    token = params.get("hub.verify_token")
    challenge = params.get("hub.challenge")

    logger.info(f"[VERIFY] mode={mode} token={token}")
    
    if mode == "subscribe" and token == VERIFY_TOKEN:
        logger.info("[VERIFY] success")
        return int(challenge)

    logger.warning("[VERIFY] failed")
    return {"error": "verification failed"}


# ✅ WhatsApp incoming messages (POST)
@app.post("/webhook/whatsapp")
async def whatsapp_webhook(request: Request):
    return await handle_whatsapp_webhook(request)


@app.get("/health")
async def health_check():
    """Health check endpoint for deployment monitoring."""
    return {"status": "healthy"}
