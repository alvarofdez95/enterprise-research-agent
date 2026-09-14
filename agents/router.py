"""Router agent that decides which tool(s) to use."""

from langgraph.graph import StateGraph, START, END
from langchain_core.messages import BaseMessage
from typing import TypedDict, Literal

class AgentState(TypedDict):
    """State for the research agent."""
    query: str
    messages: list[BaseMessage]
    tool_choice: Literal["web_search", "sql_query", "rag", "mcp"] | None

def route_query(state: AgentState) -> dict:
    """Route the query to appropriate tools."""
    # TODO: Implement routing logic
    return {"tool_choice": "web_search"}

def build_router_graph() -> StateGraph:
    """Build the router graph."""
    graph = StateGraph(AgentState)
    
    # Add nodes
    graph.add_node("route", route_query)
    
    # Add edges
    graph.add_edge(START, "route")
    graph.add_edge("route", END)
    
    return graph.compile()
