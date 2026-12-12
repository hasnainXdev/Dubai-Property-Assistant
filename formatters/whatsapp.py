"""WhatsApp output formatting.

WhatsApp text messages are limited to 4096 characters, so very long replies
are trimmed with a visible marker instead of being rejected by the API.  Emoji
are removed here, at the channel boundary, so the customer never receives them
no matter what the model produced.
"""

from __future__ import annotations

import re

MAX_LENGTH = 4000

# Emoji and pictographs, including the variation selectors and zero width
# joiners that usually travel with them.
_EMOJI_PATTERN = re.compile(
    "["
    "\U0001f000-\U0001faff"
    "\U00002600-\U000027bf"
    "\U00002b00-\U00002bff"
    "\U0000fe00-\U0000fe0f"
    "\U0001f1e6-\U0001f1ff"
    "\U00002190-\U000021ff"
    "\U00002300-\U000023ff"
    "\U000024c2-\U0001f251"
    "\U0000200d"
    "]+",
    flags=re.UNICODE,
)


def strip_emoji(text: str) -> str:
    """Remove emoji and the joiners they leave behind."""
    cleaned = _EMOJI_PATTERN.sub("", text)
    cleaned = cleaned.replace("", "").replace("‍", "")
    return re.sub(r"[ \t]{2,}", " ", cleaned)


class WhatsAppFormatter:
    def format(self, text: str) -> str:
        cleaned = strip_emoji((text or "").strip()).strip()
        if len(cleaned) <= MAX_LENGTH:
            return cleaned
        return cleaned[:MAX_LENGTH].rstrip() + "\n\n(Reply truncated. Ask for the rest.)"
