from .base import BaseFormatter

class WhatsAppFormatter:
    def format(self, text: str) -> str:
        return text.strip()