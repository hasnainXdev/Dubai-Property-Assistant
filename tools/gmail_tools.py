"""Gmail confirmation tool.

The tool deliberately takes only a booking reference.  The recipient, the
subject and the body are all derived from the stored booking record, so the
model cannot send a confirmation to an address it made up and cannot email a
confirmation for a viewing that was never booked.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from langchain_core.tools import BaseTool, tool

from services.booking_coordinator import BookingCoordinator

logger = logging.getLogger(__name__)


def build_confirmation_tool(
    coordinator: BookingCoordinator, customer_id: str, progress: Any = None
) -> BaseTool:
    """Create the tool that emails a booking confirmation."""

    @tool
    async def send_viewing_confirmation(booking_id: str) -> str:
        """Email the customer a confirmation for an already booked viewing.

        Call this only after a booking tool call reported that the viewing was
        confirmed. Use the booking_id returned by that call. The email is sent
        to the address captured in the booking, so no address is needed here.

        Args:
            booking_id: The booking reference returned by the booking tool.
        """
        if not booking_id.strip():
            return json.dumps(
                {
                    "sent": False,
                    "error": "A booking reference is required to send a confirmation.",
                }
            )

        if progress is not None:
            await progress.report("📧 Sending confirmation email...")

        outcome = await coordinator.send_confirmation(booking_id.strip(), customer_id)
        payload = outcome.model_dump(mode="json")
        payload["booking_id"] = booking_id
        return json.dumps(payload, ensure_ascii=False)

    return send_viewing_confirmation
