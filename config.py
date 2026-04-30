import os
from dotenv import load_dotenv

load_dotenv()

# API Keys
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")

# WhatsApp Config
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN")
PHONE_NUMBER_ID = os.getenv("PHONE_NUMBER_ID")
VERIFY_TOKEN= os.getenv("VERIFY_TOKEN")

# Business Configuration
BUSINESS_NAME = os.getenv("BUSINESS_NAME", "")
BUSINESS_HOURS = os.getenv("BUSINESS_HOURS", "")
BOOKING_LINK = os.getenv("BOOKING_LINK", "")

# FAQ
FAQ_1 = os.getenv("FAQ_1", "")
FAQ_2 = os.getenv("FAQ_2", "")
