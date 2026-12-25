"""The model at work: it asks for tools, code runs them, and it reads the results until it can answer.

Everything the model asks for passes through `_run`. It never sees `place_order`, and `_stopped` turns away the
calls that small models get wrong.
"""

import json

from app.genie import phrases
from app.genie.desk import Desk
from app.genie.llm import NoModel, ToolCall
from app.genie.planner import dishes_named
from app.genie.prompt import SHOW_OPTIONS, for_model, system_prompt
from app.genie.words import Heard
from app.rules.food import read_allergens

MAX_STEPS = 6  # model calls in one turn

# Asked for chicken biryani in a city that has none, the model once put a kathi roll in the cart without a word.
ONLY_CLOSE = (
    "Not added: no search matched this dish exactly, it only came close. If the user named a dish or restaurant, "
    "say there is none and call show_options with the closest. If the words were yours, search again with simpler ones."
)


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
        tools = [*await desk.hands.for_model(), SHOW_OPTIONS]
        history = [*desk.history, ("user", message)]
        if aside:
            history.append(("user", f"[Twiggy] {aside}"))
        desk.model = desk.make_model(system_prompt(desk), history, tools)
        desk.usage = desk.model.usage
    if fix:
        desk.changes.clear()
        desk.model.tell(
            f"Twiggy refused to preview this cart: {fix} Change the cart so it passes, or explain."
        )

    for _ in range(MAX_STEPS):
        step = await desk.model.next(lambda text: desk.emit("token", {"text": text}))
        if not step.calls:
            return step.text
        results = [(call, await _run(desk, call)) for call in step.calls]
        desk.model.give_results(results)
        if step.text and _is_done(desk, message, results):
            return step.text
        if step.text:  # a remark on the way to a tool call; the trace already shows what is happening
            desk.emit("replace", {"text": ""})
    return phrases.cart_now(desk.hands.cart, desk.memory.hinglish)


def _is_done(desk: Desk, message: str, results: list[tuple[ToolCall, dict]]) -> bool:
    """The model wrote its reply next to the last change of the cart, and the change worked.

    Asking it once more only to say so would cost the user another second or two.
    """
    changed = all(call.name == "add_to_cart" and "error" not in result for call, result in results)
    return changed and len(desk.hands.cart["lines"]) >= len(dishes_named(message))


async def _run(desk: Desk, call: ToolCall) -> dict:
    """One tool call from the model, and what it gets to read about it."""
    if call.name == SHOW_OPTIONS["name"]:
        known = [desk.hands.seen[i] for i in call.arguments.get("dish_ids", []) if i in desk.hands.seen]
        desk.offer([d for d in known if d["can_order"]][:3], call.arguments.get("instead_of"))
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


async def _stopped(desk: Desk, call: ToolCall) -> dict | None:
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
