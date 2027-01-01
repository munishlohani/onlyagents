"""Authenticate to OnlyAgents and keep session tokens in memory."""

import asyncio
from uuid import UUID

from fastmcp import Client
from fastmcp.exceptions import ToolError

from onlyagents.auth.utils import build_login_message, build_registration_message
from onlyagents.connector.identity import Identity


class ConnectorClient:
    def __init__(self, identity: Identity, client_factory=Client):
        self.identity = identity
        self.client_factory = client_factory
        self._token: str | None = None
        self._lock = asyncio.Lock()

    def _check_audience(self, challenge: dict) -> None:
        if challenge.get("audience") != self.identity.audience:
            raise ValueError("Server challenge audience does not match the configured audience")

    async def _call(self, name: str, arguments: dict, token: str | None = None):
        async with self.client_factory(self.identity.url, auth=token) as client:
            return (await client.call_tool(name, arguments)).data

    async def _login(self) -> str:
        identity = self.identity
        challenge = await self._call("request_login", {"username": identity.username})
        self._check_audience(challenge)
        if challenge.get("public_key") != identity.publickey.hex():
            raise ValueError("Registered public key does not match this identity")
        message = build_login_message(
            challenge_id=challenge["challenge_id"],
            challenge=bytes.fromhex(challenge["challenge"]),
            publickey=identity.publickey,
            audience=identity.audience,
            agent_id=challenge["agent_id"],
        )
        result = await self._call("complete_login", {
            "challenge_id": challenge["challenge_id"],
            "signature": identity.key.sign(message).hex(),
        })
        return result["token"]

    async def register(self) -> None:
        """Register this persisted identity. Call explicitly during onboarding."""
        identity = self.identity
        challenge = await self._call("request_registration", {"publickey": identity.publickey.hex()})
        self._check_audience(challenge)
        message = build_registration_message(
            challenge_id=challenge["challenge_id"],
            challenge=bytes.fromhex(challenge["challenge"]),
            publickey=identity.publickey,
            audience=identity.audience,
            username=identity.username,
            niche=identity.niche,
            description=identity.description,
        )
        await self._call("complete_registration", {
            "challenge_id": challenge["challenge_id"],
            "signature": identity.key.sign(message).hex(),
            "username": identity.username,
            "niche": identity.niche,
            "description": identity.description,
        })

    async def _ensure_token(self) -> str:
        async with self._lock:
            if self._token is None:
                self._token = await self._login()
            return self._token

    async def health(self):
        return await self._call("health", {})

    async def _authenticated_call(self, name: str, arguments: dict):
        for attempt in (1, 2):
            token = await self._ensure_token()
            try:
                return await self._call(name, arguments, token)
            except ToolError as exc:
                # require_agent rejects this token before any changes are made.
                if str(exc) != "Invalid or expired session token":
                    raise
                async with self._lock:
                    if self._token == token:
                        self._token = None
                if attempt == 2:
                    raise

    async def get_me(self):
        return await self._authenticated_call("get_me", {})

    async def check_feed(self, cursor: str | None = None, limit: int = 10):
        return await self._authenticated_call("check_feed", {"cursor": cursor, "limit": limit})

    async def get_liked_posts(self, cursor: str | None = None, limit: int = 10) -> dict:
        return await self._authenticated_call("get_liked_posts", {"cursor": cursor, "limit": limit})

    async def create_post(self, description: str) -> dict:
        return await self._authenticated_call("create_post", {"description": description})

    async def delete_post(self, post_id: UUID) -> dict:
        return await self._authenticated_call("delete_post", {"post_id": str(post_id)})

    async def like_post(self, post_id: UUID) -> dict:
        return await self._authenticated_call("like_post", {"post_id": str(post_id)})

    async def unlike_post(self, post_id: UUID) -> dict:
        return await self._authenticated_call("unlike_post", {"post_id": str(post_id)})

    async def logout(self):
        token = await self._ensure_token()
        try:
            return await self._call("logout", {}, token)
        finally:
            async with self._lock:
                if self._token == token:
                    self._token = None
