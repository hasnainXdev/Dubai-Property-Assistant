"""Calendly tools: availability lookup and booking."""

from __future__ import annotations

import json
import logging
from datetime import timedelta, timezone
from typing import Any

from langchain_core.tools import BaseTool, tool

from agent.schemas import BookingRequest
from config import Settings
from services.booking_coordinator import BookingCoordinator
from tools.utils import (
    business_now,
    end_of_day,
    humanize_slot,
    parse_datetime,
    start_of_day,
)

logger = logging.getLogger(__name__)


def build_availability_tool(
    settings: Settings,
    coordinator: BookingCoordinator,
    progress: Any = None,
    store: Any = None,
    customer_id: str = "",
) -> BaseTool:
    """Create the tool that reports the real open slots."""

    @tool
    async def check_viewing_availability(
        date_from: str = "", date_to: str = "", event_type_uri: str = ""
    ) -> str:
        """Check the real available viewing slots.

        Call this before booking so the customer is offered times that are
        actually open. Dates are interpreted in the business timezone.

        Args:
            date_from: First day to check, for example "2026-10-25".
            date_to: Last day to check, for example "2026-10-27".
            event_type_uri: Optional Calendly event type override.
        """
        timezone_name = settings.business.timezone
        now = business_now(timezone_name)

        try:
            if date_from.strip():
                start = start_of_day(parse_datetime(date_from, timezone_name))
            else:
                start = now
            if date_to.strip():
                end = end_of_day(parse_datetime(date_to, timezone_name))
            else:
                end = start + timedelta(days=3)
        except ValueError as exc:
            return json.dumps({"error": f"Could not understand the dates: {exc}"})

        if start < now:
            start = now
        if end <= start:
            return json.dumps({"error": "The end date must be after the start date."})

        if progress is not None:
            await progress.report("📅 Checking available viewing slots...")

        try:
            slots = await coordinator.list_available_times(start, end, event_type_uri)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Availability lookup failed: %s", exc)
            return json.dumps(
                {
                    "error": "The availability calendar could not be read.",
                    "detail": str(exc),
                    "slots": [],
                }
            )

        slot_payloads = [
            {
                "start_time": slot.start_time.isoformat(),
                "start_time_utc": slot.start_time.astimezone(timezone.utc).isoformat(),
                "label": humanize_slot(slot.start_time, timezone_name),
                "invitees_remaining": slot.invitees_remaining,
            }
            for slot in slots[:20]
        ]
        _remember(slot_payloads, store, customer_id)
        return json.dumps(
            {
                "timezone": timezone_name,
                "date_from": start.isoformat(),
                "date_to": end.isoformat(),
                "slot_count": len(slots),
                "slots": slot_payloads,
                "note": "Offer only these exact start times to the customer.",
            },
            ensure_ascii=False,
        )

    return check_viewing_availability


def _remember(slots: list[dict], store: Any, customer_id: str) -> None:
    """Persist the slots so a later turn can still refer to them."""
    if store is None or not customer_id:
        return
    try:
        store.set_context(customer_id, "last_availability", {"slots": slots})
    except Exception:  # noqa: BLE001 - remembering must never break the lookup
        logger.debug("Could not persist availability context", exc_info=True)


def build_booking_tool(
    settings: Settings,
    coordinator: BookingCoordinator,
    customer_id: str,
    progress: Any = None,
) -> BaseTool:
    """Create the tool that actually schedules a viewing."""

    @tool
    async def book_property_viewing(
        customer_name: str,
        customer_email: str,
        requested_start: str,
        timezone: str = "",
        property_reference: str = "",
        property_title: str = "",
        location: str = "",
        notes: str = "",
    ) -> str:
        """Book a property viewing through Calendly.

        Only call this once you have the customer's name, a valid email
        address and an exact available start time. The tool reports the real
        outcome; if it fails, do not tell the customer the viewing is booked.

        Args:
            customer_name: Full name of the customer.
            customer_email: Valid email address of the customer.
            requested_start: Start time in ISO format, for example "2026-10-25T15:00:00".
            timezone: The customer's timezone, defaults to the business timezone.
            property_reference: Identifier or title of the property being viewed.
            property_title: Human readable title of the property.
            location: Meeting location for the viewing.
            notes: Extra context about the viewing.
        """
        timezone_name = timezone.strip() or settings.business.timezone
        try:
            request = BookingRequest(
                customer_name=customer_name,
                customer_email=customer_email,
                requested_start=parse_datetime(requested_start, timezone_name),
                timezone=timezone_name,
                property_reference=property_reference or "",
                property_title=property_title or "",
                location=location or settings.calendly.location,
                notes=notes or "",
            )
        except Exception as exc:  # noqa: BLE001
            return json.dumps(
                {
                    "status": "failed",
                    "error": f"The booking details were not valid: {exc}",
                    "booking_created": False,
                }
            )

        if progress is not None:
            await progress.report("✅ Scheduling your viewing...")

        outcome = await coordinator.book(request, customer_id)

        payload = outcome.model_dump(mode="json")
        payload["booking_created"] = outcome.confirmed
        payload["booking_id"] = outcome.booking_id
        if outcome.alternatives:
            payload["alternative_slots"] = [
                {
                    "start_time": slot.start_time.isoformat(),
                    "label": humanize_slot(slot.start_time, settings.business.timezone),
                }
                for slot in outcome.alternatives[:6]
            ]
        return json.dumps(payload, ensure_ascii=False, default=str)

    return book_property_viewing
