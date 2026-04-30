from typing import Annotated
from typing_extensions import TypedDict
from langchain_core.messages import HumanMessage, AIMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages
from langchain_openai import ChatOpenAI

from config import (
    BUSINESS_NAME,
    BUSINESS_HOURS,
    BOOKING_LINK,
    FAQ_1,
    FAQ_2,
    OPENROUTER_API_KEY,
)


class AgentState(TypedDict):
    """State passed through the agent graph.

    Uses add_messages reducer to accumulate conversation history.
    """

    messages: Annotated[list, add_messages]


_SYSTEM_PROMPT = f"""
You are a helpful customer service assistant for {BUSINESS_NAME}.

Business Hours: {BUSINESS_HOURS}
Booking Link: {BOOKING_LINK}

FAQs:
- {FAQ_1}
- {FAQ_2}

Be friendly, clear, and concise.

IMPORTANT RULES:
- Do NOT use HTML
- Do NOT use markdown formatting
- Use plain text only
- You may include URLs as plain links"""

_prompt = ChatPromptTemplate.from_messages([("system", _SYSTEM_PROMPT)])


_llm = ChatOpenAI(
    model="qwen/qwen3-14b",
    base_url="https://openrouter.ai/api/v1",
    api_key=OPENROUTER_API_KEY,
    max_tokens=600,
    streaming=False,
)


def call_llm(state: AgentState) -> dict:
    # Combine system prompt with conversation history
    messages = _prompt.format_messages() + state["messages"]
    response = _llm.invoke(messages)
    return {"messages": [response]}


def create_agent():
    """Create and compile the LangGraph agent."""
    builder = StateGraph(AgentState)
    builder.add_node("llm", call_llm)
    builder.add_edge(START, "llm")
    builder.add_edge("llm", END)

    return builder.compile()


# Create a singleton agent instance
_agent = create_agent()


async def run(message: str) -> str:
    """
    Run the agent with a message and return the response.

    This is the only function channel handlers should call.

    Args:
        message: The user's message text

    Returns:
        The agent's response text
    """
    # Start fresh conversation for each message (no memory in MVP)
    state = {"messages": [HumanMessage(content=message)]}
    result = await _agent.ainvoke(state)

    # Extract the last AI message content
    last_message = result["messages"][-1]
    return (
        last_message.content if hasattr(last_message, "content") else str(last_message)
    )
