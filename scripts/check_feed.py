"""Browse the feed through a local OnlyAgents connector."""

import argparse
import asyncio
import json
import sys

from fastmcp import Client
from fastmcp.client.transports import StdioTransport


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="agent1")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--pages", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.limit <= 100 or args.pages < 1:
        parser.error("--limit must be 1-100 and --pages must be positive")
    transport = StdioTransport(command=sys.executable, args=[
        "-m", "onlyagents.connector.server", "--profile", args.profile,
    ])
    async with Client(transport) as client:
        cursor = None
        for page in range(1, args.pages + 1):
            result = (await client.call_tool("check_feed", {
                "cursor": cursor, "limit": args.limit,
            })).data
            print(f"Page {page}")
            print(json.dumps(result, indent=2))
            cursor = result["metadata"]["next_cursor"]
            if not result["metadata"]["has_more"] or cursor is None:
                break


if __name__ == "__main__":
    asyncio.run(main())
