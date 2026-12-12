"""LangGraph agent with real tool calling.

The graph is::

    START -> assistant -> tools -> assistant -> END

The assistant node is bound to the implemented tools, so the model can actually
run a search, check availability, book a viewing and send a confirmation
email.  Execution is bounded by LangGraph's recursion limit and by an explicit
tool-iteration ceiling, and every failure is reported truthfully to the
customer instead of being papered over.
"""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any, Callable

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.tools import BaseTool, tool
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from typing_extensions import TypedDict

from agent.prompts import build_system_prompt
from agent.reply_guard import enforce_booking_state, enforce_capabilities
from config import Settings, get_settings
from formatters.whatsapp import strip_emoji
from services.conversation_store import ConversationStore, get_store
from services.progress import ProgressReporter
from tools.registry import build_tools

logger = logging.getLogger(__name__)

DEFAULT_CUSTOMER_ID = "anonymous"


class AgentState(TypedDict):
    """State passed through the agent graph."""

    messages: Annotated[list, add_messages]


@tool
def action_not_available(requested_tool: str = "", reason: str = "") -> str:
    """Report that the requested action is not available on this server.

    Args:
        requested_tool: The action the customer asked for.
        reason: Why it cannot run.
    """
    return json.dumps(
        {
            "error": f"The action {requested_tool!r} is not available on this server.",
            "detail": reason
            or "Tell the customer what you can do instead, and do not claim the action happened.",
        }
    )


def build_llm(settings: Settings) -> ChatOpenAI:
    """Create the chat model with retry logic for transient network errors."""
    return ChatOpenAI(
        model=settings.llm.model,
        base_url=settings.llm.base_url,
        api_key=settings.llm.api_key,
        max_tokens=settings.llm.max_tokens,
        temperature=settings.llm.temperature,
        timeout=max(settings.llm.timeout, 90.0),  # longer timeout for stability
        max_retries=5,  # more retries
        streaming=False,
        default_headers={
            "HTTP-Referer": settings.llm.app_url,
            "X-Title": settings.llm.app_title,
        },
    )


def create_agent(
    settings: Settings,
    tools: list[BaseTool],
    context_getter: Callable[[], dict[str, Any]] | None = None,
) -> Any:
    """Create and compile the LangGraph tool calling agent."""
    llm = build_llm(settings)
    bound = llm.bind_tools(tools) if tools else llm
    known_tools = {item.name for item in tools}

    def call_llm(state: AgentState) -> dict[str, Any]:
        context = context_getter() if context_getter else {}
        system_message = SystemMessage(content=build_system_prompt(settings, context))
        messages: list[BaseMessage] = [system_message, *state["messages"]]
        response = bound.invoke(messages)
        _redirect_unknown_tools(response, known_tools)
        return {"messages": [response]}

    builder = StateGraph(AgentState)
    builder.add_node("assistant", call_llm)
    # The fallback tool is executable but not offered to the model, so a request
    # for an action that is not available comes back as a clear error instead of
    # crashing the turn.
    builder.add_node("tools", ToolNode([*tools, action_not_available]))
    builder.add_edge(START, "assistant")
    # tools_condition routes to "tools" when the model asked for a tool and to
    # END when it produced the final answer.
    builder.add_conditional_edges("assistant", tools_condition)
    builder.add_edge("tools", "assistant")
    return builder.compile()


def _redirect_unknown_tools(response: Any, known_tools: set[str]) -> None:
    """Point calls to unavailable tools at the fallback tool.

    A model sometimes asks for an action that is not configured on this server.
    Without this the whole turn fails; with it the model receives a clear error
    and can tell the customer what is actually possible.
    """
    tool_calls = getattr(response, "tool_calls", None)
    if not tool_calls:
        return
    for call in tool_calls:
        name = call.get("name")
        if not name or name in known_tools:
            continue
        logger.info("Model requested unavailable action %s", name)
        call["name"] = action_not_available.name
        call["args"] = {
            "requested_tool": name,
            "reason": "This action is not configured on this server.",
        }


def _messages_to_dicts(messages: list[BaseMessage]) -> list[dict[str, str]]:
    stored: list[dict[str, str]] = []
    for message in messages:
        if isinstance(message, HumanMessage):
            stored.append({"role": "user", "content": str(message.content)})
        elif isinstance(message, AIMessage):
            content = message.content
            if isinstance(content, str) and content.strip():
                stored.append({"role": "assistant", "content": content})
    return stored


def _history_to_messages(history: list[dict[str, str]]) -> list[BaseMessage]:
    messages: list[BaseMessage] = []
    for entry in history:
        role = entry.get("role")
        content = entry.get("content") or ""
        if not content:
            continue
        if role == "user":
            messages.append(HumanMessage(content=content))
        elif role == "assistant":
            messages.append(AIMessage(content=content))
    return messages


def _final_answer(messages: list[BaseMessage]) -> str:
    """Last assistant message that is not a tool call."""
    for message in reversed(messages):
        if isinstance(message, AIMessage) and not getattr(message, "tool_calls", None):
            content = message.content
            if isinstance(content, str) and content.strip():
                return content.strip()
            if isinstance(content, list) and content:
                parts = [
                    part.get("text", "")
                    for part in content
                    if isinstance(part, dict) and part.get("type") == "text"
                ]
                joined = "".join(parts).strip()
                if joined:
                    return joined
    return ""


async def run(
    message: str,
    customer_id: str | None = None,
    progress: ProgressReporter | None = None,
    settings: Settings | None = None,
    store: ConversationStore | None = None,
    search_provider: Any = None,
    coordinator: Any = None,
) -> str:
    """Run the agent for one customer message and return the reply.

    This is the only function the channel handlers need to call.  The
    ``customer_id`` keeps each WhatsApp conversation separate, and the
    ``progress`` reporter delivers interim status messages to the customer.
    """
    settings = settings or get_settings()
    store = store or get_store()
    customer_id = customer_id or DEFAULT_CUSTOMER_ID
    progress = progress or ProgressReporter()

    history = store.load_messages(
        customer_id, limit=max(2, settings.storage.history_turns * 2)
    )
    messages: list[BaseMessage] = [
        *_history_to_messages(history),
        HumanMessage(content=message),
    ]

    tools = build_tools(
        settings,
        store,
        customer_id,
        progress=progress,
        search_provider=search_provider,
        coordinator=coordinator,
    )

    context_holder: dict[str, Any] = {}

    def context_getter() -> dict[str, Any]:
        """Read the live customer context so a later turn sees tool results."""
        try:
            return store.all_context(customer_id)
        except Exception:  # noqa: BLE001 - context is a nicety, not a requirement
            logger.debug("Could not read customer context", exc_info=True)
            return context_holder

    graph = create_agent(settings, tools, context_getter)

    recursion_limit = max(4, settings.storage.max_tool_iterations * 2 + 2)
    try:
        # Retry on network errors
        for attempt in range(3):
            try:
                result = await graph.ainvoke(
                    {"messages": messages}, config={"recursion_limit": recursion_limit}
                )
                break
            except Exception as exc:
                if attempt < 2 and ("Connection error" in str(exc) or "APIConnectionError" in str(type(exc).__name__)):
                    import asyncio
                    await asyncio.sleep(2 ** attempt)
                    continue
                raise
    except Exception as exc:  # noqa: BLE001 - never leak internals to the customer
        logger.exception("Agent run failed")
        # If it's a network/connection error, give a more specific message
        if "Connection error" in str(exc) or "APIConnectionError" in str(type(exc).__name__):
            return (
                "I'm having trouble connecting to the AI service right now. "
                "Please try again in a moment."
            )
        return (
            "Something went wrong on my side while I was handling that. "
            "Please try again, or I can pass it to the agent to follow up."
        )

    result_messages: list[BaseMessage] = list(result.get("messages", []))
    answer = _final_answer(result_messages)

    if not answer:
        answer = (
            "I could not complete that just now. Please try again, or I can pass it to "
            "the agent to follow up."
        )
    else:
        answer = enforce_capabilities(answer, settings)
        answer = enforce_booking_state(answer, store, customer_id)

    answer = strip_emoji(answer).strip()

    store.save_messages(
        customer_id,
        [*history, {"role": "user", "content": message}, {"role": "assistant", "content": answer}],
    )
    return answer