"""Deterministic truthfulness guard for the final reply.

The prompt already tells the model what it may claim, but a small model can
still slip: it can offer to book a viewing when booking is not configured, or
say that a confirmation email was sent when no email tool exists.  Both are
false claims about what the system did, so they are corrected here, in code,
before the reply reaches the customer.

The guard is deliberately narrow.  It only touches sentences that contain an
explicit claim or an explicit offer, and only when the matching integration is
actually switched off.
"""

from __future__ import annotations

import re
from typing import Any

from config import Settings

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")

# An offer to perform an action, as opposed to a statement of fact.
_BOOKING_OFFER_PATTERNS = (
    r"would you like to book",
    r"would you like to schedule",
    r"would you like to arrange",
    r"do you want to book",
    r"do you want to schedule",
    r"want to book a viewing",
    r"shall i book",
    r"should i book",
    r"let me know if you(?:'d| would) like to book",
    r"i can book (?:a|an|the|your) viewing",
    r"i can schedule (?:a|an|the|your) viewing",
    r"i can (?:book|schedule) (?:a|an|the|your) viewing",
    r"or (?:book|schedule|arrange) a viewing",
    r"(?:book|schedule|arrange) a viewing\?",
)

# A claim that a message was sent.
_EMAIL_SENT_PATTERNS = (
    r"i(?:'ve| have)? ?sent (?:you |your )?(?:a |an |the )?(?:confirmation|e-?mail)",
    r"(?:a |an |the )?confirmation e-?mail (?:has been |was |is )?sent",
    r"i(?:'ve| have)? ?emailed (?:you |your )?(?:the )?confirmation",
    r"e-?mail sent to you",
)

_BOOKING_OFFER = re.compile("|".join(_BOOKING_OFFER_PATTERNS), re.IGNORECASE)
_EMAIL_SENT = re.compile("|".join(_EMAIL_SENT_PATTERNS), re.IGNORECASE)

# A claim that a viewing was booked.
_BOOKED_CLAIM_PATTERNS = (
    r"your viewing (?:is|has been|was) (?:booked|confirmed|scheduled)",
    r"the viewing (?:is|has been|was) (?:booked|confirmed|scheduled)",
    r"viewing (?:is|has been|was) (?:booked|confirmed|scheduled)",
    r"(?:i|we) (?:have|has) (?:successfully )?booked (?:the |your |a )?viewing",
    r"booking (?:is |was |has been )?confirmed",
    r"successfully booked",
    r"your (?:appointment|viewing) (?:is|has been) confirmed",
)

_BOOKED_CLAIM = re.compile("|".join(_BOOKED_CLAIM_PATTERNS), re.IGNORECASE)


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_SPLIT.split(text) if part.strip()]


def _drop_matching(text: str, pattern: re.Pattern[str]) -> tuple[str, bool]:
    """Remove the sentences that match ``pattern``."""
    kept: list[str] = []
    removed = False
    for sentence in _sentences(text):
        if pattern.search(sentence):
            removed = True
            continue
        kept.append(sentence)
    return " ".join(kept), removed


def enforce_capabilities(answer: str, settings: Settings) -> str:
    """Correct claims in ``answer`` that the configuration cannot support."""
    if not answer:
        return answer

    availability = settings.availability_report()
    text = answer.strip()

    if not availability["calendly"]:
        text, removed = _drop_matching(text, _BOOKING_OFFER)
        if removed:
            note = (
                "Self service booking is not available in this chat, so I cannot book a "
                "viewing here."
            )
            if settings.business.booking_link:
                note += f" You can book one directly: {settings.business.booking_link}"
            elif settings.business.contact_email:
                note += (
                    f" Please contact {settings.business.contact_email} and our team will "
                    "arrange it."
                )
            text = f"{text}\n\n{note}".strip()

    if not availability["gmail"]:
        text, removed = _drop_matching(text, _EMAIL_SENT)
        if removed:
            text = (
                f"{text}\n\nI was not able to send a confirmation email, so I am giving you "
                "the booking details here instead."
            ).strip()

    return text


def enforce_booking_state(answer: str, store: Any, customer_id: str) -> str:
    """Remove a claim that a viewing is booked when no confirmed booking exists."""
    if not answer:
        return answer

    record = None
    try:
        record = store.latest_booking(customer_id)
    except Exception:  # noqa: BLE001 - the guard must never break a turn
        return answer

    if record and record.get("status") == "confirmed":
        return answer

    text, removed = _drop_matching(answer, _BOOKED_CLAIM)
    if not removed:
        return answer

    note = "No viewing is confirmed yet, so I have not booked anything."
    if record and record.get("status") == "failed":
        error = (record.get("payload") or {}).get("error")
        if error:
            note = f"No viewing is confirmed yet. The booking did not go through: {error}"
    return f"{text}\n\n{note}".strip()