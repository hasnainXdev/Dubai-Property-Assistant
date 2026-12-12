"""Progress reporting for long running operations.

Progress messages are only sent when a real operation starts, and the same
message is never sent twice in one request, so the customer never receives a
duplicate or a message describing something that has not happened.
"""

from __future__ import annotations

import logging
from typing import Awaitable, Callable

logger = logging.getLogger(__name__)


class ProgressReporter:
    """Deduplicates and delivers progress updates."""

    def __init__(self, send: Callable[[str], Awaitable[None]] | None = None) -> None:
        self._send = send
        self._sent: set[str] = set()

    async def report(self, message: str) -> None:
        if not message or message in self._sent:
            return
        self._sent.add(message)
        if self._send is None:
            return
        try:
            await self._send(message)
        except Exception:  # noqa: BLE001 - progress must never break the workflow
            logger.debug("Progress message could not be delivered", exc_info=True)
