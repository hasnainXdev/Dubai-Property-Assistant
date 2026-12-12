"""Booking continuity across turns and independence of the search capability."""

from __future__ import annotations

import json

import pytest
from langchain_core.messages import AIMessage

import agent.agent as agent_module
from agent.agent import run
from agent.prompts import build_system_prompt
from integrations.search import SearchHit
from tests.conftest import FakeSearchProvider
from tests.scripted_model import ScriptedChatModel

pytestmark = pytest.mark.asyncio


def _provider() -> FakeSearchProvider:
    return FakeSearchProvider(
        hits=[
            SearchHit(
                title="2 Bedroom Apartment in Dubai Marina",
                url="https://example.com/listings/marina-2br",
                source="example.com",
                snippet="2 bedroom apartment for sale in Dubai Marina, AED 1,250,000",
            ),
            SearchHit(
                title="Studio in Business Bay",
                url="https://example.com/listings/bay-studio",
                source="example.com",
                snippet="Studio apartment for rent in Business Bay, AED 45,000",
            ),
        ]
    )


async def test_search_results_are_remembered_for_the_next_turn(
    monkeypatch, settings, store, coordinator
):
    """The customer can refer back to a listing by position."""
    provider = _provider()
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_properties",
                        "args": {"location": "Dubai"},
                        "id": "call_1",
                    }
                ],
            ),
            AIMessage(content="Here are two options."),
            AIMessage(content="The second one is the Business Bay studio."),
        ]
    )
    monkeypatch.setattr(agent_module, "build_llm", lambda settings: model)

    await run(
        "Show me apartments in Dubai",
        customer_id="continuity",
        settings=settings,
        store=store,
        coordinator=coordinator,
        search_provider=provider,
    )

    context = store.all_context("continuity")
    assert "last_search" in context
    assert len(context["last_search"]["listings"]) == 2

    prompt = build_system_prompt(settings, context)
    assert "RECENT SEARCH RESULTS" in prompt
    assert "Dubai Marina" in prompt
    assert "Business Bay" in prompt


async def test_availability_slots_are_remembered(settings, store, coordinator):
    """The slots offered to the customer survive into the next turn."""
    from tools.calendly_tools import build_availability_tool

    tool = build_availability_tool(settings, coordinator, store=store, customer_id="slots")
    payload = json.loads(await tool.ainvoke({"date_from": "2099-01-01", "date_to": "2099-01-02"}))

    assert payload["slot_count"] == 1
    context = store.all_context("slots")
    assert "last_availability" in context
    assert context["last_availability"]["slots"]


async def test_search_works_without_any_booking_integration(settings, store):
    """Property search is independent of booking and email."""
    from tools.property_search import build_property_search_tool

    settings.calendly.token = ""
    settings.gmail.mcp_command = ""

    provider = _provider()
    tool = build_property_search_tool(settings, provider=provider)
    payload = json.loads(await tool.ainvoke({"location": "Dubai"}))

    assert payload["found_count"] == 2
    assert payload["listings"][0]["price"] == 1250000
    assert payload["listings"][0]["currency"] == "AED"


async def test_price_is_only_reported_when_the_source_states_it(settings, store):
    """A listing without a price in the source keeps an empty price."""
    from tools.property_search import build_property_search_tool

    provider = FakeSearchProvider(
        hits=[
            SearchHit(
                title="Penthouse in Palm Jumeirah",
                url="https://example.com/listings/palm-penthouse",
                source="example.com",
                snippet="Penthouse in Palm Jumeirah, 4 bedroom, contact for price",
            )
        ]
    )
    tool = build_property_search_tool(settings, provider=provider)
    payload = json.loads(await tool.ainvoke({"location": "Palm Jumeirah"}))

    listing = payload["listings"][0]
    assert listing["price"] is None
    assert listing["bedrooms"] == 4
    assert listing["property_type"] == "penthouse"
    assert "price" in listing["unverified_fields"]


async def test_availability_wording_is_only_reported_when_stated(settings, store):
    from tools.property_search import build_property_search_tool

    provider = FakeSearchProvider(
        hits=[
            SearchHit(
                title="Villa in Arabian Ranches",
                url="https://example.com/listings/ranches-villa",
                source="example.com",
                snippet="4 bedroom villa for sale in Arabian Ranches, AED 4,200,000",
            )
        ]
    )
    tool = build_property_search_tool(settings, provider=provider)
    payload = json.loads(await tool.ainvoke({"location": "Arabian Ranches"}))

    listing = payload["listings"][0]
    assert listing["availability"] == "for sale"
    assert listing["bedrooms"] == 4
    assert listing["price"] == 4200000


async def test_duplicate_listings_are_collapsed(settings, store):
    from tools.property_search import build_property_search_tool

    duplicate = SearchHit(
        title="2 Bedroom Apartment in Dubai Marina",
        url="https://example.com/listings/marina-2br?utm_source=google",
        source="example.com",
        snippet="2 bedroom apartment for sale in Dubai Marina, AED 1,250,000",
    )
    original = SearchHit(
        title="2 Bedroom Apartment in Dubai Marina",
        url="https://example.com/listings/marina-2br",
        source="example.com",
        snippet="2 bedroom apartment for sale in Dubai Marina, AED 1,250,000",
    )
    tool = build_property_search_tool(
        settings, provider=FakeSearchProvider(hits=[original, duplicate])
    )
    payload = json.loads(await tool.ainvoke({"location": "Dubai Marina"}))

    assert payload["found_count"] == 1
