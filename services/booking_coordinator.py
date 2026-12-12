"""Booking coordinator.

This module owns the rule that a confirmation email may only be sent for a
booking that actually succeeded.  The dependency is enforced in code, not by
prompting the model:

* :meth:`BookingCoordinator.book` is the only way to create a booking and it
  persists the result.
* :meth:`BookingCoordinator.send_confirmation` refuses to send anything
  unless a *confirmed* booking exists in the store, and it always sends to the
  email address that was captured in that booking record.  The model cannot
  choose the recipient, so it cannot email an address it invented.

A failed email never invalidates a successful booking and never causes a
second booking.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

from agent.schemas import (
    AvailabilitySlot,
    BookingOutcome,
    BookingRequest,
    BookingStatus,
    EmailOutcome,
)
from config import Settings
from integrations.calendar_base import CalendarError, CalendarProvider, SchedulingUnavailable
from integrations.email_base import EmailSendError
from services.conversation_store import ConversationStore

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[str], Awaitable[None]]


def _business_tz(settings: Settings):
    from zoneinfo import ZoneInfo

    return ZoneInfo(settings.business.timezone)


class RequestedTimeUnavailable(Exception):
    """Raised when the requested slot is not in the calendar's availability."""

    def __init__(self, message: str, alternatives: list[AvailabilitySlot]) -> None:
        super().__init__(message)
        self.alternatives = alternatives


class BookingCoordinator:
    """Coordinates calendar scheduling and the confirmation email."""

    def __init__(
        self,
        settings: Settings,
        store: ConversationStore,
        calendar: CalendarProvider | None = None,
        email: Any | None = None,
        # Backwards compat aliases for tests
        calendly: Any | None = None,
        gmail: Any | None = None,
        progress: ProgressCallback | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._calendar = calendar or calendly
        self._email = email or gmail
        self._progress = progress

    # -- availability ------------------------------------------------------
    @property
    def booking_available(self) -> bool:
        return self._calendar is not None and self._calendar.configured

    @property
    def email_available(self) -> bool:
        return self._email is not None and self._email.configured

    async def _emit(self, message: str) -> None:
        if self._progress is None:
            return
        try:
            await self._progress(message)
        except Exception:  # noqa: BLE001 - a progress message must never break a workflow
            logger.debug("Progress callback failed", exc_info=True)

    async def list_available_times(
        self,
        start: datetime,
        end: datetime,
        event_type_uri: str = "",
    ) -> list[AvailabilitySlot]:
        """Return the real open slots for the configured event type."""
        if self._calendar is None or not self._calendar.configured:
            raise CalendarError("Calendar is not configured on this server")
        uri = event_type_uri or await self._calendar.resolve_event_type_uri()
        return await self._calendar.list_available_times(uri, start, end)

    # -- booking -----------------------------------------------------------
    async def book(self, request: BookingRequest, customer_id: str) -> BookingOutcome:
        """Schedule a viewing and persist the outcome."""
        if not self.booking_available or self._calendar is None:
            return BookingOutcome(
                status=BookingStatus.FAILED,
                customer_name=request.customer_name,
                customer_email=request.customer_email,
                property_reference=request.property_reference,
                property_title=request.property_title,
                timezone=request.timezone,
                error="Online booking is not configured on this server.",
            )

        key = request.idempotency_key
        existing = self._store.find_booking_by_idempotency_key(key)
        if existing and existing["status"] == BookingStatus.CONFIRMED.value:
            logger.info("Reusing existing booking %s for customer %s", existing["booking_id"], customer_id)
            return self._outcome_from_record(existing, duplicate=True)

        try:
            event_type = await self._calendar.resolve_event_type()
            event_type_uri = request.event_type_uri or event_type["uri"]
            duration = int(event_type.get("duration") or self._settings.calendly.duration_minutes)
        except CalendarError as exc:
            return self._failed(request, customer_id, key, str(exc))

        await self._emit("Checking available viewing times...")

        alternatives: list[AvailabilitySlot] = []
        try:
            alternatives = await self._calendar.list_available_times(
                event_type_uri,
                datetime.now(timezone.utc),
                datetime.now(timezone.utc)
                + timedelta(days=self._settings.calendly.availability_window_days),
            )
            if alternatives and not self._contains_start(alternatives, request.requested_start):
                return self._failed(
                    request,
                    customer_id,
                    key,
                    "The requested time is not available.",
                    alternatives=alternatives,
                )
        except CalendarError as exc:
            logger.warning("Availability check failed, continuing to booking: %s", exc)

        await self._emit("Confirming your booking...")

        try:
            invitee = await self._calendar.create_invitee(
                event_type_uri=event_type_uri,
                start_time=request.requested_start,
                email=request.customer_email,
                name=request.customer_name,
                timezone_name=request.timezone,
            )
        except SchedulingUnavailable as exc:
            return await self._scheduling_link_fallback(request, customer_id, key, event_type, exc)
        except CalendarError as exc:
            return self._failed(request, customer_id, key, str(exc))

        event_uri = invitee.get("event")
        start_time = request.requested_start
        end_time = request.requested_start + timedelta(minutes=duration)
        location = request.location or self._settings.calendly.location

        if event_uri:
            try:
                event = await self._calendar.get_scheduled_event(str(event_uri))
                if event.get("start_time"):
                    start_time = datetime.fromisoformat(
                        str(event["start_time"]).replace("Z", "+00:00")
                    )
                if event.get("end_time"):
                    end_time = datetime.fromisoformat(
                        str(event["end_time"]).replace("Z", "+00:00")
                    )
                event_location = event.get("location")
                if isinstance(event_location, dict) and event_location.get("location"):
                    location = str(event_location["location"])
            except CalendarError as exc:
                logger.warning("Could not load the scheduled event details: %s", exc)

        outcome = BookingOutcome(
            booking_id=f"bk_{key}",
            status=(
                BookingStatus.CONFIRMED
                if invitee.get("status", "active") == "active"
                else BookingStatus.FAILED
            ),
            event_uri=str(event_uri) if event_uri else None,
            invitee_uri=str(invitee.get("uri")) if invitee.get("uri") else None,
            start_time=start_time,
            end_time=end_time,
            timezone=request.timezone,
            location=location,
            customer_name=str(invitee.get("name") or request.customer_name),
            customer_email=str(invitee.get("email") or request.customer_email),
            property_reference=request.property_reference,
            property_title=request.property_title,
            reschedule_url=invitee.get("reschedule_url"),
            cancel_url=invitee.get("cancel_url"),
            event_type_name=event_type.get("name"),
        )

        self._persist(outcome, customer_id, key)
        return outcome

    async def _scheduling_link_fallback(
        self,
        request: BookingRequest,
        customer_id: str,
        key: str,
        event_type: dict,
        exc: Exception,
    ) -> BookingOutcome:
        """Free plan path: hand the customer a real single use booking link."""
        if not self._settings.calendly.allow_scheduling_link_fallback:
            return self._failed(request, customer_id, key, str(exc))
        try:
            link = await self._calendar.create_scheduling_link(event_type["uri"])
        except CalendarError as link_error:
            return self._failed(request, customer_id, key, str(link_error))
        logger.info("Direct scheduling unavailable (%s); using a scheduling link", exc)
        outcome = BookingOutcome(
            booking_id=f"bk_{key}",
            status=BookingStatus.REQUIRES_ACTION,
            start_time=request.requested_start,
            timezone=request.timezone,
            location=request.location or self._settings.calendly.location,
            customer_name=request.customer_name,
            customer_email=request.customer_email,
            property_reference=request.property_reference,
            property_title=request.property_title,
            scheduling_url=link.get("booking_url"),
            event_type_name=event_type.get("name"),
            error="Direct scheduling is not enabled on this Calendly plan.",
        )
        self._persist(outcome, customer_id, key)
        return outcome

    # -- confirmation email -------------------------------------------------
    async def send_confirmation(
        self, booking_id: str, customer_id: str
    ) -> EmailOutcome:
        """Send the confirmation email for an already confirmed booking."""
        if not self.email_available or self._email is None:
            return EmailOutcome(
                sent=False,
                error="Confirmation email is not configured on this server.",
            )

        record = self._store.get_booking(booking_id)
        if record is None:
            return EmailOutcome(
                sent=False,
                error=(
                    "No booking was found for that reference, so no confirmation email "
                    "was sent. A viewing must be booked before a confirmation is emailed."
                ),
            )
        if record["status"] != BookingStatus.CONFIRMED.value:
            return EmailOutcome(
                sent=False,
                error=(
                    "That viewing is not confirmed, so no confirmation email was sent. "
                    "The booking has to succeed first."
                ),
            )
        if record["customer_id"] != customer_id:
            return EmailOutcome(
                sent=False, error="That booking belongs to a different conversation."
            )
        if record["email_sent"]:
            return EmailOutcome(
                sent=True,
                recipient=str(record["payload"].get("customer_email", "")),
                subject=str(record["payload"].get("email_subject", "")),
                duplicate_suppressed=True,
            )

        payload = record["payload"]
        recipient = str(payload.get("customer_email") or "")
        if not recipient:
            return EmailOutcome(sent=False, error="The booking has no email address to confirm.")

        subject = str(
            payload.get("email_subject")
            or f"{self._settings.gmail.subject_prefix}: {payload.get('property_title') or 'Property Viewing'}"
        )
        body = str(payload.get("email_body") or "")

        await self._emit("Sending your confirmation email...")

        try:
            outcome = await self._email.send_email(recipient, subject, body)
        except EmailSendError as exc:
            logger.error("Email send failed for booking %s: %s", booking_id, exc)
            return EmailOutcome(sent=False, recipient=recipient, subject=subject, error=str(exc))
        except Exception as exc:  # noqa: BLE001
            logger.error("Unexpected email failure for booking %s: %s", booking_id, exc)
            return EmailOutcome(sent=False, recipient=recipient, subject=subject, error=str(exc))

        if outcome.sent:
            self._store.mark_email_sent(booking_id)
        return outcome

    async def book_and_confirm(
        self, request: BookingRequest, customer_id: str
    ) -> tuple[BookingOutcome, EmailOutcome | None]:
        """Book, then email only if the booking actually succeeded."""
        outcome = await self.book(request, customer_id)
        if not outcome.confirmed:
            return outcome, None
        email_outcome = await self.send_confirmation(outcome.booking_id, customer_id)
        outcome.email_sent = email_outcome.sent
        return outcome, email_outcome

    # -- helpers ------------------------------------------------------------
    @staticmethod
    def _contains_start(slots: list[AvailabilitySlot], wanted: datetime) -> bool:
        target = wanted.astimezone(timezone.utc)
        return any(slot.start_time.astimezone(timezone.utc) == target for slot in slots)

    def _failed(
        self,
        request: BookingRequest,
        customer_id: str,
        key: str,
        message: str,
        alternatives: list[AvailabilitySlot] | None = None,
    ) -> BookingOutcome:
        outcome = BookingOutcome(
            booking_id=f"bk_{key}",
            status=BookingStatus.FAILED,
            customer_name=request.customer_name,
            customer_email=request.customer_email,
            property_reference=request.property_reference,
            property_title=request.property_title,
            timezone=request.timezone,
            alternatives=list(alternatives or []),
            error=message,
        )
        self._persist(outcome, customer_id, key)
        return outcome

    def _outcome_from_record(self, record: dict, duplicate: bool = False) -> BookingOutcome:
        """Rebuild a :class:`BookingOutcome` from a stored booking record."""
        payload = record.get("payload") or {}
        # The stored row also carries the rendered email subject and body, which
        # are not part of the outcome model, so only known fields are passed on.
        known_fields = set(BookingOutcome.model_fields)
        data = {key: value for key, value in payload.items() if key in known_fields}
        try:
            outcome = BookingOutcome.model_validate(data)
        except Exception:  # noqa: BLE001 - never fail because of a stored row
            logger.warning("Stored booking %s could not be parsed", record.get("booking_id"))
            outcome = BookingOutcome(
                booking_id=str(record.get("booking_id", "")),
                status=BookingStatus.FAILED,
                error="The stored booking record could not be read.",
            )
        outcome.email_sent = bool(record.get("email_sent"))
        if duplicate:
            outcome.notes = ["duplicate_request_suppressed"]
        return outcome

    def _persist(self, outcome: BookingOutcome, customer_id: str, key: str) -> None:
        payload = outcome.model_dump(mode="json")
        payload["email_subject"] = self._build_subject(outcome)
        payload["email_body"] = self._build_email_body(outcome)
        self._store.save_booking(
            {
                "booking_id": outcome.booking_id,
                "customer_id": customer_id,
                "idempotency_key": key,
                "status": outcome.status.value,
                "payload": payload,
                "email_sent": outcome.email_sent,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )

    def _build_subject(self, outcome: BookingOutcome) -> str:
        reference = outcome.property_title or outcome.property_reference or "Property"
        return f"{self._settings.gmail.subject_prefix}: {reference}"

    def _build_email_body(self, outcome: BookingOutcome) -> str:
        business = self._settings.business
        lines = [
            f"Hello {outcome.customer_name},",
            "",
            "Your property viewing is confirmed.",
            "",
        ]
        if outcome.property_title or outcome.property_reference:
            lines.append(
                f"Property: {outcome.property_title or outcome.property_reference}"
            )
        if outcome.start_time:
            local = outcome.start_time.astimezone(_business_tz(self._settings))
            lines.append(
                f"Start time: {local.strftime('%A, %d %B %Y at %H:%M')} "
                f"({self._settings.business.timezone})"
            )
            lines.append(
                f"Start time (UTC): {outcome.start_time.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC"
            )
            lines.append(f"Invitee timezone: {outcome.timezone}")
        if outcome.end_time:
            lines.append(
                f"End time: {outcome.end_time.astimezone(_business_tz(self._settings)).strftime('%H:%M')} "
                f"({self._settings.business.timezone})"
            )
        if outcome.location:
            lines.append(f"Meeting location: {outcome.location}")
        if outcome.event_type_name:
            lines.append(f"Event type: {outcome.event_type_name}")
        if outcome.event_uri:
            lines.append(f"Booking reference: {outcome.event_uri}")
        if outcome.reschedule_url:
            lines.append(f"Reschedule: {outcome.reschedule_url}")
        if outcome.cancel_url:
            lines.append(f"Cancel: {outcome.cancel_url}")
        lines.extend(
            [
                "",
                f"{business.name} - {business.location}",
                f"Business hours: {business.hours}",
                f"Contact: {business.contact_email}",
                "",
                "If you need to change anything, reply to this message and our team will help.",
            ]
        )
        return "\n".join(lines)
