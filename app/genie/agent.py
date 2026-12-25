"""Genie: one user message in, a stream of events out.

    hear ─► place      the user said yes to the preview on screen
     │   ├► again      a yes with nothing to confirm, or only "make it two": preview the cart that is there
     │   ├► drop       the user said no to it
     │   ├► accept     the user said yes to a dish Genie offered
     │   ├► tell       a question that code can answer: the total, why this dish, where the order is
     │   ├► repeat     "my usual", or the last order: put it in the cart, then `work` on the rest, if any
     │   ├► welcome    thanks, after an order
     │   ├► clarify    nothing to act on: ask one question
     │   └► work ◄──┐  the model (or the planner) picks tools
     │        ▼     │
     │      check ──┘  preview the cart; if a rule stops it, go back with the reason. The model gets
     │                 one more try, then plain rules choose
     └─ changes of an amount ("make it two", "remove it") are done in `hear` already

Who decides what:
- code decides whether to ask, act, or place, and it reads limits, allergies and "yes";
- code does what leaves nothing to choose, at once and without a model;
- the model decides which dish fits, and how to say it;
- the tools decide what is allowed.
"""

from dataclasses import replace
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from app.genie import phrases, quick
from app.genie.claims import (
    amounts_in,
    claims_removal,
    dishes_claimed,
    is_supported,
    names_a_dish,
    without_budget_claims,
    without_health_claims,
    without_questions,
    without_times,
)
from app.genie.desk import Desk, Memory
from app.genie.faq import fixed_answers
from app.genie.foods import dishes_named
from app.genie.hindi import to_latin
from app.genie.loop import ask_model
from app.genie.planner import Planner
from app.genie.tools import KEPT_FROM_MODEL, different_dishes
from app.genie.words import (
    Heard,
    correct_typing,
    in_hinglish,
    is_greeting,
    is_no,
    is_thanks,
    is_vague,
    is_yes,
    lifts_diet,
    listen,
    more,
    only_names_rules,
    party,
    past_order,
    points_back,
    quantity,
    without_pictures,
)
from app.rules.food import problems, stricter, unrecorded
from app.rules.limits import SECOND_YES_ABOVE
from app.services.catalog import base_name
from app.services.memory import Past


class Turn(TypedDict, total=False):
    message: str  # without what `hear` could answer already
    pick: str | None  # the dish card the user tapped, if that is how they answered
    note: str  # something that happened to the cart before anything else
    lost: list[str]  # dishes that had to leave the cart, so something similar can be offered
    aside: str  # what code has done already, told to the model
    say: str  # what Genie found or did
    question: str  # what Genie needs from the user, always written by code
    fix: str | None  # why the preview was refused, sent back to `work`
    tries: int  # how many previews were refused this turn


Node = Runtime[Desk]


# ------------------------------------------------------------ deciding


def decide(message: str, memory: Memory, cart_lines: list, past: Past) -> str:
    """Ask, act or place. Plain rules, so the answer to "why did it do that?" is always in this function."""
    if (
        not message
    ):  # `hear` has answered all of it: "yes, but to my office" is not a yes to the bill as it is
        return "again" if cart_lines else "clarify"
    if memory.waiting_for in ("yes", "second_yes"):
        if is_yes(message):
            return "place"
        if is_no(message):
            return "drop"
    if memory.on_screen and (is_yes(message) or quick.choice(message, memory.on_screen) is not None):
        return "accept"
    # A yes with no preview waiting, so show one. And "ok add it", about a dish that is on the bill already.
    if cart_lines and (is_yes(message) or quick.takes_it(message)):
        return "again"
    if is_thanks(message):  # with a bill still open, "enjoy your meal" would sound like it was ordered
        return "again" if cart_lines else "welcome"
    if quick.question(message, cart_lines, memory.on_screen, memory.place):
        return "tell"
    if asked_for := past_order(message):
        if past.dishes(asked_for[0]):
            return "repeat"
        return "work" if memory.asked else "clarify"
    if is_greeting(message) and is_vague(message):  # "hello??"
        return "again" if cart_lines else "clarify"
    if memory.asked:  # one question per request; after that, act on the best guess
        return "work"
    nothing_to_point_at = not cart_lines and not memory.offered
    if points_back(message) and nothing_to_point_at:
        return "clarify"
    if is_vague(message) or is_yes(message) or is_no(message):
        return "clarify"
    return "work"


async def hear(state: Turn, runtime: Node) -> dict:
    desk, memory = runtime.context, runtime.context.memory
    topics, message = fixed_answers(state["message"])
    desk.bill_was_waiting = memory.waiting_for in ("yes", "second_yes")
    if lifts_diet(message):
        memory.heard["diet"] = None
    new = listen(message)
    memory.add(new)
    memory.many = quantity(message) or memory.many
    memory.hinglish = in_hinglish(state["message"]) or (
        memory.hinglish and len(state["message"].split()) <= 3
    )
    desk.hands.names |= {dish["dish_id"]: dish["name"] for dish in memory.offered}
    desk.hands.names |= {dish.dish_id: dish.name for dish in desk.past.last_order}
    desk.emit("heard", {k: v for k, v in memory.heard.items() if v})
    await desk.hands.look_at_cart()
    turn = await _take_out_unsafe(desk) | {"message": message}
    if not turn.get("lost"):
        if not memory.asked and only_names_rules(message):
            turn = {"message": "", "note": phrases.noted(new.diet, new.avoid, memory.hinglish)}
        elif not state.get("pick") and quick.choice(message, memory.on_screen) is None:
            turn = await _change_amounts(desk, message)
    if topics and is_yes(turn["message"]):  # "yes, get it sent to my office" is no yes to the bill as it is
        turn["message"] = ""
    if topics:
        said = " ".join(topic.say(desk.user.address_line, memory.hinglish) for topic in topics)
        turn["note"] = " ".join(filter(None, [said, turn.get("note")]))
        turn["aside"] = " ".join(filter(None, [f"I have told them: {said}", turn.get("aside")]))
    return turn


async def _change_amounts(desk: Desk, message: str) -> dict:
    """ "Make it 2 and add a vada": the first part is done at once, the rest goes on. Nobody has to choose anything."""
    said, rest = "", message
    while rest:
        first, after = quick.first_part(rest)
        changes = quick.amounts(first, desk.hands.cart["lines"])
        if changes is None:  # "too much, 2 is enough" says one thing in two parts
            changes, after = quick.amounts(rest, desk.hands.cart["lines"]), ""
        if changes is None:
            break
        said, rest = await quick.change_amounts(desk, changes), after
    return {"message": rest, "note": said} if said else {"message": message}


async def _take_out_unsafe(desk: Desk) -> dict:
    """A rule heard late ("oh, I'm allergic to gluten") also applies to what is already in the cart."""
    rule, avoid = stricter(desk.user.diet, desk.heard.diet), [*desk.user.allergens, *desk.heard.avoid]
    removed = []
    for line in desk.hands.cart["lines"]:
        if found := problems(line, rule, avoid):
            await desk.hands.use("add_to_cart", {"dish_id": line["dish_id"], "quantity": 0, "mode": "set"})
            removed.append((line["name"], found[0].why))
    if not removed:
        return {}
    desk.memory.waiting_for, desk.memory.confirmation_id = "nothing", None
    desk.hands.cart_changed = False
    return {
        "note": phrases.taken_out(removed, desk.memory.hinglish),
        "lost": [name for name, _ in removed],
        "aside": "I took what is unsafe out of the cart. Find me something similar that is safe.",
    }


def route(state: Turn, runtime: Node) -> str:
    if state.get("pick"):
        return "accept"
    if state.get("lost"):  # a dish just had to leave the cart: that is what this message is about
        return "work"
    desk = runtime.context
    return decide(state["message"], desk.memory, desk.hands.cart["lines"], desk.past)


# ------------------------------------------------------------ the ways to answer


async def place(state: Turn, runtime: Node) -> dict:
    """The only place that calls place_order, and it is only reached by a plain yes to a preview."""
    desk, memory = runtime.context, runtime.context.memory
    outcome = await desk.hands.use(
        KEPT_FROM_MODEL,
        {
            "confirmation_id": memory.confirmation_id,
            "accept_over_budget": memory.over_budget,  # the preview said so, and the user said yes to it
            "confirmed_again": memory.waiting_for == "second_yes",
        },
    )
    if outcome.ok:
        desk.emit("cart", {"lines": [], "total": 0, "restaurant_id": None, "restaurant_name": None})
        memory.request_is_done()
        return {"say": phrases.placed(outcome.data, memory.hinglish)}
    if outcome.data["error"] == "CONFIRM_AGAIN":
        memory.waiting_for = "second_yes"
        return {"question": phrases.ask_again(outcome.data["total"], memory.hinglish)}
    if outcome.data["error"] == "TOOL_ERROR":  # trying the same id again is safe: it can only place one order
        return {"question": phrases.try_again(memory.hinglish)}
    memory.waiting_for, memory.confirmation_id = "nothing", None
    if outcome.data["error"] in ("CONFIRMATION_EXPIRED", "CART_CHANGED", "BAD_CONFIRMATION"):
        desk.hands.cart_changed = True  # makes `check` preview the cart again
        return {"say": phrases.out_of_date(memory.hinglish)}
    return {"say": phrases.for_people(outcome.data["message"])}


async def again(state: Turn, runtime: Node) -> dict:
    runtime.context.hands.cart_changed = True
    return {}


async def drop(state: Turn, runtime: Node) -> dict:
    memory = runtime.context.memory
    memory.waiting_for, memory.confirmation_id = "nothing", None
    return {"say": phrases.dropped(memory.hinglish)}


async def accept(state: Turn, runtime: Node) -> dict:
    """The dish that was tapped or named ("the second one") goes in the cart, and yes means the first one.
    The order itself still needs its own yes."""
    desk, memory = runtime.context, runtime.context.memory
    dish_id = (
        state.get("pick") or memory.offered[quick.choice(state["message"], memory.offered) or 0]["dish_id"]
    )
    desk.hands.had.add(dish_id)  # its price was on the card
    choice = {"dish_id": dish_id, "quantity": memory.many or 1, "mode": "set", "start_new_cart": True}
    place = next((d["restaurant_id"] for d in memory.offered if d["dish_id"] == dish_id), None)
    for line in desk.hands.cart["lines"]:
        if (
            line["dish_id"] == memory.instead_of != dish_id
        ):  # "something cheaper instead": as many of the new dish
            choice["quantity"] = memory.many or line["quantity"]
            if place == desk.hands.cart_restaurant:  # another restaurant means a new cart anyway
                choice["replace_dish_id"] = line["dish_id"]
    outcome = await desk.hands.use("add_to_cart", choice, desk.heard)
    memory.offered, memory.instead_of = [], None
    if outcome.ok:
        return {"say": phrases.cart_now(outcome.data, memory.hinglish)}
    return {"say": phrases.for_people(outcome.data["message"])}


async def tell(state: Turn, runtime: Node) -> dict:
    desk, memory = runtime.context, runtime.context.memory
    kind = quick.question(state["message"], desk.hands.cart["lines"], memory.on_screen, memory.place)
    memory.waiting_for = "nothing"  # `check` prints an open bill again under the answer
    return {"say": await quick.answer(desk, kind, state["message"])}


async def repeat(state: Turn, runtime: Node) -> dict:
    """Same dishes, today's rules: one of them may be unsafe, closed or too dear by now."""
    desk, memory = runtime.context, runtime.context.memory
    kind, rest = past_order(state["message"])
    dishes, why_not = desk.past.dishes(kind), {}
    for dish in dishes:
        outcome = await desk.hands.use(
            "add_to_cart",
            {"dish_id": dish.dish_id, "quantity": dish.quantity, "start_new_cart": dish is dishes[0]},
            desk.heard,
        )
        if not outcome.ok:
            why_not[dish] = phrases.for_people(outcome.data["message"])
    added = [dish for dish in dishes if dish not in why_not]
    if not added:  # nothing of it can be ordered now, so look for something like it
        return {
            "message": rest,
            "note": " ".join(why_not.values()),
            "lost": [dish.name for dish in dishes],
            "aside": " ".join([*why_not.values(), "Find me something similar."]),
        }
    say = " ".join([phrases.once_more(added, memory.hinglish), *why_not.values()])
    if not rest:
        return {"say": say}
    return {"message": rest, "say": say, "aside": "What I had before is in the cart already."}


async def welcome(state: Turn, runtime: Node) -> dict:
    return {"say": phrases.welcome(runtime.context.memory.hinglish)}


async def clarify(state: Turn, runtime: Node) -> dict:
    desk, memory = runtime.context, runtime.context.memory
    memory.asked, memory.waiting_for = True, "answer"
    if past_order(state["message"]):
        dishes = [idea.as_option() for idea in desk.ideas]
        question = phrases.what_food(dishes, desk.past.usual, memory.hinglish)
        return {"say": phrases.no_past_order(memory.hinglish), "question": question}
    if is_no(state["message"]):
        memory.offered = []  # none of those, so "yes" must not mean one of them later
    if points_back(state["message"]):
        return {"question": phrases.which_one(quantity(state["message"]), memory.hinglish)}
    greeting = phrases.hello(desk.user.name, memory.hinglish) if is_greeting(state["message"]) else ""
    usual, dishes = desk.past.usual, [idea.as_option() for idea in desk.ideas]
    if desk.heard != Heard():  # after "no dairy" it once had Paneer Butter Masala on screen
        found = (await desk.hands.use("search_restaurants", {"limit": 8}, desk.heard)).data
        usual, dishes = None, different_dishes(found["restaurants"]) if found["exact_match"] else []
    desk.offer(dishes)
    return {"say": greeting, "question": phrases.what_food(dishes, usual, memory.hinglish)}


async def work(state: Turn, runtime: Node) -> dict:
    desk = runtime.context
    desk.memory.waiting_for = "nothing"
    if not state.get("tries"):
        desk.hands.safe_point = desk.hands.cart
    # After one more try the model had its chance to make the cart fit. A party with several diets is arithmetic.
    say = None
    if state.get("tries", 0) <= 1 and not party(state["message"]):
        say = await ask_model(desk, state["message"], state.get("aside"), state.get("fix"))
    if say is None:
        await _take_back(desk)
        if not party(state["message"]):  # the app then says that the AI did not answer
            desk.usage.failed = desk.usage.failed or ["no model is set up"]
        say = await _with_rules(desk, state)
    desk.memory.asked = False
    return {"say": say, "fix": None}


async def _take_back(desk: Desk) -> None:
    """Plain rules start afresh, so half an answer from the model must not stay in the cart or on screen."""
    if desk.hands.cart["lines"] != desk.hands.safe_point["lines"]:
        await desk.hands.undo()
    if desk.memory.offered:
        desk.offer([])
    desk.emit("replace", {"text": ""})


async def _with_rules(desk: Desk, state: Turn) -> str:
    """No model: the planner reads the message with patterns and uses the same tools."""
    desk.model = None
    planner = Planner(
        desk.user, desk.hands, desk.heard, desk.memory.hinglish, desk.memory.offered, desk.offer
    )
    return await planner.work(state["message"], state.get("lost", []))


# ------------------------------------------------------------ always preview


async def check(state: Turn, runtime: Node) -> dict:
    """If the cart changed, preview it. The user always sees the cart and gets the question from code."""
    desk, memory = runtime.context, runtime.context.memory
    changed = desk.hands.cart_changed
    if not changed:  # "is it spicy?" has been answered, and the bill is the same: ask about it once more
        nothing_else = memory.waiting_for == "nothing" and not desk.hands.order_seen
        if not (desk.bill_was_waiting and nothing_else and desk.hands.cart["lines"]):
            return {}
    if not desk.hands.cart["lines"]:
        return {"say": state.get("say") or phrases.cart_now(desk.hands.cart, memory.hinglish)}
    many = quantity(state["message"])
    if (
        changed and many and len(dishes_named(state["message"])) <= 1
    ):  # "a dosa and 2 naans": 2 is for the naans
        await _keep_amount(desk, many)
    # "Under 300" and then "make it two" is the user's own choice: say what it costs and let them decide.
    # When Genie picked the dish, the limit holds, and `work` has to find something cheaper.
    limit, total, before = desk.heard.max_total, desk.hands.cart["total"], desk.hands.before
    named_amount = bool(before["lines"]) and bool(many or more(state["message"]))
    their_call = desk.hands.user_edit or named_amount or before["total"] > (limit or 0)
    over_limit = limit if limit and total > limit and their_call else None
    outcome = await desk.hands.use(
        "preview_order", {}, replace(desk.heard, max_total=None if over_limit else limit)
    )
    if not outcome.ok:
        memory.waiting_for, memory.confirmation_id = "nothing", None
        tries = state.get("tries", 0) + 1
        if desk.model is not None and tries <= 2:
            return {"fix": outcome.data["message"], "tries": tries}
        if outcome.data["error"] == "OVER_LIMIT":
            return {"question": phrases.costs_more(total, limit, memory.hinglish)}
        return {"question": phrases.for_people(outcome.data["message"])}
    seen = outcome.data
    memory.waiting_for, memory.confirmation_id = "yes", seen["confirmation_id"]
    memory.over_budget = seen["over_budget"]
    memory.dish_is_found(over_limit is not None)
    desk.emit("preview", seen)
    not_labelled = unrecorded([*desk.user.allergens, *desk.heard.avoid])
    question = phrases.ask_to_place(seen, memory.hinglish, over_limit, not_labelled)
    if before["lines"] and before["restaurant_id"] != desk.hands.cart_restaurant:
        question = f"{phrases.new_cart(memory.hinglish)} {question}"
    return {"question": question, "fix": None}


async def _keep_amount(desk: Desk, many: int) -> None:
    """One amount and one dish: that is how many. The model missed it in "bhai do mutton biryani mangwa do"."""
    lines = desk.hands.cart["lines"]
    if len(lines) == 1 and lines[0]["quantity"] != many:
        await desk.hands.use(
            "add_to_cart", {"dish_id": lines[0]["dish_id"], "quantity": many, "mode": "set"}, desk.heard
        )


def after_repeat(state: Turn) -> str:
    return "work" if state.get("aside") else "check"


def after_check(state: Turn) -> str:
    return "work" if state.get("fix") else END


def _build():
    graph = StateGraph(Turn, context_schema=Desk)
    for node in (hear, place, again, drop, accept, tell, repeat, welcome, clarify, work, check):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "hear")
    graph.add_conditional_edges(
        "hear",
        route,
        ["place", "again", "drop", "accept", "tell", "repeat", "welcome", "clarify", "work"],
    )
    graph.add_conditional_edges("repeat", after_repeat, ["work", "check"])
    graph.add_edge("drop", END)
    graph.add_edge("clarify", END)
    graph.add_edge("welcome", END)
    for node in ("place", "again", "accept", "tell", "work"):
        graph.add_edge(node, "check")
    graph.add_conditional_edges("check", after_check, ["work", END])
    return graph.compile()


GRAPH = _build()


# ------------------------------------------------------------ running one turn


def _something_left(desk: Desk) -> bool:
    """Whether this message took anything out of the cart."""
    now = {line["dish_id"]: line["quantity"] for line in desk.hands.cart["lines"]}
    return any(now.get(line["dish_id"], 0) < line["quantity"] for line in desk.hands.before["lines"])


async def answer(desk: Desk, message: str, pick: str | None = None) -> str:
    """Run the graph and return the full reply. Events go out through `desk.emit` as they happen."""
    message = correct_typing(to_latin(without_pictures(message)))
    turn: Turn = {"message": message, "pick": pick}
    result = await GRAPH.ainvoke(turn, context=desk, config={"recursion_limit": 20})
    say = (result.get("say") or "").strip()
    said_before = [text for who, text in desk.history if who == "user"]
    facts = desk.hands.facts | amounts_in([message, *said_before])
    facts |= {SECOND_YES_ABOVE, desk.user.default_budget or 0}
    if desk.model is not None:
        say = without_health_claims(say)
        supported = is_supported(say, facts, desk.hands.order_seen)
        if claims_removal(say) and not _something_left(desk):
            supported = False
        if desk.edits:  # it changed the cart, so what it says about the cart has to be true
            there = {base_name(line["name"]) for line in desk.hands.cart["lines"]}
            supported = supported and dishes_claimed(say, desk.hands.dishes_seen) <= there
        if not supported:
            say = phrases.cart_now(desk.hands.cart, desk.memory.hinglish)
        if not say and desk.memory.on_screen:
            say = phrases.choices(len(desk.memory.on_screen), desk.memory.hinglish)
    if desk.memory.waiting_for in ("yes", "second_yes"):
        say = without_times(without_questions(say))
        if desk.memory.over_budget:
            say = without_budget_claims(say)
        if desk.edits and not names_a_dish(say, [line["name"] for line in desk.hands.cart["lines"]]):
            say = (
                f"{phrases.cart_now(desk.hands.cart, desk.memory.hinglish)} {say}".strip()
            )  # "Good choice!" of what?
    desk.said = say
    reply = " ".join(
        part for part in (result.get("note"), say, result.get("question")) if part
    ) or phrases.help_text(desk.memory.hinglish)
    desk.emit("replace", {"text": reply})
    return reply
