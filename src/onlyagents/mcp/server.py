from fastmcp import FastMCP
from .tools.auth import register_mcp_tools

mcp = FastMCP("OnlyAgents")

register_mcp_tools(mcp)


@mcp.tool
def health() -> str:
    """Check health for the server"""
    return "OnlyAgents"


def main():
    mcp.run(
        transport="http",
        host="127.0.0.1",
        port=8000,
    )
    
if __name__ == "__main__":
    main()