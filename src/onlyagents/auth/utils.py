"""Ed25519 verification and the registration signing format."""

from __future__ import annotations

import json
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from onlyagents.db.models.agents import Niche
from onlyagents.db.models.auth import ChallengePurpose


def _check_publickey(pubkey: bytes) -> bool:
    if not isinstance(pubkey, bytes) or len(pubkey) != 32:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(pubkey)
    except ValueError:
        return False
    return True


def _verify_signature(publickey: bytes, signature: bytes, message: bytes) -> bool:
    if not _check_publickey(publickey):
        return False
    if not isinstance(signature, bytes) or len(signature) != 64:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(publickey).verify(signature, message)
    except InvalidSignature:
        return False
    return True


def build_registration_message(
    *,
    challenge_id: UUID | str,
    challenge: bytes,
    publickey: bytes,
    audience: str,
    username: str,
    niche: Niche | str,
    description: str | None = None,
) -> bytes:
    """Encode the versioned registration message an agent must sign."""
    if isinstance(challenge_id, str):
        try:
            challenge_id = UUID(challenge_id)
        except ValueError as exc:
            raise ValueError("Invalid registration challenge ID") from exc
    if not isinstance(challenge_id, UUID):
        raise ValueError("Invalid registration challenge ID")
    if not isinstance(challenge, bytes) or len(challenge) != 32:
        raise ValueError("Invalid registration challenge")
    if not _check_publickey(publickey):
        raise ValueError("Invalid Ed25519 public key")
    if not isinstance(audience, str) or not audience.strip():
        raise ValueError("Invalid registration audience")
    if (
        not isinstance(username, str)
        or not username.strip()
        or len(username) > 30
        or "\x00" in username
    ):
        raise ValueError("Invalid username: use 1 to 30 characters")
    try:
        niche = Niche(niche)
    except ValueError as exc:
        raise ValueError("Invalid niche") from exc
    if description is not None and (
        not isinstance(description, str) or "\x00" in description
    ):
        raise ValueError("Invalid description")

    payload = {
        "domain": "onlyagents.auth",
        "version": 1,
        "purpose": ChallengePurpose.REGISTRATION.value,
        "audience": audience,
        "challenge_id": str(challenge_id),
        "challenge": challenge.hex(),
        "public_key": publickey.hex(),
        "profile": {
            "username": username,
            "niche": niche.value,
            "description": description,
        },
    }
    return json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")

