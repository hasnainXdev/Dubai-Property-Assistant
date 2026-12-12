"""Agent graph behaviour: intent routing, tool use, truthfulness, bounds."""

from __future__ import annotations

import json

import pytest
from langchain_core.messages import AIMessage

import agent.agent as agent_module
from agent.agent import run
from agent.prompts import build_system_prompt
from integrations.search import SearchHit
from services.progress import ProgressReporter
from tests.conftest import FakeSearchProvider
from tests.scripted_model import ScriptedChatModel

pytestmark = pytest.mark.asyncio


def _install(monkeypatch, model: ScriptedChatModel) -> None:
    monkeypatch.setattr(agent_module, "build_llm", lambda settings: model)


async def test_faq_is_answered_without_calling_a_tool(
    monkeypatch, settings, store, coordinator
):
    """1. Ordinary property FAQ answered without a tool call."""
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content=(
                    "We are open Sunday to Thursday 9:00 AM to 7:00 PM and Friday "
                    "2:00 PM to 7:00 PM."
                )
            )
        ]
    )
    _install(monkeypatch, model)

    reply = await run(
        "What are your hours?",
        customer_id="faq",
        settings=settings,
        store=store,
        coordinator=coordinator,
    )

    assert "9:00 AM" in reply
    first_turn = model.seen[0]
    assert not any(getattr(message, "tool_calls", None) for message in first_turn)


async def test_property_request_invokes_the_search_tool(
    monkeypatch, settings, store, coordinator
):
    """2. Property search invokes the real search-tool interface."""
    provider = FakeSearchProvider()
    provider.hits = [
        SearchHit(
            title="2 Bedroom Apartment for Sale in Dubai Marina",
            url="https://example.com/listings/marina-2br",
            source="example.com",
            snippet="2 bedroom apartment for sale in Dubai Marina, AED 1,250,000",
        )
    ]
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_properties",
                        "args": {
                            "location": "Dubai Marina",
                            "property_type": "apartment",
                            "bedrooms": 2,
                        },
                        "id": "call_1",
                    }
                ],
            ),
            AIMessage(content="I found one matching apartment in Dubai Marina."),
        ]
    )
    _install(monkeypatch, model)

    reply = await run(
        "I want to view a two-bedroom apartment in Dubai Marina.",
        customer_id="search",
        settings=settings,
        store=store,
        coordinator=coordinator,
        search_provider=provider,
    )

    assert provider.queries, "the search provider was never called"
    assert "Dubai Marina" in provider.queries[0]
    assert "Dubai Marina" in reply
    # the tool result was fed back to the model
    assert len(model.seen) >= 2


async def test_search_results_never_invent_missing_fields(
    settings, store, coordinator
):
    """3. Search results are presented without inventing missing fields."""
    from integrations.search import SearchHit

    provider = FakeSearchProvider(
        hits=[
            SearchHit(
                title="Studio in Business Bay",
                url="https://example.com/listings/bay-studio",
                source="example.com",
                snippet="Bright studio apartment in Business Bay. Price on request.",
            )
        ]
    )
    from tools.property_search import build_property_search_tool

    tool = build_property_search_tool(settings, provider=provider)
    raw = await tool.ainvoke({"location": "Business Bay"})
    payload = json.loads(raw)

    assert payload["found_count"] == 1
    listing = payload["listings"][0]
    assert listing["price"] is None
    assert listing["bedrooms"] is None
    assert "price" in listing["unverified_fields"]
    assert listing["title"] == "Studio in Business Bay"


async def test_booking_tool_rejects_missing_information(settings, store):
    """4. Missing booking information triggers a concise clarification."""
    from tools.calendly_tools import build_booking_tool
    from services.booking_coordinator import BookingCoordinator

    coordinator = BookingCoordinator(settings=settings, store=store)
    tool = build_booking_tool(settings, coordinator, customer_id="c1")

    raw = await tool.ainvoke(
        {
            "customer_name": "Sara",
            "customer_email": "not-an-email",
            "requested_start": "2099-01-01T15:00:00",
        }
    )
    payload = json.loads(raw)

    assert payload["booking_created"] is False
    assert "error" in payload
    assert store.find_booking_by_idempotency_key("nope") is None


async def test_agent_asks_for_only_the_next_missing_detail(
    monkeypatch, settings, store, coordinator
):
    """4b. The model asks for the next required field instead of guessing."""
    model = ScriptedChatModel(
        responses=[
            AIMessage(content="Happy to book that. What email address should I send the confirmation to?")
        ]
    )
    _install(monkeypatch, model)

    reply = await run(
        "I want to view a 2 bed apartment in JVC tomorrow.",
        customer_id="clarify",
        settings=settings,
        store=store,
        coordinator=coordinator,
    )

    assert "email" in reply.lower()
    assert not any(getattr(message, "tool_calls", None) for message in model.seen[0])


async def test_unavailable_time_is_reported_with_real_alternatives(
    settings, store, stub_calendly, stub_gmail
):
    """5. Unavailable appointment times are handled correctly."""
    from agent.schemas import AvailabilitySlot, BookingRequest
    from datetime import datetime, timedelta, timezone
    from services.booking_coordinator import BookingCoordinator

    slot = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=2)
    slot = slot.replace(hour=10)
    stub_calendly.slots = [AvailabilitySlot(start_time=slot)]

    coordinator = BookingCoordinator(
        settings=settings, store=store, calendly=stub_calendly, gmail=stub_gmail
    )
    request = BookingRequest(
        customer_name="Omar",
        customer_email="omar@example.com",
        requested_start=slot + timedelta(hours=3),
        timezone="Asia/Dubai",
    )

    outcome = await coordinator.book(request, "c-unavailable")

    assert outcome.status.value == "failed"
    assert outcome.confirmed is False
    assert outcome.alternatives, "no alternative slots were offered"
    assert stub_calendly.created_invitees == []
    assert stub_gmail.sent == []


async def test_tool_loop_is_bounded(monkeypatch, settings, store, coordinator):
    """The graph cannot loop forever calling tools."""
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_properties",
                        "args": {"location": "Dubai"},
                        "id": f"call_{index}",
                    }
                ],
            )
            for index in range(40)
        ]
    )
    _install(monkeypatch, model)

    provider = FakeSearchProvider(hits=[])
    reply = await run(
        "Find me something",
        customer_id="looper",
        settings=settings,
        store=store,
        coordinator=coordinator,
        search_provider=provider,
    )

    assert isinstance(reply, str)
    assert len(provider.queries) <= settings.storage.max_tool_iterations + 2


async def test_unknown_tool_request_is_handled_gracefully(
    monkeypatch, settings, store, coordinator
):
    """A request for an action that is not configured does not break the turn."""
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "send_telegram_message",
                        "args": {"body": "hi"},
                        "id": "call_1",
                    }
                ],
            ),
            AIMessage(content="A consultant will arrange the viewing for you."),
        ]
    )
    _install(monkeypatch, model)

    reply = await run(
        "Book me a viewing tomorrow",
        customer_id="unknown-tool",
        settings=settings,
        store=store,
        coordinator=coordinator,
    )

    assert isinstance(reply, str)
    assert reply.strip()
    # The model was told the action is not available instead of the turn failing.
    tool_messages = [
        message
        for turn in model.seen
        for message in turn
        if getattr(message, "type", "") == "tool"
    ]
    assert tool_messages
    assert "not available" in str(tool_messages[0].content)


async def test_failures_produce_truthful_responses(settings, store, coordinator):
    """10. Search failures produce truthful customer-facing responses."""
    from tools.property_search import build_property_search_tool
    from integrations.search import SearchProviderError

    provider = FakeSearchProvider(error=SearchProviderError("upstream exploded"))
    tool = build_property_search_tool(settings, provider=provider)
    payload = json.loads(await tool.ainvoke({"location": "Dubai Marina"}))

    assert payload["found_count"] == 0
    assert payload["listings"] == []
    assert "error" in payload
    assert "could not be completed" in payload["error"].lower()


async def test_progress_messages_track_real_operations(settings, store, coordinator):
    """12. Progress messages correspond to actual operations."""
    sent: list[str] = []
    reporter = ProgressReporter(send=lambda message: _collect(sent, message))

    from integrations.search import SearchHit
    from tools.property_search import build_property_search_tool

    provider = FakeSearchProvider(
        hits=[SearchHit(title="Villa in Arabian Ranches", url="https://e.com/1", source="e.com")]
    )
    tool = build_property_search_tool(settings, provider=provider, progress=reporter)
    await tool.ainvoke({"location": "Arabian Ranches"})

    assert "🔍 Searching Dubai property listings..." in sent


async def test_no_progress_message_when_nothing_runs(settings, store, coordinator):
    """12b. No progress message is sent for an ordinary conversation."""
    sent: list[str] = []
    reporter = ProgressReporter(send=lambda message: _collect(sent, message))

    from agent.agent import run as agent_run

    model = ScriptedChatModel(responses=[AIMessage(content="Sure, happy to help.")])
    import agent.agent as agent_module

    original = agent_module.build_llm
    agent_module.build_llm = lambda settings: model
    try:
        await agent_run(
            "Hello",
            customer_id="quiet",
            progress=reporter,
            settings=settings,
            store=store,
            coordinator=coordinator,
        )
    finally:
        agent_module.build_llm = original

    assert sent == []


async def test_progress_messages_are_not_repeated(settings, store, coordinator):
    """12c. The same progress message is not sent twice in one request."""
    sent: list[str] = []
    reporter = ProgressReporter(send=lambda message: _collect(sent, message))

    await reporter.report("📅 Checking available viewing slots...")
    await reporter.report("📅 Checking available viewing slots...")

    assert sent == ["📅 Checking available viewing slots..."]


async def test_language_rules(settings):
    """13. English responses follow the language rules."""
    prompt = build_system_prompt(settings)
    assert "English only" in prompt
    assert "Roman Urdu" not in prompt
    assert "Urdu" not in prompt


async def test_system_prompt_describes_real_tool_state(settings):
    """The prompt reflects what is actually configured."""
    settings.calendly.token = ""
    settings.gmail.mcp_command = ""
    prompt = build_system_prompt(settings)
    assert "NOT configured" in prompt

    settings.calendly.token = "token"
    settings.gmail.mcp_command = "uvx"
    prompt = build_system_prompt(settings)
    assert "check_viewing_availability" in prompt
    assert "send_viewing_confirmation" in prompt


async def _collect(sink: list[str], message: str) -> None:
    sink.append(message)
