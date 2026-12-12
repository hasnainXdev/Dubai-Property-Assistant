"""Email provider abstraction.

All email backends implement this interface so the booking coordinator can use
any provider (Gmail MCP, SMTP, demo) without code changes.
"""

from __future__ import annotations

from typing import Any, Protocol

from agent.schemas import EmailOutcome


class EmailSendError(RuntimeError):
    """Base error for email providers."""

    def __init__(self, message: str, payload: Any = None) -> None:
        super().__init__(message)
        self.payload = payload


class EmailProvider(Protocol):
    """Protocol for all email providers."""

    async def send_email(self, to: str, subject: str, body: str) -> EmailOutcome: ...

    @property
    def configured(self) -> bool: ...

    @property
    def name(self) -> str: ...


class SmtpEmailClient:
    """Send email via SMTP (e.g., Gmail app password, SendGrid, etc.)."""

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        use_tls: bool = True,
        from_email: str = "",
        from_name: str = "",
        timeout: float = 30.0,
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._use_tls = use_tls
        self._from_email = from_email or username
        self._from_name = from_name
        self._timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self._host and self._username and self._password)

    @property
    def name(self) -> str:
        return "smtp"

    async def send_email(self, to: str, subject: str, body: str) -> EmailOutcome:
        if not self.configured:
            return EmailOutcome(
                sent=False,
                recipient=to,
                subject=subject,
                error="SMTP is not configured on this server.",
            )

        import smtplib
        from email.message import EmailMessage
        import asyncio

        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = f"{self._from_name} <{self._from_email}>" if self._from_name else self._from_email
        msg["To"] = to
        msg.set_content(body)

        try:
            await asyncio.to_thread(self._send_smtp, msg)
        except smtplib.SMTPException as exc:
            return EmailOutcome(sent=False, recipient=to, subject=subject, error=f"SMTP error: {exc}")
        except Exception as exc:
            return EmailOutcome(sent=False, recipient=to, subject=subject, error=f"Email send failed: {exc}")

        return EmailOutcome(sent=True, recipient=to, subject=subject)

    def _send_smtp(self, msg: "EmailMessage") -> None:
        import smtplib

        with smtplib.SMTP(self._host, self._port, timeout=self._timeout) as server:
            server.ehlo()
            if self._use_tls:
                server.starttls()
                server.ehlo()
            server.login(self._username, self._password)
            server.send_message(msg)


class DemoEmailClient:
    """Local outbox for demos — writes emails to a file instead of sending."""

    def __init__(self, outbox_path: str = "data/outbox") -> None:
        import os

        self._outbox_path = outbox_path
        os.makedirs(outbox_path, exist_ok=True)

    @property
    def configured(self) -> bool:
        return True

    @property
    def name(self) -> str:
        return "demo"

    async def send_email(self, to: str, subject: str, body: str) -> EmailOutcome:
        import json
        import os
        import asyncio
        from datetime import datetime, timezone

        filename = f"email_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')}.json"
        filepath = os.path.join(self._outbox_path, filename)
        payload = {
            "to": to,
            "subject": subject,
            "body": body,
            "sent_at": datetime.now(timezone.utc).isoformat(),
            "mode": "demo",
        }
        await asyncio.to_thread(self._write_file, filepath, payload)
        return EmailOutcome(sent=True, recipient=to, subject=subject, message_id=filename)

    def _write_file(self, path: str, data: dict) -> None:
        import json

        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    async def list_outbox(self) -> list[dict[str, Any]]:
        import os
        import json

        files = sorted(os.listdir(self._outbox_path), reverse=True)
        emails = []
        for filename in files:
            if filename.endswith(".json"):
                try:
                    with open(os.path.join(self._outbox_path, filename), "r", encoding="utf-8") as f:
                        emails.append(json.load(f))
                except (json.JSONDecodeError, OSError):
                    continue
        return emails


# Re-export GmailMCPError for backward compatibility
class GmailMCPError(EmailSendError):
    """Legacy alias for the Gmail MCP error."""

    pass


class GmailMCPClient:
    """Existing Gmail MCP implementation — kept for backward compat."""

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

        self._stack: Any = None
        self._session: Any = None
        self._lock: Any = None

    @property
    def configured(self) -> bool:
        return bool(self._command or self._url)

    @property
    def name(self) -> str:
        return "gmail_mcp"

    async def _ensure_session(self) -> tuple[Any, Any]:
        import asyncio
        from contextlib import AsyncExitStack

        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self._session is not None:
                return self._stack, self._session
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
                    import os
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
            except Exception as exc:
                await stack.aclose()
                raise GmailMCPError(f"Could not connect to the Gmail MCP server: {exc}") from exc
            self._stack = stack
            self._session = session
            return stack, session

    async def send_email(self, to: str, subject: str, body: str) -> EmailOutcome:
        if not self.configured:
            return EmailOutcome(
                sent=False,
                recipient=to,
                subject=subject,
                error="Gmail MCP is not configured on this server.",
            )
        try:
            tool = await self._find_send_tool()
            arguments = self._build_arguments(tool, to, subject, body)
            _, session = await self._ensure_session()
            result = await session.call_tool(
                getattr(tool, "name"),
                arguments,
                read_timeout_seconds=self._timeout,
            )
        except GmailMCPError:
            raise
        except Exception as exc:
            await self._reset()
            raise GmailMCPError(f"Gmail MCP send failed: {exc}") from exc

        if bool(getattr(result, "is_error", False)):
            raise GmailMCPError(f"Gmail MCP reported an error: {self._result_text(result)}")

        return EmailOutcome(
            sent=True,
            recipient=to,
            subject=subject,
            message_id=self._extract_message_id(result),
        )

    # -- tool discovery / argument mapping (unchanged from original) --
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

    async def _find_send_tool(self) -> Any:
        tools = await self._list_tools()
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
        for candidate in self._SEND_TOOL_CANDIDATES:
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

    async def _list_tools(self) -> list[Any]:
        _, session = await self._ensure_session()
        try:
            result = await session.list_tools()
        except Exception as exc:
            raise GmailMCPError(f"Could not list Gmail MCP tools: {exc}") from exc
        return list(getattr(result, "tools", []) or [])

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

    def _build_arguments(self, tool: Any, to: str, subject: str, body: str) -> dict[str, Any]:
        schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}
        properties: dict[str, Any] = schema.get("properties") or {}
        required: list[str] = schema.get("required") or []

        recipient_key = self._pick_key(properties, self._RECIPIENT_KEYS)
        subject_key = self._pick_key(properties, self._SUBJECT_KEYS)
        body_key = self._pick_key(properties, self._BODY_KEYS)
        html_key = self._pick_key(properties, self._HTML_KEYS)
        from_key = self._pick_key(properties, self._FROM_KEYS)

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
                for candidate in (
                    self._RECIPIENT_KEYS
                    + self._SUBJECT_KEYS
                    + self._BODY_KEYS
                    + self._HTML_KEYS
                    + self._FROM_KEYS
                )
            }
        ]
        if missing:
            raise GmailMCPError(
                f"Gmail MCP tool {getattr(tool, 'name', '?')!r} requires additional arguments "
                f"this client cannot supply: {missing}"
            )
        return arguments

    @staticmethod
    def _result_text(result: Any) -> str:
        import json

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

    @staticmethod
    def _extract_message_id(result: Any) -> str | None:
        structured = getattr(result, "structured_content", None) or getattr(
            result, "structuredContent", None
        )
        if isinstance(structured, dict):
            for key in ("messageId", "message_id", "id", "threadId", "thread_id"):
                value = structured.get(key)
                if value:
                    return str(value)
        import re

        text = GmailMCPClient._result_text(result)
        match = re.search(r"\b([0-9a-f]{16,})\b", text)
        return match.group(1) if match else None

    async def _reset(self) -> None:
        if self._stack is not None:
            try:
                await self._stack.aclose()
            except Exception:
                pass
        self._stack = None
        self._session = None