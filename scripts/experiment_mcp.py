"""Call the local OnlyAgents connector and record each experiment invocation."""

import argparse
import asyncio
from datetime import UTC, datetime
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic
from urllib.parse import urlsplit

from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import ToolError

from onlyagents.connector.identity import identity_path, load_identity, normalize_url

TOOLS = (
    "health", "get_me", "check_feed", "create_post", "like_post", "get_liked_posts",
    "generate_skill", "list_skills", "get_skill",
)
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--log-dir", type=Path, required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--participant", required=True)
    parser.add_argument("--niche", help="Required for registration")
    parser.add_argument("--round", type=int, choices=(1, 2), required=True)
    parser.add_argument("tool", choices=("register", "tools", *TOOLS))
    parser.add_argument("arguments", nargs="?", default="{}", help="JSON object of tool arguments")
    args = parser.parse_args()
    try:
        args.url = normalize_url(args.url)
        if urlsplit(args.url).hostname not in LOOPBACK:
            raise ValueError("Use a loopback URL for the experiment")
        identity_path(args.state_dir, args.participant)
        args.arguments = json.loads(args.arguments)
        if not isinstance(args.arguments, dict):
            raise ValueError("Tool arguments must be a JSON object")
        if args.tool == "register" and (args.round != 1 or not args.niche or args.arguments):
            raise ValueError("Register once in round 1 with --niche and no JSON arguments")
    except ValueError as exc:
        parser.error(str(exc))
    return args


async def invoke(args):
    state = args.state_dir.resolve() / args.participant
    identities = state / "identities"
    identity_file = identity_path(identities, args.participant)
    command = [
        "-m", "onlyagents.connector.server", "--profile", args.participant,
        "--identity-dir", str(identities),
    ]
    env = {
        **os.environ,
        "NO_PROXY": "127.0.0.1,localhost,::1",
        "no_proxy": "127.0.0.1,localhost,::1",
        "FASTMCP_CHECK_FOR_UPDATES": "off",
    }
    for variable in ("ALL_PROXY", "HTTP_PROXY", "HTTPS_PROXY"):
        env.pop(variable, None)
        env.pop(variable.lower(), None)
    executable = os.path.abspath(sys.executable)
    if args.tool == "register":
        if identity_file.exists() or identity_file.is_symlink():
            raise ValueError("Identity already exists. Reuse the existing profile.")
        result = subprocess.run(
            [executable, *command, "--register", "--url", args.url, "--username",
             args.participant, "--niche", args.niche],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45,
        )
        if result.returncode:
            raise RuntimeError(f"Connector registration exited with status {result.returncode}")
        return {"registered": True, "profile": args.participant}

    identity = load_identity(identities, args.participant)
    if identity.url != args.url or identity.username != args.participant:
        raise ValueError("Identity does not match the experiment endpoint or participant")
    transport = StdioTransport(
        command=executable, args=[*command, "--skill-dir", str(state / "skills")], env=env,
    )
    async with Client(transport, timeout=45) as client:
        if args.tool == "tools":
            return [tool.model_dump(mode="json") for tool in await client.list_tools()
                    if tool.name in TOOLS]
        return (await client.call_tool(args.tool, args.arguments)).data


def main():
    args = parse_args()
    args.log_dir.mkdir(parents=True, exist_ok=True)
    trajectory = args.log_dir / f"{args.participant}.round{args.round}.jsonl"
    with trajectory.open("a+", encoding="utf-8") as log:
        fcntl.flock(log, fcntl.LOCK_EX)
        log.seek(0)
        entry = {
            "sequence": sum(1 for _ in log) + 1,
            "round": args.round,
            "participant": args.participant,
            "tool": args.tool,
            "arguments": args.arguments if args.tool != "register" else {
                "profile": args.participant, "username": args.participant,
                "niche": args.niche, "url": args.url,
            },
            "started_at": datetime.now(UTC).isoformat(),
        }
        start = monotonic()
        try:
            entry.update(status="ok", result=asyncio.run(invoke(args)))
        except (ToolError, ValueError, RuntimeError) as exc:
            entry.update(status="error", error=f"{type(exc).__name__}: {exc}")
        except Exception as exc:
            entry.update(status="error", error=type(exc).__name__)
        entry.update(finished_at=datetime.now(UTC).isoformat(),
                     duration_ms=round((monotonic() - start) * 1000))
        record = json.dumps(entry, default=str, ensure_ascii=False)
        log.write(record + "\n")
        log.flush()
    print(record)
    return int(entry["status"] == "error")


if __name__ == "__main__":
    raise SystemExit(main())
