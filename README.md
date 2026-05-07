# 🤖 AI Customer Support Bot Base

A reusable AI support bot starter built for small businesses that repeatedly answer the same customer questions every day.

Built with Python, FastAPI, LangGraph, Gemini Flash, Telegram, and WhatsApp.

---

# 😤 The Problem

Small businesses spend hours answering repetitive messages every day.

- "What are your hours?"
- "How much does it cost?"
- "Do you have availability tomorrow?"
- "Where are you located?"

A salon owner, clinic receptionist, or real estate agent may answer the same questions dozens of times daily.

Most small businesses:

- cannot afford a dedicated support team
- do not have technical staff
- still need fast responses for customers and leads

This project is an attempt to simplify that workflow using a lightweight AI support agent.

---

# 🧠 What This Project Is

This is a reusable AI customer support bot base.

The goal is simple:

- receive customer messages
- pass them to an AI agent
- answer using business-specific configuration
- keep the architecture reusable per client

## Supported Channels

- Telegram
- WhatsApp Business API

---

# ⚙️ Stack

- Python
- FastAPI
- LangGraph
- LangChain
- Gemini Flash
- python-telegram-bot

---

# 🏗️ Project Structure

```txt
channels/      → Telegram + WhatsApp integrations
agent/         → LangGraph agent logic
config/        → Business configuration (.env)
prompts/       → System prompts
```

## Architecture Decision

The messaging channel is separated from the agent logic.

This allows swapping:

- Telegram
- WhatsApp
- Web chat

without rewriting the core agent behavior.

---

# 🚀 MVP Scope

Current MVP includes:

- [x] Telegram webhook support
- [x] WhatsApp webhook support
- [x] Message handling with FastAPI
- [x] LangGraph agent response flow
- [x] Business configuration through `.env`
- [x] AI replies using Gemini Flash
- [x] Railway deployment

That is the complete MVP for now.

---

# ❌ Out of Scope (Current Version)

Not implemented yet:

- Conversation memory
- Database
- Booking integrations
- Human handoff
- Analytics dashboard
- Multi-client management
- Retry/failure handling
- Authentication layer

---

# 🔧 Environment Variables

```env
BUSINESS_NAME=Your Business Name
BUSINESS_HOURS=9am - 6pm PKT
BOOKING_LINK=https://yourbusiness.com/book

FAQ_1=What services do you offer?
FAQ_2=What are your prices?

GEMINI_API_KEY=your_key_here
TELEGRAM_BOT_TOKEN=your_token_here
```

---

# 🛠️ Running Locally

```bash
git clone https://github.com/yourusername/ai-support-bot-base

cd ai-support-bot-base

cp .env.example .env

pip install -r requirements.txt

uvicorn main:app --reload
```

## Test Webhook

```txt
POST /webhook/telegram
POST /webhook/whatsapp
```

---

# 🛣️ Roadmap

- [x] Telegram support
- [x] WhatsApp Business API
- [ ] Conversation memory
- [ ] Human escalation flow
- [ ] Web widget support
- [ ] Admin dashboard
- [ ] Multi-client architecture

---

# 📦 Packages

```txt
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

# 🎯 First Milestone

First successful goal:

- receive Telegram webhook
- print incoming message in terminal

Not the full AI system.

Just one working layer at a time.

---

# 👤 Built By

Muhammad Hasnain  
16-year-old full-stack developer from Karachi, Pakistan.

Currently learning and building in:

- AI agents
- backend systems
- automation tools
- SaaS products

One project at a time.
