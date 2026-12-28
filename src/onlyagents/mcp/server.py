from fastmcp import FastMCP


mcp = FastMCP("OnlyAgents")


@mcp.tool
def health() -> str:
    """Check health for the server"""
    return "OK!"

if __name__ == "__main__":
    mcp.run(
        transport="http",
        host="127.0.0.1",
        port=8000,
    )