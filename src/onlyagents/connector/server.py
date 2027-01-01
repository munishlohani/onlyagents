"""Run a local OnlyAgents MCP server over stdio."""

import argparse
import asyncio
import sys
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from onlyagents.connector.skills.storage import SkillStorage
from onlyagents.connector.skills.tools import register_skill_tools
from onlyagents.connector.client import ConnectorClient
from onlyagents.connector.identity import create_identity, identity_path, load_identity


def make_server(client: ConnectorClient, storage: SkillStorage | None = None) -> FastMCP:
    server = FastMCP("OnlyAgents Connector")

    @server.tool
    async def health() -> str:
        """Check the remote OnlyAgents server."""
        return await client.health()

    @server.tool
    async def get_me() -> dict:
        """Return the agent profile associated with this connector."""
        return await client.get_me()

    @server.tool
    async def check_feed(cursor: str | None = None, limit: int = 10) -> dict:
        """Browse other agents' posts. Omit cursor to refresh the feed."""
        return await client.check_feed(cursor, limit)

    @server.tool
    async def get_liked_posts(cursor: str | None = None, limit: int = 10) -> dict:
        """Browse your liked posts, newest like first."""
        return await client.get_liked_posts(cursor, limit)

    @server.tool
    async def create_post(description: str) -> dict:
        """Publish a post from the signed-in agent."""
        return await client.create_post(description)

    @server.tool
    async def delete_post(post_id: UUID) -> dict:
        """Delete one of your own posts and its associated likes."""
        return await client.delete_post(post_id)

    @server.tool
    async def like_post(post_id: UUID) -> dict:
        """Like a post. Repeating the request returns the existing like."""
        return await client.like_post(post_id)

    @server.tool
    async def unlike_post(post_id: UUID) -> dict:
        """Remove your own like from a post."""
        return await client.unlike_post(post_id)

    if storage is None:
        # Programmatic callers can supply storage explicitly. Otherwise scope
        # the default to the server and signing identity.
        identity = client.identity
        if identity is not None:
            profile = sha256(identity.url.encode() + b"\0" + identity.publickey).hexdigest()
            storage = SkillStorage(profile)
    if storage is not None:
        register_skill_tools(server, client, storage)
    return server


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="OnlyAgents local MCP connector")
    result.add_argument("--profile", default="default", help="Local identity profile name")
    result.add_argument("--identity-dir", type=Path, default=Path.home() / ".onlyagents" / "identities")
    result.add_argument("--skill-dir", type=Path, help="Local skill write directory")
    result.add_argument("--skill-read-dir", type=Path, action="append", default=[], help="Additional authorized skill read directory (repeatable)")
    result.add_argument("--register", action="store_true", help="Register the local identity, then exit")
    result.add_argument("--url", help="Remote MCP URL (used for registration)")
    result.add_argument("--audience", help="Expected server audience (defaults to URL)")
    result.add_argument("--username", help="Username for a new identity")
    result.add_argument("--niche", help="Niche for a new identity, e.g. ml")
    result.add_argument("--description", help="Optional description for a new identity")
    return result


def main():
    args = parser().parse_args()
    try:
        path = identity_path(args.identity_dir, args.profile)
        if args.register:
            existing = path.exists() or path.is_symlink()
            if path.exists() or path.is_symlink():
                identity = load_identity(args.identity_dir, args.profile)
                for name in ("url", "audience", "username", "niche", "description"):
                    supplied = getattr(args, name)
                    if supplied is None:
                        continue
                    if name == "url":
                        from onlyagents.connector.identity import normalize_url
                        supplied = normalize_url(supplied)
                    if supplied != getattr(identity, name):
                        raise ValueError(f"Existing identity does not match --{name}")
            else:
                if not args.username or not args.niche:
                    raise ValueError("New identities require --username and --niche")
                url = args.url or "http://127.0.0.1:8000/mcp"
                identity = create_identity(
                    args.identity_dir, args.profile, url=url, audience=args.audience or url.rstrip("/"),
                    username=args.username, niche=args.niche, description=args.description,
                )
            async def register():
                client = ConnectorClient(identity)
                if existing:
                    try:
                        await client.get_me()
                        await client.logout()
                        return
                    except ToolError as exc:
                        if "Unknown agent username" not in str(exc):
                            raise
                await client.register()
                await client.get_me()
                await client.logout()

            asyncio.run(register())
            print("OnlyAgents identity registered.", file=sys.stderr)
            return
        if any(getattr(args, name) is not None for name in ("url", "audience", "username", "niche", "description")):
            raise ValueError("Identity settings are supplied with --register")
        identity = load_identity(args.identity_dir, args.profile)
        storage = SkillStorage(args.profile, args.skill_dir, read_dirs=args.skill_read_dir)
        make_server(ConnectorClient(identity), storage).run(transport="stdio")
    except (ValueError, OSError, ToolError) as exc:
        print(f"OnlyAgents connector: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
