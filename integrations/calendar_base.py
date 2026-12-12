"""Calendar provider abstraction.

All calendar backends must implement this interface so the booking coordinator
can use any provider (Calendly, Cal.com, demo) without code changes.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Protocol

from agent.schemas import AvailabilitySlot

logger = logging.getLogger(__name__)


class CalendarError(RuntimeError):
    """Base error for calendar providers."""

    def __init__(self, message: str, status_code: int | None = None, payload: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


class SchedulingUnavailable(CalendarError):
    """Raised when direct scheduling is not permitted for this account/plan."""


class CalendarProvider(Protocol):
    """Protocol for all calendar providers."""

    async def resolve_event_type(self) -> dict[str, Any]: ...

    async def resolve_event_type_uri(self) -> str: ...

    async def list_available_times(
        self, event_type_uri: str, start: datetime, end: datetime
    ) -> list[AvailabilitySlot]: ...

    async def create_invitee(
        self,
        event_type_uri: str,
        start_time: datetime,
        email: str,
        name: str,
        timezone_name: str,
    ) -> dict[str, Any]: ...

    async def get_scheduled_event(self, event_uri: str) -> dict[str, Any]: ...

    async def create_scheduling_link(self, event_type_uri: str) -> dict[str, Any]: ...

    @property
    def configured(self) -> bool: ...

    @property
    def name(self) -> str: ...


class CalendlyProvider:
    """Existing Calendly implementation wrapped to the provider protocol."""

    def __init__(
        self,
        token: str,
        api_base: str = "https://api.calendly.com",
        timeout: float = 25.0,
        configured_event_type_uri: str = "",
        transport: Any = None,
    ) -> None:
        from integrations.calendly_client import (
            CalendlyClient,
            CalendlyError,
            CalendlySchedulingUnavailable,
        )

        self._client = CalendlyClient(
            token=token,
            api_base=api_base,
            timeout=timeout,
            configured_event_type_uri=configured_event_type_uri,
            transport=transport,
        )
        self._CalendlyError = CalendlyError
        self._CalendlySchedulingUnavailable = CalendlySchedulingUnavailable

    @property
    def configured(self) -> bool:
        return bool(self._client._token)

    @property
    def name(self) -> str:
        return "calendly"

    async def resolve_event_type(self) -> dict[str, Any]:
        return await self._client.resolve_event_type()

    async def resolve_event_type_uri(self) -> str:
        return await self._client.resolve_event_type_uri()

    async def list_available_times(
        self, event_type_uri: str, start: datetime, end: datetime
    ) -> list[AvailabilitySlot]:
        return await self._client.list_available_times(event_type_uri, start, end)

    async def create_invitee(
        self,
        event_type_uri: str,
        start_time: datetime,
        email: str,
        name: str,
        timezone_name: str,
    ) -> dict[str, Any]:
        try:
            return await self._client.create_invitee(
                event_type_uri, start_time, email, name, timezone_name
            )
        except self._CalendlySchedulingUnavailable:
            raise SchedulingUnavailable("Scheduling API not available on this plan", 403)
        except self._CalendlyError as exc:
            raise CalendarError(str(exc), exc.status_code, exc.payload)

    async def get_scheduled_event(self, event_uri: str) -> dict[str, Any]:
        try:
            return await self._client.get_scheduled_event(event_uri)
        except self._CalendlyError as exc:
            raise CalendarError(str(exc), exc.status_code, exc.payload)

    async def create_scheduling_link(self, event_type_uri: str) -> dict[str, Any]:
        try:
            return await self._client.create_scheduling_link(event_type_uri)
        except self._CalendlyError as exc:
            raise CalendarError(str(exc), exc.status_code, exc.payload)


class DemoCalendarProvider:
    """Deterministic in-process calendar for demos.

    Generates slots from business hours, persists bookings to SQLite so
    availability shrinks after a booking, and survives restarts.  Zero
    external dependencies.
    """

    def __init__(
        self,
        settings: Any,
        store: Any,
        slot_interval_minutes: int = 60,
        days_ahead: int = 14,
        start_hour: int = 9,
        end_hour: int = 18,
        working_days: str = "0,1,2,3,4",  # Mon-Fri
        location: str = "Business Bay, Dubai, United Arab Emirates",
        event_name: str = "Property Viewing",
        event_duration_minutes: int = 45,
    ) -> None:
        self._settings = settings
        self._store = store
        self._slot_interval = slot_interval_minutes
        self._days_ahead = days_ahead
        self._start_hour = start_hour
        self._end_hour = end_hour
        self._working_days = {int(d.strip()) for d in working_days.split(",") if d.strip()}
        self._location = location
        self._event_name = event_name
        self._event_duration = event_duration_minutes
        self._event_uri = "demo://event_types/property-viewing"
        self._initialized = False

    @property
    def configured(self) -> bool:
        return True

    @property
    def name(self) -> str:
        return "demo"

    async def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        await self._store._initialise_demo_calendar()
        self._initialized = True

    async def resolve_event_type(self) -> dict[str, Any]:
        return {
            "uri": self._event_uri,
            "name": self._event_name,
            "duration": self._event_duration,
            "active": True,
            "kind": "solo",
        }

    async def resolve_event_type_uri(self) -> str:
        return self._event_uri

    async def list_available_times(
        self, event_type_uri: str, start: datetime, end: datetime
    ) -> list[AvailabilitySlot]:
        await self._ensure_initialized()
        from datetime import timedelta, timezone
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(self._settings.business.timezone)
        now = datetime.now(tz)
        if start.tzinfo is None:
            start = start.replace(tzinfo=tz)
        if end.tzinfo is None:
            end = end.replace(tzinfo=tz)
        if start < now:
            start = now + timedelta(minutes=30)

        booked = await self._store.get_demo_booked_slots(start, end)

        slots: list[AvailabilitySlot] = []
        current = start
        while current <= end:
            if current.weekday() in self._working_days:
                slot_start = current.replace(hour=self._start_hour, minute=0, second=0, microsecond=0)
                slot_end = slot_start.replace(hour=self._end_hour, minute=0, second=0, microsecond=0)
                while slot_start + timedelta(minutes=self._event_duration) <= slot_end:
                    if slot_start >= start and slot_start < end:
                        if slot_start not in booked:
                            slots.append(
                                AvailabilitySlot(
                                    start_time=slot_start.astimezone(timezone.utc),
                                    invitees_remaining=1,
                                    scheduling_url=None,
                                )
                            )
                    slot_start += timedelta(minutes=self._slot_interval)
            current += timedelta(days=1)
        return slots

    async def create_invitee(
        self,
        event_type_uri: str,
        start_time: datetime,
        email: str,
        name: str,
        timezone_name: str,
    ) -> dict[str, Any]:
        await self._ensure_initialized()
        from datetime import timedelta, timezone
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(timezone_name)
        if start_time.tzinfo is None:
            start_time = start_time.replace(tzinfo=tz)

        # Check if slot is already booked
        booked = await self._store.get_demo_booked_slots(start_time, start_time + timedelta(minutes=1))
        if start_time in booked:
            raise CalendarError("The requested time has just been booked by someone else", 409)

        booking_id = f"demo_{abs(hash((email, start_time.isoformat()))) % 10000000:07d}"
        event_uri = f"demo://scheduled_events/{booking_id}"
        invitee_uri = f"demo://invitees/{booking_id}"

        await self._store.save_demo_booking(
            {
                "booking_id": booking_id,
                "event_uri": event_uri,
                "invitee_uri": invitee_uri,
                "start_time": start_time.isoformat(),
                "end_time": (start_time + timedelta(minutes=self._event_duration)).isoformat(),
                "email": email,
                "name": name,
                "timezone": timezone_name,
                "location": self._location,
            }
        )

        return {
            "uri": invitee_uri,
            "event": event_uri,
            "email": email,
            "name": name,
            "status": "active",
            "timezone": timezone_name,
            "reschedule_url": f"https://calendly.com/reschedulings/{booking_id}",
            "cancel_url": f"https://calendly.com/cancellations/{booking_id}",
        }

    async def get_scheduled_event(self, event_uri: str) -> dict[str, Any]:
        await self._ensure_initialized()
        booking = await self._store.get_demo_booking_by_event_uri(event_uri)
        if not booking:
            raise CalendarError("Event not found", 404)
        return {
            "uri": booking["event_uri"],
            "start_time": booking["start_time"],
            "end_time": booking["end_time"],
            "location": {"kind": "physical", "location": booking.get("location", self._location)},
        }

    async def create_scheduling_link(self, event_type_uri: str) -> dict[str, Any]:
        # Demo doesn't have a public booking page; return a placeholder
        return {"booking_url": f"https://calendly.com/demo/property-viewing?mode=demo"}


class CalComProvider:
    """Cal.com v2 API provider — free tier supports booking creation."""

    def __init__(
        self,
        username: str,
        event_slug: str,
        api_base: str = "https://api.cal.com",
        api_version: str = "2024-08-13",
        timeout: float = 25.0,
        api_key: str = "",
    ) -> None:
        import httpx

        self._username = username
        self._event_slug = event_slug
        self._api_base = api_base.rstrip("/")
        self._api_version = api_version
        self._timeout = timeout
        self._api_key = api_key
        self._transport = None

    @property
    def configured(self) -> bool:
        return bool(self._username and self._event_slug)

    @property
    def name(self) -> str:
        return "calcom"

    def _headers(self) -> dict[str, str]:
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "cal-api-version": self._api_version,
        }
        if self._api_key:
            h["Authorization"] = f"Bearer {self._api_key}"
        return h

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        import httpx

        url = f"{self._api_base}{path}"
        async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
            try:
                response = await client.request(method, url, headers=self._headers(), **kwargs)
            except httpx.HTTPError as exc:
                raise CalendarError(f"Cal.com request failed: {exc}") from exc
        if response.status_code >= 400:
            try:
                payload = response.json()
            except ValueError:
                payload = response.text[:500]
            raise CalendarError(
                f"Cal.com returned HTTP {response.status_code}: {payload}",
                response.status_code,
                payload,
            )
        if not response.content:
            return {}
        return response.json()

    async def resolve_event_type(self) -> dict[str, Any]:
        return {
            "uri": f"calcom://event_types/{self._username}/{self._event_slug}",
            "name": self._event_slug,
            "duration": 45,
            "active": True,
            "kind": "solo",
        }

    async def resolve_event_type_uri(self) -> str:
        return f"calcom://event_types/{self._username}/{self._event_slug}"

    async def list_available_times(
        self, event_type_uri: str, start: datetime, end: datetime
    ) -> list[AvailabilitySlot]:
        from datetime import timezone

        params = {
            "username": self._username,
            "eventSlug": self._event_slug,
            "startTime": start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "endTime": end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        data = await self._request("GET", "/v2/slots", params=params)
        slots: list[AvailabilitySlot] = []
        for day, day_slots in (data.get("data") or {}).get("slots", {}).items():
            for slot in day_slots:
                try:
                    slot_start = datetime.fromisoformat(slot.get("time", "").replace("Z", "+00:00"))
                except (ValueError, AttributeError):
                    continue
                if slot_start.tzinfo is None:
                    slot_start = slot_start.replace(tzinfo=timezone.utc)
                slots.append(
                    AvailabilitySlot(
                        start_time=slot_start.astimezone(timezone.utc),
                        invitees_remaining=1,
                        scheduling_url=None,
                    )
                )
        return sorted(slots, key=lambda s: s.start_time)

    async def create_invitee(
        self,
        event_type_uri: str,
        start_time: datetime,
        email: str,
        name: str,
        timezone_name: str,
    ) -> dict[str, Any]:
        from datetime import timezone

        payload = {
            "eventTypeSlug": self._event_slug,
            "username": self._username,
            "start": start_time.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "attendee": {"name": name, "email": email, "timeZone": timezone_name},
        }
        data = await self._request("POST", "/v2/bookings", json=payload)
        booking = data.get("data") or {}
        return {
            "uri": f"calcom://bookings/{booking.get('uid')}",
            "event": f"calcom://bookings/{booking.get('uid')}",
            "email": email,
            "name": name,
            "status": "active" if booking.get("status") == "ACCEPTED" else "pending",
            "timezone": timezone_name,
            "reschedule_url": f"https://cal.com/{self._username}/{self._event_slug}/{booking.get('uid')}/reschedule",
            "cancel_url": f"https://cal.com/{self._username}/{self._event_slug}/{booking.get('uid')}/cancel",
        }

    async def get_scheduled_event(self, event_uri: str) -> dict[str, Any]:
        booking_uid = event_uri.replace("calcom://bookings/", "")
        data = await self._request("GET", f"/v2/bookings/{booking_uid}")
        booking = data.get("data") or {}
        return {
            "uri": event_uri,
            "start_time": booking.get("startTime"),
            "end_time": booking.get("endTime"),
            "location": {"kind": "physical", "location": booking.get("location", "")},
        }

    async def create_scheduling_link(self, event_type_uri: str) -> dict[str, Any]:
        # Cal.com supports single-use links too
        payload = {
            "eventTypeSlug": self._event_slug,
            "username": self._username,
        }
        data = await self._request("POST", "/v2/scheduling-links", json=payload)
        link = data.get("data") or {}
        return {"booking_url": link.get("bookingUrl", "")}