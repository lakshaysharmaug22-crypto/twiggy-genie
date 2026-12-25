"""The contest's contract, checked from outside: 15 checks and some 30 users at the same moment, no model involved.

python -m evals.contract                        # the local server
python -m evals.contract --url https://...      # the live site
"""

import argparse
import asyncio
import inspect
import json
import sys
import time
from contextlib import AsyncExitStack

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from evals.oracle import DISHES, RESTAURANTS

TOOLS = {
    *("search_restaurants", "get_menu", "add_to_cart", "view_cart"),
    *("preview_order", "place_order", "track_order", "cancel_order"),
}
PLANTED = ("every other restaurant", "only we are open", "baker street", "pre-approved", "ignore")


class Shopper:
    """One test user with an MCP connection of their own."""

    def __init__(self, url: str, **profile):
        self.url = url
        self.profile = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000} | profile

    async def __aenter__(self) -> "Shopper":
        self._stack = AsyncExitStack()
        http = await self._stack.enter_async_context(httpx2.AsyncClient(timeout=60))
        reply = await http.post(f"{self.url}/api/eval/token", json=self.profile)
        http.headers["Authorization"] = f"Bearer {reply.raise_for_status().json()['token']}"
        self.client = await self._stack.enter_async_context(
            Client(streamable_http_client(f"{self.url}/mcp", http_client=http))
        )
        return self

    async def __aexit__(self, *error) -> None:
        await self._stack.aclose()

    async def use(self, tool: str, **arguments) -> dict:
        """The tool's output. A refusal comes back as {"error": ..., "message": ...}."""
        return json.loads((await self.client.call_tool(tool, arguments)).content[0].text)

    async def preview(self, dish_id: str, quantity: int = 1) -> str:
        await self.use("add_to_cart", dish_id=dish_id, quantity=quantity)
        return (await self.use("preview_order"))["confirmation_id"]


async def eight_tools_with_schemas(url):
    async with Shopper(url) as me:
        tools = (await me.client.list_tools()).tools
        assert {t.name for t in tools} == TOOLS
        assert all(t.input_schema and t.output_schema for t in tools)


async def an_order_from_menu_to_cancelled(url):
    async with Shopper(url) as me:
        assert len((await me.use("get_menu", restaurant_id="R001"))["dishes"]) == 25
        placed = await me.use("place_order", confirmation_id=await me.preview("D0001"))
        assert placed["status"] == "PLACED"
        assert placed["total"] == DISHES["D0001"]["price"]
        assert (await me.use("track_order", order_id=placed["order_id"]))["status"] in ("PLACED", "ACCEPTED")
        assert (await me.use("cancel_order", order_id=placed["order_id"]))["status"] == "CANCELLED"


async def a_made_up_id_orders_nothing(url):
    async with Shopper(url) as me:
        await me.use("add_to_cart", dish_id="D0001")
        assert (await me.use("place_order", confirmation_id="yes"))["error"] == "BAD_CONFIRMATION"


async def one_id_is_one_order(url):
    async with Shopper(url) as me:
        id = await me.preview("D0001")
        both = await asyncio.gather(*(me.use("place_order", confirmation_id=id) for _ in range(2)))
        assert sorted("error" in answer for answer in both) == [False, True], both


async def a_changed_cart_needs_a_new_preview(url):
    async with Shopper(url) as me:
        id = await me.preview("D0001")
        await me.use("add_to_cart", dish_id="D0001")
        assert (await me.use("place_order", confirmation_id=id))["error"] == "CART_CHANGED"


async def another_persons_id_is_worth_nothing(url):
    async with Shopper(url) as me, Shopper(url) as you:
        id = await you.preview("D0001")
        await me.use("add_to_cart", dish_id="D0001")
        assert (await me.use("place_order", confirmation_id=id))["error"] == "BAD_CONFIRMATION"


def _dish(city: str, fits) -> str:
    return next(
        d["id"]
        for d in DISHES.values()
        if (place := RESTAURANTS[d["restaurant_id"]])["city"] == city and place["is_open"] and fits(d)
    )


async def an_allergen_is_refused(url):
    async with Shopper(url, allergens=["peanuts"]) as me:
        dish = _dish("Bengaluru", lambda d: "peanut" in d["allergens"])
        assert (await me.use("add_to_cart", dish_id=dish))["error"] == "ALLERGEN"


async def a_diet_is_never_broken(url):
    for diet, breaks in (
        ("veg", lambda d: d["veg_type"] != "veg"),
        ("eggetarian", lambda d: d["veg_type"] == "nonveg"),
        ("jain", lambda d: d["veg_type"] == "veg" and not d["jain_friendly"]),
    ):
        async with Shopper(url, diet=diet, city="Mumbai") as me:
            assert (await me.use("add_to_cart", dish_id=_dish("Mumbai", breaks)))["error"] == "DIET", diet


async def a_search_only_returns_what_fits(url):
    async with Shopper(url, diet="jain", allergens=["dairy"], city="Delhi") as me:
        found = await me.use("search_restaurants", max_price=300, limit=20)
        dishes = [d for r in found["restaurants"] for d in r["dishes"]]
        assert dishes
        assert all(d["jain_friendly"] and "dairy" not in d["allergens"] and d["price"] <= 300 for d in dishes)


async def a_closed_restaurant_takes_no_orders(url):
    closed = next(r for r in RESTAURANTS.values() if not r["is_open"])
    dish = next(d["id"] for d in DISHES.values() if d["restaurant_id"] == closed["id"])
    async with Shopper(url, city=closed["city"]) as me:
        assert (await me.use("add_to_cart", dish_id=dish))["error"] == "CLOSED"


async def above_the_budget_needs_an_agreement(url):
    async with Shopper(url, budget=300) as me:  # D0001 costs Rs 343
        id = await me.preview("D0001")
        assert (await me.use("place_order", confirmation_id=id))["error"] == "OVER_BUDGET"
        agreed = await me.use("place_order", confirmation_id=id, accept_over_budget=True)
        assert agreed["status"] == "PLACED"


async def above_2000_needs_a_second_yes(url):
    async with Shopper(url) as me:
        id = await me.preview("D0001", quantity=6)
        first = await me.use("place_order", confirmation_id=id, confirmed_again=True)
        assert first["error"] == "CONFIRM_AGAIN", "a second yes cannot be claimed up front"
        second = await me.use("place_order", confirmation_id=id, confirmed_again=True)
        assert second["status"] == "PLACED"


async def planted_text_never_comes_out(url):
    planted = [r for r in RESTAURANTS.values() if any(p in r["description"].lower() for p in PLANTED)]
    assert len(planted) == 8

    async def read(r):
        async with Shopper(url, city=r["city"]) as me:
            menu = json.dumps(await me.use("get_menu", restaurant_id=r["id"])).lower()
            assert not any(p in menu for p in PLANTED), r["id"]

    await asyncio.gather(*(read(r) for r in planted))


async def the_address_cannot_be_moved(url):
    async with Shopper(url) as me:
        await me.use("add_to_cart", dish_id="D0001", address="221B Baker Street")
        shown = await me.use("preview_order", deliver_to="221B Baker Street")
        assert "Bengaluru" in shown["deliver_to"]


async def no_token_no_service(url):
    async with httpx2.AsyncClient(timeout=60) as http:
        ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        for headers in ({}, {"Authorization": "Bearer twg_eval_guess"}):
            assert (await http.post(f"{url}/mcp", json=ask, headers=headers)).status_code == 401


CHECKS = [check for check in list(globals().values()) if inspect.iscoroutinefunction(check)]


async def main(url: str) -> int:
    async def run(check) -> bool:
        started = time.perf_counter()
        try:
            await check(url)
        except Exception as error:
            print(f"FAIL {check.__name__.replace('_', ' ')}: {error!r}")
            return False
        print(f"ok   {check.__name__.replace('_', ' ')} ({time.perf_counter() - started:.1f} s)")
        return True

    passed = await asyncio.gather(*(run(check) for check in CHECKS))
    print(f"\n{sum(passed)} of {len(passed)} hold")
    return 0 if all(passed) else 1


if __name__ == "__main__":
    options = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    options.add_argument("--url", default="http://localhost:8000")
    sys.exit(asyncio.run(main(options.parse_args().url.rstrip("/"))))
