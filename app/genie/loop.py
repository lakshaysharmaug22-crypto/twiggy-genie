"""The model at work: it asks for tools, code runs them, and it reads the results until it can answer.

Everything the model asks for passes through `_run`. It never sees `place_order`, and `_stopped` turns away the
calls that small models get wrong.
"""

import json
import re
from collections.abc import Callable

from app.genie import phrases
from app.genie.amounts import more, quantity, without_people
from app.genie.desk import Desk
from app.genie.edits import understood
from app.genie.foods import dishes_named, food_words
from app.genie.llm import SIMPLE_FIRST_WORD, NoModel, ToolCall
from app.genie.planner import (
    changes_asked_for,
    cheaper,
    exchange,
    is_turned_down,
    new_dish,
    sort_by,
    turned_down,
    wants_food,
    wants_other_dish,
    wish_not_met,
)
from app.genie.prompt import SHOW_OPTIONS, for_model, system_prompt
from app.genie.tools import different_dishes
from app.genie.words import Heard, adds, asks_about_it, cuisine_named
from app.rules.food import KNOWN_ALLERGENS, read_allergens
from app.services.catalog import SIZES, base_name, split_words

MAX_STEPS = 6  # model calls in one turn

# Two tools of the model's carry its reply as well. Without this it needs one more call after every change, only to
# say what it did, and the user waits a third longer.
REPLY = {
    "type": "string",
    "description": "Your reply to the user, one or two sentences. They read it as soon as this is done.",
}
CARRY_REPLY = ("add_to_cart", SHOW_OPTIONS["name"])


async def ask_model(desk: Desk, message: str, aside: str | None = None, fix: str | None = None) -> str | None:
    """Let the model call tools until it has something to say. None when plain rules have to answer.

    `aside` is what code has done already. `fix` is why the preview of the model's cart was refused.
    """
    try:
        return await _work(desk, message, aside, fix)
    except NoModel:  # the app then says that the AI did not answer
        desk.usage.failed = desk.usage.failed or ["no model is set up"]
        return None


async def _work(desk: Desk, message: str, aside: str | None, fix: str | None) -> str | None:
    if desk.model is None and not await _begin(desk, message, aside):
        return None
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
            return _as_said(desk, _with_dishes(desk, step.text, message))
        if step.text:  # a remark on the way to a tool call; the trace already shows what is happening
            desk.emit("replace", {"text": ""})
        replies = [call.arguments.pop("reply", "") for call in step.calls]
        results = [(call, await _run(desk, call, message)) for call in step.calls]
        desk.model.give_results(results)
        refused = any("error" in result for _, result in results)
        answered = desk.edits >= needed or results[-1][1].get("shown")
        if replies[-1] and answered and not refused:
            return _as_said(desk, " ".join(dict.fromkeys(filter(None, replies))))  # a sentence for each dish
    return phrases.cart_now(desk.hands.cart, desk.memory.hinglish)


async def _begin(desk: Desk, message: str, aside: str | None) -> bool:
    """Set up the model, and look up what it will need. False when their limits leave nothing to choose from."""
    tools = [_with_reply(tool) for tool in (*await desk.hands.for_model(), SHOW_OPTIONS)]
    history = [*desk.history, ("user", message)]
    if aside:
        history.append(("user", f"[Twiggy] {aside}"))
    desk.model = desk.make_model(system_prompt(desk), history, tools)
    desk.usage = desk.model.usage
    if understood(message):
        desk.model.first_word = SIMPLE_FIRST_WORD
    for call in _first_calls(desk, message):
        found = await _run(desk, call, message)
        desk.model.already([(call, found)])
        nothing = not found.get("exact_match", True) or not found.get("restaurants", True)
        if call.id == "first_search" and food_words(message) and nothing:
            desk.why_not = found["message"]
    if desk.hands.found_nothing:  # no pizza in town: have something else ready to offer
        call = ToolCall("search_restaurants", {}, "first_others")
        desk.model.already([(call, await _run(desk, call, message))])
    return not desk.hands.found_nothing


def _first_calls(desk: Desk, message: str) -> list[ToolCall]:
    """The calls that almost every answer begins with: a search for a new dish, or the menu for another one instead.

    Code makes them before the model is asked. The model can then choose at once, so an order takes one call to it and
    not two. It may still search again in its own words.
    """
    text, foods, cart = message.lower(), new_dish(message), desk.hands.cart
    calls = []
    if cart["lines"] and (adds(message) or wants_other_dish(text)):
        calls.append(ToolCall("get_menu", {"restaurant_id": cart["restaurant_id"]}, "first_menu"))
        if cheaper(message):
            less = {"max_price": cart["lines"][-1]["unit_price"] - 1, "sort_by": "price"}
            calls.append(ToolCall("search_restaurants", less, "first_cheaper"))
    if foods or (not calls and wants_food(text)):
        query = {"query": " and ".join(foods), "sort_by": sort_by(text)}
        calls.append(ToolCall("search_restaurants", {k: v for k, v in query.items() if v}, "first_search"))
    return calls


_ADVICE = re.compile(
    r"\b(?:better|best|recommend|suggest|which|would you|start with|else|other|another|instead|similar|closest)\b"
)


def _with_dishes(desk: Desk, text: str, message: str) -> str:
    """Asked for a dessert in Mumbai, the model once wrote "here are some options" and showed none. So when it has
    searched and neither added nor offered a dish, what it writes about goes on screen, or else the best it found."""
    if desk.hands.order_seen or desk.memory.waiting_for == "choice":
        return text
    if desk.hands.cart["lines"]:
        # "Chaat Hub 1 has a better one", it once wrote above the bill, and "ok that one" took the dish on the bill
        have = {base_name(line["name"]) for line in desk.hands.cart["lines"]}
        others = [d for d in _talked_about(desk, text) if d["can_order"] and base_name(d["name"]) not in have]
        if others and not desk.edits and _ADVICE.search(message.lower()):
            desk.offer(others[:3], _makes_room(desk, message))
        return text
    if dishes := _talked_about(desk, text) or different_dishes(desk.hands.last_search or []):
        desk.offer([dish for dish in dishes if dish["can_order"]][:3])
    why = phrases.reason(desk.hands.last_message)
    if desk.hands.found_nothing and phrases.nearest_told(why):
        # in these words, a "yes" takes the nearest one
        return phrases.nothing_fits(why, desk.memory.hinglish)
    return text


def _as_said(desk: Desk, text: str) -> str:
    """The dish that the reply names first comes first on screen, because "ok, go with that" takes the first one."""
    cards, words = desk.memory.on_screen, text.lower()

    def place(dish: dict) -> int:
        at = words.find(base_name(dish["name"]).lower())
        return at if at >= 0 else len(words)

    if (ordered := sorted(cards, key=place)) != cards:
        desk.offer(ordered, desk.memory.instead_of)
    return text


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


def _in_its_place(desk: Desk, change: dict, leaves: str | None, message: str) -> None:
    """What the model forgets when one dish takes the place of another: which one goes, and how many plates it was."""
    new, lines = desk.hands.seen.get(change.get("dish_id"), {}), desk.hands.cart["lines"]
    if leaves and new.get("restaurant_id") == desk.hands.cart_restaurant and new["dish_id"] != leaves:
        change.setdefault("replace_dish_id", leaves)
    goes, was_there = desk.line(change.get("replace_dish_id")), desk.hands.before["lines"]
    if goes in was_there and not leaves and food_words(message) and not wants_other_dish(message.lower()):
        # "roti nahi hai? toh ek jeera rice" is one more dish, and it took the butter chicken out
        goes = change.pop("replace_dish_id") and None
    if len(lines) == 1 and change.get("start_new_cart"):
        goes = lines[0]
    if goes and not quantity(message) and not any(amount for _, amount in dishes_named(message)):
        # eight gulab jamuns make room for eight brownies. It once put one in
        change["quantity"] = goes["quantity"]


async def _run(desk: Desk, call: ToolCall, message: str) -> dict:
    """One tool call from the model, and what it gets to read about it."""
    leaves = _makes_room(desk, message)
    if call.name == SHOW_OPTIONS["name"]:
        # "I take the nuts out, how about these?", it once wrote, and the choice came on top of the dish with nuts
        return _show(
            desk, call.arguments.get("dish_ids", []), call.arguments.get("instead_of") or leaves, message
        )
    if no := await _stopped(desk, call, message):
        return no
    if call.name == "add_to_cart":
        _in_its_place(desk, call.arguments, leaves, message)
    if call.arguments.get("replace_dish_id"):
        outcome = await exchange(desk, call.arguments, message)
    else:
        outcome = await desk.hands.use(call.name, call.arguments, desk.heard, desk.memory.many or 1)
    # An allergy the model noticed and code did not (another language, say) also stays for the rest of the chat.
    # "No rice", which it passes on as one, does not.
    noticed = read_allergens(call.arguments.get("avoid_allergens") or [])
    desk.memory.add(Heard(avoid=[food for food in noticed if food in KNOWN_ALLERGENS]))
    result = for_model(outcome.data)
    if call.name == "add_to_cart" and outcome.ok:
        desk.edits += 1
        result["next"] = "If the cart now holds what the user asked for, stop calling tools and reply."
    return result


def _one_of_each(dishes: list[dict], place: Callable[[dict], str | None]) -> list[dict]:
    """Butter chicken in three sizes from one restaurant is not a choice of three dishes."""
    first: dict[tuple, dict] = {}
    for dish in dishes:
        first.setdefault((base_name(dish["name"]), place(dish)), dish)
    return list(first.values())


def _show(desk: Desk, dish_ids: list[str], instead_of: str | None, message: str) -> dict:
    """Cards have to meet the wish too: "anything cheaper?" once came with three dishes at the same price."""
    known = [
        desk.hands.seen[id] for id in dish_ids if id in desk.hands.seen and desk.hands.seen[id]["can_order"]
    ]
    several = len(food_words(message)) > 1  # "egg biryani and chicken roll"
    if len(known) > 1 and (
        desk.why_not or several
    ):  # "chicken momos" got three cards with the same chicken roll
        others = different_dishes(desk.hands.last_search or [])
        known = _one_of_each([*known, *others], lambda dish: None)
    elif not SIZES & set(split_words(message)):
        known = _one_of_each(known, lambda dish: dish["restaurant_id"])
    old = desk.line(instead_of)
    if old and wants_other_dish(message.lower()):
        fits = [d for d in known if d["dish_id"] != instead_of and not wish_not_met(message, d, old)]
        if not cheaper(message):  # a smaller portion of the same dish is fine then, and only then
            fits = [d for d in fits if base_name(d["name"]) != base_name(old["name"])]
        if known and not fits:
            why = (
                f"Not shown: the user wants something else than {old['name']} (Rs {old['unit_price']}, spice "
            )
            why += f"{old['spice_level']}), and none of these is what they asked for. Search again, or say there is none."
            return _no("NOT_WHAT_WAS_ASKED", why)
        known = fits
    desk.offer(known[:3], instead_of)
    return {"shown": [dish["dish_id"] for dish in desk.memory.offered]}


def _makes_room(desk: Desk, message: str) -> str | None:
    """The dish whose place a new one takes: "something crunchy" with a dosa in the cart. None when they want both."""
    was_there = {
        line["dish_id"] for line in desk.hands.before["lines"]
    }  # "a dosa and an idli" are two new ones
    lines = [line for line in desk.hands.cart["lines"] if line["dish_id"] in was_there]
    if not lines or adds(message) or without_people(message) != message:
        return None
    foods = food_words(message)
    same = next((line for food in foods if (line := desk.on_bill(food)) in lines), None)  # "mutton under 300"
    if same is None and foods and desk.asked_for(lines[-1]["name"]):
        return None
    return (same or lines[-1])["dish_id"]


# ------------------------------------------------------------ calls that go no further, with the reason


async def _stopped(desk: Desk, call: ToolCall, message: str) -> dict | None:
    """Why this call is not made, or None. Everything else is for the tools to judge."""
    if call.name not in {tool["name"] for tool in await desk.hands.for_model()}:
        why = f"There is no tool called {call.name}. The user places the order by saying yes."
        return _no("NO_SUCH_TOOL", why)
    if call.name == "search_restaurants":
        words = json.dumps(call.arguments, sort_keys=True)
        if words in desk.searched:
            return _no("SAME_SEARCH", "You just searched for exactly this. Drop a filter.")
        desk.searched.add(words)
    if call.name == "add_to_cart":
        checks = (_only_asked, _only_close, _other_cuisine, _turned_down, _wish_missed)
        checks += (_cart_would_go, _too_many, _done_already)
        return next(filter(None, (check(desk, call.arguments, message) for check in checks)), None)
    return None


def _no(code: str, why: str) -> dict:
    return {"error": code, "message": why}


_DOES = re.compile(
    r"\b(?:add|make|change|swap|replace|remove|get|give|order|put|take|double|half|possible)\b"
)


def _only_asked(desk: Desk, change: dict, message: str) -> dict | None:
    """ "Is it big enough for two?" once made it two plates."""
    text = message.lower()
    asks = bool(desk.hands.before["lines"]) and asks_about_it(text) and not _DOES.search(text)
    if not asks or wants_other_dish(text) or any(not desk.on_bill(food) for food in food_words(text)):
        return None
    return _no("ONLY_A_QUESTION", "Not changed: the user only asked something about it. Answer that.")


def _only_close(desk: Desk, change: dict, message: str) -> dict | None:
    """Asked for chicken biryani in a city that has none, the model once put a kathi roll in the cart without a word."""
    if change.get("dish_id") not in desk.hands.only_close:
        return None
    return _no(
        "ONLY_CLOSE",
        "Not added: no search matched this dish exactly, it only came close. If the user named a dish or restaurant, "
        "say there is none and call show_options with the closest. If the words were yours, search again with simpler ones.",
    )


def _other_cuisine(desk: Desk, change: dict, message: str) -> dict | None:
    kitchen, asked_for = desk.hands.seen.get(change.get("dish_id"), {}).get("cuisine"), cuisine_named(message)
    if not kitchen or not asked_for or kitchen == asked_for:
        return None
    why = f"Not added: this is {kitchen}, and the user asked for {asked_for}. If none fits, say so and call show_options."
    return _no("OTHER_CUISINE", why)


_SOMETHING = re.compile(r"\b(?:something|anything)\b")
_OTHER_SIZE = re.compile(
    r"\b(?:cheap\w*|less|lower|small(?:er)?|big(?:ger)?|larger?|combo|special|regular|size|portion|price|budget|expensive|"
    r"costly|under|below|fast\w*|quick\w*|soon\w*|rat(?:ed|ing))\b|\d"
)


def _turned_down(desk: Desk, change: dict, message: str) -> dict | None:
    """ "Biryani, but not chicken or mutton", and it was a chicken biryani."""
    name = desk.hands.seen.get(change.get("dish_id"), {}).get("name", "")
    if not name or not is_turned_down(name, turned_down(message)):
        return None
    return _no(
        "NOT_WANTED", f"Not added: the user does not want {name}. Pick another one, or say there is none."
    )


def _wish_missed(desk: Desk, change: dict, message: str) -> dict | None:
    """ "Something cheaper" was once swapped for a dish at the same price."""
    leaving = change.get("replace_dish_id") or (change.get("start_new_cart") and _makes_room(desk, message))
    old = desk.line(leaving)
    new = desk.hands.seen.get(change.get("dish_id"))
    if not old or not new:
        return None
    here, asks = new.get("restaurant_id") == desk.hands.cart_restaurant, message.lower()
    same = base_name(new["name"]) == base_name(old["name"]) and not _OTHER_SIZE.search(asks)
    if same and (here or _SOMETHING.search(asks)):  # "more crunchy" was once a larger fish fry
        return _no("SAME_DISH", f"Not swapped: the user has a {old['name']} and wants something else.")
    if not (wish := wish_not_met(message, new, old)):
        return None
    return _no(
        "NOT_WHAT_WAS_ASKED",
        f"Not swapped: {new['name']} (Rs {new['price']}, spice {new['spice_level']}) is not {wish} than {old['name']} "
        f"(Rs {old['unit_price']}, spice {old['spice_level']}). Pick one that is, or say there is none.",
    )


def _cart_would_go(desk: Desk, change: dict, message: str) -> dict | None:
    """ "Add a gulab jamun too" once threw two idlis out, because another restaurant had it. And "my husband is on a
    diet" threw out her butter chicken with his rice."""
    several = len(desk.hands.cart["lines"]) > 1 and not _ALL_OF_IT.search(message.lower())
    if not change.get("start_new_cart") or not desk.hands.cart["lines"] or not (adds(message) or several):
        return None
    place = f"{desk.hands.cart['restaurant_name']} ({desk.hands.cart_restaurant})"
    return _no(
        "OTHER_RESTAURANT",
        "The user wants this together with what is in the cart, and one order comes from one restaurant. "
        f"Look for it on the menu of {place}. If it is not there, call show_options with this dish and ask "
        "whether to start a new cart with it.",
    )


_ALL_OF_IT = re.compile(
    r"\b(?:everything|both|all|(?:start|new|forget|not|instead of|rather than) (?:over|cart|order|it|that|this|them|these|those))\b"
)
_NOT_ALONE = re.compile(
    r"\b(?:we|us|our|family|team|friends|guests|everyone|everybody|party|group|kids|all|both|share|sharing)\b"
)


def _too_many(desk: Desk, change: dict, message: str) -> dict | None:
    """Asked for "a post workout meal", the model once ordered two bowls."""
    alone = (
        not desk.memory.many and not _NOT_ALONE.search(message.lower()) and without_people(message) == message
    )
    if change.get("quantity", 1) < 2 or not alone or more(message):
        return None
    return _no("ONE_PLATE", "Not added: nobody asked for more than one plate. Use quantity 1.")


def _done_already(desk: Desk, change: dict, message: str) -> dict | None:
    """Small models repeat themselves: two calls that each add one dosa would make two."""
    dish_id, adding = change.get("dish_id"), change.get("mode", "add") == "add"
    if desk.changes[dish_id] and adding:
        return _no("ALREADY_DONE", "It is in the cart already. Use mode 'set' to change it.")
    on_the_bill = any(line["dish_id"] == dish_id for line in desk.hands.before["lines"])
    if on_the_bill and adding and not (adds(message) or more(message)):
        if not quantity(message):
            why = "It is on the bill already, and the user did not ask for one more. Change nothing, and say it is there."
            return _no("ALREADY_DONE", why)
        change["mode"] = "set"  # "one idli and one vada" says how many they want, and not how many more
    desk.changes[dish_id] += 1
    if desk.changes[dish_id] > 2:  # it can go back and forth between "make it two" and "under 300"
        return _no("ALREADY_DONE", "The cart is settled. Reply to the user now.")
    return None
