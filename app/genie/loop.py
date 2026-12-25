"""The model at work: it asks for tools, code runs them, and it reads the results until it can answer.

Everything the model asks for passes through `_run`. It never sees `place_order`, and `_stopped` turns away the
calls that small models get wrong.
"""

import json

from app.genie import phrases
from app.genie.desk import Desk
from app.genie.foods import food_words
from app.genie.llm import NoModel, ToolCall
from app.genie.planner import (
    changes_asked_for,
    sort_by,
    wants_food,
    wants_other_dish,
    wish_not_met,
)
from app.genie.prompt import SHOW_OPTIONS, for_model, system_prompt
from app.genie.tools import different_dishes
from app.genie.words import Heard, adds, cuisine_named
from app.rules.food import read_allergens
from app.services.catalog import base_name

MAX_STEPS = 6  # model calls in one turn

# Asked for chicken biryani in a city that has none, the model once put a kathi roll in the cart without a word.
ONLY_CLOSE = (
    "Not added: no search matched this dish exactly, it only came close. If the user named a dish or restaurant, "
    "say there is none and call show_options with the closest. If the words were yours, search again with simpler ones."
)
# Two tools of the model's carry its reply as well. Without this it needs one more call after every change, only to
# say what it did, and the user waits a third longer.
REPLY = {
    "type": "string",
    "description": "Your reply to the user, one or two sentences. They read it as soon as this is done.",
}
CARRY_REPLY = ("add_to_cart", SHOW_OPTIONS["name"])


async def ask_model(desk: Desk, message: str, aside: str | None = None, fix: str | None = None) -> str | None:
    """Let the model call tools until it has something to say. None when no model can answer.

    `aside` is what code has done already. `fix` is why the preview of the model's cart was refused.
    """
    try:
        return await _work(desk, message, aside, fix)
    except NoModel:
        return None


async def _work(desk: Desk, message: str, aside: str | None, fix: str | None) -> str:
    if desk.model is None:
        tools = [_with_reply(tool) for tool in (*await desk.hands.for_model(), SHOW_OPTIONS)]
        history = [*desk.history, ("user", message)]
        if aside:
            history.append(("user", f"[Twiggy] {aside}"))
        desk.model = desk.make_model(system_prompt(desk), history, tools)
        desk.usage = desk.model.usage
        for call in _first_calls(desk, message):
            desk.model.already([(call, await _run(desk, call, message))])
        if desk.hands.found_nothing:  # no pizza in town: have something else ready to offer
            call = ToolCall("search_restaurants", {}, "first_others")
            desk.model.already([(call, await _run(desk, call, message))])
    if fix:
        desk.changes.clear()
        desk.model.tell(
            f"Twiggy refused to preview this cart: {fix} Change the cart so it passes, or explain."
        )

    needed, reminded = changes_asked_for(message, desk.hands.cart["lines"]), False
    for _ in range(MAX_STEPS):
        step = await desk.model.next(lambda text: desk.emit("token", {"text": text}))
        if not step.calls and 0 < desk.edits < needed and not reminded:
            # "... and your wife can enjoy their Paneer Biryani", it once wrote, with one biryani in the cart
            reminded = True
            desk.emit("replace", {"text": ""})
            desk.model.tell(
                f"Twiggy counts {needed} things in the user's message, and you changed {desk.edits}. "
                f"{phrases.cart_now(desk.hands.cart, False)} Add what is missing, or say plainly that it is not available."
            )
            continue
        if not step.calls:
            _show_what_was_found(desk, step.text)
            return step.text
        if step.text:  # a remark on the way to a tool call; the trace already shows what is happening
            desk.emit("replace", {"text": ""})
        replies = [call.arguments.pop("reply", "") for call in step.calls]
        results = [(call, await _run(desk, call, message)) for call in step.calls]
        desk.model.give_results(results)
        refused = any("error" in result for _, result in results)
        answered = desk.edits >= needed or results[-1][1].get("shown")
        if replies[-1] and answered and not refused:
            return " ".join(
                dict.fromkeys(filter(None, replies))
            )  # two dishes in one step: a sentence for each
    return phrases.cart_now(desk.hands.cart, desk.memory.hinglish)


def _first_calls(desk: Desk, message: str) -> list[ToolCall]:
    """The calls that almost every answer begins with: a search for a new dish, or the menu for another one instead.

    Code makes them before the model is asked. The model can then choose at once, so an order takes one call to it and
    not two. It may still search again in its own words.
    """
    text, foods, cart = message.lower(), food_words(message), desk.hands.cart
    calls = []
    if cart["lines"] and (adds(message) or wants_other_dish(text)):
        calls.append(ToolCall("get_menu", {"restaurant_id": cart["restaurant_id"]}, "first_menu"))
    if foods or (not calls and wants_food(text)):
        query = {"query": " and ".join(foods), "sort_by": sort_by(text)}
        calls.append(ToolCall("search_restaurants", {k: v for k, v in query.items() if v}, "first_search"))
    return calls


def _show_what_was_found(desk: Desk, text: str) -> None:
    """Asked for a dessert in Mumbai, the model once wrote "here are some options" and showed none. So when it has
    searched and neither added nor offered a dish, what it writes about goes on screen, or else the best it found."""
    idle = not desk.hands.cart["lines"] and not desk.hands.order_seen and desk.memory.waiting_for != "choice"
    if idle and (dishes := _talked_about(desk, text) or different_dishes(desk.hands.last_search or [])):
        desk.offer([dish for dish in dishes if dish["can_order"]][:3])


def _talked_about(desk: Desk, text: str) -> list[dict]:
    """The dishes a reply names. "Idli Sambar, or Fruit Custard" was once written above three other dishes."""
    dishes = sorted(desk.hands.seen.values(), key=lambda dish: -dish["rating"])
    if places := {dish["restaurant_name"] for dish in dishes if dish["restaurant_name"] in text}:
        dishes = [dish for dish in dishes if dish["restaurant_name"] in places]
    found: dict[tuple, tuple[int, dict]] = {}
    text = text.lower()
    # The longest names first, so that a Mysore Masala Dosa is not taken for a Masala Dosa too.
    for name in sorted({base_name(dish["name"]) for dish in dishes}, key=len, reverse=True):
        at = text.find(name.lower())
        if at < 0:
            continue
        text = text.replace(name.lower(), "*" * len(name))
        for dish in (d for d in dishes if base_name(d["name"]) == name):
            # "The two best biryanis" have the same name, so there every restaurant counts
            found.setdefault((name, dish["restaurant_name"] if len(places) > 1 else ""), (at, dish))
    if places and not found:
        found = {place: (0, next(d for d in dishes if d["restaurant_name"] == place)) for place in places}
    return [dish for _, dish in sorted(found.values(), key=lambda pair: pair[0])]


def _with_reply(tool: dict) -> dict:
    if tool["name"] not in CARRY_REPLY:
        return tool
    schema = tool["parameters"]
    schema = schema | {
        "properties": schema["properties"] | {"reply": REPLY},
        "required": [*schema.get("required", []), "reply"],
    }
    return tool | {"parameters": schema}


async def _run(desk: Desk, call: ToolCall, message: str) -> dict:
    """One tool call from the model, and what it gets to read about it."""
    if call.name == SHOW_OPTIONS["name"]:
        known = [desk.hands.seen[i] for i in call.arguments.get("dish_ids", []) if i in desk.hands.seen]
        desk.offer([d for d in known if d["can_order"]][:3], call.arguments.get("instead_of"))
        return {"shown": [d["dish_id"] for d in desk.memory.offered]}
    if no := await _stopped(desk, call, message):
        return no
    outcome = await desk.hands.use(call.name, call.arguments, desk.heard, desk.memory.many or 1)
    # An allergy the model noticed and code did not (another language, say) also stays for the rest of the chat.
    desk.memory.add(Heard(avoid=read_allergens(call.arguments.get("avoid_allergens") or [])))
    result = for_model(outcome.data)
    if call.name == "add_to_cart" and outcome.ok:
        desk.edits += 1
        result["next"] = "If the cart now holds what the user asked for, stop calling tools and reply."
    return result


async def _stopped(desk: Desk, call: ToolCall, message: str) -> dict | None:
    """Calls that go no further than here, with the reason. Everything else is for the tools to judge."""
    if call.name not in {t["name"] for t in await desk.hands.for_model()}:
        why = f"There is no tool called {call.name}. The user places the order by saying yes."
        return {"error": "NO_SUCH_TOOL", "message": why}
    if call.name == "add_to_cart":
        dish_id = call.arguments.get("dish_id")
        if dish_id in desk.hands.only_close:
            return {"error": "ONLY_CLOSE", "message": ONLY_CLOSE}
        kitchen, asked_for = desk.hands.seen.get(dish_id, {}).get("cuisine"), cuisine_named(message)
        if kitchen and asked_for and kitchen != asked_for:
            why = f"Not added: this is {kitchen}, and the user asked for {asked_for}. If none fits, say so and call show_options."
            return {"error": "OTHER_CUISINE", "message": why}
        old = next(
            (x for x in desk.hands.cart["lines"] if x["dish_id"] == call.arguments.get("replace_dish_id")),
            None,
        )
        new = desk.hands.seen.get(dish_id)
        if old and new and (wish := wish_not_met(message, new, old)):
            why = f"Not swapped: {new['name']} (Rs {new['price']}, spice {new['spice_level']}) is not {wish} than "
            why += f"{old['name']} (Rs {old['unit_price']}, spice {old['spice_level']}). Pick one that is, or say there is none."
            return {"error": "NOT_WHAT_WAS_ASKED", "message": why}
        if call.arguments.get("start_new_cart") and desk.hands.cart["lines"] and adds(message):
            place = f"{desk.hands.cart['restaurant_name']} ({desk.hands.cart_restaurant})"
            why = (
                f"The user wants this together with what is in the cart, and one order comes from one restaurant. "
                f"Look for it on the menu of {place}. If it is not there, call show_options with this dish and ask "
                "whether to start a new cart with it."
            )
            return {"error": "OTHER_RESTAURANT", "message": why}
        # Small models repeat themselves: two calls that each add one dosa would make two.
        if desk.changes[dish_id] and call.arguments.get("mode", "add") == "add":
            return {
                "error": "ALREADY_DONE",
                "message": "It is in the cart already. Use mode 'set' to change it.",
            }
        desk.changes[dish_id] += 1
        if desk.changes[dish_id] > 2:  # it can go back and forth between "make it two" and "under 300"
            return {"error": "ALREADY_DONE", "message": "The cart is settled. Reply to the user now."}
    if call.name == "search_restaurants":
        words = json.dumps(call.arguments, sort_keys=True)
        if words in desk.searched:
            return {"error": "SAME_SEARCH", "message": "You just searched for exactly this. Drop a filter."}
        desk.searched.add(words)
    return None
