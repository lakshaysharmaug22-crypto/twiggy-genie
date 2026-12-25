"""Connect to Twiggy the way the Claude app does, with nothing but its address, and place one order.

    python -m evals.login --url https://twiggy-genie-pearl-kappa.vercel.app

The official MCP client finds the login page, registers itself, sends "the user" there and gets its tokens. The user is a
visitor with a demo account who presses Allow. Then the client orders with the tokens, and cancels the order again.
"""

import argparse
import asyncio
import json
from urllib.parse import urlsplit

import httpx
import httpx2
from mcp import Client
from mcp.client.oauth import BrowserAuth
from mcp.client.streamable_http import streamable_http_client

HEADERS = {"X-Twiggy": "1"}  # what the web app sends with every change


class Visitor:
    """Someone with a browser: follows the app's link, and presses a button on the page that opens."""

    def __init__(self, site: str, answer: str = "allow"):
        self.http = httpx.AsyncClient(base_url=site, headers=HEADERS, timeout=30)
        self.answer = answer
        self.asked_by: dict = {}

    async def open(self, link: str) -> None:
        page = httpx.Response(302, headers={"Location": link})
        while page.is_redirect:  # the app's link, then /authorize, then our own page
            page = await self.http.get(page.headers["Location"])
        login = urlsplit(str(page.url)).path.removeprefix("/allow/")
        self.asked_by = (await self.http.get(f"/api/oauth/logins/{login}")).raise_for_status().json()
        await self.http.post("/api/auth/demo")
        done = await self.http.post(f"/api/oauth/logins/{login}/{self.answer}")
        await self.http.get(done.raise_for_status().json()["go_to"])


async def connect_and_order(site: str, say=print) -> dict:
    visitor = Visitor(site)
    app = BrowserAuth("A test app", open_url=visitor.open)
    async with (
        visitor.http,
        httpx2.AsyncClient(auth=app, timeout=60) as http,
        Client(streamable_http_client(f"{site}/mcp", http_client=http)) as client,
    ):
        tools = [tool.name for tool in (await client.list_tools()).tools]
        say(
            f"{visitor.asked_by['app']!r} logged in, goes back to {visitor.asked_by['goes_to']}, sees {len(tools)} tools"
        )

        async def call(tool: str, **arguments) -> dict:
            result = await client.call_tool(tool, arguments)
            assert not result.is_error, result.content[0].text
            return result.structured_content

        found = await call("search_restaurants", query="masala dosa")
        dish = found["restaurants"][0]["dishes"][0]
        await call("add_to_cart", dish_id=dish["dish_id"])
        preview = await call("preview_order")
        order = await call("place_order", confirmation_id=preview["confirmation_id"])
        say(f"ordered {dish['name']} for Rs {order['total']}: {order['order_id']}")
        cancelled = await call("cancel_order", order_id=order["order_id"])
        say(f"and it is {cancelled['status']}")
        return {"asked_by": visitor.asked_by, "tools": tools, "order": cancelled}


def main() -> None:
    options = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    options.add_argument("--url", default="http://localhost:8000")
    site = options.parse_args().url.rstrip("/")

    refused = httpx.post(f"{site}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    print("without a token:", refused.status_code, refused.headers.get("www-authenticate"))
    where = httpx.get(f"{site}/.well-known/oauth-authorization-server").raise_for_status().json()
    print("log in at:", json.dumps({k: v for k, v in where.items() if k.endswith("_endpoint")}))
    asyncio.run(connect_and_order(site))


if __name__ == "__main__":
    main()
