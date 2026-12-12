"""Centralised, validated application configuration.

Every environment variable used by the application is declared here once, using
``pydantic-settings``.  Modules must never read ``os.environ`` directly; they
import the ``settings`` object (or the backwards compatible module level
constants at the bottom of this file).

Nested settings classes keep related configuration together while still being
populated from flat environment variables via ``env_prefix``.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class _Base(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )


class LLMSettings(_Base):
    """OpenRouter / Groq / OpenAI-compatible chat model configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        env_prefix="LLM_",
    )

    api_key: str = Field(
        default="",
        validation_alias=AliasChoices("LLM_API_KEY", "OPENROUTER_API_KEY", "GROQ_API_KEY"),
    )
    base_url: str = "https://api.groq.com/openai/v1"
    model: str = "openai/gpt-oss-120b"
    max_tokens: int = 800
    temperature: float = 0.2
    timeout: float = 60.0
    app_title: str = "Dubai Property Assistant"
    app_url: str = "https://example.com"

    @property
    def configured(self) -> bool:
        return bool(self.api_key.strip())


class BusinessSettings(_Base):
    """Who the agent is acting for."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        env_prefix="BUSINESS_",
    )

    name: str = "Dubai Property Hub"
    location: str = "Dubai, United Arab Emirates"
    timezone: str = "Asia/Dubai"
    hours: str = (
        "Sunday to Thursday 9:00 AM - 7:00 PM, Friday 2:00 PM - 7:00 PM, Saturday closed"
    )
    currency: str = "AED"
    contact_email: str = "viewings@dubai-property-hub.example"
    booking_link: str = Field(
        default="",
        validation_alias=AliasChoices("BUSINESS_BOOKING_LINK", "BOOKING_LINK"),
    )
    faq_1: str = Field(
        default="",
        validation_alias=AliasChoices("BUSINESS_FAQ_1", "FAQ_1"),
    )
    faq_2: str = Field(
        default="",
        validation_alias=AliasChoices("BUSINESS_FAQ_2", "FAQ_2"),
    )

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:  # pragma: no cover
            raise ValueError(f"Unknown timezone: {value!r}") from exc
        return value

    @property
    def property_details(self) -> list[str]:
        return [detail for detail in (self.faq_1, self.faq_2) if detail.strip()]


class WhatsAppSettings(_Base):
    """WhatsApp Cloud API configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        env_prefix="WHATSAPP_",
    )

    token: str = Field(
        default="",
        validation_alias=AliasChoices("WHATSAPP_TOKEN", "WHATSAPP_ACCESS_TOKEN"),
    )
    phone_number_id: str = Field(
        default="",
        validation_alias=AliasChoices("WHATSAPP_PHONE_NUMBER_ID", "PHONE_NUMBER_ID"),
    )
    verify_token: str = Field(
        default="",
        validation_alias=AliasChoices("WHATSAPP_VERIFY_TOKEN", "VERIFY_TOKEN"),
    )
    api_version: str = "v25.0"
    timeout: float = 20.0
    enabled: bool = True

    @property
    def configured(self) -> bool:
        return bool(self.token.strip() and self.phone_number_id.strip())


class TelegramSettings(_Base):
    """Telegram channel configuration (built, currently unused)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        env_prefix="TELEGRAM_",
    )

    bot_token: str = Field(
        default="",
        validation_alias=AliasChoices("TELEGRAM_BOT_TOKEN", "TELEGRAM_TOKEN"),
    )
    enabled: bool = False


class SearchSettings(_Base):
    """Web property-search configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        env_prefix="SEARCH_",
    )

    provider: str = "auto"  # auto | tavily | brave | duckduckgo
    tavily_api_key: str = ""
    brave_api_key: str = ""
    max_results: int = 5
    timeout: float = 25.0
    max_retries: int = 2
    backoff_seconds: float = 1.5
    default_currency: str = "AED"
    areas: str = (
        "Dubai Marina, Downtown Dubai, Business Bay, JVC, Palm Jumeirah, "
        "Dubai Hills Estate, Jumeirah Village Circle, Arabian Ranches, "
        "Dubai Creek Harbour, Al Barsha"
    )
    property_types: str = (
        "apartment, villa, townhouse, studio, penthouse, office, duplex, building"
    )
    include_content: bool = True

    @field_validator("provider")
    @classmethod
    def _known_provider(cls, value: str) -> str:
        allowed = {"auto", "tavily", "brave", "duckduckgo"}
        normalised = value.strip().lower()
        if normalised not in allowed:
            raise ValueError(f"SEARCH_PROVIDER must be one of {sorted(allowed)}")
        return normalised

    @property
    def supported_areas(self) -> list[str]:
        return [item.strip() for item in self.areas.split(",") if item.strip()]

    @property
    def supported_property_types(self) -> list[str]:
        return [item.strip() for item in self.property_types.split(",") if item.strip()]

    @property
    def configured_provider(self) -> str:
        """Resolve the provider that will actually be used right now."""
        if self.provider != "auto":
            return self.provider
        if self.tavily_api_key.strip():
            return "tavily"
        if self.brave_api_key.strip():
            return "brave"
        return "duckduckgo"


class CalendlySettings(_Base):
    """Calendly scheduling configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        env_prefix="CALENDLY_",
    )

    token: str = Field(
        default="",
        validation_alias=AliasChoices(
            "CALENDLY_TOKEN",
            "CALENDLY_API_TOKEN",
            "CALENDLY_PERSONAL_ACCESS_TOKEN",
        ),
    )
    event_type_uri: str = ""
    booking_url: str = ""
    timezone: str = "Asia/Dubai"
    duration_minutes: int = 45
    location: str = "Business Bay, Dubai, United Arab Emirates"
    api_base: str = "https://api.calendly.com"
    timeout: float = 25.0
    availability_window_days: int = 14
    allow_scheduling_link_fallback: bool = True

    @property
    def configured(self) -> bool:
        return bool(self.token.strip())


class DemoSettings(_Base):
    """Demo mode configuration (zero-credential simulated integrations)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        env_prefix="DEMO_",
    )

    enabled: bool = False
    calendar: bool = True
    email: bool = True
    outbox_path: str = "data/outbox"
    slot_interval_minutes: int = 60
    days_ahead: int = 14
    start_hour: int = 9
    end_hour: int = 18
    working_days: str = "0,1,2,3,4"  # Mon-Fri
    location: str = "Business Bay, Dubai, United Arab Emirates"
    event_name: str = "Property Viewing"
    event_duration_minutes: int = 45
    simulate_conflict: bool = False


class CalComSettings(_Base):
    """Cal.com v2 API configuration (free tier supports booking creation)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        env_prefix="CALCOM_",
    )

    username: str = ""
    event_slug: str = ""
    api_base: str = "https://api.cal.com"
    api_version: str = "2024-08-13"
    timeout: float = 25.0
    api_key: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.username.strip() and self.event_slug.strip())


class SmtpSettings(_Base):
    """SMTP email configuration (real emails via app password, SendGrid, etc.)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        env_prefix="SMTP_",
    )

    host: str = ""
    port: int = 587
    username: str = ""
    password: str = ""
    use_tls: bool = True
    from_email: str = ""
    from_name: str = ""
    timeout: float = 30.0

    @property
    def configured(self) -> bool:
        return bool(self.host.strip() and self.username.strip() and self.password.strip())


class GmailSettings(_Base):
    """Gmail MCP server configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        env_prefix="GMAIL_",
    )

    enabled: bool = True
    mcp_command: str = ""
    mcp_args: str = ""
    mcp_env: str = ""
    mcp_url: str = ""
    tool_name: str = ""
    sender_email: str = ""
    sender_name: str = ""
    subject_prefix: str = "Property Viewing Confirmation"
    timeout: float = 90.0
    connect_timeout: float = 30.0

    @field_validator("mcp_env")
    @classmethod
    def _validate_mcp_env(cls, value: str) -> str:
        raw = (value or "").strip()
        if not raw:
            return ""
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"GMAIL_MCP_ENV is not valid JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("GMAIL_MCP_ENV must be a JSON object")
        return raw

    @property
    def configured(self) -> bool:
        return bool(self.mcp_command.strip() or self.mcp_url.strip())

    @property
    def command_args(self) -> list[str]:
        return [part for part in self.mcp_args.split(" ") if part]

    @property
    def env_overrides(self) -> dict[str, str]:
        import json

        raw = self.mcp_env.strip()
        if not raw:
            return {}
        try:
            parsed: Any = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"GMAIL_MCP_ENV is not valid JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("GMAIL_MCP_ENV must be a JSON object")
        return {str(key): str(value) for key, value in parsed.items()}


class StorageSettings(_Base):
    """Conversation / idempotency persistence."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        env_prefix="STORAGE_",
    )

    database_path: str = "data/agent.sqlite3"
    history_turns: int = 8
    max_tool_iterations: int = 6


class Settings(_Base):
    """Root settings object."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    llm: LLMSettings = Field(default_factory=LLMSettings)
    business: BusinessSettings = Field(default_factory=BusinessSettings)
    whatsapp: WhatsAppSettings = Field(default_factory=WhatsAppSettings)
    telegram: TelegramSettings = Field(default_factory=TelegramSettings)
    search: SearchSettings = Field(default_factory=SearchSettings)
    calendly: CalendlySettings = Field(default_factory=CalendlySettings)
    demo: DemoSettings = Field(default_factory=DemoSettings)
    calcom: CalComSettings = Field(default_factory=CalComSettings)
    smtp: SmtpSettings = Field(default_factory=SmtpSettings)
    gmail: GmailSettings = Field(default_factory=GmailSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)

    def availability_report(self) -> dict[str, bool]:
        """Explicit availability checks for optional integrations."""
        # Calendar provider determines if booking is available
        calendar_configured = (
            self.demo.enabled and self.demo.calendar
        ) or self.calendly.configured or self.calcom.configured
        # Email provider determines if email is available
        email_configured = (
            self.demo.enabled and self.demo.email
        ) or self.smtp.configured or (self.gmail.enabled and self.gmail.configured)
        return {
            "llm": self.llm.configured,
            "whatsapp": self.whatsapp.configured,
            "search": True,
            "calendly": calendar_configured,
            "gmail": email_configured,
        }

    @property
    def calendar_provider(self) -> str:
        """Which calendar backend is active."""
        if self.demo.enabled and self.demo.calendar:
            return "demo"
        if self.calcom.configured:
            return "calcom"
        return "calendly"

    @property
    def email_provider(self) -> str:
        """Which email backend is active."""
        if self.demo.enabled and self.demo.email:
            return "demo"
        if self.smtp.configured:
            return "smtp"
        return "gmail_mcp"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

# ---------------------------------------------------------------------------
# Backwards compatible module level constants.
# These are kept so existing imports (agent/agent.py, channels/*) keep working.
# ---------------------------------------------------------------------------
OPENROUTER_API_KEY = settings.llm.api_key
TELEGRAM_BOT_TOKEN = settings.telegram.bot_token
WHATSAPP_TOKEN = settings.whatsapp.token
PHONE_NUMBER_ID = settings.whatsapp.phone_number_id
VERIFY_TOKEN = settings.whatsapp.verify_token
BUSINESS_NAME = settings.business.name
BUSINESS_HOURS = settings.business.hours
BOOKING_LINK = settings.business.booking_link
FAQ_1 = settings.business.faq_1
FAQ_2 = settings.business.faq_2
