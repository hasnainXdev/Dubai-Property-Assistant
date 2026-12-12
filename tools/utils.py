"""Helpers shared by the tool layer."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


def parse_datetime(value: str | datetime, default_tz: str = "Asia/Dubai") -> datetime:
    """Parse a datetime coming from the model.

    The model often returns a naive local time such as ``2026-10-25T15:00``.
    A naive value is interpreted in ``default_tz`` rather than being rejected,
    because rejecting it would push the agent into a clarification loop for
    something it can reasonably resolve.
    """
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            for pattern in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%d %B %Y %H:%M", "%d %B %Y"):
                try:
                    parsed = datetime.strptime(text, pattern)
                    break
                except ValueError:
                    continue
            else:
                raise ValueError(
                    f"Could not understand the date {value!r}. Use an ISO format such as "
                    "2026-10-25T15:00:00."
                )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(default_tz))
    return parsed


def business_now(timezone_name: str) -> datetime:
    return datetime.now(ZoneInfo(timezone_name))


def to_business_tz(value: datetime, timezone_name: str) -> datetime:
    return value.astimezone(ZoneInfo(timezone_name))


def humanize_slot(value: datetime, timezone_name: str) -> str:
    local = to_business_tz(value, timezone_name)
    return local.strftime("%A, %d %B %Y at %I:%M %p")


def start_of_day(value: datetime) -> datetime:
    return value.replace(hour=0, minute=0, second=0, microsecond=0)


def end_of_day(value: datetime) -> datetime:
    return start_of_day(value) + timedelta(days=1) - timedelta(seconds=1)


def utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
