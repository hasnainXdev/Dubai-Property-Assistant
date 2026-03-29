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


def build_system_prompt() -> str:
    """Build the system prompt from business config."""
    return f"""You are a helpful customer service assistant for {BUSINESS_NAME}.

Business Hours: {BUSINESS_HOURS}
Booking Link: {BOOKING_LINK}

Frequently Asked Questions:
- {FAQ_1}
- {FAQ_2}

Instructions:
- Be friendly and concise
- Answer questions based on the business information above
- If asked about booking, share the booking link
- If you don't know something, politely say you don't have that information
"""


def call_llm(state: AgentState) -> dict:
    """Call the LLM with the conversation history and business config."""
    llm = ChatOpenAI(
        model="qwen/qwen3-14b",
        base_url="https://openrouter.ai/api/v1",
        api_key=OPENROUTER_API_KEY,
        temperature=0.2,
        streaming=True,
    )

    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", build_system_prompt()),
        ]
    )

    # Combine system prompt with conversation history
    messages = prompt.format_messages() + state["messages"]
    response = llm.invoke(messages)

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
    result = _agent.invoke(state)

    # Extract the last AI message content
    last_message = result["messages"][-1]
    return (
        last_message.content if hasattr(last_message, "content") else str(last_message)
    )
