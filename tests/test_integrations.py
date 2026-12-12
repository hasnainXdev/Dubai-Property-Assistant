"""Integration clients: Calendly REST, WhatsApp REST and the Gmail MCP mapping."""

from __future__ import annotations

import json

import httpx
import pytest

from integrations.calendly_client import (
    CalendlyClient,
    CalendlyError,
    CalendlySchedulingUnavailable,
)
from integrations.gmail_mcp_client import GmailMCPClient, GmailMCPError
from services.whatsapp_client import WhatsAppClient, WhatsAppError

pytestmark = pytest.mark.asyncio


async def test_calendly_resolves_the_configured_event_type():
    """The configured event type is validated against the account."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/users/me":
            return httpx.Response(
                200,
                json={
                    "resource": {
                        "uri": "https://api.calendly.com/users/U1",
                        "current_organization": "https://api.calendly.com/organizations/O1",
                        "timezone": "Asia/Dubai",
                    }
                },
            )
        if request.url.path == "/event_types":
            return httpx.Response(
                200,
                json={
                    "collection": [
                        {
                            "uri": "https://api.calendly.com/event_types/E1",
                            "name": "Property Viewing",
                            "duration": 45,
                            "active": True,
                            "kind": "solo",
                        }
                    ],
                    "pagination": {"count": 1},
                },
            )
        return httpx.Response(404, json={"message": "not found"})

    client = CalendlyClient(
        token="token",
        configured_event_type_uri="https://api.calendly.com/event_types/E1",
        transport=httpx.MockTransport(handler),
    )
    event_type = await client.resolve_event_type()

    assert event_type["uri"] == "https://api.calendly.com/event_types/E1"
    assert "/users/me" in calls


async def test_calendly_rejects_an_unknown_configured_event_type():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/users/me":
            return httpx.Response(
                200,
                json={"resource": {"uri": "https://api.calendly.com/users/U1"}},
            )
        return httpx.Response(
            200, json={"collection": [], "pagination": {"count": 0}}
        )

    client = CalendlyClient(
        token="token",
        configured_event_type_uri="https://api.calendly.com/event_types/NOPE",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(CalendlyError):
        await client.resolve_event_type()


async def test_calendly_lists_available_times():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "collection": [
                    {
                        "status": "available",
                        "invitees_remaining": 1,
                        "start_time": "2026-11-02T10:00:00.000000Z",
                        "scheduling_url": "https://calendly.com/x/y",
                    }
                ]
            },
        )

    client = CalendlyClient(token="token", transport=httpx.MockTransport(handler))
    slots = await client.list_available_times(
        "https://api.calendly.com/event_types/E1",
        __import__("datetime").datetime(2026, 11, 1),
        __import__("datetime").datetime(2026, 11, 3),
    )

    assert len(slots) == 1
    assert slots[0].start_time.isoformat().startswith("2026-11-02T10:00:00")


async def test_calendly_creates_an_invitee_with_the_scheduling_api():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        captured["auth"] = request.headers.get("authorization")
        return httpx.Response(
            201,
            json={
                "resource": {
                    "uri": "https://api.calendly.com/scheduled_events/E/invitees/I",
                    "event": "https://api.calendly.com/scheduled_events/E",
                    "email": "buyer@example.com",
                    "name": "Sara",
                    "status": "active",
                    "timezone": "Asia/Dubai",
                }
            },
        )

    client = CalendlyClient(token="token", transport=httpx.MockTransport(handler))
    resource = await client.create_invitee(
        event_type_uri="https://api.calendly.com/event_types/E1",
        start_time=__import__("datetime").datetime(
            2026, 11, 2, 10, 0, tzinfo=__import__("datetime").timezone.utc
        ),
        email="buyer@example.com",
        name="Sara",
        timezone_name="Asia/Dubai",
    )

    assert resource["status"] == "active"
    assert captured["auth"] == "Bearer token"
    assert captured["body"]["event_type"] == "https://api.calendly.com/event_types/E1"
    assert captured["body"]["start_time"].endswith("Z")
    assert captured["body"]["invitee"]["email"] == "buyer@example.com"
    assert captured["body"]["invitee"]["timezone"] == "Asia/Dubai"


async def test_calendly_reports_a_forbidden_scheduling_api_distinctly():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={
                "title": "Permission Denied",
                "message": "The Scheduling API is only available on paid Calendly plans.",
            },
        )

    client = CalendlyClient(token="token", transport=httpx.MockTransport(handler))
    with pytest.raises(CalendlySchedulingUnavailable):
        await client.create_invitee(
            event_type_uri="https://api.calendly.com/event_types/E1",
            start_time=__import__("datetime").datetime(
                2026, 11, 2, 10, 0, tzinfo=__import__("datetime").timezone.utc
            ),
            email="buyer@example.com",
            name="Sara",
            timezone_name="Asia/Dubai",
        )


async def test_gmail_maps_arguments_onto_the_discovered_tool():
    """The Gmail MCP tool schema drives how the payload is built."""

    class FakeTool:
        name = "send_email"
        input_schema = {
            "type": "object",
            "properties": {
                "to": {"type": "array", "items": {"type": "string"}},
                "subject": {"type": "string"},
                "body": {"type": "string"},
            },
            "required": ["to", "subject", "body"],
        }

    client = GmailMCPClient(command="true")
    arguments = client.build_arguments(
        FakeTool(), "buyer@example.com", "Your viewing", "See you at 3pm"
    )

    assert arguments["to"] == ["buyer@example.com"]
    assert arguments["subject"] == "Your viewing"
    assert arguments["body"] == "See you at 3pm"


async def test_gmail_reports_a_missing_send_tool():
    class FakeTool:
        name = "search_threads"
        input_schema = {"type": "object", "properties": {}}

    client = GmailMCPClient(command="true")
    with pytest.raises(GmailMCPError):
        client.build_arguments(FakeTool(), "a@b.com", "s", "b")


async def test_gmail_without_configuration_reports_failure():
    client = GmailMCPClient(command="")
    outcome = await client.send_email("a@b.com", "s", "b")
    assert outcome.sent is False
    assert "not configured" in (outcome.error or "").lower()


async def test_whatsapp_client_sends_the_expected_payload():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        captured["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})

    client = WhatsAppClient(
        token="token", phone_number_id="12345", transport=httpx.MockTransport(handler)
    )
    result = await client.send_text("971500000000", "Hello there")

    assert result["messages"][0]["id"] == "wamid.1"
    assert captured["url"].endswith("/v25.0/12345/messages")
    assert captured["body"]["messaging_product"] == "whatsapp"
    assert captured["body"]["to"] == "971500000000"
    assert captured["body"]["text"]["body"] == "Hello there"
    assert captured["auth"] == "Bearer token"


async def test_whatsapp_client_raises_on_an_api_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "bad"}})

    client = WhatsAppClient(
        token="token", phone_number_id="12345", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(WhatsAppError):
        await client.send_text("971500000000", "Hello")
