"""The booking state guard: no confirmed booking, no booking claim."""

from __future__ import annotations

import pytest

from agent.reply_guard import enforce_booking_state
from agent.schemas import BookingRequest, BookingStatus
from services.booking_coordinator import BookingCoordinator

pytestmark = pytest.mark.asyncio


async def test_claim_is_removed_when_no_booking_exists(settings, store):
    answer = "Your viewing is confirmed for Tuesday at 3:00 PM in Dubai Marina."
    guarded = enforce_booking_state(answer, store, "nobody")

    assert "Your viewing is confirmed" not in guarded
    assert "No viewing is confirmed yet" in guarded


async def test_claim_is_kept_when_a_confirmed_booking_exists(
    settings, store, stub_calendly, stub_gmail
):
    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )
    slot = stub_calendly.slots[0].start_time
    request = BookingRequest(
        customer_name="Sara",
        customer_email="sara@example.com",
        requested_start=slot,
        timezone="Asia/Dubai",
    )
    outcome = await coordinator.book(request, "booked")

    answer = "Your viewing is confirmed for the scheduled slot."
    guarded = enforce_booking_state(answer, store, "booked")

    assert guarded == answer
    assert outcome.status == BookingStatus.CONFIRMED


async def test_claim_is_removed_after_a_failed_booking(settings, store, stub_calendly, stub_gmail):
    from integrations.calendly_client import CalendlySchedulingUnavailable

    stub_calendly.invitee_error = CalendlySchedulingUnavailable("paid plan required", 403)
    settings.calendly.allow_scheduling_link_fallback = False
    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )
    slot = stub_calendly.slots[0].start_time
    request = BookingRequest(
        customer_name="Sara",
        customer_email="sara@example.com",
        requested_start=slot,
        timezone="Asia/Dubai",
    )
    await coordinator.book(request, "failed-customer")

    answer = "Your viewing is confirmed and I have booked it for you."
    guarded = enforce_booking_state(answer, store, "failed-customer")

    assert "Your viewing is confirmed" not in guarded
    assert "did not go through" in guarded


async def test_a_question_about_booking_is_not_removed(settings, store):
    answer = "What is the best day for you to come and see the apartment?"
    guarded = enforce_booking_state(answer, store, "nobody")

    assert guarded == answer
