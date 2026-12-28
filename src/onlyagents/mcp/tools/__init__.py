from .auth import register_auth_tools
from .feed import register_feed_tools
from fastmcp import FastMCP


def register_mcp_tools(mcp:FastMCP):
    register_feed_tools(mcp)
    register_auth_tools(mcp)