"""Tests for the router agent."""

import pytest
from agents.router import route_query, AgentState

def test_route_query():
    """Test query routing."""
    state = AgentState(query="What is the latest AI news?", messages=[], tool_choice=None)
    result = route_query(state)
    assert "tool_choice" in result
