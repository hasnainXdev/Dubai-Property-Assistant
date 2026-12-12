"""Booking to email dependency, idempotency and partial failure handling."""

from __future__ import annotations

from datetime import timedelta

import pytest

from agent.schemas import BookingRequest, BookingStatus
from integrations.calendly_client import CalendlySchedulingUnavailable
from services.booking_coordinator import BookingCoordinator

pytestmark = pytest.mark.asyncio


def _request(slot, email: str = "buyer@example.com", name: str = "Sara Khan"):
    return BookingRequest(
        customer_name=name,
        customer_email=email,
        requested_start=slot,
        timezone="Asia/Dubai",
        property_reference="https://example.com/listings/marina-2br",
        property_title="2 Bedroom Apartment, Dubai Marina",
    )


async def test_successful_booking_triggers_confirmation_email(
    settings, store, stub_calendly, stub_gmail
):
    """6. Successful booking triggers confirmation email delivery."""
    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )
    slot = stub_calendly.slots[0].start_time
    outcome, email = await coordinator.book_and_confirm(_request(slot), "c1")

    assert outcome.status == BookingStatus.CONFIRMED
    assert outcome.confirmed is True
    assert email is not None and email.sent is True
    assert len(stub_gmail.sent) == 1
    recipient, subject, body = stub_gmail.sent[0]
    assert recipient == "buyer@example.com"
    assert "Dubai Marina" in subject
    assert "Sara Khan" in body
    assert "Business Bay, Dubai" in body
    # The email has to carry the confirmed date, time, timezone and contact.
    assert "Start time:" in body
    assert "Asia/Dubai" in body
    assert "UTC" in body
    assert settings.business.contact_email in body
    assert settings.business.hours in body


async def test_failed_booking_never_sends_a_confirmation_email(
    settings, store, stub_calendly, stub_gmail
):
    """7. Failed booking never triggers confirmation email delivery."""
    stub_calendly.invitee_error = CalendlySchedulingUnavailable("paid plan required", 403)
    settings.calendly.allow_scheduling_link_fallback = False

    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )
    slot = stub_calendly.slots[0].start_time
    outcome, email = await coordinator.book_and_confirm(_request(slot), "c2")

    assert outcome.status == BookingStatus.FAILED
    assert email is None
    assert stub_gmail.sent == []


async def test_free_plan_fallback_returns_a_link_but_sends_no_email(
    settings, store, stub_calendly, stub_gmail
):
    """A fallback link is not a booking, so no confirmation is emailed."""
    stub_calendly.invitee_error = CalendlySchedulingUnavailable("paid plan required", 403)

    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )
    slot = stub_calendly.slots[0].start_time
    outcome, email = await coordinator.book_and_confirm(_request(slot), "c3")

    assert outcome.status == BookingStatus.REQUIRES_ACTION
    assert outcome.scheduling_url == "https://calendly.com/d/abc/45min"
    assert email is None
    assert stub_gmail.sent == []


async def test_failed_email_does_not_recreate_the_booking(
    settings, store, stub_calendly, stub_gmail
):
    """8. Failed email delivery does not recreate a successful booking."""
    from integrations.gmail_mcp_client import GmailMCPError

    stub_gmail.error = GmailMCPError("gmail server unreachable")
    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )
    slot = stub_calendly.slots[0].start_time

    outcome, email = await coordinator.book_and_confirm(_request(slot), "c4")

    assert outcome.status == BookingStatus.CONFIRMED
    assert email is not None and email.sent is False
    assert email.error
    assert len(stub_calendly.created_invitees) == 1

    # retrying only the email must not create a second booking
    stub_gmail.error = None
    retry = await coordinator.send_confirmation(outcome.booking_id, "c4")

    assert retry.sent is True
    assert len(stub_calendly.created_invitees) == 1
    assert len(stub_gmail.sent) == 1


async def test_repeated_booking_does_not_create_a_duplicate(
    settings, store, stub_calendly, stub_gmail
):
    """9. Repeated events do not produce duplicate bookings or emails."""
    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )
    slot = stub_calendly.slots[0].start_time
    request = _request(slot)

    first = await coordinator.book(request, "c5")
    second = await coordinator.book(request, "c5")

    assert first.booking_id == second.booking_id
    assert len(stub_calendly.created_invitees) == 1
    # The stored booking has to be read back faithfully, otherwise a repeated
    # request would be reported as a failure.
    assert second.status == BookingStatus.CONFIRMED
    assert second.confirmed is True
    assert second.start_time == first.start_time
    assert second.customer_email == "buyer@example.com"
    assert "duplicate_request_suppressed" in second.notes


async def test_repeated_confirmation_does_not_send_a_second_email(
    settings, store, stub_calendly, stub_gmail
):
    """9b. The confirmation email is only sent once per booking."""
    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )
    slot = stub_calendly.slots[0].start_time
    outcome = await coordinator.book(_request(slot), "c6")

    first = await coordinator.send_confirmation(outcome.booking_id, "c6")
    second = await coordinator.send_confirmation(outcome.booking_id, "c6")

    assert first.sent is True
    assert second.duplicate_suppressed is True
    assert len(stub_gmail.sent) == 1


async def test_email_without_a_booking_is_refused(
    settings, store, stub_calendly, stub_gmail
):
    """The model cannot send a confirmation for a booking that does not exist."""
    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )

    outcome = await coordinator.send_confirmation("bk_does_not_exist", "c7")

    assert outcome.sent is False
    assert "No booking was found" in (outcome.error or "")
    assert stub_gmail.sent == []


async def test_email_for_a_failed_booking_is_refused(
    settings, store, stub_calendly, stub_gmail
):
    """A failed booking never becomes emailable."""
    stub_calendly.invitee_error = CalendlySchedulingUnavailable("paid plan required", 403)
    settings.calendly.allow_scheduling_link_fallback = False
    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )
    slot = stub_calendly.slots[0].start_time
    outcome = await coordinator.book(_request(slot), "c8")
    assert outcome.status == BookingStatus.FAILED

    email = await coordinator.send_confirmation(outcome.booking_id, "c8")

    assert email.sent is False
    assert stub_gmail.sent == []


async def test_email_cannot_cross_customers(settings, store, stub_calendly, stub_gmail):
    """One customer cannot email another customer's booking."""
    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )
    slot = stub_calendly.slots[0].start_time
    outcome = await coordinator.book(_request(slot), "owner")

    email = await coordinator.send_confirmation(outcome.booking_id, "attacker")

    assert email.sent is False
    assert stub_gmail.sent == []


async def test_recipient_comes_from_the_booking_not_the_caller(
    settings, store, stub_calendly, stub_gmail
):
    """The confirmation goes to the address captured in the booking."""
    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )
    slot = stub_calendly.slots[0].start_time
    outcome = await coordinator.book(_request(slot, email="real@example.com"), "c9")

    await coordinator.send_confirmation(outcome.booking_id, "c9")

    assert stub_gmail.sent[0][0] == "real@example.com"


async def test_booking_is_kept_when_email_fails(settings, store, stub_calendly, stub_gmail):
    """The confirmed booking survives an email failure."""
    from integrations.gmail_mcp_client import GmailMCPError

    stub_gmail.error = GmailMCPError("boom")
    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )
    slot = stub_calendly.slots[0].start_time
    outcome = await coordinator.book(_request(slot), "c10")

    record = store.get_booking(outcome.booking_id)
    assert record is not None
    assert record["status"] == BookingStatus.CONFIRMED.value
    assert record["email_sent"] is False
    assert record["payload"]["customer_email"] == "buyer@example.com"


async def test_progress_messages_are_emitted_for_real_steps(
    settings, store, stub_calendly, stub_gmail
):
    """Progress labels match the operations that actually ran."""
    sent: list[str] = []

    async def sink(message: str) -> None:
        sent.append(message)

    coordinator = BookingCoordinator(
        settings=settings,
        store=store,
        calendly=stub_calendly,
        gmail=stub_gmail,
        progress=sink,
    )
    slot = stub_calendly.slots[0].start_time
    await coordinator.book_and_confirm(_request(slot), "c11")

    assert "Checking available viewing times..." in sent
    assert "Confirming your booking..." in sent
    assert "Sending your confirmation email..." in sent


async def test_booking_request_rejects_a_past_time(settings):
    from agent.schemas import utc_now

    with pytest.raises(ValueError):
        BookingRequest(
            customer_name="Sara",
            customer_email="sara@example.com",
            requested_start=utc_now() - timedelta(days=1),
            timezone="Asia/Dubai",
        )


async def test_booking_request_rejects_an_invalid_email(settings):
    with pytest.raises(ValueError):
        BookingRequest(
            customer_name="Sara",
            customer_email="not-an-email",
            requested_start=__import__("datetime").datetime.now(
                __import__("datetime").timezone.utc
            )
            + timedelta(days=1),
            timezone="Asia/Dubai",
        )
