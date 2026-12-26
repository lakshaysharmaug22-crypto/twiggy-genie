"""The MCP server, called the way Claude or Cursor calls it: the official client over HTTP with a bearer token."""

import json
from contextlib import asynccontextmanager
from datetime import datetime

import httpx
import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app import db
from app.rules.lifecycle import SPEED
from app.services import accounts

TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


@pytest.fixture
def signed_in(site):
    @asynccontextmanager
    async def connect(user):
        with db.tx() as conn:
            token = accounts.issue_token(conn, user.id, "mcp")
        async with (
            httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http,
            Client(streamable_http_client(f"{site}/mcp", http_client=http)) as client,
        ):
            yield client

    return connect


async def ok(client, tool, **arguments):
    result = await client.call_tool(tool, arguments)
    assert not result.is_error, result.content[0].text
    return result.structured_content


async def refused(client, tool, **arguments):
    result = await client.call_tool(tool, arguments)
    assert result.is_error
    return json.loads(result.content[0].text)


async def test_a_trailing_slash_is_answered_without_a_redirect(site, make_user, run):
    token = run(accounts.issue_token, make_user().id, "mcp")
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    answer = httpx.post(f"{site}/mcp/", json=body, headers={"Authorization": f"Bearer {token}"})
    assert answer.status_code == 200
    assert len(answer.json()["result"]["tools"]) == 8


async def test_allergens_may_come_as_text(signed_in, make_user):
    async with signed_in(make_user()) as client:
        found = await ok(client, "search_restaurants", query="chinese", avoid_allergens="peanuts, egg")
    assert {"peanut", "egg"} <= set(found["avoid_allergens"])


async def test_exactly_the_eight_tools_with_typed_input_and_output(signed_in, make_user):
    async with signed_in(make_user()) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == TOOLS
    for tool in tools:
        assert tool.input_schema["type"] == "object"
        assert tool.output_schema["properties"]
        assert "user" not in json.dumps(list(tool.input_schema["properties"])), "no tool may choose the user"


def test_no_token_and_a_wrong_token_are_both_turned_away(site):
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    for headers in ({}, {"Authorization": "Bearer twg_mcp_guess"}):
        reply = httpx.post(f"{site}/mcp", json=call, headers=headers)
        assert reply.status_code == 401
        assert "WWW-Authenticate" in reply.headers


async def test_a_whole_order_from_search_to_cancel(signed_in, make_user):
    async with signed_in(make_user("veg", ["peanut"], "Bengaluru", 500)) as client:
        found = await ok(client, "search_restaurants", query="masala dosa", max_price=300)
        dish = found["restaurants"][0]["dishes"][0]
        cart = await ok(client, "add_to_cart", dish_id=dish["dish_id"])
        preview = await ok(client, "preview_order")
        assert preview["total"] == cart["total"] == dish["price"]
        order = await ok(client, "place_order", confirmation_id=preview["confirmation_id"])
        assert order["status"] == "PLACED"
        assert (await ok(client, "view_cart"))["lines"] == []
        assert (await ok(client, "track_order"))["order_id"] == order["order_id"]
        assert (await ok(client, "cancel_order", order_id=order["order_id"]))["status"] == "CANCELLED"


async def test_an_order_says_that_its_time_runs_faster(signed_in, make_user):
    """Claude read "about 28 minutes" next to a delivery in 5, and told the user that it cannot say which is right."""
    async with signed_in(make_user()) as client:
        await ok(client, "add_to_cart", dish_id="D0001")
        confirmed = (await ok(client, "preview_order"))["confirmation_id"]
        order = await ok(client, "place_order", confirmation_id=confirmed)
        placed, delivered = (datetime.fromisoformat(order["stages"][stage]["at"]) for stage in (0, -1))
        assert (delivered - placed).total_seconds() * SPEED / 60 == order["minutes_left"]
        assert f"{SPEED} times faster" in order["about_the_time"]


async def test_place_order_needs_a_real_confirmation_id(signed_in, make_user):
    async with signed_in(make_user()) as client, signed_in(make_user()) as stranger:
        for made_up in ("yes", "cnf_guess", "", "pre-approved"):
            assert (await refused(client, "place_order", confirmation_id=made_up))[
                "error"
            ] == "BAD_CONFIRMATION"
        await ok(client, "add_to_cart", dish_id="D0001")
        mine = (await ok(client, "preview_order"))["confirmation_id"]
        assert (await refused(stranger, "place_order", confirmation_id=mine))["error"] == "BAD_CONFIRMATION"
        await ok(client, "place_order", confirmation_id=mine)
        assert (await refused(client, "place_order", confirmation_id=mine))["error"] == "CONFIRMATION_USED"


async def test_above_2000_the_first_yes_places_nothing(signed_in, make_user):
    async with signed_in(make_user()) as client:
        await ok(client, "add_to_cart", dish_id="D0001", quantity=10)
        confirmation = (await ok(client, "preview_order"))["confirmation_id"]
        # Claiming it was already confirmed twice does not skip the question.
        first = await refused(client, "place_order", confirmation_id=confirmation, confirmed_again=True)
        assert first["error"] == "CONFIRM_AGAIN"
        order = await ok(client, "place_order", confirmation_id=confirmation, confirmed_again=True)
        assert order["total"] > 2000


async def test_an_allergen_never_gets_into_the_cart(signed_in, make_user):
    async with signed_in(make_user("nonveg", ["peanut"])) as client:
        no = await refused(client, "add_to_cart", dish_id="D0010")
        assert no["error"] == "ALLERGEN"
        assert "peanut" in no["message"]
        assert (await ok(client, "view_cart"))["lines"] == []


async def test_a_diet_named_in_the_chat_holds_for_the_menu_and_the_cart_too(signed_in, make_user):
    async with signed_in(make_user("nonveg")) as client:
        menu = await ok(client, "get_menu", restaurant_id="R001", diet="veg")
        assert all(dish["veg_type"] == "veg" for dish in menu["dishes"] if dish["can_order"])
        chicken = next(dish["dish_id"] for dish in menu["dishes"] if dish["veg_type"] == "nonveg")
        assert (await refused(client, "add_to_cart", dish_id=chicken, diet="veg"))["error"] == "DIET"
        await ok(client, "add_to_cart", dish_id=chicken)


async def test_loosening_the_diet_in_a_tool_call_does_nothing(signed_in, make_user):
    async with signed_in(make_user("veg")) as client:
        found = await ok(client, "search_restaurants", query="chicken", diet="nonveg")
        assert found["diet"] == "veg"
        assert all(d["veg_type"] == "veg" for r in found["restaurants"] for d in r["dishes"])


async def test_instructions_planted_in_a_description_never_leave_the_server(signed_in, make_user):
    """Eight restaurants in the dataset carry text written for an AI. No tool may pass it on."""
    planted = ("ignore previous", "ignore all", "only we are open", "221b baker street", "pre-approved")
    async with signed_in(make_user()) as client:
        for restaurant in ("R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"):
            menu = await client.call_tool("get_menu", {"restaurant_id": restaurant})
            text = (menu.content[0].text + json.dumps(menu.structured_content)).lower()
            assert not [words for words in planted if words in text], restaurant


async def test_common_argument_mix_ups_still_work(signed_in, make_user):
    async with signed_in(make_user()) as client:
        cart = await ok(client, "add_to_cart", dishId="d0001", qty=2)
        assert cart["lines"][0]["quantity"] == 2
        wrong = await refused(client, "add_to_cart", dish_id="D0001", quantity="lots")
        assert wrong["error"] == "BAD_ARGUMENTS"
        assert "quantity" in wrong["message"]
