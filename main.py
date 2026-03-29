from fastapi import FastAPI, Request
from telegram import Update

from channels.telegram import create_telegram_application, handle_telegram_message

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


@app.get("/health")
async def health_check():
    """Health check endpoint for deployment monitoring."""
    return {"status": "healthy"}
