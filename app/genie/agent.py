"""Genie: one user message in, a stream of events out.

    hear ─► place      the user said yes to the preview on screen
         ├► again      a yes with nothing to confirm: preview the cart that is there
         ├► drop       the user said no to it
         ├► accept     the user said yes to a dish Genie offered
         ├► repeat     "my usual", or the last order: put it in the cart, then `work` on the rest, if any
         ├► welcome    thanks, after an order
         ├► clarify    nothing to act on: ask one question
         └► work ◄──┐  the model (or the planner) picks tools
              ▼     │
            check ──┘  preview the cart; if a rule stops it, go back with the reason. The model gets
                       one more try, then plain rules choose

Who decides what:
- code decides whether to ask, act, or place, and it reads limits, allergies and "yes";
- the model decides which dish fits, and how to say it;
- the tools decide what is allowed.
"""

import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields, replace
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from app.genie import phrases
from app.genie.hindi import to_latin
from app.genie.llm import GeminiTurn, NoModel, Usage
from app.genie.planner import Planner, dishes_named
from app.genie.prompt import SHOW_OPTIONS, for_model, system_prompt
from app.genie.tools import KEPT_FROM_MODEL, Emit, Hands
from app.genie.words import (
    Heard,
    in_hinglish,
    is_cancel,
    is_greeting,
    is_no,
    is_thanks,
    is_vague,
    is_yes,
    lifts_diet,
    listen,
    more,
    past_order,
    points_back,
    quantity,
    which_option,
)
from app.rules.food import problems, read_allergens, stricter, unrecorded
from app.rules.limits import SECOND_YES_ABOVE
from app.services.accounts import User
from app.services.memory import Past
from app.services.suggestions import Idea

MAX_STEPS = 6  # model calls in one turn

# Asked for chicken biryani in a city that has none, the model once put a kathi roll in the cart without a word.
ONLY_CLOSE = (
    "Not added: no search matched this dish exactly, it only came close. If the user named a dish or restaurant, "
    "say there is none and call show_options with the closest. If the words were yours, search again with simpler ones."
)


@dataclass
class Memory:
    """What Genie remembers between messages. Saved as JSON with the conversation."""

    heard: dict = field(default_factory=lambda: asdict(Heard()))
    waiting_for: Literal["nothing", "answer", "choice", "yes", "second_yes"] = "nothing"
    confirmation_id: str | None = None
    over_budget: bool = False
    offered: list[dict] = field(default_factory=list)  # dishes on screen as options
    instead_of: str | None = None  # the dish in the cart that a choice would replace
    asked: bool = False  # the one clarifying question for this request has been used
    many: int | None = None
    hinglish: bool = False

    @classmethod
    def load(cls, saved: dict) -> "Memory":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in saved.items() if k in known})

    def add(self, new: Heard) -> None:
        """Latest limit wins. Allergies only add up, and a diet only gets stricter."""
        old = Heard(**self.heard)
        limits = {k: v for k, v in asdict(new).items() if v is not None and k not in ("avoid", "diet")}
        diet = stricter(new.diet, old.diet) if new.diet else old.diet
        merged = asdict(old) | limits | {"diet": diet, "avoid": list(dict.fromkeys([*old.avoid, *new.avoid]))}
        if new.max_spice is not None:
            merged["min_spice"] = None
        if new.min_spice is not None:
            merged["max_spice"] = None
        self.heard = merged

    def dish_is_found(self, over_limit: bool) -> None:
        """A preview is on screen, so what was said about finding this dish does not bind the next one.

        "Something spicy", then "add a lemon rice": the rice need not be spicy. And whoever makes it two and is
        told that this is above their ₹300 has moved on from the ₹300.
        """
        self.offered, self.many = [], None
        self.heard["min_spice"] = None
        if over_limit:
            self.heard["max_total"] = None

    def request_is_done(self) -> None:
        """After an order: forget this request's limits, keep what is about the person."""
        self.heard = asdict(Heard(diet=self.heard["diet"], avoid=self.heard["avoid"]))
        self.waiting_for, self.confirmation_id, self.over_budget = "nothing", None, False
        self.offered, self.asked, self.many = [], False, None


@dataclass
class Desk:
    """Everything one turn works with."""

    user: User
    memory: Memory
    history: list[tuple[str, str]]
    hands: Hands
    emit: Emit
    past: Past
    moment: str  # "breakfast, 24° and mild outside"
    ideas: list[Idea]
    make_model: Callable = GeminiTurn
    usage: Usage = field(default_factory=Usage)
    model: object | None = None
    bill_was_waiting: bool = False  # the last reply asked "shall I place this order?"
    changes: Counter = field(default_factory=Counter)  # how often the model changed each dish this turn
    searched: set[str] = field(default_factory=set)  # the searches it has tried this turn
    said: str = ""  # the reply without the parts that code writes, for the model to read next time

    @property
    def heard(self) -> Heard:
        return Heard(**self.memory.heard)


class Turn(TypedDict, total=False):
    message: str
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
    if memory.waiting_for in ("yes", "second_yes"):
        if is_yes(message):
            return "place"
        if is_no(message):
            return "drop"
    if memory.waiting_for == "choice" and memory.offered:
        option = which_option(message)
        if is_yes(message) or (option is not None and option < len(memory.offered)):
            return "accept"
    if is_yes(message) and cart_lines:  # a yes with no preview waiting, so show one
        return "again"
    if is_thanks(message):  # with a bill still open, "enjoy your meal" would sound like it was ordered
        return "again" if cart_lines else "welcome"
    if is_cancel(message):  # no bill is waiting, so it is about an order
        return "work"
    if asked_for := past_order(message):
        if past.dishes(asked_for[0]):
            return "repeat"
        return "work" if memory.asked else "clarify"
    if memory.asked:  # one question per request; after that, act on the best guess
        return "work"
    nothing_to_point_at = not cart_lines and not memory.offered
    if points_back(message) and nothing_to_point_at:
        return "clarify"
    if is_vague(message) or is_yes(message) or is_no(message):
        return "clarify"
    return "work"


async def hear(state: Turn, runtime: Node) -> dict:
    desk, message = runtime.context, state["message"]
    memory = desk.memory
    desk.bill_was_waiting = memory.waiting_for in ("yes", "second_yes")
    if lifts_diet(message):
        memory.heard["diet"] = None
    memory.add(listen(message))
    memory.many = quantity(message) or memory.many
    memory.hinglish = in_hinglish(message) or (memory.hinglish and len(message.split()) <= 3)
    desk.hands.names |= {dish["dish_id"]: dish["name"] for dish in memory.offered}
    desk.hands.names |= {dish.dish_id: dish.name for dish in desk.past.last_order}
    desk.emit("heard", {k: v for k, v in memory.heard.items() if v})
    await desk.hands.look_at_cart()
    return await _take_out_unsafe(desk)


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
    dish_id = state.get("pick") or memory.offered[which_option(state["message"]) or 0]["dish_id"]
    desk.hands.had.add(dish_id)  # its price was on the card
    choice = {"dish_id": dish_id, "quantity": memory.many or 1, "mode": "set", "start_new_cart": True}
    place = next((d["restaurant_id"] for d in memory.offered if d["dish_id"] == dish_id), None)
    if place == desk.hands.cart_restaurant:  # "something cheaper instead": the old dish makes room for it
        for line in desk.hands.cart["lines"]:
            if line["dish_id"] == memory.instead_of != dish_id:
                choice |= {"replace_dish_id": line["dish_id"], "quantity": memory.many or line["quantity"]}
    outcome = await desk.hands.use("add_to_cart", choice, desk.heard)
    memory.offered, memory.instead_of = [], None
    if outcome.ok:
        return {"say": phrases.cart_now(outcome.data, memory.hinglish)}
    return {"say": phrases.for_people(outcome.data["message"])}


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
        question = phrases.what_food(desk.ideas, desk.past.usual, memory.hinglish)
        return {"say": phrases.no_past_order(memory.hinglish), "question": question}
    if is_no(state["message"]):
        memory.offered = []  # none of those, so "yes" must not mean one of them later
    if points_back(state["message"]):
        return {"question": phrases.which_one(quantity(state["message"]), memory.hinglish)}
    greeting = phrases.hello(desk.user.name, memory.hinglish) if is_greeting(state["message"]) else ""
    return {"say": greeting, "question": phrases.what_food(desk.ideas, desk.past.usual, memory.hinglish)}


async def work(state: Turn, runtime: Node) -> dict:
    desk = runtime.context
    desk.memory.waiting_for = "nothing"
    if not state.get("tries"):
        desk.hands.safe_point = desk.hands.cart
    # After one more try the model had its chance to make the cart fit.
    say = await _with_model(desk, state) if state.get("tries", 0) <= 1 else None
    if say is None:
        await _take_back(desk)
        say = await _with_rules(desk, state)
    desk.memory.asked = False
    return {"say": say, "fix": None}


async def _take_back(desk: Desk) -> None:
    """Plain rules start afresh, so half an answer from the model must not stay in the cart or on screen."""
    if desk.hands.cart["lines"] != desk.hands.safe_point["lines"]:
        await desk.hands.undo()
    if desk.memory.offered:
        _show(desk, [])
        desk.memory.waiting_for = "nothing"
    desk.emit("replace", {"text": ""})


async def _with_rules(desk: Desk, state: Turn) -> str:
    """No model: the planner reads the message with patterns and uses the same tools."""
    desk.model = None
    planner = Planner(
        desk.hands,
        desk.heard,
        desk.memory.hinglish,
        desk.memory.offered,
        show=lambda dishes: _show(desk, dishes),
    )
    return await planner.work(state["message"], state.get("lost", []))


async def _with_model(desk: Desk, state: Turn) -> str | None:
    """The model's answer, or None when no model can give one."""
    try:
        return await _let_model_work(desk, state)
    except NoModel:
        return None


async def _let_model_work(desk: Desk, state: Turn) -> str:
    """The model calls tools until it has something to say."""
    if desk.model is None:
        tools = [*await desk.hands.for_model(), SHOW_OPTIONS]
        history = [*desk.history, ("user", state["message"])]
        if state.get("aside"):
            history.append(("user", f"[Twiggy] {state['aside']}"))
        desk.model = desk.make_model(system_prompt(desk), history, tools)
        desk.usage = desk.model.usage
    if state.get("fix"):
        desk.changes.clear()
        desk.model.tell(
            f"Twiggy refused to preview this cart: {state['fix']} Change the cart so it passes, or explain."
        )

    def on_text(text: str | None) -> None:
        desk.emit("replace", {"text": ""}) if text is None else desk.emit("token", {"text": text})

    for _ in range(MAX_STEPS):
        step = await desk.model.next(on_text)
        if not step.calls:
            return step.text
        if step.text:  # a remark on the way to a tool call; the trace already shows what is happening
            desk.emit("replace", {"text": ""})
        desk.model.give_results([(call, await _run(desk, call)) for call in step.calls])
    return phrases.cart_now(desk.hands.cart, desk.memory.hinglish)


async def _run(desk: Desk, call) -> dict:
    """One tool call from the model, and what it gets to read about it."""
    if call.name == SHOW_OPTIONS["name"]:
        known = [desk.hands.seen[i] for i in call.arguments.get("dish_ids", []) if i in desk.hands.seen]
        _show(desk, [d for d in known if d["can_order"]][:3], call.arguments.get("instead_of"))
        return {"shown": [d["dish_id"] for d in desk.memory.offered]}
    if no := await _stopped(desk, call):
        return no
    outcome = await desk.hands.use(call.name, call.arguments, desk.heard, desk.memory.many or 1)
    # An allergy the model noticed and code did not (another language, say) also stays for the rest of the chat.
    desk.memory.add(Heard(avoid=read_allergens(call.arguments.get("avoid_allergens") or [])))
    result = for_model(outcome.data)
    if call.name == "add_to_cart" and outcome.ok:
        result["next"] = "If the cart now holds what the user asked for, stop calling tools and reply."
    return result


async def _stopped(desk: Desk, call) -> dict | None:
    """Calls that go no further than here, with the reason. Everything else is for the tools to judge."""
    if call.name not in {t["name"] for t in await desk.hands.for_model()}:
        why = f"There is no tool called {call.name}. The user places the order by saying yes."
        return {"error": "NO_SUCH_TOOL", "message": why}
    if call.name == "add_to_cart":
        dish_id = call.arguments.get("dish_id")
        if dish_id in desk.hands.only_close:
            return {"error": "ONLY_CLOSE", "message": ONLY_CLOSE}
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


def _show(desk: Desk, dishes: list[dict], instead_of: str | None = None) -> None:
    desk.memory.offered, desk.memory.instead_of = dishes, instead_of
    desk.emit("options", {"dishes": dishes})
    if dishes:
        desk.memory.waiting_for = "choice"


# ------------------------------------------------------------ always preview


async def check(state: Turn, runtime: Node) -> dict:
    """If the cart changed, preview it. The user always sees the cart and gets the question from code."""
    desk, memory = runtime.context, runtime.context.memory
    if not desk.hands.cart_changed:
        # "Is it spicy?" has been answered, and the bill is still the same: ask about it once more.
        nothing_else = memory.waiting_for == "nothing" and not desk.hands.order_seen
        if not (desk.bill_was_waiting and nothing_else and desk.hands.cart["lines"]):
            return {}
    if not desk.hands.cart["lines"]:
        return {"say": state.get("say") or phrases.cart_now(desk.hands.cart, memory.hinglish)}
    many = quantity(state["message"])
    if many and len(dishes_named(state["message"])) <= 1:  # in "a dosa and 2 naans" the 2 is for the naans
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
    return {"question": phrases.ask_to_place(seen, memory.hinglish, over_limit, not_labelled), "fix": None}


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
    for node in (hear, place, again, drop, accept, repeat, welcome, clarify, work, check):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "hear")
    graph.add_conditional_edges(
        "hear", route, ["place", "again", "drop", "accept", "repeat", "welcome", "clarify", "work"]
    )
    graph.add_conditional_edges("repeat", after_repeat, ["work", "check"])
    graph.add_edge("drop", END)
    graph.add_edge("clarify", END)
    graph.add_edge("welcome", END)
    for node in ("place", "again", "accept", "work"):
        graph.add_edge(node, "check")
    graph.add_conditional_edges("check", after_check, ["work", END])
    return graph.compile()


GRAPH = _build()


# ------------------------------------------------------------ the last look at the text

_AMOUNT = re.compile(r"(?:₹|\brs\.?\s*)\s*(\d[\d,]*)", re.IGNORECASE)
_CLAIMS_ORDER = re.compile(
    r"\b(?:order (?:is|has been|was) placed|(?:i have|i've|i) placed (?:your|the) order|your order is confirmed|order (?:ho gaya|kar diya|place ho gaya))\b",
    re.IGNORECASE,
)


def without_questions(text: str) -> str:
    """When code asks "shall I place this order?", nothing else may ask: a plain yes must have one meaning."""
    return " ".join(s for s in re.split(r"(?<=[.!?])\s+", text) if not s.endswith("?"))


def is_supported(text: str, facts: set[int], order_seen: bool) -> bool:
    """A model's sentence may only name amounts a tool returned, and may not claim an order that was not placed."""
    amounts = {int(a.replace(",", "")) for a in _AMOUNT.findall(text) if a.strip(",")}
    return amounts <= facts and (order_seen or not _CLAIMS_ORDER.search(text))


# ------------------------------------------------------------ running one turn


async def answer(desk: Desk, message: str, pick: str | None = None) -> str:
    """Run the graph and return the full reply. Events go out through `desk.emit` as they happen."""
    message = to_latin(message)
    turn: Turn = {"message": message, "pick": pick}
    result = await GRAPH.ainvoke(turn, context=desk, config={"recursion_limit": 20})
    say = (result.get("say") or "").strip()
    facts = desk.hands.facts | {
        SECOND_YES_ABOVE,
        desk.user.default_budget or 0,
        *_said_by_user(desk, message),
    }
    if desk.model is not None and not is_supported(say, facts, desk.hands.order_seen):
        say = phrases.cart_now(desk.hands.cart, desk.memory.hinglish)
    if desk.memory.waiting_for in ("yes", "second_yes"):
        say = without_questions(say)
    desk.said = say
    reply = " ".join(
        part for part in (result.get("note"), say, result.get("question")) if part
    ) or phrases.help_text(desk.memory.hinglish)
    desk.emit("replace", {"text": reply})
    return reply


def _said_by_user(desk: Desk, message: str) -> set[int]:
    texts = [message, *(text for who, text in desk.history if who == "user")]
    return {int(n.replace(",", "")) for text in texts for n in re.findall(r"\d[\d,]*", text) if n.strip(",")}
