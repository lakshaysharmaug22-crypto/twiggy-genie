"""Genie's hands: an ordinary MCP client of Twiggy's own server.

Genie has no private route to the database. It connects to /mcp with the user's token, exactly like
Claude or Cursor would, so it meets the same auth, schemas and refusals. The connection stays inside the
process (an ASGI transport instead of a network hop), which saves a round trip per tool call.
"""

import json
import re
import time
from collections.abc import Callable, Iterator
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app import mcp_server
from app.genie.phrases import for_people
from app.genie.words import Heard
from app.rules.food import STRICTNESS, label
from app.services.catalog import base_name

# The model never sees this one. Only code calls it, and only after a plain yes from the user.
KEPT_FROM_MODEL = "place_order"

Emit = Callable[[str, dict], None]


@dataclass
class Outcome:
    """The result of one tool call. `data` is the tool's typed output, or the refusal."""

    tool: str
    arguments: dict
    ok: bool
    data: dict[str, Any]


def tighten(tool: str, arguments: dict, heard: Heard, quantity: int = 1) -> dict:
    """Add what the user said to a tool call. Rules can only get tighter, whatever the caller asked for."""
    args = {k: v for k, v in arguments.items() if v is not None}
    if tool == "search_restaurants":
        limit = heard.max_price or (heard.max_total // max(quantity, 1) if heard.max_total else None)
        for name, value, pick in (
            ("max_price", limit, min),
            ("max_eta_minutes", heard.max_eta, min),
            ("max_spice", heard.max_spice, min),
            ("min_spice", heard.min_spice, max),
            ("min_rating", heard.min_rating, max),
        ):
            if value is not None:
                args[name] = pick(args[name], value) if name in args else value
    if tool in ("search_restaurants", "get_menu", "add_to_cart"):
        if heard.diet:
            args["diet"] = max(heard.diet, args.get("diet") or "nonveg", key=STRICTNESS.index)
        if heard.avoid:
            args["avoid_allergens"] = list(
                dict.fromkeys([*(args.get("avoid_allergens") or []), *heard.avoid])
            )
    if tool == "preview_order" and heard.max_total:
        args["max_total"] = min(args.get("max_total") or heard.max_total, heard.max_total)
    return args


def different_dishes(restaurants: list[dict], count: int = 3) -> list[dict]:
    """Options worth choosing between: no two with the same name."""
    options: dict[str, dict] = {}
    for rank in range(max((len(r["dishes"]) for r in restaurants), default=0)):
        for r in restaurants:
            for d in r["dishes"][rank : rank + 1]:
                place = {"restaurant_id": r["restaurant_id"], "restaurant_name": r["name"]}
                options.setdefault(base_name(d["name"]), d | place)
    return list(options.values())[:count]


class Hands:
    """One user's MCP session for one turn. Counts calls and reports each one as a readable step."""

    def __init__(self, token: str, emit: Emit):
        self._token = token
        self._emit = emit
        self._stack = AsyncExitStack()
        self._tools: list[dict] = []
        self.calls = 0
        self._looked_up: dict[str, Outcome] = {}
        self.seen: dict[str, dict] = {}  # every dish a tool returned this turn, by id
        self.names: dict[str, str] = {}  # dish and restaurant names by id, so the trace is readable
        self.last_search: list[dict] | None = None  # the restaurants it returned
        self.last_message = ""  # and what it said about them, such as why there are none
        self.only_close: set[str] = set()  # dishes and restaurants that came up without matching a search
        self._matched: set[str] = set()  # and those that did match one
        self.cart: dict = {"lines": [], "restaurant_id": None, "total": 0}
        self.cart_changed = False
        self.before: dict = self.cart  # the cart when the turn began
        self.safe_point: dict = self.cart  # the cart that `undo` goes back to
        self.had: set[str] = set()  # dishes whose price the user has already seen
        self.user_edit = False  # the user changed something they had already seen, so the price is their call
        self.order_seen = False  # a tool returned an order this turn, so Genie may talk about one
        self.facts: set[int] = set()  # every rupee amount a tool returned, to check Genie's sentences against

    async def __aenter__(self) -> "Hands":
        http = await self._stack.enter_async_context(
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=mcp_server.asgi_app),
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=20,
            )
        )
        self._client = await self._stack.enter_async_context(
            Client(streamable_http_client("http://twiggy.internal/mcp", http_client=http))
        )
        return self

    async def __aexit__(self, *error) -> None:
        await self._stack.aclose()

    async def for_model(self) -> list[dict]:
        """The server's own tool list, minus place_order, in the plain JSON Schema that models accept."""
        if not self._tools:
            listed = await self._client.list_tools()
            self._tools = [
                {"name": t.name, "description": t.description, "parameters": _for_genie(t.input_schema)}
                for t in listed.tools
                if t.name != KEPT_FROM_MODEL
            ]
        return self._tools

    async def use(
        self, tool: str, arguments: dict | None = None, heard: Heard | None = None, quantity: int = 1
    ) -> Outcome:
        args = tighten(tool, arguments or {}, heard or Heard(), quantity)
        question = f"{tool} {json.dumps(args, sort_keys=True)}"
        if question in self._looked_up:  # the rules repeat what the model has looked up before it gave up
            self._remember(self._looked_up[question])
            return self._looked_up[question]
        self.calls += 1
        step = {
            "id": self.calls,
            "tool": tool,
            "arguments": args,
            "label": doing(tool, args, self.names),
            "status": "running",
        }
        self._emit("step", step)
        started = time.perf_counter()
        result = await self._client.call_tool(tool, args)
        data = _refusal(result.content[0].text) if result.is_error else result.structured_content
        outcome = Outcome(tool, args, not result.is_error, data)
        self._remember(outcome)
        if tool in ("search_restaurants", "get_menu"):
            # the same question has the same answer all through a turn
            self._looked_up[question] = outcome
        self._emit(
            "step",
            step
            | {
                "status": "done" if outcome.ok else "refused",
                "result": done(outcome),
                "ms": round((time.perf_counter() - started) * 1000),
            },
        )
        return outcome

    @property
    def dishes_seen(self) -> set[str]:
        return {dish["name"] for dish in self.seen.values()}

    @property
    def places_seen(self) -> set[str]:
        return {dish["restaurant_name"] for dish in self.seen.values() if dish.get("restaurant_name")}

    @property
    def found_nothing(self) -> bool:
        """The last search had no result at all, not even something close."""
        return self.last_search == []

    @property
    def cart_restaurant(self) -> str | None:
        return self.cart["restaurant_id"]

    def _remember(self, outcome: Outcome) -> None:
        data = outcome.data
        self.facts |= set(_rupees(data))
        places = data.get("restaurants", [])
        if outcome.tool == "search_restaurants":
            self.last_search, self.last_message = places, data["message"]
        if "restaurant" in data and "dishes" in data:
            places = [data["restaurant"] | {"dishes": data["dishes"]}]
        self.names |= {line["dish_id"]: line["name"] for line in data.get("lines", [])}
        if data.get("restaurant_id"):
            self.names[data["restaurant_id"]] = data["restaurant_name"]
        for place in places:
            self._note_match(place, data.get("exact_match"))
            self.names[place["restaurant_id"]] = place["name"]
            for dish in place["dishes"]:
                self.names[dish["dish_id"]] = dish["name"]
                self.seen[dish["dish_id"]] = dish | {
                    "restaurant_id": place["restaurant_id"],
                    "restaurant_name": place["name"],
                    "cuisine": place["cuisine"],
                }
        if outcome.ok and "order_id" in data:
            self.order_seen = True
            self._emit("order", data)
        if outcome.ok and outcome.tool in ("view_cart", "add_to_cart"):
            self.cart = data
            self._emit("cart", data)
            if outcome.tool == "add_to_cart":
                self.cart_changed = True
                self.user_edit = self.user_edit or outcome.arguments["dish_id"] in self.had

    def _note_match(self, place: dict, exact: bool | None) -> None:
        """`exact` is None for a menu: its dishes are as close as the restaurant was when it was searched for."""
        ids = {place["restaurant_id"], *(dish["dish_id"] for dish in place["dishes"])}
        if exact is None and place["restaurant_id"] != self.cart_restaurant:
            exact = place["restaurant_id"] not in self.only_close
        if exact:
            self._matched |= ids
        elif exact is False:
            self.only_close |= ids
        self.only_close -= self._matched

    async def look_at_cart(self) -> None:
        """Start of a turn: the cart may have changed in another tab or through a group link."""
        await self.use("view_cart")
        self.before = self.safe_point = self.cart
        self.had = {line["dish_id"] for line in self.cart["lines"]}

    async def undo(self) -> None:
        """Put the cart back as it was at the last safe point."""
        before = {line["dish_id"]: line["quantity"] for line in self.safe_point["lines"]}
        for line in self.cart["lines"]:
            if line["dish_id"] not in before:
                await self.use("add_to_cart", {"dish_id": line["dish_id"], "quantity": 0, "mode": "set"})
        for dish_id, amount in before.items():
            await self.use(
                "add_to_cart", {"dish_id": dish_id, "quantity": amount, "mode": "set", "start_new_cart": True}
            )
        self.cart_changed = self.user_edit = False


MONEY = ("price", "unit_price", "line_total", "total", "default_budget")


def _rupees(value: Any) -> Iterator[int]:
    """Every amount of money in a tool result: the money fields, and "Rs 343" inside a message."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in MONEY and isinstance(item, int):
                yield item
            else:
                yield from _rupees(item)
    elif isinstance(value, list):
        for item in value:
            yield from _rupees(item)
    elif isinstance(value, str):
        yield from (int(n.replace(",", "")) for n in re.findall(r"\bRs (\d[\d,]*)", value))


def _refusal(text: str) -> dict:
    """The refusal a tool sent, or a plain sentence when the tool itself broke."""
    try:
        body = json.loads(text)
    except ValueError:
        body = None
    if isinstance(body, dict) and "error" in body:
        return body
    return {
        "error": "TOOL_ERROR",
        "message": "Something went wrong at Twiggy. Nothing was changed, please try again.",
    }


def _for_genie(schema: dict) -> dict:
    """Without the city: it is the one of the user's address. Asked about an area, the model once searched there."""
    schema = _simple(schema)
    schema.get("properties", {}).pop("city", None)
    return schema


def _simple(schema: dict) -> dict:
    """Drop defaults and turn "X or null" into X. Optional arguments are simply not required."""
    if "anyOf" in schema:
        options = [o for o in schema["anyOf"] if o.get("type") != "null"]
        schema = {**options[0], **{k: v for k, v in schema.items() if k != "anyOf"}}
    simple = {
        k: v
        for k, v in schema.items()
        if k in ("type", "description", "enum", "minimum", "maximum", "required")
    }
    if "items" in schema:
        simple["items"] = _simple(schema["items"])
    if "properties" in schema:
        simple["properties"] = {name: _simple(value) for name, value in schema["properties"].items()}
    return simple


# ------------------------------------------------------------ the readable trace


def doing(tool: str, args: dict, names: dict[str, str]) -> str:
    def name(key: str) -> str:
        return names.get(args.get(key), args.get(key) or "a dish")

    match tool:
        case "search_restaurants":
            return "Looking for " + _search_words(args)
        case "get_menu":
            return f"Opening the menu of {name('restaurant_id')}"
        case "add_to_cart":
            if args.get("replace_dish_id"):
                return f"Swapping {name('replace_dish_id')} for {name('dish_id')}"
            if args.get("mode") == "set":
                amount = args.get("quantity", 1)
                return (
                    f"Removing {name('dish_id')}"
                    if amount == 0
                    else f"Changing {name('dish_id')} to {amount}"
                )
            return f"Adding {args.get('quantity', 1)} x {name('dish_id')}"
        case "view_cart":
            return "Checking the cart"
        case "preview_order":
            return "Checking every rule before asking you"
        case "place_order":
            return "Placing the order you confirmed"
        case "track_order":
            return "Checking where the order is"
        case "cancel_order":
            return "Cancelling the order"
    return tool


def _search_words(args: dict) -> str:
    words = [args.get("query") or args.get("cuisine") or "dishes"]
    if args.get("diet") or args.get("veg_only"):
        words.insert(0, args.get("diet") or "veg")
    if args.get("min_spice"):
        words.insert(0, "spicy")
    if args.get("max_price"):
        words.append(f"under ₹{args['max_price']}")
    if args.get("max_eta_minutes"):
        words.append(f"within {args['max_eta_minutes']} min")
    if args.get("max_spice") is not None:
        words.append(f"spice {args['max_spice']} or less")
    if args.get("min_rating"):
        words.append(f"rated {args['min_rating']:g} or more")
    if args.get("avoid_allergens"):
        words.append("without " + ", ".join(label(a) for a in args["avoid_allergens"]))
    return " ".join(words)


def done(outcome: Outcome) -> str:
    data = outcome.data
    if not outcome.ok:
        return for_people(data["message"])
    match outcome.tool:
        case "search_restaurants" | "get_menu" | "track_order" | "cancel_order" | "place_order":
            return for_people(data["message"])
        case "preview_order":
            return f"₹{data['total']}, about {data['eta_minutes']} min, all rules passed"
        case _:
            dishes = ", ".join(f"{line['quantity']} x {line['name']}" for line in data["lines"])
            return f"{dishes}: ₹{data['total']}" if dishes else "The cart is empty"
