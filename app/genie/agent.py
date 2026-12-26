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

import re
from dataclasses import replace
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from app.genie import choices, edits, phrases
from app.genie.amounts import COUNT, eat_mild, more, one_joins, one_leaves, only_mine, quantity
from app.genie.claims import (
    amounts_in,
    claims_removal,
    claims_to_add,
    dishes_claimed,
    is_supported,
    miscounts,
    names_a_dish,
    names_another_place,
    says_two,
    says_why_not,
    without_budget_claims,
    without_questions,
    without_times,
    without_unknowns,
)
from app.genie.desk import Desk, Memory
from app.genie.faq import ONLY_THE_MENU, fixed_answers
from app.genie.foods import dishes_named, food_words, not_wanted
from app.genie.loop import ask_model
from app.genie.planner import FOOD_FOR, group, in_code, kinds_of, meal_for, new_dish, plan, sort_by
from app.genie.questions import Scene, asked_about, goes_without, question
from app.genie.spelling import in_latin, tidy
from app.genie.tools import KEPT_FROM_MODEL, Hands, different_dishes
from app.genie.words import (
    NO_LIMIT,
    Heard,
    adds,
    diet_for_now,
    in_hinglish,
    is_greeting,
    is_leaving,
    is_no,
    is_thanks,
    is_vague,
    is_yes,
    leaves_it_to_you,
    lifts_diet,
    listen,
    one_for_them,
    only_names_rules,
    past_order,
    points_back,
    several_options,
    wants_meat,
    without_rules,
)
from app.rules.food import unrecorded
from app.rules.limits import MAX_QUANTITY, SECOND_YES_ABOVE
from app.services.catalog import FILLER, base_name, split_words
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
    """Ask, act or place. The first rule that holds decides, so "why did it do that?" always has its answer here."""
    yes, no, thanks = is_yes(message), is_no(message), is_thanks(message)
    # "your best dish" and "3 different snacks" are orders
    vague = is_vague(message) and not sort_by(message) and not kinds_of(message)
    bill_waits = memory.waiting_for in ("yes", "second_yes")
    picks = memory.on_screen and (yes or choices.choice(message, memory.on_screen) is not None)
    before = past_order(message)
    nothing_there = not cart_lines and not memory.offered
    bill_or_ask = "again" if cart_lines else "clarify"
    rules = [
        # `hear` has answered all of it: "yes, but to my office" is not a yes to the bill as it is
        (not message, bill_or_ask),
        (bill_waits and yes, "place"),
        (bill_waits and no, "drop"),
        (picks, "accept"),
        (not cart_lines and is_leaving(message), "drop"),
        # a yes with no preview waiting, so show one; and "ok add it", about a dish that is on the bill already
        (cart_lines and (yes or thanks or choices.takes_what_is_there(message, cart_lines)), "again"),
        (cart_lines and no and memory.on_screen, "again"),  # none of those: what is in the cart stays
        (thanks or (yes and memory.on_its_way), "welcome"),
        (question(message, cart_lines, memory.on_screen, memory.place), "tell"),
        (before and past.dishes(before[0]), "repeat"),
        (group(message) and not cart_lines, "work"),  # "we are five": that is enough to plan a meal
        (is_greeting(message) and vague, bill_or_ask),
        (memory.asked and not no, "work"),  # one question per request; after that, act on the best guess
        (before, "clarify"),  # an earlier order that is not there
        (points_back(message) and nothing_there and not dishes_named(message), "clarify"),
        (yes or no or (vague and not cart_lines), "clarify"),
    ]
    return next((node for holds, node in rules if holds), "work")


async def hear(state: Turn, runtime: Node) -> dict:
    """Read the message, remember what it says, and do at once what leaves nothing to choose."""
    desk, memory = runtime.context, runtime.context.memory
    desk.bill_was_waiting = memory.waiting_for in ("yes", "second_yes")
    desk.bill_or_cards = desk.bill_was_waiting or bool(memory.on_screen)
    await desk.hands.look_at_cart()
    topics, message = fixed_answers(state["message"], memory.refused)
    _the_other_card(desk, message)
    message = _the_nearest_dish(desk, message)
    message = _what_it_comes_to(desk, message)
    new = _remember(desk, message, state["message"])
    turn = await _at_once(desk, message, new, bool(state.get("pick")))
    if topics and is_yes(turn["message"]):  # "yes, get it sent to my office" is no yes to the bill as it is
        turn["message"] = ""
    if topics:
        said = " ".join(topic.say(desk.user.address_line, memory.hinglish) for topic in topics)
        turn["note"] = " ".join(filter(None, [said, turn.get("note")]))
        turn["aside"] = " ".join(filter(None, [f"I have told them: {said}", turn.get("aside")]))
    return turn


def _the_other_card(desk: Desk, message: str) -> None:
    """ "Actually the other one" is a card they did not take, so those come back on screen."""
    memory = desk.memory
    if memory.others and choices.THE_OTHER.search(message.lower()):
        memory.offered, memory.waiting_for = memory.others, "choice"
        memory.instead_of = next((line["dish_id"] for line in desk.hands.cart["lines"]), None)


def _the_nearest_dish(desk: Desk, message: str) -> str:
    """After "Nothing is under ₹150. The cheapest is Idli Sambar at ₹184", an "ok fine" means that Idli Sambar, and
    their limit is gone. With cards or a bill on screen, a yes is about those."""
    memory = desk.memory
    nearest = phrases.nearest_told(desk.history[-1][1]) if desk.history else ""
    if not nearest:
        return message
    words = set(split_words(nearest))
    asked_about_it = not memory.on_screen and not desk.bill_was_waiting
    only_how_many = quantity(message) and not food_words(message)  # "then 1"
    # "ok 300 then", after "The cheapest is Masala Dosa at ₹272", is still about that dosa
    raised = listen(message).max_total if is_vague(without_rules(message)) else None
    takes_it = asked_about_it and (is_yes(message) or leaves_it_to_you(message) or only_how_many)
    takes_it = takes_it or raised or NO_LIMIT.search(message.lower())
    names_it = set(split_words(message)) & words and not not_wanted(message)
    if not takes_it and not names_it:
        return message
    memory.heard |= {"max_total": None, "max_price": None, "max_eta": None, "min_rating": None}
    if raised:
        return f"{nearest} under {raised}"
    says_more = set(food_words(message)) - words
    desk.takes_nearest = not says_more
    return message if says_more else f"{quantity(message) or ''} {nearest}".strip()


_UNDO = re.compile(r"\W*(?:undo|go back)(?: (?:it|that|this))?\W*")
_FINE_WITHOUT = re.compile(  # after "there is no dessert restaurant"
    r"\W*(?:(?:ok|okay|no|it's|that's|then)\W+)*(?:fine|good|ok|okay|great) without\b.{0,8}"
)
_SHE_SAYS = re.compile(
    r"^\W*(?:s?he|they|my \w+) (?:says?|said|asks?|asked)(?: (?:me )?to)? (?=(?:make|add|remove|swap|change|take)\b)",
    re.I,
)
_SHE_WANTS = re.compile(
    rf"\W*(?:(?:ok|okay|oh|and|wait|actually)\W+)*s?he (?:wants|needs|will have|gets) {COUNT}\W*"
)
_SURELY_MILD = re.compile(  # asks, and does not wish for something milder
    r"\W*(?:(?:hope |i hope )?(?:it|this|that)(?:'s| is)\W+)?not (?:(?:that|too|very|so|really) )?spicy\W+"
    r"(?:right|no|na|is it|correct|i hope|hopefully)\W*"
)


def _what_it_comes_to(desk: Desk, message: str) -> str:
    """ "My mom is eating too" asks for one more plate, and "no coffee? fine, order" says yes. In those plain words the
    rest of the code understands it."""
    lines, table = desk.hands.cart["lines"], desk.memory.table
    message = goes_without(message, desk.history[-1][1], lines) if desk.history else message
    message = _SHE_SAYS.sub("", message)
    if edits.START_WITH.search(message) and food_words(message):  # "start over with pani puri"
        return edits.START_WITH.sub("clear the cart, " if lines else "", message)
    if not lines:
        return message
    text, many = message.lower(), sum(line["quantity"] for line in lines)
    if _UNDO.fullmatch(text) and not desk.memory.before:  # before the first dish there was none
        return "clear the cart"
    if _FINE_WITHOUT.fullmatch(text):  # the bill once more
        return ""
    if _SURELY_MILD.fullmatch(text):
        return "is it spicy?"
    if one_joins(message):
        return "one more person" if table else "one more plate"
    if many > 1 and one_leaves(message):
        return "one of them isn't coming" if table else "one less"
    if many > 1 == len(lines) and only_mine(message):
        return "make it 1"
    if len(lines) == 2 and (theirs := _SHE_WANTS.fullmatch(text)) and desk.each_has_their_own():
        return f"make hers {theirs[1]}"
    for in_plain_words in (edits.takes_one_off, edits.which_goes, edits.makes_one, edits.instead):
        if plain := in_plain_words(message, lines):
            return plain
    if many > (some := edits.dislikes(message, lines)) > 0:  # "one of them hates vada"
        return f"swap {some} of them for something else"
    # "the mutton one is for my dad, he likes it less spicy" says which plate it is
    says_which = food_words(message) or (len(lines) == 2 and desk.each_has_their_own())
    if many > (some := eat_mild(message)) > 0 and not says_which:
        return f"swap {some} of them for something less spicy"  # one of the plates, and not all of them
    return message


def _remember(desk: Desk, message: str, as_typed: str) -> Heard:
    """Limits, allergies and amounts for the rest of the chat. Returns what is new."""
    memory, hands = desk.memory, desk.hands
    if NO_LIMIT.search(message.lower()):
        memory.heard |= {"max_total": None, "max_price": None}
    if lifts_diet(as_typed) or (memory.diet_for_now and wants_meat(message)):
        memory.heard["diet"] = None
    new = listen(message, first=not hands.cart["lines"] and not memory.offered)
    one_plate = one_for_them(message) or (memory.table and edits.THEIR_PLATE.search(message.lower()))
    if meal_for(desk, message) or (hands.cart["lines"] and one_plate):
        new = replace(new, diet=None)  # "one of them is jain" is about one plate
        if (
            "vegan" in message.lower() and "dairy" not in new.avoid
        ):  # and dairy is left out for the whole table
            new = replace(new, avoid=[*new.avoid, "dairy"])
    limit = desk.heard.max_total or desk.heard.max_price or desk.user.default_budget
    more_to_spend = bool(limit) and (new.max_total or new.max_price or 0) > limit
    desk.may_cost_more = more_to_spend and hands.cart["total"] <= limit  # else the bill needed that already
    if new.diet:  # "something veg" after "I'm vegetarian" does not end that rule
        memory.diet_for_now = diet_for_now(message) and (memory.diet_for_now or not memory.heard["diet"])
    memory.add(new)
    many = quantity(message) or (0 if hands.cart["lines"] else more(message)) or 0  # "yes, add 2", of a card
    if 0 < many <= MAX_QUANTITY:
        memory.many = many
    named = {word for food in food_words(message) for word in split_words(food)}
    tired_of = set(split_words(not_wanted(message))) if _TIRED_OF.search(message.lower()) else set()
    memory.tired_of = sorted(({*memory.tired_of} - named) | (tired_of - FILLER))
    memory.hinglish = in_hinglish(as_typed) or (memory.hinglish and len(as_typed.split()) <= 3)
    hands.names |= {dish["dish_id"]: dish["name"] for dish in memory.offered}
    hands.seen |= {dish["dish_id"]: dish for dish in memory.offered}
    hands.names |= {dish.dish_id: dish.name for dish in desk.past.last_order}
    desk.emit("heard", {k: v for k, v in memory.heard.items() if v})
    return new


_TIRED_OF = re.compile(
    r"\b(?:(?:bored|tired|sick) of|hates?|(?:don't|do not|doesn't) (?:like|want)|not (?:a )?(?:big )?fan of|can't stand|no more|"
    r"anything (?:but|except)|had .*\b(?:yesterday|last night|today|for (?:lunch|dinner|breakfast)))\b"
)
_ANOTHER = re.compile(r"\W*(?:(?:ok|okay|then|no)\W+)*another(?: one)?\W*")


async def _at_once(desk: Desk, message: str, new: Heard, tapped: bool) -> dict:
    """Take out what is unsafe, note a rule, or change an amount. What is left of the message goes on."""
    memory = desk.memory
    if more(message) and food_words(message) and desk.on_bill(" ".join(food_words(message))):
        memory.offered, memory.waiting_for = [], "nothing"  # "one more rice" is not the other rice on screen
    chosen = choices.choice(message, memory.on_screen)
    lost = await _take_out_unsafe(desk)
    if lost and new.diet == "jain" and "jain" not in message.lower():  # "grandma doesn't eat onion"
        lost["note"] = f"{lost['note']} {phrases.why_jain(memory.hinglish)}"
    if lost and chosen is None:
        return lost | {"message": message}
    if lost:  # "the one without nuts" has said already what comes instead
        memory.waiting_for = "choice"
        return {"message": message, "note": lost["note"], "aside": lost["aside"]}
    if tapped or chosen is not None or meal_for(desk, message):  # "8 now" is not eight of the last dish
        return {"message": message}
    if not desk.bill_was_waiting and _ANOTHER.fullmatch(message.lower()):
        return {"message": message}  # after a "no" to the bill, that is another dish and not one more
    if is_no(message):  # "ok skip it", after "nothing matches 'omelette'", once emptied the cart
        return {"message": message}
    if not memory.asked and only_names_rules(message):
        return {"message": "", "note": phrases.noted(new.diet, new.avoid, memory.hinglish)}
    return await _take_first(desk, message) or await _change_amounts(desk, message)


async def _take_first(desk: Desk, message: str) -> dict | None:
    """ "The first one, and tell me why": the choice is made at once, the rest goes on."""
    first, rest = edits.first_part(message)
    place = choices.choice(first, desk.memory.on_screen)
    if place is None or not rest or several_options(message, len(desk.memory.on_screen)):
        return None
    note = await _put_in_cart(desk, desk.memory.offered[place]["dish_id"])
    if edits.amounts(rest, desk.hands.cart["lines"]):  # "and make it two" has been heard already
        rest = ""
    return {"message": rest, "note": note}


async def _change_amounts(desk: Desk, message: str) -> dict:
    """ "Make it 2 and add a vada": the first part is done at once, the rest goes on. Nobody has to choose anything."""
    if edits.BOTH.fullmatch(message.lower()) and (gone := edits.taken_off(desk)):  # "no, both"
        return {"message": "", "note": await edits.change_amounts(desk, gone)}
    if desk.memory.before and edits.PUT_BACK.search(message.lower()):
        return {"message": "", "note": await edits.put_back(desk, message)}
    said, rest = "", re.sub(r"^(?:(?:oh|no|wait|sorry|actually)\W+)+(?=\w+ \w+)", "", message.lower())
    while rest:
        first, after = edits.first_part(rest)
        changes = edits.amounts(first, desk.hands.cart["lines"])
        if changes is None and (fewer := edits.fewer_instead(first, after, desk.hands.cart["lines"])):
            changes, after = fewer, ""  # "too costly, one is fine"
        if changes is None:  # "too much, 2 is enough" says one thing in two parts
            changes, after = edits.amounts(rest, desk.hands.cart["lines"]), ""
        if changes is None:
            break
        if all(many == 0 for _, many in changes) and (
            edits.takes_it_off(after) or edits.only_complains(after)
        ):
            after = (
                ""  # "nobody wants the vada, take it off" is about one dish, and so is "no vada, too much"
            )
        if one_joins(after):  # "make it two, my colleague wants one as well" once came to three
            after = ""
        said, rest = await edits.change_amounts(desk, changes), after
    return {"message": rest, "note": said} if said else {"message": message}


async def _take_out_unsafe(desk: Desk) -> dict:
    """A rule heard late ("oh, I'm allergic to gluten") also applies to what is already in the cart."""
    removed = []
    for line in desk.hands.cart["lines"]:
        if found := desk.problems_with(line):
            await desk.hands.use("add_to_cart", {"dish_id": line["dish_id"], "quantity": 0, "mode": "set"})
            removed.append((line["name"], found[0].why))
            desk.memory.many = line["quantity"]  # what comes in its place is for as many people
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
    desk, memory = runtime.context, runtime.context.memory
    memory.waiting_for, memory.confirmation_id = "nothing", None
    return {"say": phrases.dropped(bool(desk.hands.cart["lines"]), memory.hinglish)}


async def accept(state: Turn, runtime: Node) -> dict:
    """The dish that was tapped or named ("the second one") goes in the cart, and yes means the first one.
    The order itself still needs its own yes."""
    desk, memory = runtime.context, runtime.context.memory
    if state.get("pick"):
        return {"say": await _put_in_cart(desk, state["pick"])}
    place = choices.choice(state["message"], memory.offered)
    dish = memory.offered[choices.first_choice(memory.offered) if place is None else place]
    comes_on_top = adds(state["message"]) or (is_yes(state["message"]) and not memory.instead_of)
    if dish["dish_id"] == memory.instead_of:  # "₹400 gets you 2 of them", and then "ok add them": two in all
        comes_on_top = False
    if comes_on_top and desk.hands.cart["lines"]:  # "ok add that too"
        asked = not desk.history or phrases.asks_for_new_cart(desk.history[-1][1])
        if dish["restaurant_id"] != desk.hands.cart_restaurant and not asked:
            # nine plates once made room for one dessert, after a mere "yes"
            desk.offer([dish])
            return {"say": phrases.other_restaurant(dish, memory.hinglish)}
        memory.instead_of, memory.many = None, quantity(state["message"])
    return {"say": await _put_in_cart(desk, dish["dish_id"])}


async def _put_in_cart(desk: Desk, dish_id: str) -> str:
    memory = desk.memory
    desk.hands.had.add(dish_id)  # its price was on the card
    choice = {"dish_id": dish_id, "quantity": memory.many or 1, "mode": "set", "start_new_cart": True}
    place = next((d["restaurant_id"] for d in memory.offered if d["dish_id"] == dish_id), None)
    for line in desk.hands.cart["lines"]:
        # "something cheaper instead": as many of the new dish
        if line["dish_id"] == memory.instead_of != dish_id:
            choice["quantity"] = memory.many or line["quantity"]
            if place == desk.hands.cart_restaurant:  # another restaurant means a new cart anyway
                choice["replace_dish_id"] = line["dish_id"]
    outcome = await desk.hands.use("add_to_cart", choice, desk.heard)
    memory.instead_of, memory.waiting_for = None, "nothing"
    if outcome.ok:
        return phrases.cart_now(outcome.data, memory.hinglish)
    return phrases.for_people(outcome.data["message"])


async def tell(state: Turn, runtime: Node) -> dict:
    desk, memory = runtime.context, runtime.context.memory
    choosing = memory.on_screen
    answer, scene = question(state["message"], desk.hands.cart["lines"], choosing, memory.place)
    memory.waiting_for = "nothing"  # `check` prints an open bill again under the answer
    say = await answer(desk, scene)
    if choosing and choosing == memory.offered and not desk.hands.cart_changed:
        # the question was about them, so "yes, that one" still means one of them
        memory.waiting_for = "choice"
    return {"say": say}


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
    if changes := edits.amounts(rest, desk.hands.cart["lines"]):  # "... but two plates this time"
        say, rest = await edits.change_amounts(desk, changes), ""
    if not rest:
        return {"say": say}
    return {"message": rest, "say": say, "aside": "What I had before is in the cart already."}


async def welcome(state: Turn, runtime: Node) -> dict:
    return {"say": phrases.welcome(runtime.context.memory.hinglish)}


async def clarify(state: Turn, runtime: Node) -> dict:
    desk, memory = runtime.context, runtime.context.memory
    if memory.on_its_way and not state["message"]:  # "call the rider" has its answer, and the food is coming
        return {}
    if memory.on_screen and (not state["message"] or quantity(state["message"])):
        # "the healthier one" has its answer, and "get me 2" does not say of which: the choice is still open
        desk.offer(memory.offered, memory.instead_of)
        if memory.offered:  # "no nuts" may have been about all of them
            return {"question": phrases.choices(len(memory.offered), memory.hinglish)}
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
    # "breakfast for dinner lol" once got a paneer curry, because it was nine in the evening
    kitchen = next((food for meal, food in FOOD_FOR.items() if meal in state["message"].lower()), None)
    if desk.heard != Heard() or kitchen:  # after "no dairy" it once had Paneer Butter Masala on screen
        look = {"query": kitchen, "limit": 8}
        found = (await desk.hands.use("search_restaurants", look, desk.heard)).data
        if found["exact_match"] or not kitchen:
            usual, dishes = None, different_dishes(found["restaurants"]) if found["exact_match"] else []
    desk.offer(dishes)
    return {"say": greeting, "question": phrases.what_food(dishes, usual, memory.hinglish)}


_OFFERS_TO_PLACE = re.compile(r"\b(?:place|order|confirm)\b[^.!?]*\?\W*$", re.IGNORECASE)


async def work(state: Turn, runtime: Node) -> dict:
    desk, message = runtime.context, state["message"]
    choosing, desk.memory.waiting_for = desk.memory.on_screen, "nothing"
    limits = dict(desk.memory.heard)
    if not state.get("tries"):
        desk.hands.safe_point = desk.hands.cart
        desk.was_offered = desk.memory.offered, desk.memory.instead_of
    await _make_room(desk, message)
    say = None
    whole_table = bool(state.get("lost") and desk.memory.table)
    no_choice = desk.takes_nearest or whole_table or in_code(desk, message)
    if state.get("tries", 0) <= 1 and not no_choice:  # after one more try, the model had its chance
        say = await ask_model(desk, message, state.get("aside"), state.get("fix"))
    if say is None:
        await _take_back(desk)
        desk.model = None
        say = await plan(desk, message, state.get("lost", []))
    desk.memory.heard |= {name: limits[name] for name in ("max_price", "max_eta")}
    asked = asked_about(Scene(message.lower(), desk.hands.cart["lines"], choosing)) if choosing else []
    if choosing and choosing == desk.memory.offered and (asked or not desk.hands.cart["lines"]):
        desk.memory.waiting_for = "choice"  # nothing came of it, so "the second one" still means one of them
    if desk.hands.cart["lines"] and _OFFERS_TO_PLACE.search(say):  # then there has to be a bill to say yes to
        desk.hands.cart_changed = True
    nothing_shown = not desk.hands.cart["lines"] and not desk.memory.offered
    # then the next message is the answer, so act on it
    desk.memory.asked = say.endswith("?") and nothing_shown
    return {"say": say, "fix": None}


_FASTEST = re.compile(r"arrives within .* in (\d+) minutes\.")


async def _make_room(desk: Desk, message: str) -> None:
    """ "Something spicy under ₹300 that arrives in 30 minutes", a bill, and then "10 masala dosas". The fastest dosa
    takes 35 minutes, and ten of them cost more than ₹300. The dosas are what they want now, so for this message the
    ₹300 is about one of them, and it may take a little longer. The bill says both."""
    heard, new, foods = desk.heard, listen(message), new_dish(message)
    many = (
        1 if desk.memory.table else quantity(message) or 1
    )  # with "make it 6 people", 1500 is still for all
    if heard.max_total and many > 1 and not (new.max_total or new.max_price):
        desk.memory.heard["max_price"] = heard.max_price or heard.max_total
    if heard.max_eta and foods and not new.max_eta:
        found = await desk.hands.use("search_restaurants", {"query": " and ".join(foods)}, desk.heard)
        if fastest := _FASTEST.search(found.data["message"]):
            desk.memory.heard["max_eta"] = int(fastest[1]) + 5


async def _take_back(desk: Desk) -> None:
    """Plain rules start afresh, so half an answer from the model must not stay in the cart or on screen."""
    if desk.hands.cart["lines"] != desk.hands.safe_point["lines"]:
        await desk.hands.undo()
    if (desk.memory.offered, desk.memory.instead_of) != desk.was_offered:
        desk.offer([])
        # "tell me more about the second" was not answered, and "I'll take the second" still means one of them
        desk.memory.offered, desk.memory.instead_of = desk.was_offered
    desk.emit("replace", {"text": ""})


# ------------------------------------------------------------ always preview


async def check(state: Turn, runtime: Node) -> dict:
    """If the cart changed, preview it. The user always sees the cart and gets the question from code."""
    desk, message = runtime.context, state["message"]
    changed = desk.hands.cart_changed
    if not changed and not _still_open(desk):
        return {}
    if not desk.hands.cart["lines"]:
        return {"say": state.get("say") or phrases.cart_now(desk.hands.cart, desk.memory.hinglish)}
    if changed and await _keep_amount(desk, message) and state.get("say", "").startswith(phrases.CART_NOW):
        state = state | {"say": phrases.cart_now(desk.hands.cart, desk.memory.hinglish)}
    # "Under 300" and then "make it two" is the user's own choice: say what it costs and let them decide.
    # When Genie picked the dish, the limit holds, and `work` has to find something cheaper.
    limit = desk.heard.max_total
    over_limit = limit if limit and desk.hands.cart["total"] > limit and _their_call(desk, message) else None
    heard = replace(desk.heard, max_total=None if over_limit else limit)
    outcome = await desk.hands.use("preview_order", {}, heard)
    if not outcome.ok:
        return _refused(desk, state, outcome.data)
    return {"say": state.get("say", "")} | _bill(desk, outcome.data, over_limit)


def _still_open(desk: Desk) -> bool:
    """ "Is it spicy?" has been answered, and the bill is the same: ask about it once more. Also after "nah, the butter
    chicken it is", when there were cards in place of the bill."""
    nothing_else = desk.memory.waiting_for == "nothing" and not desk.hands.order_seen
    return bool(desk.bill_or_cards and nothing_else and desk.hands.cart["lines"])


async def _keep_amount(desk: Desk, message: str) -> bool:
    """One amount and one dish: that is how many. The model missed it in "bhai do mutton biryani mangwa do"."""
    many, lines = quantity(message), desk.hands.cart["lines"]
    one_dish = len(lines) == 1 and len(dishes_named(message)) <= 1  # "a dosa and 2 naans": 2 is for the naans
    if many and one_dish and lines[0]["quantity"] != many:
        change = {"dish_id": lines[0]["dish_id"], "quantity": many, "mode": "set"}
        return (await desk.hands.use("add_to_cart", change, desk.heard)).ok
    return False


def _their_call(desk: Desk, message: str) -> bool:
    """Whether the user caused this total: they named an amount, or it was above the limit before."""
    before = desk.hands.before
    named_amount = bool(before["lines"]) and bool(quantity(message) or more(message) or adds(message))
    return desk.hands.user_edit or named_amount or before["total"] > desk.heard.max_total


def _bill(desk: Desk, seen: dict, over_limit: int | None) -> dict:
    memory, before = desk.memory, desk.hands.before
    memory.waiting_for, memory.confirmation_id = "yes", seen["confirmation_id"]
    memory.over_budget = seen["over_budget"]
    limit, wait = desk.heard.max_total, desk.heard.max_eta
    late = wait if wait and seen["eta_minutes"] > wait else None
    in_cart = {line["dish_id"] for line in desk.hands.cart["lines"]}
    memory.dish_is_found(over_limit is not None, late is not None, in_cart)
    desk.emit("preview", seen)
    not_labelled = unrecorded([*desk.user.allergens, *desk.heard.avoid])
    question = phrases.ask_to_place(seen, memory.hinglish, over_limit, not_labelled, limit, late)
    if before["lines"] and before["restaurant_id"] != desk.hands.cart_restaurant:
        question = f"{phrases.new_cart(memory.hinglish)} {question}"
    return {"question": question, "fix": None}


def _refused(desk: Desk, state: Turn, why: dict) -> dict:
    """A rule stops this cart. The model hears why and may change it; without a model the user does."""
    memory, tries = desk.memory, state.get("tries", 0) + 1
    memory.waiting_for, memory.confirmation_id = "nothing", None
    if desk.model is not None and tries <= 2:
        return {"fix": why["message"], "tries": tries}
    if why["error"] == "OVER_LIMIT":
        total, limit = desk.hands.cart["total"], desk.heard.max_total
        return {"question": phrases.costs_more(total, limit, memory.hinglish)}
    return {"question": phrases.for_people(why["message"])}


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


async def answer(desk: Desk, message: str, pick: str | None = None) -> str:
    """Run the graph and return the full reply. Events go out through `desk.emit` as they happen."""
    at_home = re.compile(rf"\bi(?:'m| am)(?: \w+)? in {desk.user.city}\b", re.IGNORECASE)  # says nothing new
    message, hinglish = tidy(at_home.sub("", message)), desk.memory.hinglish
    turn: Turn = {"message": message, "pick": pick}
    result = await GRAPH.ainvoke(turn, context=desk, config={"recursion_limit": 20})
    say = (result.get("say") or "").strip()
    if desk.model is not None:
        say = _checked(desk, say, message)
    if desk.memory.waiting_for in ("yes", "second_yes"):
        say = _above_the_bill(desk, say)
    desk.said = say
    parts = [part for part in (result.get("note"), say, result.get("question")) if part]
    if len(parts) > 1 and all(part.startswith(phrases.CART_NOW) for part in parts[:2]):
        parts = parts[1:]  # "make it two and add a vada": the cart after both
    reply = " ".join(dict.fromkeys(parts)) or phrases.help_text(hinglish)  # nothing twice
    if desk.memory.on_screen and (
        nobody_labels := unrecorded(listen(message).avoid)
    ):  # a bill says so itself
        reply = f"{reply} {phrases.only_by_name(nobody_labels, hinglish)}"
    before = desk.hands.before["lines"]
    if before and before != desk.hands.cart["lines"] and not desk.hands.order_seen:
        desk.memory.before = before  # for "undo"
    if desk.hands.last_message:  # it searched
        desk.memory.refused = "for this user's safety" in desk.hands.last_message
    if desk.hands.calls > 1:  # more than the look at the cart, so it is about something new
        desk.memory.on_its_way = desk.hands.order_seen and "cancelled" not in reply
    desk.emit("replace", {"text": reply})
    return reply


def _checked(desk: Desk, say: str, message: str) -> str:
    """What the model wrote, or plain facts instead when no tool result supports it."""
    hands, hinglish = desk.hands, desk.memory.hinglish
    written = [message, *(text for who, text in desk.history if who == "user")]
    facts = hands.facts | amounts_in(written) | {SECOND_YES_ABOVE, desk.user.default_budget or 0}
    in_cart = {base_name(line["name"]) for line in hands.cart["lines"]}
    known = without_unknowns(in_latin(say))
    say = known or (ONLY_THE_MENU.say("", hinglish) if say and choices.ASKS.search(message.lower()) else "")
    made_up = (
        not is_supported(say, facts, hands.order_seen)
        or (claims_removal(say) and not _something_left(hands))
        or (desk.edits and not dishes_claimed(say, hands.dishes_seen) <= in_cart)
        or (desk.edits and len(hands.cart["lines"]) == 1 and says_two(say))
        or (len(hands.cart["lines"]) == 1 and miscounts(say, hands.cart["lines"][0]["quantity"]))
        or (not desk.edits and claims_to_add(say) and not names_a_dish(say, in_cart))
        or (desk.edits and names_another_place(say, hands.cart.get("restaurant_name"), hands.places_seen))
    )
    if made_up and desk.memory.on_screen:
        return phrases.choices(len(desk.memory.on_screen), hinglish)
    if made_up:
        return phrases.cart_now(hands.cart, hinglish)
    if desk.memory.on_screen:
        why = phrases.reason(desk.why_not)
        if why and (phrases.nearest_told(why) or not says_why_not(say)):
            # "These are great too!", it once wrote, without a word about the peanut chikki
            return phrases.offer(why, hinglish)
        return say or phrases.choices(len(desk.memory.on_screen), hinglish)
    return say


def _something_left(hands: Hands) -> bool:
    """Whether this message took anything out of the cart."""
    now = {line["dish_id"]: line["quantity"] for line in hands.cart["lines"]}
    return any(now.get(line["dish_id"], 0) < line["quantity"] for line in hands.before["lines"])


def _above_the_bill(desk: Desk, say: str) -> str:
    """The bill says the time, the budget and what to answer, so the sentence above it should not."""
    say, why = without_times(without_questions(say)), phrases.reason(desk.why_not)
    if (
        why and not desk.edits and not says_why_not(say)
    ):  # "do you have sushi?" once got the bill, and no answer
        say = why
    if desk.memory.over_budget:
        say = without_budget_claims(say)
    if desk.edits and not names_a_dish(say, [line["name"] for line in desk.hands.cart["lines"]]):
        # "Good choice!" of what?
        now = phrases.cart_now(desk.hands.cart, desk.memory.hinglish)
        # nor "It has a top 4.9 rating" after "I took Fish Fry out of your cart"
        say = f"{now} {say}" if re.match(r"(?:It|This|They)\b", say) else f"{say} {now}".strip()
    return say
