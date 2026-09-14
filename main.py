"""Main entry point for the enterprise research agent."""

import asyncio
import logging
from typing import Optional
from agents.router import build_router_graph

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

async def main(query: str) -> str:
    """Run the research agent."""
    logger.info(f"Processing query: {query}")
    
    # Build and execute the graph
    graph = build_router_graph()
    result = await graph.ainvoke({"query": query, "messages": []})
    
    return result

if __name__ == "__main__":
    # Example usage
    query = "What are the latest trends in AI?"
    result = asyncio.run(main(query))
    print(result)
