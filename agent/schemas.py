"""Pydantic schemas shared by tools, the agent and the integrations layer.

These models are the contract between the LLM, the tool wrappers and the
external services.  They are deliberately strict: invalid input is rejected
before any external call happens.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SearchPurpose(str, Enum):
    SALE = "sale"
    RENT = "rent"
    UNKNOWN = "unknown"


class PropertySearchCriteria(BaseModel):
    """What the customer is looking for."""

    model_config = ConfigDict(extra="forbid")

    location: str = Field(
        default="",
        description="Area or community, for example 'Dubai Marina' or 'Downtown Dubai'.",
    )
    property_type: str = Field(
        default="",
        description="apartment, villa, townhouse, studio, penthouse, office...",
    )
    bedrooms: int | None = Field(
        default=None,
        description="Number of bedrooms. Use 0 for studios, null if not specified.",
    )
    min_price: float | None = Field(default=None, description="Minimum price.")
    max_price: float | None = Field(default=None, description="Maximum price.")
    currency: str = Field(default="AED", description="ISO currency code for the price range.")
    purpose: SearchPurpose = Field(
        default=SearchPurpose.UNKNOWN, description="sale, rent or unknown."
    )
    additional_requirements: str = Field(
        default="",
        description="Anything else the customer asked for, such as 'sea view' or 'furnished'.",
    )

    @field_validator("bedrooms")
    @classmethod
    def _bedrooms_not_negative(cls, value: int | None) -> int | None:
        if value is not None and value < 0:
            raise ValueError("bedrooms cannot be negative")
        return value

    @field_validator("currency")
    @classmethod
    def _normalise_currency(cls, value: str) -> str:
        value = (value or "AED").strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", value):
            raise ValueError("currency must be a 3 letter ISO code")
        return value

    @model_validator(mode="after")
    def _check_price_range(self) -> "PropertySearchCriteria":
        if (
            self.min_price is not None
            and self.max_price is not None
            and self.max_price < self.min_price
        ):
            raise ValueError("max_price must be greater than or equal to min_price")
        if self.min_price is not None and self.min_price < 0:
            raise ValueError("min_price cannot be negative")
        if self.max_price is not None and self.max_price < 0:
            raise ValueError("max_price cannot be negative")
        return self

    @property
    def is_actionable(self) -> bool:
        """At least one discriminating criterion is present."""
        return bool(
            self.location.strip()
            or self.property_type.strip()
            or self.bedrooms is not None
            or self.min_price is not None
            or self.max_price is not None
            or self.additional_requirements.strip()
        )

    def missing_essentials(self) -> list[str]:
        """Names of the fields that are still required for a useful search."""
        missing: list[str] = []
        if not self.location.strip():
            missing.append("location")
        return missing


class PropertyListing(BaseModel):
    """A single listing found on the public web.

    Only fields that were actually present in the retrieved evidence are
    populated.  ``verified_fields`` records which ones those are; anything
    absent is simply ``None`` rather than guessed.
    """

    model_config = ConfigDict(extra="forbid")

    title: str = Field(description="Listing title as published by the source.")
    url: str = Field(description="Public listing page URL.")
    source: str = Field(description="Name of the site the listing came from.")
    location: str | None = Field(default=None, description="Area / community if stated.")
    property_type: str | None = Field(default=None)
    bedrooms: int | None = Field(default=None)
    price: float | None = Field(default=None)
    currency: str | None = Field(default=None)
    availability: str | None = Field(
        default=None, description="Availability wording exactly as published, if any."
    )
    details: str = Field(default="", description="Short excerpt supporting the match.")
    verified_fields: list[str] = Field(default_factory=list)

    def summary_line(self) -> str:
        parts = [self.title]
        if self.location:
            parts.append(self.location)
        if self.bedrooms is not None:
            parts.append(f"{self.bedrooms} bed")
        if self.price is not None:
            money = f"{self.price:,.0f} {self.currency}".strip()
            parts.append(money)
        return " | ".join(p for p in parts if p)


class PropertySearchResult(BaseModel):
    """Outcome of one property search."""

    model_config = ConfigDict(extra="forbid")

    query: str
    provider: str
    listings: list[PropertyListing] = Field(default_factory=list)
    raw_result_count: int = 0
    truncated: bool = False
    notes: list[str] = Field(default_factory=list)

    @property
    def found(self) -> bool:
        return bool(self.listings)


class AvailabilitySlot(BaseModel):
    """One open slot returned by Calendly."""

    model_config = ConfigDict(extra="forbid")

    start_time: datetime
    invitees_remaining: int = 1
    scheduling_url: str | None = None


class BookingRequest(BaseModel):
    """Everything needed to schedule a property viewing."""

    model_config = ConfigDict(extra="forbid")

    customer_name: str = Field(min_length=1, description="Full name of the viewer.")
    customer_email: str = Field(description="Email used for the booking and confirmation.")
    requested_start: datetime = Field(
        description="Requested viewing start time. Must be timezone aware."
    )
    timezone: str = Field(default="Asia/Dubai", description="IANA timezone of the viewer.")
    property_reference: str = Field(
        default="", description="Identifier or title of the property being viewed."
    )
    property_title: str = Field(default="", description="Human readable property title.")
    event_type_uri: str = Field(default="", description="Calendly event type URI override.")
    location: str = Field(default="", description="Meeting location for the viewing.")
    notes: str = Field(default="", description="Extra context, e.g. 'buyer is from London'.")

    @field_validator("customer_name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("customer_name is required")
        return cleaned

    @field_validator("customer_email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        cleaned = (value or "").strip().lower()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("customer_email must be a valid email address")
        return cleaned

    @field_validator("requested_start")
    @classmethod
    def _require_aware_datetime(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("requested_start must include a timezone offset")
        return value

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown timezone: {value!r}") from exc
        return value

    @model_validator(mode="after")
    def _check_future(self) -> "BookingRequest":
        if self.requested_start < utc_now() - timedelta(minutes=5):
            raise ValueError("requested_start must be in the future")
        return self

    @property
    def idempotency_key(self) -> str:
        """Stable key so repeated webhook deliveries cannot double book."""
        import hashlib

        raw = "|".join(
            [
                self.customer_email,
                self.requested_start.astimezone(timezone.utc).isoformat(),
                self.event_type_uri or self.property_reference,
            ]
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    def missing_essentials(self) -> list[str]:
        missing: list[str] = []
        if not self.customer_name.strip():
            missing.append("customer_name")
        if not self.customer_email.strip():
            missing.append("customer_email")
        return missing


class BookingStatus(str, Enum):
    CONFIRMED = "confirmed"
    REQUIRES_ACTION = "requires_action"
    FAILED = "failed"


class BookingOutcome(BaseModel):
    """The real result of a scheduling attempt."""

    model_config = ConfigDict(extra="forbid")

    booking_id: str = ""
    status: BookingStatus = BookingStatus.FAILED
    event_uri: str | None = None
    invitee_uri: str | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    timezone: str = "Asia/Dubai"
    location: str = ""
    customer_name: str = ""
    customer_email: str = ""
    property_reference: str = ""
    property_title: str = ""
    reschedule_url: str | None = None
    cancel_url: str | None = None
    scheduling_url: str | None = None
    event_type_name: str | None = None
    email_sent: bool = False
    alternatives: list[AvailabilitySlot] = Field(
        default_factory=list, description="Real alternative slots when the request failed."
    )
    notes: list[str] = Field(default_factory=list)
    error: str | None = None

    @property
    def confirmed(self) -> bool:
        return self.status == BookingStatus.CONFIRMED and bool(self.booking_id)


class EmailOutcome(BaseModel):
    """The real result of a confirmation email attempt."""

    model_config = ConfigDict(extra="forbid")

    sent: bool = False
    recipient: str = ""
    subject: str = ""
    message_id: str | None = None
    error: str | None = None
    duplicate_suppressed: bool = Field(
        default=False,
        description="True when a confirmation had already been sent for this booking.",
    )


class ToolError(BaseModel):
    """Uniform tool failure payload returned to the model."""

    model_config = ConfigDict(extra="forbid")

    error: str
    detail: str = ""
