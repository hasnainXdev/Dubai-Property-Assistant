"""WhatsApp webhook contract, progress messages and conversation isolation."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

import agent.agent as agent_module
import channels.whatsapp as whatsapp_channel
import main as main_module
from services.conversation_store import ConversationStore
from tests.conftest import FakeSearchProvider
from tests.scripted_model import ScriptedChatModel

pytestmark = pytest.mark.asyncio


class StubWhatsAppClient:
    """Records what would have been sent to WhatsApp."""

    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []
        self.configured = True

    async def send_text(self, to: str, body: str) -> dict[str, Any]:
        self.messages.append((to, body))
        return {"messages": [{"id": f"wamid.{len(self.messages)}"}]}


def _payload(text: str = "Hello", sender: str = "971500000000", message_id: str = "wamid.1"):
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "0",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"display_phone_number": "971500000001"},
                            "messages": [
                                {
                                    "from": sender,
                                    "id": message_id,
                                    "timestamp": "1700000000",
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


@pytest.fixture
def http(monkeypatch, settings, store) -> TestClient:
    """A test client with the agent and WhatsApp client mocked."""
    client = StubWhatsAppClient()
    monkeypatch.setattr(
        whatsapp_channel, "get_whatsapp_client", lambda settings=None: client
    )
    monkeypatch.setattr(main_module, "get_store", lambda: store)
    monkeypatch.setattr(
        main_module,
        "settings",
        settings,
    )
    return TestClient(main_module.app), client


async def test_webhook_accepts_a_message_and_sends_the_reply(monkeypatch, http, store):
    """14. The existing WhatsApp request/response contract stays compatible."""
    api, client = http
    model = ScriptedChatModel(
        responses=[AIMessage(content="Our hours are 9:00 AM to 7:00 PM Sunday to Thursday.")]
    )
    monkeypatch.setattr(agent_module, "build_llm", lambda settings: model)

    response = api.post("/webhook/whatsapp", json=_payload())

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "accepted"
    assert body["message_id"] == "wamid.1"

    assert len(client.messages) == 1
    to, text = client.messages[0]
    assert to == "971500000000"
    assert "9:00 AM" in text


async def test_duplicate_delivery_is_dropped(monkeypatch, http):
    """A repeated webhook delivery does not produce a second reply."""
    api, client = http
    model = ScriptedChatModel(
        responses=[AIMessage(content="Sure."), AIMessage(content="Sure again.")]
    )
    monkeypatch.setattr(agent_module, "build_llm", lambda settings: model)

    first = api.post("/webhook/whatsapp", json=_payload())
    second = api.post("/webhook/whatsapp", json=_payload())

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["status"] == "duplicate"
    assert len(client.messages) == 1


async def test_non_text_messages_are_ignored(http):
    api, client = http
    payload = _payload()
    payload["entry"][0]["changes"][0]["value"]["messages"][0]["type"] = "image"
    payload["entry"][0]["changes"][0]["value"]["messages"][0].pop("text")

    response = api.post("/webhook/whatsapp", json=payload)

    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert client.messages == []


async def test_empty_payload_is_ignored(http):
    api, client = http
    response = api.post("/webhook/whatsapp", json={})
    assert response.status_code == 200
    assert response.json()["status"] == "ignored"


async def test_progress_message_precedes_the_final_reply(monkeypatch, http):
    """Progress messages reflect real operations and arrive before the reply."""
    api, client = http
    from integrations.search import SearchHit

    provider = FakeSearchProvider(
        hits=[SearchHit(title="Villa in Dubai Hills", url="https://e.com/1", source="e.com")]
    )
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_properties",
                        "args": {"location": "Dubai Hills Estate"},
                        "id": "call_1",
                    }
                ],
            ),
            AIMessage(content="Here is what I found in Dubai Hills Estate."),
        ]
    )
    monkeypatch.setattr(agent_module, "build_llm", lambda settings: model)
    monkeypatch.setattr(
        agent_module,
        "build_tools",
        _patched_tools(provider),
    )

    api.post("/webhook/whatsapp", json=_payload(text="Find me a villa in Dubai Hills"))

    bodies = [body for _, body in client.messages]
    assert bodies[0] == "🔍 Searching Dubai property listings..."
    assert "Here is what I found" in bodies[-1]


async def test_customers_do_not_share_conversation_state(monkeypatch, settings, store):
    """11. Different WhatsApp customers cannot see each other's state."""
    from agent.agent import run

    model = ScriptedChatModel(
        responses=[
            AIMessage(content="Your budget is noted."),
            AIMessage(content="I do not have a budget from earlier."),
        ]
    )
    monkeypatch.setattr(agent_module, "build_llm", lambda settings: model)

    await run("My budget is 2 million", customer_id="customer-a", settings=settings, store=store)
    await run("What is my budget?", customer_id="customer-b", settings=settings, store=store)

    second_turn = model.seen[1]
    system_text = second_turn[0].content
    assert "2 million" not in system_text

    history_b = store.load_messages("customer-b")
    assert all("budget is 2 million" not in entry["content"] for entry in history_b)

    history_a = store.load_messages("customer-a")
    assert any("budget is 2 million" in entry["content"] for entry in history_a)


async def test_conversation_state_survives_a_new_store_instance(settings):
    """The conversation store is durable across restarts."""
    from agent.agent import run

    store_a = ConversationStore(settings.storage.database_path)
    store_a.save_messages("durable", [{"role": "user", "content": "I live in JVC"}])

    store_b = ConversationStore(settings.storage.database_path)
    messages = store_b.load_messages("durable")
    assert messages == [{"role": "user", "content": "I live in JVC"}]


async def test_health_and_capability_endpoints(http):
    api, _ = http
    health = api.get("/health").json()
    assert health["status"] == "healthy"
    assert "llm_reachable" in health
    assert "llm_model" in health
    capabilities = api.get("/capabilities").json()
    assert "integrations" in capabilities
    assert capabilities["business"]["timezone"] == "Asia/Dubai"


def _patched_tools(provider):
    """Wrap build_tools so the search provider is the fake one."""
    from tools import registry

    original = registry.build_tools

    def wrapper(settings, store, customer_id, progress=None, search_provider=None, coordinator=None):
        return original(
            settings,
            store,
            customer_id,
            progress=progress,
            search_provider=provider,
            coordinator=coordinator,
        )

    return wrapper
