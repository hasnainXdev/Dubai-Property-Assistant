"""Calendly API client.

Uses the official Calendly v2 REST API:

* ``GET  /users/me``                                → current user
* ``GET  /event_types``                             → event types for the user
* ``GET  /event_type_available_times``               → open slots
* ``POST /invitees``                                → Scheduling API, books directly
* ``POST /scheduling_links``                        → single use link (fallback)
* ``GET  /scheduled_events/{uuid}``                 → validate a created event

The Scheduling API (``POST /invitees``) is only available on paid Calendly
plans; on a free plan the API answers ``403``.  The client surfaces that
distinctly so the caller can fall back to a single use scheduling link instead
of pretending a booking happened.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from agent.schemas import AvailabilitySlot
from integrations.calendar_base import CalendarError, SchedulingUnavailable

logger = logging.getLogger(__name__)


class CalendlyError(CalendarError):
    """Any failure returned by the Calendly API."""

    def __init__(self, message: str, status_code: int | None = None, payload: Any = None) -> None:
        super().__init__(message, status_code, payload)


class CalendlySchedulingUnavailable(SchedulingUnavailable, CalendlyError):
    """Raised when direct scheduling is not permitted for this account."""


class CalendlyClient:
    """Thin async wrapper around the endpoints the agent needs."""

    def __init__(
        self,
        token: str,
        api_base: str = "https://api.calendly.com",
        timeout: float = 25.0,
        configured_event_type_uri: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._token = token
        self._api_base = api_base.rstrip("/")
        self._timeout = timeout
        self._configured_event_type_uri = configured_event_type_uri.strip()
        self._transport = transport
        self._event_type_cache: dict[str, Any] | None = None
        self._user_cache: dict[str, Any] | None = None

    # -- plumbing ---------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        url = f"{self._api_base}{path}"
        async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
            try:
                response = await client.request(method, url, headers=self._headers(), **kwargs)
            except httpx.HTTPError as exc:
                raise CalendlyError(f"Calendly request failed: {exc}") from exc
        if response.status_code >= 400:
            raise self._error_for(response)
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:  # pragma: no cover - defensive
            raise CalendlyError("Calendly returned a non JSON response") from exc

    def _error_for(self, response: httpx.Response) -> CalendlyError:
        message = f"Calendly returned HTTP {response.status_code}"
        payload: Any = None
        try:
            payload = response.json()
        except ValueError:
            payload = response.text[:500]
        if isinstance(payload, dict):
            detail = payload.get("message") or payload.get("title") or payload.get("details")
            if detail:
                message = f"{message}: {detail}"
        if response.status_code == 403:
            return CalendlySchedulingUnavailable(message, 403, payload)
        return CalendlyError(message, response.status_code, payload)

    # -- read operations --------------------------------------------------
    async def get_current_user(self) -> dict[str, Any]:
        if self._user_cache is None:
            data = await self._request("GET", "/users/me")
            self._user_cache = data.get("resource") or {}
        return self._user_cache

    async def list_event_types(self, active_only: bool = True) -> list[dict[str, Any]]:
        if self._event_type_cache is not None:
            return self._event_type_cache
        user = await self.get_current_user()
        user_uri = user.get("uri")
        if not user_uri:
            raise CalendlyError("Calendly user response did not contain a uri")
        params: dict[str, Any] = {"count": 50, "sort": "position:asc"}
        if active_only:
            params["active"] = "true"
        if user.get("current_organization"):
            params["organization"] = user["current_organization"]
        else:
            params["user"] = user_uri
        data = await self._request("GET", "/event_types", params=params)
        collection = data.get("collection") or []
        self._event_type_cache = collection
        return collection

    async def resolve_event_type(self) -> dict[str, Any]:
        """Return the event type to book with.

        The configured event type is validated against the account.  When it is
        not configured the first active solo event type is used.
        """
        event_types = await self.list_event_types()
        if not event_types:
            raise CalendlyError("No active Calendly event types are configured for this account")
        if self._configured_event_type_uri:
            for event_type in event_types:
                if event_type.get("uri") == self._configured_event_type_uri:
                    return event_type
            raise CalendlyError(
                "CALENDLY_EVENT_TYPE_URI is not an active event type on this account",
                404,
                {"configured": self._configured_event_type_uri},
            )
        for event_type in event_types:
            if event_type.get("kind") == "solo" and event_type.get("active"):
                return event_type
        return event_types[0]

    async def resolve_event_type_uri(self) -> str:
        """Return the URI of the event type to book with."""
        event_type = await self.resolve_event_type()
        return str(event_type["uri"])

    async def list_available_times(
        self,
        event_type_uri: str,
        start: datetime,
        end: datetime,
    ) -> list[AvailabilitySlot]:
        """Return open slots for ``event_type_uri`` between ``start`` and ``end``."""
        now = datetime.now(timezone.utc)
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        if start < now:
            start = now + timedelta(minutes=30)
        if end - start > timedelta(days=31):
            end = start + timedelta(days=31)
        params = {
            "event_type": event_type_uri,
            "start_time": _iso_utc(start),
            "end_time": _iso_utc(end),
        }
        data = await self._request("GET", "/event_type_available_times", params=params)
        slots: list[AvailabilitySlot] = []
        for item in data.get("collection") or []:
            raw_start = item.get("start_time")
            if not raw_start:
                continue
            try:
                slot_start = datetime.fromisoformat(str(raw_start).replace("Z", "+00:00"))
            except ValueError:
                continue
            if slot_start.tzinfo is None:
                slot_start = slot_start.replace(tzinfo=timezone.utc)
            slots.append(
                AvailabilitySlot(
                    start_time=slot_start.astimezone(timezone.utc),
                    invitees_remaining=int(item.get("invitees_remaining") or 1),
                    scheduling_url=item.get("scheduling_url"),
                )
            )
        return sorted(slots, key=lambda slot: slot.start_time)

    # -- write operations -------------------------------------------------
    async def create_invitee(
        self,
        event_type_uri: str,
        start_time: datetime,
        email: str,
        name: str,
        timezone_name: str,
    ) -> dict[str, Any]:
        """Book directly through the Scheduling API.

        Raises :class:`CalendlySchedulingUnavailable` when the account is not
        allowed to use the Scheduling API.
        """
        payload = {
            "event_type": event_type_uri,
            "start_time": _iso_utc(start_time),
            "invitee": {
                "email": email,
                "name": name,
                "timezone": timezone_name,
            },
        }
        try:
            data = await self._request("POST", "/invitees", json=payload)
        except CalendlySchedulingUnavailable:
            raise
        resource = data.get("resource")
        if not isinstance(resource, dict) or not resource.get("uri"):
            raise CalendlyError("Calendly did not return an invitee resource")
        return resource

    async def create_scheduling_link(self, event_type_uri: str) -> dict[str, Any]:
        """Create a single use scheduling link (free plan fallback)."""
        payload = {
            "max_event_count": 1,
            "owner": event_type_uri,
            "owner_type": "EventType",
        }
        data = await self._request("POST", "/scheduling_links", json=payload)
        resource = data.get("resource")
        if not isinstance(resource, dict) or not resource.get("booking_url"):
            raise CalendlyError("Calendly did not return a booking URL")
        return resource

    async def get_invitee(self, invitee_uri: str) -> dict[str, Any]:
        data = await self._request("GET", invitee_uri.replace(self._api_base, ""))
        resource = data.get("resource")
        if not isinstance(resource, dict):
            raise CalendlyError("Calendly did not return an invitee resource")
        return resource

    async def get_scheduled_event(self, event_uri: str) -> dict[str, Any]:
        data = await self._request("GET", event_uri.replace(self._api_base, ""))
        resource = data.get("resource")
        if not isinstance(resource, dict):
            raise CalendlyError("Calendly did not return a scheduled event resource")
        return resource


def _iso_utc(value: datetime) -> str:
    """Serialise a datetime as an ISO-8601 UTC timestamp."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
