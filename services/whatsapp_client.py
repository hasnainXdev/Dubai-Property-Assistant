"""WhatsApp Cloud API client.

A single place that knows how to send a message.  Used both for the final
reply and for the interim progress updates, so both go through the same
delivery path and the same error handling.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class WhatsAppError(RuntimeError):
    """Raised when the Cloud API rejects a message."""


class WhatsAppClient:
    """Minimal Cloud API sender."""

    def __init__(
        self,
        token: str,
        phone_number_id: str,
        api_version: str = "v25.0",
        timeout: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._token = token
        self._phone_number_id = phone_number_id
        self._api_version = api_version
        self._timeout = timeout
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._token and self._phone_number_id)

    async def send_text(self, to: str, body: str) -> dict[str, Any]:
        """Send a plain text WhatsApp message. Returns the API payload."""
        if not self.configured:
            logger.warning("WhatsApp is not configured; dropping message to %s", to)
            return {"status": "skipped", "reason": "whatsapp_not_configured"}
        if not body.strip():
            return {"status": "skipped", "reason": "empty_body"}

        url = f"https://graph.facebook.com/{self._api_version}/{self._phone_number_id}/messages"
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }
        payload = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "text",
            "text": {"body": body},
        }
        async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
            response = await client.post(url, headers=headers, json=payload)
        if response.status_code >= 400:
            logger.error(
                "WhatsApp send failed with HTTP %s for %s", response.status_code, to
            )
            raise WhatsAppError(
                f"WhatsApp API returned HTTP {response.status_code}"
            )
        try:
            return response.json()
        except ValueError:  # pragma: no cover - defensive
            return {"status": "unknown"}
