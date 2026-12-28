"""Resolve OnlyAgents sessions from the HTTP Authorization header."""

from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_http_headers

from onlyagents.auth.sessions import get_authenticated_agent


def bearer_token() -> str:
    authorization = get_http_headers(include={"authorization"}).get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token or " " in token:
        raise ValueError("Authentication required")
    return token


async def require_agent():
    try:
        return await get_authenticated_agent(bearer_token())
    except ValueError as exc:
        raise ToolError(str(exc)) from None
