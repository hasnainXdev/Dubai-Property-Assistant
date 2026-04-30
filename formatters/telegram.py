class TelegramFormatter:
    def format(self, text: str) -> str:
        text = text.replace("🏡", "<b>🏡</b>")
        return text.strip()