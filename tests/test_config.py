"""Configuration loading, validation and the capability report."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from config import BusinessSettings, SearchSettings, Settings


def test_defaults_describe_a_dubai_business():
    """The shipped defaults are a Dubai agency priced in AED."""
    config = Settings()

    assert config.business.location == "Dubai, United Arab Emirates"
    assert config.business.currency == "AED"
    assert config.business.timezone == "Asia/Dubai"
    assert "Dubai" in config.business.location
    assert config.search.default_currency == "AED"
    assert "Dubai Marina" in config.search.supported_areas


def test_availability_report_reflects_the_configuration(monkeypatch):
    # Ensure demo mode and calcom are off for this test
    monkeypatch.delenv("DEMO_ENABLED", raising=False)
    monkeypatch.delenv("DEMO_CALENDAR", raising=False)
    monkeypatch.delenv("DEMO_EMAIL", raising=False)
    monkeypatch.delenv("CALCOM_USERNAME", raising=False)
    monkeypatch.delenv("CALCOM_EVENT_SLUG", raising=False)
    
    config = Settings()
    config.llm.api_key = "key"
    config.whatsapp.token = "token"
    config.whatsapp.phone_number_id = "123"
    config.calendly.token = ""
    config.gmail.enabled = True
    config.gmail.mcp_command = ""
    # Explicitly disable demo and calcom on the config object (since .env is read directly)
    config.demo.enabled = False
    config.demo.calendar = False
    config.demo.email = False
    config.calcom.username = ""
    config.calcom.event_slug = ""

    report = config.availability_report()

    assert report["llm"] is True
    assert report["whatsapp"] is True
    assert report["calendly"] is False
    assert report["gmail"] is False
    assert report["search"] is True


def test_unknown_search_provider_is_rejected():
    with pytest.raises(ValidationError):
        SearchSettings(provider="bing")


def test_business_hours_default_is_configurable():
    business = BusinessSettings(hours="Monday to Friday 10:00 AM - 6:00 PM")
    assert business.hours == "Monday to Friday 10:00 AM - 6:00 PM"


def test_legacy_environment_names_still_work(monkeypatch):
    """The old flat variable names keep working next to the new ones."""
    from config import LLMSettings

    monkeypatch.setenv("OPENROUTER_API_KEY", "legacy-key")
    config = LLMSettings()
    assert config.api_key == "legacy-key"


def test_gmail_env_overrides_must_be_json():
    from config import GmailSettings

    settings = GmailSettings(mcp_env='{"A": "B"}')
    assert settings.env_overrides == {"A": "B"}

    with pytest.raises(ValidationError):
        GmailSettings(mcp_env="not json")


def test_search_provider_resolution_prefers_configured_keys():
    search = SearchSettings(provider="auto", tavily_api_key="tav", brave_api_key="brave")
    assert search.configured_provider == "tavily"

    search = SearchSettings(provider="auto", brave_api_key="brave")
    assert search.configured_provider == "brave"

    search = SearchSettings(provider="auto")
    assert search.configured_provider == "duckduckgo"
