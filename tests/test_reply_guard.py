"""The deterministic truthfulness guard applied to the final reply."""

from __future__ import annotations

import pytest

from agent.reply_guard import enforce_capabilities

pytestmark = pytest.mark.asyncio


async def test_booking_offer_is_corrected_when_booking_is_off(settings):
    settings.calendly.token = ""
    settings.business.booking_link = "https://calendly.com/dubai-property-hub/property-viewing"

    answer = (
        "Here are two apartments in Dubai Marina.\n\n"
        "Would you like to book a viewing for either one?"
    )
    guarded = enforce_capabilities(answer, settings)

    assert "Would you like to book" not in guarded
    assert "Here are two apartments" in guarded
    assert "not available" in guarded
    assert settings.business.booking_link in guarded


async def test_booking_offer_is_kept_when_booking_is_on(settings):
    settings.calendly.token = "token"

    answer = "Would you like to book a viewing for either one?"
    guarded = enforce_capabilities(answer, settings)

    assert guarded == answer


async def test_email_claim_is_corrected_when_email_is_off(settings):
    settings.gmail.enabled = False

    answer = "Your viewing is confirmed for Tuesday at 3:00 PM. I have sent you a confirmation email."
    guarded = enforce_capabilities(answer, settings)

    assert "I have sent you a confirmation email" not in guarded
    assert "not able to send a confirmation email" in guarded
    assert "confirmed for Tuesday at 3:00 PM" in guarded


async def test_email_claim_is_kept_when_email_is_on(settings):
    settings.gmail.enabled = True
    settings.gmail.mcp_command = "uvx"

    answer = "Your viewing is confirmed. I have sent you a confirmation email."
    guarded = enforce_capabilities(answer, settings)

    assert guarded == answer


async def test_a_negative_statement_is_not_removed(settings):
    settings.calendly.token = ""
    settings.gmail.enabled = False

    answer = "I could not book the viewing and I did not send an email."
    guarded = enforce_capabilities(answer, settings)

    assert guarded == answer


async def test_a_factual_statement_about_the_booking_link_is_kept(settings):
    settings.calendly.token = ""

    answer = "You can book a viewing yourself at https://calendly.com/example."
    guarded = enforce_capabilities(answer, settings)

    assert "You can book a viewing yourself" in guarded
