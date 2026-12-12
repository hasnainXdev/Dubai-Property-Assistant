"""Shared test fixtures.

Every external service is mocked.  No test sends a real email, books a real
appointment or makes a paid search request.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.schemas import AvailabilitySlot, EmailOutcome  # noqa: E402
from config import Settings  # noqa: E402
from integrations.search import SearchHit, SearchProvider  # noqa: E402
from services.booking_coordinator import BookingCoordinator  # noqa: E402
from services.conversation_store import ConversationStore  # noqa: E402

BUSINESS_TZ = "Asia/Dubai"


def future_slot(days: int = 1, hour: int = 15) -> datetime:
    base = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    return (base + timedelta(days=days)).replace(hour=hour)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """A Settings object wired for tests."""
    config = Settings()
    config.llm.api_key = "test-llm-key"
    config.llm.model = "qwen/qwen3-14b"
    config.business.name = "Test Dubai Realty"
    config.business.location = "Dubai, United Arab Emirates"
    config.business.timezone = BUSINESS_TZ
    config.business.currency = "AED"
    config.business.hours = "Sunday to Thursday 9:00 AM - 7:00 PM"
    config.business.contact_email = "viewings@test-realty.example"
    config.business.booking_link = "https://calendly.com/test-realty/property-viewing"
    config.business.faq_1 = "We handle apartments, villas and townhouses across Dubai."
    config.business.faq_2 = "Service fee is 2 percent of the agreed sale price."
    config.storage.database_path = str(tmp_path / "test.sqlite3")
    config.storage.max_tool_iterations = 4
    config.search.max_results = 3
    config.calendly.token = "calendly-test-token"
    config.calendly.event_type_uri = "https://api.calendly.com/event_types/TEST"
    config.gmail.enabled = True
    config.gmail.mcp_command = "true"
    # Disable demo mode by default for tests
    config.demo.enabled = False
    config.demo.calendar = False
    config.demo.email = False
    config.calcom.username = ""
    config.calcom.event_slug = ""
    config.smtp.host = ""
    return config


@pytest.fixture
def store(settings: Settings) -> ConversationStore:
    return ConversationStore(settings.storage.database_path)


class FakeSearchProvider(SearchProvider):
    """Search provider returning a fixed list of hits."""

    name = "fake"

    def __init__(self, hits: list[SearchHit] | None = None, error: Exception | None = None):
        super().__init__(timeout=1.0, max_retries=0, backoff=0.01)
        self.hits = hits or []
        self.error = error
        self.queries: list[str] = []

    async def search(self, query: str, max_results: int) -> list[SearchHit]:
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        return self.hits[:max_results]


class StubCalendly:
    """Calendly client stand in."""

    def __init__(
        self,
        slots: list[AvailabilitySlot] | None = None,
        invitee_error: Exception | None = None,
        event_types: list[dict[str, Any]] | None = None,
    ) -> None:
        self.slots = slots if slots is not None else []
        self.invitee_error = invitee_error
        self.event_types = event_types or [
            {
                "uri": "https://api.calendly.com/event_types/TEST",
                "name": "Property Viewing",
                "duration": 45,
                "active": True,
                "kind": "solo",
            }
        ]
        self.created_invitees: list[dict[str, Any]] = []
        self.scheduling_links: list[dict[str, Any]] = []
        self.availability_calls = 0

    @property
    def configured(self) -> bool:
        return True

    @property
    def name(self) -> str:
        return "stub"

    async def get_current_user(self) -> dict[str, Any]:
        return {"uri": "https://api.calendly.com/users/TEST", "name": "Agent"}

    async def list_event_types(self, active_only: bool = True) -> list[dict[str, Any]]:
        return self.event_types

    async def resolve_event_type(self) -> dict[str, Any]:
        return self.event_types[0]

    async def resolve_event_type_uri(self) -> str:
        return str(self.event_types[0]["uri"])

    async def list_available_times(
        self, event_type_uri: str, start: datetime, end: datetime
    ) -> list[AvailabilitySlot]:
        self.availability_calls += 1
        return self.slots

    async def create_invitee(
        self,
        event_type_uri: str,
        start_time: datetime,
        email: str,
        name: str,
        timezone_name: str,
    ) -> dict[str, Any]:
        if self.invitee_error is not None:
            raise self.invitee_error
        self.created_invitees.append(
            {
                "event_type": event_type_uri,
                "start_time": start_time,
                "email": email,
                "name": name,
                "timezone": timezone_name,
            }
        )
        return {
            "uri": "https://api.calendly.com/scheduled_events/EVENT/invitees/INVITEE",
            "event": "https://api.calendly.com/scheduled_events/EVENT",
            "email": email,
            "name": name,
            "status": "active",
            "timezone": timezone_name,
            "reschedule_url": "https://calendly.com/reschedulings/INVITEE",
            "cancel_url": "https://calendly.com/cancellations/INVITEE",
        }

    async def create_scheduling_link(self, event_type_uri: str) -> dict[str, Any]:
        self.scheduling_links.append({"owner": event_type_uri})
        return {"booking_url": "https://calendly.com/d/abc/45min"}

    async def get_scheduled_event(self, event_uri: str) -> dict[str, Any]:
        invitee = self.created_invitees[-1]
        start = invitee["start_time"]
        return {
            "uri": event_uri,
            "start_time": start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "end_time": (start + timedelta(minutes=45))
            .astimezone(timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "location": {"kind": "physical", "location": "Business Bay, Dubai"},
        }


class StubGmail:
    """Gmail MCP client stand in."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.sent: list[tuple[str, str, str]] = []

    @property
    def configured(self) -> bool:
        return True

    @property
    def name(self) -> str:
        return "stub"

    async def send_email(self, to: str, subject: str, body: str) -> EmailOutcome:
        if self.error is not None:
            raise self.error
        self.sent.append((to, subject, body))
        return EmailOutcome(sent=True, recipient=to, subject=subject, message_id="msg-123")


@pytest.fixture
def stub_calendly() -> StubCalendly:
    return StubCalendly(slots=[AvailabilitySlot(start_time=future_slot(), invitees_remaining=1)])


@pytest.fixture
def stub_gmail() -> StubGmail:
    return StubGmail()


@pytest.fixture
def coordinator(
    settings: Settings,
    store: ConversationStore,
    stub_calendly: StubCalendly,
    stub_gmail: StubGmail,
) -> BookingCoordinator:
    return BookingCoordinator(
        settings=settings,
        store=store,
        calendly=stub_calendly,  # type: ignore[arg-type]
        gmail=stub_gmail,  # type: ignore[arg-type]
    )


@pytest.fixture
def progress_messages() -> list[str]:
    return []
