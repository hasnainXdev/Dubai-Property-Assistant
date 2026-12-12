"""Tool registry.

Builds the set of tools for a single conversation.  The tools are created per
request because the booking and email tools are bound to one customer id and
one progress reporter.

Property search is completely independent from the booking and email workflow:
it has its own provider, its own error handling and no shared state with the
coordinator.
"""

from __future__ import annotations

import logging
from typing import Any

from langchain_core.tools import BaseTool

from config import Settings
from integrations.calendar_base import (
    CalComProvider,
    CalendarProvider,
    DemoCalendarProvider,
)
from integrations.email_base import DemoEmailClient, GmailMCPClient, SmtpEmailClient
from integrations.search import SearchProvider
from services.booking_coordinator import BookingCoordinator
from services.conversation_store import ConversationStore
from tools.calendly_tools import build_availability_tool, build_booking_tool
from tools.gmail_tools import build_confirmation_tool
from tools.property_search import build_property_search_tool

logger = logging.getLogger(__name__)


def _build_calendar_provider(settings: Settings, store: ConversationStore) -> CalendarProvider:
    """Create the calendar provider based on configuration."""
    if settings.demo.enabled and settings.demo.calendar:
        return DemoCalendarProvider(
            settings=settings,
            store=store,
            slot_interval_minutes=settings.demo.slot_interval_minutes,
            days_ahead=settings.demo.days_ahead,
            start_hour=settings.demo.start_hour,
            end_hour=settings.demo.end_hour,
            working_days=settings.demo.working_days,
            location=settings.demo.location,
            event_name=settings.demo.event_name,
            event_duration_minutes=settings.demo.event_duration_minutes,
        )
    if settings.calcom.configured:
        return CalComProvider(
            username=settings.calcom.username,
            event_slug=settings.calcom.event_slug,
            api_base=settings.calcom.api_base,
            api_version=settings.calcom.api_version,
            timeout=settings.calcom.timeout,
            api_key=settings.calcom.api_key,
        )
    # Default: Calendly
    from integrations.calendar_base import CalendlyProvider

    return CalendlyProvider(
        token=settings.calendly.token,
        api_base=settings.calendly.api_base,
        timeout=settings.calendly.timeout,
        configured_event_type_uri=settings.calendly.event_type_uri,
    )


def _build_email_provider(settings: Settings) -> Any:
    """Create the email provider based on configuration."""
    if settings.demo.enabled and settings.demo.email:
        return DemoEmailClient(outbox_path=settings.demo.outbox_path)
    if settings.smtp.configured:
        return SmtpEmailClient(
            host=settings.smtp.host,
            port=settings.smtp.port,
            username=settings.smtp.username,
            password=settings.smtp.password,
            use_tls=settings.smtp.use_tls,
            from_email=settings.smtp.from_email,
            from_name=settings.smtp.from_name,
            timeout=settings.smtp.timeout,
        )
    # Default: Gmail MCP
    return GmailMCPClient(
        command=settings.gmail.mcp_command,
        args=settings.gmail.command_args,
        env=settings.gmail.env_overrides,
        url=settings.gmail.mcp_url,
        tool_name=settings.gmail.tool_name,
        sender_email=settings.gmail.sender_email,
        sender_name=settings.gmail.sender_name,
        timeout=settings.gmail.timeout,
        connect_timeout=settings.gmail.connect_timeout,
    )


def build_coordinator(
    settings: Settings,
    store: ConversationStore,
    customer_id: str,
    progress: Any = None,
    calendar: CalendarProvider | None = None,
    email: Any = None,
) -> BookingCoordinator:
    """Create the coordinator for one customer."""
    if calendar is None:
        calendar = _build_calendar_provider(settings, store)
    if email is None:
        email = _build_email_provider(settings)

    return BookingCoordinator(
        settings=settings,
        store=store,
        calendly=calendar,  # type: ignore[arg-type] - provider matches protocol
        gmail=email,
        progress=progress,
    )


def build_tools(
    settings: Settings,
    store: ConversationStore,
    customer_id: str,
    progress: Any = None,
    search_provider: SearchProvider | None = None,
    coordinator: BookingCoordinator | None = None,
) -> list[BaseTool]:
    """Return the tools the model may call for this conversation."""
    tools: list[BaseTool] = []

    tools.append(
        build_property_search_tool(
            settings,
            provider=search_provider,
            progress=progress,
            store=store,
            customer_id=customer_id,
        )
    )

    active_coordinator = coordinator or build_coordinator(
        settings, store, customer_id, progress=progress
    )

    if active_coordinator.booking_available:
        tools.append(
            build_availability_tool(
                settings,
                active_coordinator,
                progress=progress,
                store=store,
                customer_id=customer_id,
            )
        )
        tools.append(
            build_booking_tool(
                settings,
                active_coordinator,
                customer_id=customer_id,
                progress=progress,
            )
        )

    if active_coordinator.email_available:
        tools.append(build_confirmation_tool(active_coordinator, customer_id, progress=progress))

    logger.info(
        "Built %s tools for customer %s (booking=%s, email=%s, calendar=%s, email_provider=%s)",
        len(tools),
        customer_id or "-",
        active_coordinator.booking_available,
        active_coordinator.email_available,
        settings.calendar_provider,
        settings.email_provider,
    )
    return tools