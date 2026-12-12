"""SQLite backed conversation store.

The MVP started a fresh conversation for every inbound message, which makes a
multi step booking impossible.  This store keeps the small amount of state a
booking conversation needs, keyed by the WhatsApp customer id so two customers
can never see each other's data.

Three things are persisted:

``conversations``
    The rolling message history used to rebuild the agent's context.
``customer_context``
    Small key/value facts about a customer (chosen property, collected
    booking fields) that must survive between messages.
``bookings``
    Every scheduling attempt with its idempotency key and the email status.
    This is what makes "book once, email once" enforceable across restarts and
    repeated webhook deliveries.

Limitations: SQLite is a single file database.  It works well for a single
process deployment; running multiple app replicas against the same file over a
network filesystem is not supported.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    customer_id TEXT PRIMARY KEY,
    messages    TEXT NOT NULL DEFAULT '[]',
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customer_context (
    customer_id TEXT NOT NULL,
    key         TEXT NOT NULL,
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (customer_id, key)
);

CREATE TABLE IF NOT EXISTS bookings (
    booking_id       TEXT PRIMARY KEY,
    customer_id      TEXT NOT NULL,
    idempotency_key  TEXT NOT NULL UNIQUE,
    status           TEXT NOT NULL,
    payload          TEXT NOT NULL,
    email_sent       INTEGER NOT NULL DEFAULT 0,
    email_sent_at    TEXT,
    created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS processed_messages (
    message_id   TEXT PRIMARY KEY,
    customer_id  TEXT NOT NULL,
    processed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS demo_calendar_bookings (
    booking_id     TEXT PRIMARY KEY,
    event_uri      TEXT NOT NULL UNIQUE,
    invitee_uri    TEXT NOT NULL UNIQUE,
    start_time     TEXT NOT NULL,
    end_time       TEXT NOT NULL,
    email          TEXT NOT NULL,
    name           TEXT NOT NULL,
    timezone       TEXT NOT NULL,
    location       TEXT NOT NULL,
    created_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_demo_calendar_start ON demo_calendar_bookings(start_time);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ConversationStore:
    """Durable storage for conversations, booking records and idempotency."""

    def __init__(self, database_path: str) -> None:
        self._path = Path(database_path)
        self._lock = threading.Lock()
        if str(self._path) != ":memory:":
            self._path.parent.mkdir(parents=True, exist_ok=True)
        self._initialise()

    # -- plumbing ---------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self._path), timeout=15.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _initialise(self) -> None:
        with self._lock, self._connect() as connection:
            connection.executescript(_SCHEMA)

    async def _initialise_demo_calendar(self) -> None:
        # The demo calendar table is created by the same schema; no separate init needed.
        pass

    # -- conversation history ---------------------------------------------
    def load_messages(self, customer_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT messages FROM conversations WHERE customer_id = ?", (customer_id,)
            ).fetchone()
        if not row:
            return []
        try:
            messages = json.loads(row["messages"])
        except json.JSONDecodeError:  # pragma: no cover - defensive
            logger.warning("Discarding corrupt conversation history for %s", customer_id)
            return []
        return messages[-limit:] if limit and limit > 0 else messages

    def save_messages(self, customer_id: str, messages: list[dict[str, Any]]) -> None:
        payload = json.dumps(messages, ensure_ascii=False)
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO conversations (customer_id, messages, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(customer_id) DO UPDATE SET
                    messages = excluded.messages,
                    updated_at = excluded.updated_at
                """,
                (customer_id, payload, _now()),
            )

    def clear_messages(self, customer_id: str) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                "DELETE FROM conversations WHERE customer_id = ?", (customer_id,)
            )

    # -- customer context --------------------------------------------------
    def set_context(self, customer_id: str, key: str, value: Any) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO customer_context (customer_id, key, value, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(customer_id, key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (customer_id, key, json.dumps(value, ensure_ascii=False), _now()),
            )

    def get_context(self, customer_id: str, key: str, default: Any = None) -> Any:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM customer_context WHERE customer_id = ? AND key = ?",
                (customer_id, key),
            ).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:  # pragma: no cover - defensive
            return default

    def all_context(self, customer_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT key, value FROM customer_context WHERE customer_id = ?", (customer_id,)
            ).fetchall()
        context: dict[str, Any] = {}
        for row in rows:
            try:
                context[row["key"]] = json.loads(row["value"])
            except json.JSONDecodeError:  # pragma: no cover - defensive
                continue
        return context

    # -- webhook idempotency ----------------------------------------------
    def claim_message(self, message_id: str, customer_id: str) -> bool:
        """Return ``True`` the first time a WhatsApp message id is seen."""
        if not message_id:
            return True
        with self._lock, self._connect() as connection:
            try:
                connection.execute(
                    "INSERT INTO processed_messages (message_id, customer_id, processed_at) "
                    "VALUES (?, ?, ?)",
                    (message_id, customer_id, _now()),
                )
            except sqlite3.IntegrityError:
                return False
        return True

    # -- bookings ----------------------------------------------------------
    def save_booking(self, booking: dict[str, Any]) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO bookings (
                    booking_id, customer_id, idempotency_key, status, payload,
                    email_sent, email_sent_at, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(booking_id) DO UPDATE SET
                    status = excluded.status,
                    payload = excluded.payload
                """,
                (
                    booking["booking_id"],
                    booking["customer_id"],
                    booking["idempotency_key"],
                    booking["status"],
                    json.dumps(booking.get("payload") or {}, ensure_ascii=False, default=str),
                    1 if booking.get("email_sent") else 0,
                    booking.get("email_sent_at"),
                    booking.get("created_at") or _now(),
                ),
            )

    def get_booking(self, booking_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM bookings WHERE booking_id = ?", (booking_id,)
            ).fetchone()
        return self._row_to_booking(row) if row else None

    def find_booking_by_idempotency_key(self, key: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM bookings WHERE idempotency_key = ?", (key,)
            ).fetchone()
        return self._row_to_booking(row) if row else None

    def latest_booking(self, customer_id: str) -> dict[str, Any] | None:
        """Return the most recent booking attempt for a customer."""
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM bookings WHERE customer_id = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (customer_id,),
            ).fetchone()
        return self._row_to_booking(row) if row else None

    def mark_email_sent(self, booking_id: str) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                "UPDATE bookings SET email_sent = 1, email_sent_at = ? WHERE booking_id = ?",
                (_now(), booking_id),
            )

    @staticmethod
    def _row_to_booking(row: sqlite3.Row) -> dict[str, Any]:
        try:
            payload = json.loads(row["payload"])
        except json.JSONDecodeError:  # pragma: no cover - defensive
            payload = {}
        return {
            "booking_id": row["booking_id"],
            "customer_id": row["customer_id"],
            "idempotency_key": row["idempotency_key"],
            "status": row["status"],
            "payload": payload,
            "email_sent": bool(row["email_sent"]),
            "email_sent_at": row["email_sent_at"],
            "created_at": row["created_at"],
        }

    # -- demo calendar bookings ---------------------------------------------
    async def get_demo_booked_slots(self, start: datetime, end: datetime) -> set[datetime]:
        """Return set of booked start times in the given range."""
        from datetime import timezone
        import sqlite3

        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT start_time FROM demo_calendar_bookings WHERE start_time >= ? AND start_time < ?",
                (start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat()),
            ).fetchall()
        booked: set[datetime] = set()
        for row in rows:
            try:
                dt = datetime.fromisoformat(row["start_time"].replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                booked.add(dt.astimezone(timezone.utc))
            except (ValueError, AttributeError):
                continue
        return booked

    async def save_demo_booking(self, booking: dict[str, Any]) -> None:
        from datetime import timezone
        import sqlite3

        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO demo_calendar_bookings (
                    booking_id, event_uri, invitee_uri, start_time, end_time,
                    email, name, timezone, location, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    booking["booking_id"],
                    booking["event_uri"],
                    booking["invitee_uri"],
                    booking["start_time"],
                    booking["end_time"],
                    booking["email"],
                    booking["name"],
                    booking["timezone"],
                    booking["location"],
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    async def get_demo_booking_by_event_uri(self, event_uri: str) -> dict[str, Any] | None:
        import sqlite3

        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM demo_calendar_bookings WHERE event_uri = ?",
                (event_uri,),
            ).fetchone()
        if not row:
            return None
        return dict(row)

_store: ConversationStore | None = None
_store_lock = threading.Lock()


def get_store(database_path: str | None = None) -> ConversationStore:
    """Return the process wide conversation store."""
    global _store
    with _store_lock:
        if _store is None:
            from config import settings

            _store = ConversationStore(database_path or settings.storage.database_path)
        return _store


def reset_store() -> None:
    """Drop the cached store. Used by tests."""
    global _store
    with _store_lock:
        _store = None
