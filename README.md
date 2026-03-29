# AI Customer Agent — MVP

> Simple. Flexible. Swappable. No overengineering.

---

## Rules

1. No microservices. Single app, single process, single responsibility per file.
2. No retries, no branching logic, no complex tooling — not yet.
3. Business logic never lives in agent code. Config file only.
4. Messaging channel (Telegram/WhatsApp) is swappable without touching the agent.
5. One feature at a time. If it is not in MVP scope, it does not exist yet.
6. Every client gets their own deployment. Not one app serving multiple clients.

---

## Project Structure

```
agent/
├── main.py               # FastAPI app entry point, webhook routes only
├── agent.py              # LangGraph agent — pure business logic, no channel code
├── channels/
│   ├── telegram.py       # Telegram webhook handler
│   └── whatsapp.py       # WhatsApp webhook handler (plug in later)
├── config.py             # All business logic loaded from .env
├── .env                  # Business config — never commit this
├── requirements.txt      # Locked packages only
└── README.md             # This file
```

---

## What Each File Does

**main.py**
Starts FastAPI. Registers webhook routes. Nothing else. No business logic here.

**agent.py**
LangGraph agent. Receives a plain text message. Returns a plain text response.
Does not know if message came from Telegram or WhatsApp. Does not care.

**channels/telegram.py**
Receives Telegram update. Extracts message text and chat id. Calls agent. Sends response back.

**channels/whatsapp.py**
Same as telegram.py but for WhatsApp Business API webhook format. Plug in when ready.

**config.py**
Loads all client-specific business logic from .env file.
Example variables: BUSINESS_NAME, BUSINESS_SERVICES, FAQ_1, FAQ_2, BOOKING_LINK.
Agent reads from config. Never hardcode client info in agent.py.

**.env**
```
GEMINI_API_KEY=your_key
TELEGRAM_BOT_TOKEN=your_token
BUSINESS_NAME=Karachi Salon
BUSINESS_HOURS=10am to 8pm Monday to Saturday
BOOKING_LINK=https://wa.me/923001234567
FAQ_1=We offer haircut, color, and bridal packages
FAQ_2=Walk-ins welcome but appointments get priority
```

---

## MVP Scope (build only this)

- [ ] Receive Telegram message via webhook
- [ ] Pass message to LangGraph agent
- [ ] Agent replies using business config from .env
- [ ] Response sent back to Telegram user
- [ ] Deploy on Railway.app

That is the entire MVP. Nothing else.

---

## Out of Scope (do not touch until MVP is live)

- WhatsApp API integration
- Memory / conversation history
- Booking system integration
- Payment handling
- Multi-client dashboard
- Retry logic
- Any database

---

## Swapping Telegram to WhatsApp Later

Only `channels/whatsapp.py` changes.
`agent.py` stays completely untouched.
`config.py` stays completely untouched.
That is the entire migration.

---

## Deployment (Railway.app)

1. Push code to GitHub
2. Connect repo to Railway
3. Add all `.env` variables in Railway dashboard
4. Deploy — done

---

## Packages

```
fastapi
uvicorn
langgraph
langchain-core
langchain-google-genai
python-telegram-bot
python-dotenv
httpx
```

---

## Running Locally

1. Copy `.env.example` to `.env` and fill in your values
2. Run: `uvicorn main:app --reload`
3. Test webhook: `POST /webhook/telegram`

---

## First Goal Today

Webhook receives a Telegram message and prints it in terminal.
Not the full agent. Not the config. Just that one thing working.
Then build the next layer.
