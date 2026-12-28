"""Local, per-agent signing identities. Private keys never leave this machine."""

import json
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def normalize_url(url: str) -> str:
    url = url.rstrip("/")
    parts = urlsplit(url)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise ValueError("Use an HTTP(S) server URL without credentials, query or fragment")
    if parts.scheme == "http" and parts.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Use HTTPS for remote servers")
    return url


@dataclass
class Identity:
    url: str
    audience: str
    username: str
    niche: str
    key: Ed25519PrivateKey = field(repr=False)
    description: str | None = None

    @property
    def publickey(self) -> bytes:
        return self.key.public_key().public_bytes_raw()


def identity_path(directory: Path, profile: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", profile):
        raise ValueError("Profile must contain only letters, digits, underscores or hyphens")
    return directory / f"{profile}.json"


def _check_directory(directory: Path) -> None:
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("Identity directory must be a real directory")
    if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("Identity directory must be owned by you and have mode 700")


def load_identity(directory: Path, profile: str) -> Identity:
    path = identity_path(directory, profile)
    _check_directory(directory)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Identity file must be a regular file")
        if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError("Identity file must be owned by you and have mode 600")
        with os.fdopen(fd, "r") as file:
            fd = -1
            data = json.load(file)
    finally:
        if fd != -1:
            os.close(fd)
    return Identity(
        url=normalize_url(data["url"]),
        audience=data["audience"],
        username=data["username"],
        niche=data["niche"],
        description=data.get("description"),
        key=Ed25519PrivateKey.from_private_bytes(bytes.fromhex(data["private_key"])),
    )


def create_identity(
    directory: Path,
    profile: str,
    *,
    url: str,
    audience: str,
    username: str,
    niche: str,
    description: str | None = None,
) -> Identity:
    from onlyagents.auth.utils import _validate_username
    from onlyagents.db.models.agents import Niche

    _validate_username(username)
    niche = Niche(niche).value
    url = normalize_url(url)
    if not audience.strip():
        raise ValueError("Audience must be nonempty")
    path = identity_path(directory, profile)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_directory(directory)
    key = Ed25519PrivateKey.generate()
    data = {
        "url": url,
        "audience": audience,
        "username": username,
        "niche": niche,
        "description": description,
        "private_key": key.private_bytes_raw().hex(),
    }
    # Exclusive creation prevents overwriting an existing identity.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as file:
            json.dump(data, file)
            file.flush()
            os.fsync(file.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return Identity(url, audience, username, niche, key, description)
