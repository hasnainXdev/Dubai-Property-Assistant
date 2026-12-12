"""Gmail integration through the Model Context Protocol.

The application talks to a *real* Gmail MCP server over the MCP protocol
(stdio or streamable HTTP).  It does not implement its own Gmail API calls and
it does not pretend that sending works when no server is reachable.

Supported server transports:

``stdio``
    A local MCP server process, configured with ``GMAIL_MCP_COMMAND`` and
    ``GMAIL_MCP_ARGS``.  Example::

        GMAIL_MCP_COMMAND=uvx
        GMAIL_MCP_ARGS=--from gworkspace-mcp workspace-mcp --tools gmail

``streamable http``
    A remote MCP endpoint, configured with ``GMAIL_MCP_URL``.

The send tool is discovered from the server's ``tools/list`` response, so any
maintained Gmail MCP server exposing a send capability can be used.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import AsyncExitStack
from typing import Any

from agent.schemas import EmailOutcome

logger = logging.getLogger(__name__)

# Candidate names for the "send" capability, best first.
_SEND_TOOL_CANDIDATES = (
    "send_email",
    "send_gmail_message",
    "gmail_send_email",
    "send_message",
    "gmail.send_email",
)

_RECIPIENT_KEYS = ("to", "recipient", "recipients", "email", "to_email", "to_address")
_SUBJECT_KEYS = ("subject", "title")
_BODY_KEYS = ("body", "text", "message", "content", "plain_text", "body_text", "message_body")
_HTML_KEYS = ("htmlbody", "html_body", "html", "body_html")
_FROM_KEYS = ("from", "from_email", "sender", "sender_email")


class GmailMCPError(RuntimeError):
    """Raised when the Gmail MCP server is unreachable or fails a call."""


class GmailMCPClient:
    """Async client for a Gmail MCP server."""

    def __init__(
        self,
        command: str = "",
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        url: str = "",
        tool_name: str = "",
        sender_email: str = "",
        sender_name: str = "",
        timeout: float = 90.0,
        connect_timeout: float = 30.0,
    ) -> None:
        self._command = command.strip()
        self._args = list(args or [])
        self._env = dict(env or {})
        self._url = url.strip()
        self._tool_name = tool_name.strip()
        self._sender_email = sender_email.strip()
        self._sender_name = sender_name.strip()
        self._timeout = timeout
        self._connect_timeout = connect_timeout

        self._stack: AsyncExitStack | None = None
        self._session: Any = None
        self._lock = asyncio.Lock()

    @property
    def configured(self) -> bool:
        return bool(self._command or self._url)

    # -- connection management -------------------------------------------
    async def _connect(self) -> tuple[AsyncExitStack, Any]:
        stack = AsyncExitStack()
        try:
            if self._url:
                from mcp.client.streamable_http import streamable_http_client

                streams = await stack.enter_async_context(streamable_http_client(self._url))
            else:
                if not self._command:
                    raise GmailMCPError(
                        "Gmail MCP is not configured. Set GMAIL_MCP_COMMAND or GMAIL_MCP_URL."
                    )
                from mcp import StdioServerParameters
                from mcp.client.stdio import stdio_client

                merged_env = {**os.environ, **self._env}
                server_params = StdioServerParameters(
                    command=self._command,
                    args=self._args,
                    env=merged_env,
                )
                streams = await stack.enter_async_context(stdio_client(server_params))
            read_stream, write_stream = streams
            from mcp import ClientSession

            session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
            await asyncio.wait_for(session.initialize(), timeout=self._connect_timeout)
        except GmailMCPError:
            await stack.aclose()
            raise
        except Exception as exc:  # noqa: BLE001 - surfaced as a typed error
            await stack.aclose()
            raise GmailMCPError(f"Could not connect to the Gmail MCP server: {exc}") from exc
        return stack, session

    async def _ensure_session(self) -> tuple[AsyncExitStack, Any]:
        async with self._lock:
            if self._session is not None:
                return self._stack, self._session
            stack, session = await self._connect()
            self._stack = stack
            self._session = session
            return stack, session

    async def close(self) -> None:
        async with self._lock:
            if self._stack is not None:
                try:
                    await self._stack.aclose()
                except Exception:  # noqa: BLE001 - best effort teardown
                    logger.debug("Gmail MCP session teardown failed", exc_info=True)
            self._stack = None
            self._session = None

    async def _reset(self) -> None:
        async with self._lock:
            if self._stack is not None:
                try:
                    await self._stack.aclose()
                except Exception:  # noqa: BLE001 - best effort teardown
                    logger.debug("Gmail MCP session reset failed", exc_info=True)
            self._stack = None
            self._session = None

    # -- tool discovery ---------------------------------------------------
    async def list_tools(self) -> list[Any]:
        _, session = await self._ensure_session()
        try:
            result = await session.list_tools()
        except Exception as exc:  # noqa: BLE001
            raise GmailMCPError(f"Could not list Gmail MCP tools: {exc}") from exc
        return list(getattr(result, "tools", []) or [])

    def _schema_of(self, tool: Any) -> dict[str, Any]:
        schema = getattr(tool, "input_schema", None)
        if schema is None:
            schema = getattr(tool, "inputSchema", None)
        return schema if isinstance(schema, dict) else {}

    async def find_send_tool(self) -> Any:
        tools = await self.list_tools()
        if not tools:
            raise GmailMCPError("The Gmail MCP server did not expose any tools")
        by_name = {getattr(tool, "name", ""): tool for tool in tools}
        if self._tool_name:
            tool = by_name.get(self._tool_name)
            if tool is None:
                raise GmailMCPError(
                    f"Gmail MCP tool {self._tool_name!r} was not found on the server. "
                    f"Available tools: {sorted(by_name)}"
                )
            return tool
        for candidate in _SEND_TOOL_CANDIDATES:
            if candidate in by_name:
                return by_name[candidate]
        for tool in tools:
            name = str(getattr(tool, "name", "")).lower()
            if "send" in name and "email" in name or name in {"send_message", "gmail_send"}:
                return tool
        raise GmailMCPError(
            "The Gmail MCP server does not expose an email sending tool. "
            f"Available tools: {sorted(by_name)}"
        )

    # -- argument mapping -------------------------------------------------
    @staticmethod
    def _normalise(key: str) -> str:
        return key.replace("_", "").replace("-", "").lower()

    def _pick_key(self, properties: dict[str, Any], candidates: tuple[str, ...]) -> str | None:
        normalised = {self._normalise(key): key for key in properties}
        for candidate in candidates:
            key = normalised.get(self._normalise(candidate))
            if key:
                return key
        return None

    def build_arguments(
        self, tool: Any, to: str, subject: str, body: str
    ) -> dict[str, Any]:
        """Map our payload onto whatever the discovered tool expects."""
        schema = self._schema_of(tool)
        properties: dict[str, Any] = schema.get("properties") or {}
        required: list[str] = schema.get("required") or []

        recipient_key = self._pick_key(properties, _RECIPIENT_KEYS)
        subject_key = self._pick_key(properties, _SUBJECT_KEYS)
        body_key = self._pick_key(properties, _BODY_KEYS)
        html_key = self._pick_key(properties, _HTML_KEYS)
        from_key = self._pick_key(properties, _FROM_KEYS)

        if not recipient_key:
            raise GmailMCPError(
                f"Gmail MCP tool {getattr(tool, 'name', '?')!r} has no recipient parameter "
                "that this client recognises (expected one of to/recipient/email)."
            )
        if not subject_key:
            raise GmailMCPError(
                f"Gmail MCP tool {getattr(tool, 'name', '?')!r} has no subject parameter."
            )
        if not body_key:
            raise GmailMCPError(
                f"Gmail MCP tool {getattr(tool, 'name', '?')!r} has no body parameter."
            )

        def shape(key: str, value: str) -> Any:
            prop = properties.get(key) or {}
            if prop.get("type") == "array":
                return [value]
            return value

        arguments: dict[str, Any] = {
            recipient_key: shape(recipient_key, to),
            subject_key: shape(subject_key, subject),
            body_key: shape(body_key, body),
        }
        if html_key:
            arguments[html_key] = shape(html_key, body)
        if from_key and self._sender_email:
            arguments[from_key] = shape(from_key, self._sender_email)

        missing = [
            key
            for key in required
            if key not in arguments and self._normalise(key) not in {
                self._normalise(candidate)
                for candidate in _RECIPIENT_KEYS + _SUBJECT_KEYS + _BODY_KEYS + _HTML_KEYS + _FROM_KEYS
            }
        ]
        if missing:
            raise GmailMCPError(
                f"Gmail MCP tool {getattr(tool, 'name', '?')!r} requires additional arguments "
                f"this client cannot supply: {missing}"
            )
        return arguments

    # -- public API -------------------------------------------------------
    async def send_email(
        self, to: str, subject: str, body: str
    ) -> EmailOutcome:
        """Send a plain text email through the Gmail MCP server."""
        if not self.configured:
            return EmailOutcome(
                sent=False,
                recipient=to,
                subject=subject,
                error="Gmail MCP is not configured on this server.",
            )
        try:
            tool = await self.find_send_tool()
            arguments = self.build_arguments(tool, to, subject, body)
            _, session = await self._ensure_session()
            result = await session.call_tool(
                getattr(tool, "name"),
                arguments,
                read_timeout_seconds=self._timeout,
            )
        except GmailMCPError:
            raise
        except Exception as exc:  # noqa: BLE001
            await self._reset()
            raise GmailMCPError(f"Gmail MCP send failed: {exc}") from exc

        if bool(getattr(result, "is_error", False)):
            raise GmailMCPError(f"Gmail MCP reported an error: {_result_text(result)}")

        return EmailOutcome(
            sent=True,
            recipient=to,
            subject=subject,
            message_id=_extract_message_id(result),
        )


def _result_text(result: Any) -> str:
    chunks: list[str] = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            chunks.append(str(text))
    if not chunks:
        structured = getattr(result, "structured_content", None) or getattr(
            result, "structuredContent", None
        )
        if structured:
            chunks.append(json.dumps(structured, default=str))
    return " ".join(chunks)[:500] or "unknown error"


def _extract_message_id(result: Any) -> str | None:
    structured = getattr(result, "structured_content", None) or getattr(
        result, "structuredContent", None
    )
    if isinstance(structured, dict):
        for key in ("messageId", "message_id", "id", "threadId", "thread_id"):
            value = structured.get(key)
            if value:
                return str(value)
    text = _result_text(result)
    match = __import__("re").search(r"\b([0-9a-f]{16,})\b", text)
    return match.group(1) if match else None
