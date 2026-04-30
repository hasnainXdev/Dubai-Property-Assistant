from fastapi import Request
from agent.agent import run as run_agent
import httpx
from config import WHATSAPP_TOKEN, PHONE_NUMBER_ID


async def handle_whatsapp_webhook(request: Request):
    body = await request.json()

    try:
        entry = body["entry"][0]
        changes = entry["changes"][0]
        value = changes["value"]

        messages = value.get("messages")

        if not messages:
            return {"status": "no message"}

        msg = messages[0]

        if msg.get("type") != "text":
            return {"status": "please only send text messages"}

        sender = msg["from"]
        text = msg["text"]["body"]

        print(f"[WhatsApp] {sender}: {text}")
        reply = await run_agent(text)
        print(f"[Agent] Response: {reply}")
        if not reply or not reply.strip():
            return "Sorry, I couldn't generate a response. Please try again."
        await send_whatsapp_message(sender, reply)

    except Exception as e:
        print("WhatsApp error:", e)

    return {"status": "ok"}


async def send_whatsapp_message(to: str, message: str):
    url = f"https://graph.facebook.com/v25.0/{PHONE_NUMBER_ID}/messages"

    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json"
    }

    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": message}
    }

    async with httpx.AsyncClient() as client:
        res = await client.post(url, headers=headers, json=payload)
        print("📤 WhatsApp send status:", res.status_code)
        print("📤 WhatsApp response:", res.text)
        return res.json()