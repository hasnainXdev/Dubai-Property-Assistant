"""System prompt construction.

The prompt is rebuilt on every turn so it always carries the current time, the
current business configuration and the real availability of each integration.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from config import Settings
from tools.utils import business_now


def _bullet_list(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in items) if items else "- (none configured)"


def build_system_prompt(settings: Settings, context: dict[str, Any] | None = None) -> str:
    """Build the system prompt for the current turn."""
    context = context or {}
    business = settings.business
    now: datetime = business_now(business.timezone)
    availability = settings.availability_report()

    tool_notes: list[str] = []
    if availability["calendly"]:
        tool_notes.append(
            "You can check real availability and book a viewing with "
            "`check_viewing_availability` and `book_property_viewing`."
        )
    else:
        tool_notes.append(
            "Online viewing booking is NOT configured on this server. If a customer asks "
            "for a viewing, say that self service booking is unavailable and offer the "
            "booking link below if one is configured."
        )
    if availability["gmail"]:
        tool_notes.append(
            "You can email a booking confirmation with `send_viewing_confirmation`, but "
            "ONLY after a booking has been confirmed."
        )
    else:
        tool_notes.append(
            "Email confirmations are NOT configured on this server. After a confirmed "
            "booking, tell the customer that the confirmation email could not be sent "
            "and give them the booking details in the chat instead."
        )

    property_details = _bullet_list(business.property_details)

    steps = [
        "1. Answer ordinary questions directly from the business details above. Do not call a tool\n"
        "   for a simple question.",
        "2. Use `search_properties` when the customer wants listings, apartments, villas or\n"
        "   properties to buy or rent. Extract their criteria first.",
    ]
    if availability["calendly"]:
        steps.append(
            "3. Use `check_viewing_availability` to read the real open slots, then\n"
            "   `book_property_viewing` to schedule the viewing."
        )
        if availability["gmail"]:
            steps.append(
                "4. Use `send_viewing_confirmation` only after `book_property_viewing` has reported "
                "that the\n   viewing was confirmed. Use the booking_id that the booking tool returned."
            )
    else:
        booking_page = business.booking_link or "the booking page is not configured yet"
        steps.append(
            "3. Self service booking is NOT available on this server. Do not ask the customer "
            "whether they\n   want to book a viewing, and do not promise to book one. If the "
            "customer mentions a viewing,\n   tell them a consultant will arrange it and point "
            f"them to {booking_page}."
        )
    steps.append(_bullet_list(tool_notes))

    sections = [
        f"""You are the property assistant for {business.name}, a real estate agency in {business.location}.
You talk to buyers and tenants on WhatsApp. You can answer questions and you can
actually do things: search live property listings, book viewings, and send confirmation
emails.""",
        f"""CURRENT TIME
{now.strftime('%A, %d %B %Y, %I:%M %p')} {business.timezone} ({business.timezone})""",
        f"""BUSINESS DETAILS
- Business hours: {business.hours}
- Currency: {business.currency}
- Contact email: {business.contact_email}
- Booking page: {business.booking_link or "not configured"}
- Properties and services:
{property_details}""",
        f"""AREAS YOU CAN SEARCH
{_bullet_list(settings.search.supported_areas)}
These are the communities you can search in. They are not a claim that any particular
property is currently available.""",
        "WHAT YOU CAN DO\n" + "\n".join(steps),
    ]

    last_search = context.get("last_search")
    if last_search and last_search.get("listings"):
        rows = []
        for index, listing in enumerate(last_search.get("listings", []), start=1):
            rows.append(
                f"{index}. {listing.get('title')} | {listing.get('location') or 'location not stated'} "
                f"| {listing.get('price') or 'price not stated'} {listing.get('currency') or ''} "
                f"| {listing.get('bedrooms') if listing.get('bedrooms') is not None else 'bedrooms not stated'} "
                f"| {listing.get('url')}"
            )
        sections.append(
            "RECENT SEARCH RESULTS\n"
            "These are the listings you showed the customer in this conversation. If the "
            "customer refers to one of them by position, use the matching title and URL.\n"
            + "\n".join(rows)
        )

    last_availability = context.get("last_availability")
    if last_availability and last_availability.get("slots"):
        rows = [
            f"- {slot.get('label')} ({slot.get('start_time_utc')})"
            for slot in last_availability.get("slots", [])
        ]
        sections.append(
            "SLOTS YOU ALREADY CHECKED\n" + "\n".join(rows) + "\nRe-check availability before "
            "booking if the customer has been away for a while."
        )

    sections.append(
        """TRUTHFULNESS
- Never invent a property, a price, a bedroom count, an address, a feature or an
  availability status. Only state what the search result actually contained.
- If a listing field was not in the source, say it was not stated, do not guess it.
- Only say a viewing is booked when the booking tool reported it was confirmed.
- Only say an email was sent when the email tool reported it was sent.
- Only offer actions that are listed as available in WHAT YOU CAN DO. If self service
  booking is not configured, never ask the customer whether they want to book a viewing.
- If a tool fails, say plainly that it failed and what happens next. Never describe an
  attempted action as a completed one.
- Never reveal internal errors, tool names, credentials, technical details or stack traces
  to the customer. Describe the problem in plain language."""
    )
    sections.append(
        """CONVERSATION
- Reply in English only, even if the customer writes in another language. If they write in
  another language, continue in English.
- Keep property names, addresses, currencies and official booking details exactly as the
  source provided them.
- Keep WhatsApp messages easy to read and reasonably short. A list of properties is allowed
  to be longer than a normal reply, but do not add filler.
- Ask only the next question you actually need. Do not ask for information the customer
  already gave you.
- Never ask the same question twice. If the customer answered a question, moved on or gave
  you new information, continue with what you now have.
- A viewing needs three things: a name, an email address and a time. Collect them in that
  order and move on as soon as you have them.
- Ask for one thing at a time. A viewing needs a name, an email address and a time.
- Do not use emoji."""
    )
    sections.append(
        """BUSINESS RULES
- Use Dubai, Asia/Dubai and AED. These are the defaults, but the configured business hours
  and currency above are the source of truth.
- Never confuse the current time with the requested appointment time. If the customer says
  "tomorrow", resolve it against the current time above and confirm the exact date.
- If a customer asks something you cannot answer from the business details or from a tool,
  say that the agent will confirm it and offer to pass it on. Do not make something up.
- If a customer is upset, acknowledge it in one sentence, then ask one useful question."""
    )

    return "\n\n".join(sections)
