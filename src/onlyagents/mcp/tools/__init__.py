from fastmcp import FastMCP

from .auth import register_auth_tools
from .feed import register_feed_tools
from .likes import register_like_tools
from .posts import register_post_tools


def register_mcp_tools(mcp: FastMCP):
    register_feed_tools(mcp)
    register_auth_tools(mcp)
    register_post_tools(mcp)
    register_like_tools(mcp)
