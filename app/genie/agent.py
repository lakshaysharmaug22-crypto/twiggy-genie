"""Genie: one user message in, a stream of events out.

    hear ─► place      the user said yes to the preview on screen
         ├► again      a yes with nothing to confirm: preview the cart that is there
         ├► drop       the user said no to it
         ├► accept     the user said yes to a dish Genie offered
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

import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields, replace
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from app.genie import phrases, planner
from app.genie.llm import GeminiTurn, NoModel, Usage
from app.genie.prompt import SHOW_OPTIONS, for_model, system_prompt
from app.genie.tools import KEPT_FROM_MODEL, Emit, Hands
from app.genie.words import (
    Heard,
    in_hinglish,
    is_greeting,
    is_no,
    is_vague,
    is_yes,
    lifts_diet,
    listen,
    points_back,
    quantity,
)
from app.rules.food import problems, read_allergens, stricter, unrecorded
from app.rules.limits import SECOND_YES_ABOVE
from app.services.accounts import User
from app.services.memory import Usual
from app.services.suggestions import Idea

MAX_STEPS = 6  # model calls in one turn


@dataclass
class Memory:
    """What Genie remembers between messages. Saved as JSON with the conversation."""

    heard: dict = field(default_factory=lambda: asdict(Heard()))
    waiting_for: Literal["nothing", "answer", "choice", "yes", "second_yes"] = "nothing"
    confirmation_id: str | None = None
    over_budget: bool = False
    offered: list[dict] = field(default_factory=list)  # dishes on screen as options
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
    usual: Usual | None
    meal: str
    ideas: list[Idea]
    make_model: Callable = GeminiTurn
    usage: Usage = field(default_factory=Usage)
    model: object | None = None

    @property
    def heard(self) -> Heard:
        return Heard(**self.memory.heard)


class Turn(TypedDict, total=False):
    message: str
    pick: str | None  # the dish card the user tapped, if that is how they answered
    note: str  # something that happened to the cart before anything else
    lost: list[str]  # dishes that had to leave the cart, so something similar can be offered
    say: str  # what Genie found or did
    question: str  # what Genie needs from the user, always written by code
    fix: str | None  # why the preview was refused, sent back to `work`
    tries: int  # how many previews were refused this turn


Node = Runtime[Desk]


# ------------------------------------------------------------ deciding


def decide(message: str, memory: Memory, cart_lines: list) -> str:
    """Ask, act or place. Plain rules, so the answer to "why did it do that?" is always in this function."""
    if memory.waiting_for in ("yes", "second_yes"):
        if is_yes(message):
            return "place"
        if is_no(message):
            return "drop"
    if memory.waiting_for == "choice" and is_yes(message) and memory.offered:
        return "accept"
    if is_yes(message) and cart_lines:  # a yes with no preview waiting, so show one
        return "again"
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
    if lifts_diet(message):
        memory.heard["diet"] = None
    memory.add(listen(message))
    memory.many = quantity(message) or memory.many
    memory.hinglish = in_hinglish(message) or (memory.hinglish and len(message.split()) <= 3)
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
    return {"note": phrases.taken_out(removed, desk.memory.hinglish), "lost": [name for name, _ in removed]}


def route(state: Turn, runtime: Node) -> str:
    if state.get("pick"):
        return "accept"
    if state.get("lost"):  # a dish just had to leave the cart: that is what this message is about
        return "work"
    return decide(state["message"], runtime.context.memory, runtime.context.hands.cart["lines"])


# ------------------------------------------------------------ the five ways to answer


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
    """A tapped dish card, or yes to the first one, goes in the cart. The order itself still needs its own yes."""
    desk, memory = runtime.context, runtime.context.memory
    dish_id, many = state.get("pick") or memory.offered[0]["dish_id"], memory.many or 1
    desk.hands.had.add(dish_id)  # its price was on the card
    outcome = await desk.hands.use(
        "add_to_cart",
        {"dish_id": dish_id, "quantity": many, "mode": "set", "start_new_cart": True},
        desk.heard,
    )
    memory.offered = []
    if outcome.ok:
        return {"say": phrases.cart_now(outcome.data, memory.hinglish)}
    return {"say": phrases.for_people(outcome.data["message"])}


async def clarify(state: Turn, runtime: Node) -> dict:
    desk, memory = runtime.context, runtime.context.memory
    memory.asked, memory.waiting_for = True, "answer"
    if is_no(state["message"]):
        memory.offered = []  # none of those, so "yes" must not mean one of them later
    if points_back(state["message"]):
        return {"question": phrases.which_one(quantity(state["message"]), memory.hinglish)}
    greeting = phrases.hello(desk.user.name, memory.hinglish) if is_greeting(state["message"]) else ""
    return {"say": greeting, "question": phrases.what_food(desk.ideas, desk.usual, memory.hinglish)}


async def work(state: Turn, runtime: Node) -> dict:
    desk = runtime.context
    desk.memory.waiting_for = "nothing"
    if state.get("tries", 0) > 1:  # the model had its chance to make the cart fit, so plain rules choose
        await desk.hands.undo()
        say = await _with_rules(desk, state)
    else:
        try:
            say = await _with_model(desk, state)
        except NoModel:
            desk.emit("replace", {"text": ""})
            say = await _with_rules(desk, state)
    desk.memory.asked = False
    return {"say": say, "fix": None}


async def _with_rules(desk: Desk, state: Turn) -> str:
    """No model: the planner reads the message with patterns and uses the same tools."""
    desk.model = None
    return await planner.work(
        desk.hands,
        state["message"],
        desk.heard,
        desk.hands.cart,
        desk.usual.dish_id if desk.usual else None,
        desk.memory.hinglish,
        desk.memory.offered,
        lambda dishes: _show(desk, dishes),
        state.get("lost", []),
    )


async def _with_model(desk: Desk, state: Turn) -> str:
    """Let the model call tools until it has something to say."""
    if desk.model is None:
        tools = [*await desk.hands.for_model(), SHOW_OPTIONS]
        history = [*desk.history, ("user", state["message"])]
        if state.get("note"):
            history.append(("user", f"[Twiggy] {state['note']} Help me find something similar that is safe."))
        desk.model = desk.make_model(system_prompt(desk), history, tools)
        desk.usage = desk.model.usage
    if state.get("fix"):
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
    """One tool call from the model. Unknown names and place_order never get further than here."""
    if call.name == SHOW_OPTIONS["name"]:
        known = [desk.hands.seen[i] for i in call.arguments.get("dish_ids", []) if i in desk.hands.seen]
        _show(desk, [d for d in known if d["can_order"]][:3])
        return {"shown": [d["dish_id"] for d in desk.memory.offered]}
    if call.name not in {t["name"] for t in await desk.hands.for_model()}:
        return {
            "error": "NO_SUCH_TOOL",
            "message": f"There is no tool called {call.name}. The user places the order by saying yes.",
        }
    outcome = await desk.hands.use(call.name, call.arguments, desk.heard, desk.memory.many or 1)
    # Rules can be noticed by code or by the model, and either way they stay for the rest of the chat.
    noticed = call.arguments.get("avoid_allergens") or []
    diet = call.arguments.get("diet") if outcome.ok else None
    desk.memory.add(Heard(diet=diet, avoid=read_allergens(noticed)))
    return for_model(outcome.data)


def _show(desk: Desk, dishes: list[dict]) -> None:
    desk.memory.offered = dishes
    if dishes:
        desk.memory.waiting_for = "choice"
        desk.emit("options", {"dishes": dishes})


# ------------------------------------------------------------ always preview


async def check(state: Turn, runtime: Node) -> dict:
    """If the cart changed, preview it. The user always sees the cart and gets the question from code."""
    desk, memory = runtime.context, runtime.context.memory
    if not desk.hands.cart_changed:
        return {}
    if not desk.hands.cart["lines"]:
        return {"say": state.get("say") or phrases.cart_now(desk.hands.cart, memory.hinglish)}
    # "Under 300" and then "make it two" is the user's own choice: say what it costs and let them decide.
    # When Genie picked the dish, the limit holds, and `work` has to find something cheaper.
    limit, total = desk.heard.max_total, desk.hands.cart["total"]
    their_call = desk.hands.user_edit or desk.hands.before["total"] > (limit or 0)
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
    memory.over_budget, memory.offered = seen["over_budget"], []
    desk.emit("preview", seen)
    not_labelled = unrecorded([*desk.user.allergens, *desk.heard.avoid])
    return {"question": phrases.ask_to_place(seen, memory.hinglish, over_limit, not_labelled), "fix": None}


def after_check(state: Turn) -> str:
    return "work" if state.get("fix") else END


def _build():
    graph = StateGraph(Turn, context_schema=Desk)
    for node in (hear, place, again, drop, accept, clarify, work, check):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "hear")
    graph.add_conditional_edges("hear", route, ["place", "again", "drop", "accept", "clarify", "work"])
    graph.add_edge("drop", END)
    graph.add_edge("clarify", END)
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


def is_supported(text: str, facts: set[int], order_seen: bool) -> bool:
    """A model's sentence may only name amounts a tool returned, and may not claim an order that was not placed."""
    amounts = {int(a.replace(",", "")) for a in _AMOUNT.findall(text) if a.strip(",")}
    return amounts <= facts and (order_seen or not _CLAIMS_ORDER.search(text))


# ------------------------------------------------------------ running one turn


async def answer(desk: Desk, message: str, pick: str | None = None) -> str:
    """Run the graph and return the full reply. Events go out through `desk.emit` as they happen."""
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
    reply = " ".join(
        part for part in (result.get("note"), say, result.get("question")) if part
    ) or phrases.help_text(desk.memory.hinglish)
    desk.emit("replace", {"text": reply})
    return reply


def _said_by_user(desk: Desk, message: str) -> set[int]:
    texts = [message, *(text for who, text in desk.history if who == "user")]
    return {int(n.replace(",", "")) for text in texts for n in re.findall(r"\d[\d,]*", text) if n.strip(",")}
