"""Run the local MCP v2 business tools server over stdio."""

from enterprise_research_agent.mcp_server.server import create_business_mcp_server


def main() -> None:
    """Start the MCP server using stdio transport."""
    server = create_business_mcp_server()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
