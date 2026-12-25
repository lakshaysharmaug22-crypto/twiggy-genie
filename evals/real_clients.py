"""Do the setups that the app and the README give people work in the real programs? Needs Node.js.

    python -m evals.real_clients --url https://twiggy-genie-pearl-kappa.vercel.app

Claude Code runs the command from the README and then its own health check. For Claude Desktop this starts the bridge
from its config file the way the app does, and searches for a dish through it.
"""

import argparse
import asyncio
import os
import subprocess
import tempfile

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from evals.client import Twiggy


def claude_code(url: str, token: str, home: str) -> str:
    def claude(*arguments: str) -> str:
        return subprocess.run(
            ["npx", "-y", "@anthropic-ai/claude-code", *arguments],
            env=os.environ | {"HOME": home},  # your own settings are left alone
            cwd=home,
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    claude(
        *("mcp", "add", "--transport", "http", "twiggy", f"{url}/mcp"),
        *("--header", f"Authorization: Bearer {token}"),
    )
    status = claude("mcp", "list").strip().splitlines()[-1]
    assert "Connected" in status, status
    return status


async def claude_desktop(url: str, token: str, home: str) -> str:
    bridge = StdioServerParameters(
        command="npx",
        args=["-y", "mcp-remote", f"{url}/mcp", "--header", "Authorization:${TWIGGY}"],
        env=os.environ | {"HOME": home, "TWIGGY": f"Bearer {token}"},
    )
    async with Client(stdio_client(bridge)) as client:
        tools = (await client.list_tools()).tools
        found = await client.call_tool("search_restaurants", {"query": "masala dosa"})
    place = found.structured_content["restaurants"][0]
    return f"{len(tools)} tools, and {place['dishes'][0]['name']} at {place['name']}"


def main() -> None:
    options = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    options.add_argument("--url", default="http://localhost:8000")
    url = options.parse_args().url.rstrip("/")
    profile = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    token = Twiggy(url).new_user(profile)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        print("Claude Code:   ", claude_code(url, token, home))
        print("Claude Desktop:", asyncio.run(claude_desktop(url, token, home)))


if __name__ == "__main__":
    main()
