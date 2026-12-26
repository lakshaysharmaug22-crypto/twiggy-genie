"""Genie without a model: plain rules that choose dishes with the same tools.

It takes over when no model answers, so the site keeps taking orders. It understands less than a model does and says so,
and it can never break a rule, because the rules are in the tools. It also plans every meal for a group: a plate for
each person inside one budget is arithmetic, and a small model gets that wrong.
"""

import math
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import asdict, replace
from itertools import product

from app.genie import phrases
from app.genie.amounts import (
    Party,
    all_different,
    each_their_own,
    how_many_for,
    is_number,
    joined,
    one_of_two,
    party,
    people,
    quantity,
    some_of_them,
    theirs_first,
)
from app.genie.choices import best_by
from app.genie.claims import without_questions
from app.genie.desk import Desk
from app.genie.edits import (
    REMOVE,
    THEIR_PLATE,
    WHOSE,
    amounts,
    change_amounts,
    line_meant,
    understood,
    without_people,
)
from app.genie.foods import DIET_WORDS, NOT_HERE, dishes_named, food_words, is_a_place, not_wanted
from app.genie.questions import Scene, asked_about, something_else
from app.genie.tools import Outcome, different_dishes
from app.genie.words import (
    Heard,
    adds,
    asks_about_it,
    clauses,
    cuisine_named,
    eat_differently,
    i_am_veg,
    is_meat,
    is_vague,
    listen,
    one_for_them,
    ordinal,
    points_back,
    says_go,
    without_rules,
)
from app.rules.food import Diet, problems, stricter
from app.rules.limits import MAX_QUANTITY
from app.services.catalog import CUISINE_WORDS, FILLER, MEAT, SIZES, base_name, closest_spelling, split_words

_SWAP = re.compile(
    r"\b(?:swap|replace|change|badal do|badlo)\b(?:\s+(?:the|my))?\s*(.*?)\s*\b(?:for|with|to|se)\b\s*(.*)"
)
_MAKE_IT = re.compile(  # "make it mutton", "mutton is better", "I'd prefer mutton"
    r"\bmake (?:it|that|this) (?:an? |the )?(.+)|^(.+) instead\b|"
    r"^(?:(?:i think|maybe|no|hmm+|actually|ok(?:ay)?)\W+)*(?:the )?([a-z ]+?) (?:is|are|was|would be|will be|sounds?|looks?|seems?) (?:a lot |much |even )?(?:better|right)\b|"
    r"\bi(?:'d| would)? (?:prefer|rather have) (?:the |an? )?(.+)"
)
_KIND_ONE = re.compile(  # "egg one?", "the veg wala", "veg then"
    r"^\W*(?:(?:ok|okay|and|then|the|an?|no|maybe|hmm+)\W+)*(?:(?:any|some)thing (?:with|in) (?=.*\b(?:then|instead)\b))?"
    r"(veg|egg|chicken|mutton|paneer|prawn|fish|jain)(?: (?:one|wal[aei]))?\W*(?:then|please|instead)?\W*$"
)
_NO_RATHER = re.compile(  # "actually no, chicken", "too pricey, what about fish"
    r"^\W*(?:(?:it's|that's|this is|way|a bit|bit|hmm+|ok|no)\W+)*too (?:pricey|expensive|costly|spicy|slow|heavy|much|oily)\W+(.+)$|"
    r"^\W*(?:(?:hmm+|ok|no|or|and|so|then)\W+)*(?:what|how) about (.+)$|"
    r"^(?:(?:lol|ha(?:ha)+|hmm+|oh|arre|yaar|ugh|eww?|no|sorry)\W+)*(?:actually|no|nahi|wait|i (?:said|meant?|asked for))\b\W*(?:no\b\W*)?(.+)$"
)
_SHOW = re.compile(
    r"\b(?:top|best) (?:\d|two|three|five)\b|\b(?:rate|rank) (?:your|the|these|some)\b|"
    r"\b(?:show|dikhao|list|options|choices|ideas|menu|compare|closest|similar|difference|popular|famous|special dishes|what(?:'s| is) good|what else|restaurants|what does [a-z0-9 ]+ have|which (?:[a-z]+ ){0,2}(?:restaurants?|places?|dish(?:es)?)|"
    r"what (?:else )?(?:do (?:they|you)|can i)|do (?:you|they) (?:have|sell|serve)|available|milega|milta hai|(?:toh|aur|kya) kya hai)\b"
)
_ANOTHER = re.compile(
    r"\b(?:something|anything) (?:else|different)\b|\bkuch aur\b|\b(?:koi (?:aur|dusr[aei]|doosr[aei])|(?:dusr|doosr)[aei] wal[aei])\b|\bnot (?:this|that)(?: one)?\b|^\W*(?:(?:no|nah|nope)\W+)?not it\b|"
    r"\b(?:don'?t|do not) (?:like|want) (?:this|that|it|these|them|any)\b|"
    r"\bwhat else (?:can|could|should) (?:i|we)\b"
)
_THEY_WANT = re.compile(
    r"\b(?:s?he|my [a-z]+) (?:now |actually )?(?:wants?|prefers?|(?:would|'d) (?:like|prefer|rather have)) (.+)$"
)
_WHY = re.compile(r"\bwhy\b|\bkyu?n\b")
_EITHER = re.compile(r"\b(?:or|ya|diff(?:erence)?|vs|versus|otherwise)\b|\bif\b.*\bthen\b")
# Something to eat is wanted, and no dish is named: then the best dish that fits is an answer.
_ANYTHING = re.compile(
    r"\b(?:something|anything|some|kuch|food|khana|eat|hungry|bhook\w*|meal|lunch|dinner|breakfast|snacks?|surprise|"
    r"choose|decide|pick|recommend|suggest|order|craving|delicious|tasty|feed|near(?:by| me)|closest|whatever|quick|try|side)\b"
)
# "Something milder": what the new dish must be, next to the one it replaces.
_CHEAPER = "cheaper"
_WISHES: list[tuple[str, re.Pattern, Callable[[dict, dict], bool]]] = [
    (
        "milder",
        re.compile(
            r"\b(?:less (?:spic[ey]|chill[iy]|mirch|masaled?ar)|(?:no|zero|without(?: any)?) (?:spice|mirch)|milder|mild (?:version|one)|kam teekha|kam tikha|(?:not (?:so |too )?|too )spicy)\b"
        ),
        lambda new, old: new["spice_level"] < old["spice_level"],
    ),
    (
        "spicier",
        re.compile(
            r"\b(?:spicier|more spicy|(?:aur|zyada) (?:teekha|tikha)|make (?:mine|hers|his|theirs) (?:very |extra )?(?:spicy|hot))\b"
        ),
        lambda new, old: new["spice_level"] > old["spice_level"],
    ),
    (
        _CHEAPER,
        re.compile(
            r"\b(?:cheaper|cheapest|(?:less|low|lower|lesser) (?:rupees?|rs|price|cost|money|rate)|kam (?:paise|paisa|daam|rate|price)|(?<!most )(?:expensive|costly|pricey)|sast[aei]|too much money|too much\W*$|meh[ae]?ng[aie]|"
            r"affordable|(?:budget|pocket)[- ]friendly|on a (?:tight )?budget)\b"
        ),
        lambda new, old: new["price"] < old["unit_price"],
    ),
]
_ORDER_BY = {
    "price": re.compile(
        r"\b(?:cheap|cheapest|lowest price|(?:least|minimum) i (?:can|could) (?:spend|pay)|sast[aei]|affordable|(?:budget|pocket)[- ]friendly|on a (?:tight )?budget)\b"
    ),
    "eta": re.compile(r"\b(?:fastest|quick(?:est)?|asap|jaldi|hurry|rush|near(?:est|by| me)|closest)\b"),
    "rating": re.compile(
        r"\b(?:top|best|better|highest|higher) rat(?:ed|ing)\b|\bbetter one\b|\bbest (?:one|thing|dish|food)\b|\bmost popular\b|"
        r"\bsabse (?:acc?h?ha|acc?h?hi|badhiya|best|top)\b"
    ),
}


# ------------------------------------------------------------ what a message asks for


def changes_asked_for(message: str, lines: list) -> int:
    """At least how many changes of the cart a message needs: 'a dosa and 2 naans' -> 2."""
    dishes = 1 if _EITHER.search(message.lower()) else len(dishes_named(message))
    dishes = max(dishes, 2 if eat_differently(message) else 1)
    return max(dishes, len(clauses(message)) if lines else 1)


def wants_other_dish(text: str) -> bool:
    """ "Swap it", "something milder": the answer is on the menu of the restaurant that is in the cart."""
    swaps = (_ANOTHER, _SWAP, _MAKE_IT, _NO_RATHER, _KIND_ONE)
    return bool(_wishes(text)) or any(pattern.search(text) for pattern in swaps)


def wants_food(text: str) -> bool:
    return bool(_ANYTHING.search(text) or sort_by(text)) or listen(text) != Heard()


def sort_by(text: str) -> str | None:
    """None for "the best rated place near me" too: the usual order looks at both."""
    asked = [name for name, words in _ORDER_BY.items() if words.search(text)]
    return asked[0] if len(asked) == 1 else None


def new_dish(message: str) -> list[str]:
    """The food that a message wants: in "change the rice to dal makhani" only the dal makhani."""
    swap = _SWAP.search(message.lower())
    return (food_words(swap[2]) if swap else []) or food_words(message)


def _wishes(text: str) -> list[str]:
    return [wish for wish, pattern, _ in _WISHES if pattern.search(text)]


def cheaper(message: str) -> bool:
    return _CHEAPER in _wishes(message.lower())


def wish_not_met(message: str, new: dict, old: dict) -> str | None:
    """'cheaper' when someone asked for something cheaper than `old` and `new` is not."""
    return next(
        (w for w, pattern, fits in _WISHES if pattern.search(message.lower()) and not fits(new, old)), None
    )


_GUESTS = re.compile(  # "3 friends are coming over, dinner for all of us"
    r"\b(?:are|is) (?:coming|visiting|joining|staying)(?: over)?\b|\bfor (?:all|the rest) of us\b|\bwe have (?:guests|company)\b|\bkids\b"
)


def group(message: str) -> Party | None:
    """'1000 rupees for the 4 of us, one is jain' -> a meal to plan. None for one or two people who eat the same, and
    when it says more about the food than that, because then somebody has to choose."""
    if everybody := party(message) or two_diets(message):
        return everybody
    many = people(message) or 0
    rest = _GUESTS.sub(" ", without_people(without_rules(message.lower())))
    says_more = food_words(message) or not is_vague(rest)
    return Party(many, {}) if many > 2 and not says_more else None


def two_diets(message: str) -> Party | None:
    """ "I'm vegetarian, my husband eats meat". When two people name a dish, `_order` finds one for the other."""
    many = max(people(message) or 2, 2)
    if not (eat_differently(message) or one_of_two(message)) or (many == 2 and food_words(message)):
        return None
    return Party(many, {_the_diet(message): 1})


def _the_diet(message: str) -> Diet:
    return "jain" if "jain" in split_words(message) else "veg"


# ------------------------------------------------------------ one message


_A_MEAL = re.compile(r"\b(?:dinner|lunch|breakfast|snacks?|meal|food|party) for\b")
_THEY_LIKE = re.compile(
    r"\b(?:they|the kids|everyone|everybody) (?:all |would |do )?(?:likes?|loves?|prefers?|wants?)\b"
)
_ALL_EAT = re.compile(
    r"\b(?:every(?:one|body)|all of (?:us|them)|(?:we|they) all|sab)(?: of us)? (?:eats?|wants?|likes?|kha\w+)\b"
)


def meal_for(desk: Desk, message: str) -> Party | None:
    """The people to plan a meal for. With one on the bill, "two more joined" counts from there."""
    table, plates = desk.memory.table, sum(line["quantity"] for line in desk.hands.cart["lines"])
    if table and plates == table["people"]:
        if _ALL_EAT.search(message.lower()) and any(map(is_meat, food_words(message))):
            return Party(plates, {})  # "actually everyone eats chicken"
        if _THEY_LIKE.search(message.lower()) and food_words(message):
            return Party(**table)  # ten kids, and "they like sweet things"
        again = not food_words(message) and _costs_too_much(
            desk, message
        )  # "under 1500", for the nine of them
        return joined(message, Party(**table)) or (Party(**table) if again else None)
    if plates and not _A_MEAL.search(message.lower()):
        return party(message, plates) or two_diets(message)
    # "6 people", and then "two of them are vegetarian"
    return group(message) or (party(message, desk.memory.many) if (desk.memory.many or 0) > 1 else None)


def _only_a_limit(message: str) -> bool:
    """ "My budget is 1500", "keep it under 600": and nothing else."""
    rest = re.sub(r"\b(?:make|keep|it|within|sure|total)\b", " ", without_rules(message.lower()))
    return listen(message) != Heard() and is_vague(rest) and "?" not in message


def _costs_too_much(desk: Desk, message: str) -> bool:
    """Whether the bill is above a limit in this message."""
    said, cart = listen(message), desk.hands.cart
    dearest = max(line["unit_price"] for line in cart["lines"])
    return cart["total"] > (said.max_total or math.inf) or dearest > (said.max_price or math.inf)


def in_code(desk: Desk, message: str) -> bool:
    """What needs no model: a meal for a group, one dish for each of two people, and "change the rice to dal makhani",
    which names both dishes. A model once left the rice there and took the paneer."""
    if meal_for(desk, message) or eat_differently(message):
        return True
    if not desk.hands.cart["lines"] and each_their_own(message) and len(dishes_named(message)) == 2:
        return True  # "she wants noodles i want chicken". A model looked for a noodle chicken
    if desk.hands.cart["lines"] and one_for_them(message) and not food_words(message):
        return True
    foods, lines = dishes_named(message), desk.hands.cart["lines"]
    if not lines and (kinds_of(message) or (foods and how_many_for(message))):
        return True  # "three different snacks", "how many idlis can I get for 500?": the rest is arithmetic
    if not lines and len(foods) > 1 and any(set(split_words(food)) & NOT_HERE for food, _ in foods):
        return True  # "butter chicken and naan": the butter chicken, and that nobody has naan
    if (
        lines
        and _only_a_limit(message)
        and _still_fits(desk)
        and (desk.memory.table or not desk.may_cost_more)
    ):
        return True  # "budget is 1500", and the bill is 644
    if len(foods) == 1 and desk.says_which(foods[0][0]) and understood(message) and not adds(message):
        return True  # "paneer", and then "kadai paneer"
    genies_pick = len(lines) == 1 and not foods and not desk.asked_for(lines[0]["name"])
    says_how = sort_by(message.lower()) == "rating" or "milder" in _wishes(message.lower())
    if genies_pick and says_how and understood(message) and "?" not in message:
        return (
            True  # "the best rated one", "no spice at all". A model once named one and left the other there
        )
    text, table = message.lower(), desk.memory.table or {}
    one_plate = WHOSE.search(text) or THEIR_PLATE.search(text)
    if (
        table.get("diets")
        and one_plate
        and (_SWAP.search(text) or {"milder", "spicier"} & set(_wishes(text)))
    ):
        return True  # "swap mine", at a table with a Jain. A model once gave that plate chicken
    marked = re.search(r"\b(?:one|wal[aei]|then|instead)\b", message.lower())
    if marked and _KIND_ONE.search(message.lower()) and len(desk.hands.cart["lines"]) == 1:
        return True  # "the egg one" once came next to the mutton biryani
    swap = _SWAP.search(message.lower())
    if swap and food_words(swap[2]) and some_of_them(message) and len(desk.hands.cart["lines"]) == 1:
        return True  # "make one of them mysore". A model said that it had, and there were three dosas
    return bool(
        swap and food_words(swap[2]) and any(map(desk.on_bill, food_words(swap[1]))) and understood(message)
    )


async def plan(desk: Desk, message: str, gone: list[str]) -> str:
    """Do what the message asks with the tools, and return what to say about it.

    `gone` names dishes that just had to leave the cart, because of a rule heard in this message.
    """
    if gone and desk.memory.table:  # "all veg actually", for four people: a new meal for the four
        return await _serve(desk, Party(desk.memory.table["people"], {}), "")
    if gone:
        return await _replace_lost(desk, message, base_name(gone[0]))
    if everybody := meal_for(desk, message):
        return await _serve(desk, everybody, message)
    # "Add a vada and swap the dosa" is two edits. With an empty cart it is one order, looked up together.
    parts = clauses(message) if desk.hands.cart["lines"] else [message.lower()]
    said, lost = [await _do(desk, part) for part in parts], phrases.lost(desk.memory.hinglish)
    if desk.hands.cart_changed:  # "no wait, make it a mysore one": the part that was understood is the answer
        return " ".join(sentence for sentence in dict.fromkeys(said) if sentence != lost)
    return " ".join(dict.fromkeys(said))


async def _do(desk: Desk, text: str) -> str:
    lines, offered = desk.hands.cart["lines"], desk.memory.offered
    many = quantity(text) or (None if lines else desk.memory.many)  # "for two" may have been said before
    if lines:
        if (changes := amounts(text, lines)) is not None:
            return await change_amounts(desk, changes)
        if _only_a_size(text) and (said := await _edit(desk, text)):
            return said
        another = (_ANOTHER.search(text) or _SHOW.search(text)) and listen(text) == Heard()
        if another and not food_words(text) and not _wishes(text) and not some_of_them(text):
            return await something_else(desk, Scene(text, lines, offered))
        if asks_about_it(text) and not _wishes(text) and Scene(text, lines, offered).about_cart:
            return phrases.labels(lines)
        if said := await _edit(desk, text):
            return said
    elif offered and many and points_back(text):
        return await _add(desk, offered[0], many)
    elif offered and _wishes(text) and not food_words(text):
        return await _other_cards(desk, text)
    if (_SHOW.search(text) or (asks_about_it(text) and food_words(text))) and not _wishes(text):
        return await _show_choices(desk, " ".join(food_words(text)))  # also for "is idli ok for me?"
    if cards := asked_about(Scene(text, lines, offered)):  # "tell me about the first one"
        return phrases.labels(cards)
    return await _order(desk, text, many)


# ------------------------------------------------------------ changing the cart


async def _edit(desk: Desk, text: str) -> str | None:
    """Swap one dish for another. None when the message is about something else."""
    swap, new, rather = _SWAP.search(text), _MAKE_IT.search(text), _NO_RATHER.search(text)
    lines, foods = desk.hands.cart["lines"], food_words(text)
    if size := _only_a_size(text):  # "make it large"
        if size in split_words(lines[-1]["name"]):
            return phrases.fits_already(lines, desk.memory.hinglish)
        return await _swap(desk, "", f"{size} {base_name(lines[-1]['name'])}", text)
    if swap and not is_number(swap[2]):
        return await _swap(desk, swap[1], swap[2], text)
    theirs = _THEY_WANT.search(text) if len(lines) == 2 else None  # "she changed her mind, she wants bhel"
    if theirs and food_words(theirs[1]) and desk.each_has_their_own():
        return await _swap(desk, "hers", theirs[1], text)
    kinds = dishes_named(text)
    splits_it = new and len(lines) == 1 and len(kinds) > 1 and all(many for _, many in kinds)
    if splits_it and (said := await _some_of_each(desk, kinds)):
        return said
    if new and food_words(better := next(filter(None, new.groups()))) and not desk.on_bill(better):
        return await _swap(desk, "", better, text)
    if (kind := _KIND_ONE.search(text)) and len(lines) == 1:
        # of the same dish: an egg biryani, after a chicken biryani. "Fish", after a prawn curry, may be a fish fry
        dish = [w for w in split_words(base_name(lines[0]["name"])) if w not in MEAT | DIET_WORDS]
        said, shown = "", desk.memory.offered
        for wanted in dict.fromkeys([f"{kind[1]} {dish[-1] if dish else ''}".strip(), kind[1]]):
            said = await _swap(desk, "", wanted, text)
            if desk.hands.cart_changed or desk.memory.offered is not shown:
                break
        return said
    if _wishes(text) and all(map(desk.on_bill, foods)):  # "too expensive", "the crab is too expensive"
        whose = WHOSE.search(text)  # "something cheaper for me"
        old = " ".join(foods) or (whose[0] if whose else "")
        return await _swap(desk, old, "" if foods else text, text)
    rather = rather and not any(map(desk.on_bill, foods))  # "I mean idli and dosa both"
    if (rather or _ANOTHER.search(text)) and foods and not adds(text):
        return await _swap(desk, "", " ".join(foods), text)  # "not that one, another paneer"
    gone = [food for food in food_words(text) if REMOVE.search(text) and not line_meant(food, lines)]
    return phrases.not_in_cart(gone[0], desk.hands.cart, desk.memory.hinglish) if gone else None


async def _some_of_each(desk: Desk, kinds: list[tuple[str, int]]) -> str | None:
    """ "Make it 2 chicken 2 mutton", with four chicken biryanis on the bill. None when their menu has no such dish."""
    [line] = desk.hands.cart["lines"]
    same = split_words(base_name(line["name"]))[-1]  # biryani
    menu = await desk.hands.use("get_menu", {"restaurant_id": desk.hands.cart_restaurant}, desk.heard)
    plates = []
    for food, many in kinds:
        words = set(split_words(food))
        there = [d for d in menu.data["dishes"] if d["can_order"] and words <= set(split_words(d["name"]))]
        there = [dish for dish in there if same in split_words(dish["name"])] or there
        if not there:
            return None
        plates.append((max(there, key=lambda d: (d["dish_id"] == line["dish_id"], d["rating"])), many))
    return await _fill_cart(desk, plates) or phrases.cart_now(desk.hands.cart, desk.memory.hinglish)


async def _swap(desk: Desk, old: str, new: str, text: str) -> str:
    """'Swap the paneer for something less spicy': find the line, then the best other dish on the same menu."""
    hinglish, less = desk.memory.hinglish, cheaper(text)
    line = line_meant(old, desk.hands.cart["lines"])
    whose, table = WHOSE.search(old or text), desk.memory.table or {}
    theirs = THEIR_PLATE.search(f"the {old}")
    if (whose or theirs) and table.get("diets") and len(desk.hands.cart["lines"]) > 1:
        # "one of us is jain", and then "swap mine for chicken": the plate of the Jain is the first one
        line = desk.hands.cart["lines"][0 if theirs or not whose[1] else 1]
    lines, hers = desk.hands.cart["lines"], re.search(r"\b(?:s?he|him|her)\b", text)
    if hers and not food_words(old) and len(lines) == 2 and desk.each_has_their_own():
        line = lines[1]  # "butter chicken for me and dal for my wife", and then "she'd like it less spicy"
    elif (
        "milder" in _wishes(text) and not food_words(old) and not WHOSE.search(text) and ordinal(old) is None
    ):
        line = max(desk.hands.cart["lines"], key=lambda line: line["spice_level"])
    if line is None:
        return phrases.not_in_cart(food_words(old)[0], desk.hands.cart, hinglish)
    wanted = " ".join(food_words(new))
    if whose and wanted and set(split_words(wanted)) <= set(split_words(line["name"])):
        return phrases.fits_already([line], hinglish)  # "swap mine for chicken", and it is chicken
    heard = _for_this_plate(desk, line, wanted)
    menu = await desk.hands.use("get_menu", {"restaurant_id": desk.hands.cart_restaurant}, heard)
    on_bill = {base_name(other["name"]) for other in desk.hands.cart["lines"] if other is not line}
    dishes = [dish for dish in menu.data["dishes"] if base_name(dish["name"]) not in on_bill]
    choices = _instead_of(line, dishes, wanted, text)
    if not wanted and desk.asked_for(line["name"]):
        # "paneer", and then "less spicy": still paneer, if they have a milder one
        choices = [dish for dish in choices if desk.asked_for(dish["name"])] or choices
    if not wanted and (meat := MEAT & set(split_words(line["name"]))) and desk.asked_for(" ".join(meat)):
        # "the mutton one, less spicy" is no paneer
        choices = [dish for dish in choices if meat <= set(split_words(dish["name"]))]
        wanted = "" if choices else f"{' '.join(_wishes(text))} {' '.join(meat)}"
    wait, least, most = desk.heard.max_eta or math.inf, desk.heard.min_spice or 0, desk.heard.max_spice
    choices = [dish for dish in choices if dish["eta_minutes"] <= wait] or choices
    if {"milder", "spicier"} & set(_wishes(text)):  # "no spice at all" is not just one less
        choices = [d for d in choices if least <= d["spice_level"] <= (5 if most is None else most)]
    same = desk.on_bill(wanted) if wanted else None
    if not choices and same and same is not line:  # "swap the paneer one for another veg biryani"
        plates = same["quantity"] + line["quantity"]
        return await change_amounts(desk, [(line, 0), (same, plates)])
    if choices:
        best = _closest_to(line, choices, less)
        change = {
            "dish_id": best["dish_id"],
            "quantity": quantity(new) or line["quantity"],
            "mode": "set",
            "replace_dish_id": line["dish_id"],
        }
        outcome = await exchange(desk, change, text)
        if not outcome.ok:
            return phrases.for_people(outcome.data["message"])
        if len(outcome.data["lines"]) > 1:
            return phrases.cart_now(outcome.data, hinglish)
        return phrases.swapped(line, best, hinglish)
    sorry = phrases.nothing_to_swap(line, menu.data["restaurant"]["name"], wanted, less, hinglish)
    some = (some_of_them(text) or 0) < line["quantity"] > 1 and some_of_them(text)  # "one plate with dal"
    if (less and len(desk.hands.cart["lines"]) > 1) or some:
        return sorry  # one from another restaurant would throw the other dishes out
    if wanted:
        said = await _offer_elsewhere(desk, heard, [{"query": wanted}], line, sorry)
        if said == sorry and set(split_words(wanted)) <= CUISINE_WORDS.keys():
            # "too heavy, something lighter", in a city without a healthy restaurant: another dish at least
            return await something_else(desk, Scene(text, desk.hands.cart["lines"], []))
        return said
    want = {"max_price": line["unit_price"] - 1, "sort_by": "price"}
    same_kind = want | {"cuisine": menu.data["restaurant"]["cuisine"]}  # a cheaper dessert is a dessert
    # nothing without spice at the biryani place either: the search knows how mild it has to be
    other = [{"query": ""}] if "milder" in _wishes(text) and desk.heard.max_spice is not None else []
    return await _offer_elsewhere(desk, heard, [same_kind, want] if less else other, line, sorry)


async def exchange(desk: Desk, change: dict, message: str) -> Outcome:
    """Swap a dish for another, or only some plates of it: "swap one of them for something mild"."""
    old, some = desk.line(change["replace_dish_id"]), some_of_them(message)
    heard = _for_this_plate(desk, old, " ".join(new_dish(message))) if old else desk.heard
    if not old or not some or some >= old["quantity"]:
        there = desk.line(change["dish_id"])
        if (
            old and there and there is not old
        ):  # one more of what the others have. It once left one plate for three
            change = change | {"quantity": there["quantity"] + old["quantity"]}
        return await desk.hands.use("add_to_cart", change, heard)
    rest = {"dish_id": old["dish_id"], "quantity": old["quantity"] - some, "mode": "set"}
    new = await desk.hands.use("add_to_cart", {"dish_id": change["dish_id"], "quantity": some}, heard)
    return await desk.hands.use("add_to_cart", rest, desk.heard) if new.ok else new


def _only_a_size(text: str) -> str | None:
    """'do you have a large one?' -> 'large'. None when a dish is named as well."""
    return next((word for word in split_words(text) if word in SIZES and not food_words(text)), None)


def _for_this_plate(desk: Desk, line: dict, wanted: str) -> Heard:
    """What the dish that takes its place has to meet. The plate of the one who is vegetarian stays vegetarian."""
    diets = (desk.memory.table or {}).get("diets", {})
    for diet in ("jain", "veg"):
        if diet in diets and not problems(line, diet, []) and not is_meat(wanted):
            return replace(desk.heard, diet=stricter(diet, desk.heard.diet))
    return desk.heard


def _instead_of(line: dict, menu: list[dict], wanted: str, text: str) -> list[dict]:
    """The dishes that may take its place. Something cheaper or milder may also be another portion of the same."""
    size, name = _only_a_size(text), base_name(line["name"])
    same_is_fine = _wishes(text) or SIZES & set(split_words(wanted))
    choices = [
        dish
        for dish in menu
        if dish["can_order"]
        and dish["dish_id"] != line["dish_id"]
        and (same_is_fine or base_name(dish["name"]) != name)
        and (not size or base_name(dish["name"]) == name)
        and not wish_not_met(text, dish, line)
    ]
    on_menu = {word for dish in choices for word in split_words(dish["name"])}
    words = set(closest_spelling(split_words(wanted), on_menu))
    return [dish for dish in choices if words <= set(split_words(dish["name"]))]


def _closest_to(line: dict, choices: list[dict], cheapest: bool) -> dict:
    """The cheapest one of the same kind, or else the best one that costs no more."""
    if cheapest:
        same = set(split_words(base_name(line["name"])))
        return max(choices, key=lambda d: (len(same & set(split_words(base_name(d["name"])))), -d["price"]))
    if no_dearer := [d for d in choices if d["price"] <= line["unit_price"]]:
        return max(no_dearer, key=lambda d: d["rating"])
    return min(choices, key=lambda d: d["price"])


async def _offer_elsewhere(desk: Desk, heard: Heard, wants: list[dict], line: dict, sorry: str) -> str:
    """No paneer at the dosa place: show who has some. Another restaurant means a new cart, so the user picks."""
    for want in wants:
        found = (await desk.hands.use("search_restaurants", want, heard)).data
        options = different_dishes(found["restaurants"], 4) if found["exact_match"] else []
        if "max_price" not in want and not SIZES & set(split_words(want["query"])):
            # "another one with paneer" is not the same dish from somewhere else
            options = [dish for dish in options if base_name(dish["name"]) != base_name(line["name"])]
        if options:
            desk.offer(options[:3], line["dish_id"])
            return phrases.elsewhere(sorry, desk.memory.hinglish)
    return sorry


# ------------------------------------------------------------ finding dishes

FOOD_FOR = {"breakfast": "south indian", "snack": "street food"}


async def _show_choices(desk: Desk, foods: str) -> str:
    found = (await desk.hands.use("search_restaurants", {"query": foods or None}, desk.heard)).data
    if not found["exact_match"] or not found["restaurants"]:
        return await _offer(desk, found, phrases.reason(found["message"]), 1)
    options = different_dishes(found["restaurants"])
    desk.offer(options)
    return phrases.choices(len(options), desk.memory.hinglish)


async def _order(desk: Desk, text: str, many: int | None) -> str:
    named = dishes_named(text)[:4]
    if not desk.hands.cart["lines"] and len(named) == 1 and (limit := how_many_for(text)):
        return await _as_many_as_fit(desk, named[0][0], limit)
    kinds = None if desk.hands.cart["lines"] else kinds_of(text)
    if kinds and (said := await _one_of_each(desk, *kinds)):
        return said
    if kinds and named:
        said = await _get(desk, text, [(named[0][0], kinds[0])], None)
        return f"{said} {phrases.only_one_kind(desk.memory.hinglish)}" if desk.hands.cart["lines"] else said
    if not named and {"veg", "jain"} & set(split_words(text)) and (adds(text) or many or one_for_them(text)):
        named, many = [(_the_diet(text), many)], None  # "add something veg", "one veg please"
        if desk.hands.cart["lines"] and one_for_them(text):
            return await _find_and_add(desk, {"query": named[0][0], "limit": 20}, 1, True, None)
    if named:
        if eat_differently(text):  # "he's vegetarian, I want chicken": one of each
            named, many = [(food, amount or 1) for food, amount in named], None
            if sum(amount for _, amount in named) <= 2:
                desk.memory.table = asdict(Party(2, {_the_diet(text): 1}))
            if all(is_meat(food) for food, _ in named):  # and no "paneer for him"
                # The first dish is for the one who writes, so "something cheaper for me" is about that one
                named.insert(0 if i_am_veg(text) else len(named), (_the_diet(text), 1))
        return await _get(desk, text, named, many)
    if unwanted := not_wanted(text):
        return await _anything_but(desk, unwanted, many or 1)
    if not wants_food(text) and not quantity(text):
        if _WHY.search(text) and desk.memory.offered and desk.history:  # the reason was in the last reply
            return without_questions(desk.history[-1][1])
        if desk.hands.cart["lines"] and is_vague(text):  # "great choice", "hmm okay": the bill once more
            desk.hands.cart_changed = True
            return ""
        if desk.hands.cart["lines"] or desk.memory.offered:
            return phrases.lost(desk.memory.hinglish)
        found = (await desk.hands.use("search_restaurants", {}, desk.heard)).data  # no dead end
        desk.offer(different_dishes(found["restaurants"]) if found["exact_match"] else [])
        return f"{phrases.lost(desk.memory.hinglish)} {phrases.or_one_of_these(desk.memory.hinglish)}"
    if desk.hands.cart["lines"] and not adds(text):
        return await _refine(desk, text)
    return await _get(desk, text, [("", None)], many)


async def _get(desk: Desk, text: str, named: list[tuple[str, int | None]], many: int | None) -> str:
    """The dishes that a message names, or the best one that fits when it names none."""
    if (len(named) == 1 or all(amount is None for _, amount in named)) and not each_their_own(text):
        named = [(food, many or amount) for food, amount in named]  # "for four people" is about every dish
    if len(named) == 2 and each_their_own(text) and theirs_first(text):
        named = named[
            ::-1
        ]  # mine is always the first line, so that "she wants bhel instead" changes the other one
    if len(named) > 1 and _EITHER.search(text):
        return await _show_each(desk, [food for food, _ in named], text)
    if len(named) > 1 and not desk.hands.cart["lines"]:
        return await _order_together(desk, named)
    return await _one_by_one(desk, text, named)


async def _one_by_one(desk: Desk, text: str, named: list[tuple[str, int | None]]) -> str:
    """Each dish into the cart: next to what is there, or in its place."""
    lines, more = desk.hands.cart["lines"], adds(text)
    if lines and len(named) == 1 and is_a_place(named[0][0]):  # "dosa", and then "from sweet corner"
        if named[0][0] in desk.hands.cart["restaurant_name"].lower():
            return phrases.same_place(desk.hands.cart["restaurant_name"], desk.memory.hinglish)
        named = [(f"{base_name(lines[-1]['name']).lower()} from {named[0][0]}", named[0][1])]
    said, keep_cart, unwanted = [], bool(lines) and more, turned_down(text)
    # When Genie chose the dish on the bill, the one that the user names now takes its place.
    genies_pick = len(lines) == 1 and not more and not desk.asked_for(lines[0]["name"])
    genies_pick = genies_pick or (not more and len(named) == 1 and desk.says_which(named[0][0]))
    for food, amount in named:
        instead_of = lines[0]["dish_id"] if genies_pick and not said else None
        same = None if more else desk.on_bill(food)
        if same and amount and same["unit_price"] * amount <= (listen(text).max_total or math.inf):
            # how many they want, and not how many more
            await change_amounts(desk, [(same, amount)])
            continue
        if same:  # "mutton under 300", with a dearer one on the bill
            instead_of = same["dish_id"]
        if not food:  # "I'm bored of paneer", and then "something else"
            unwanted = [*unwanted, *({word} for word in desk.memory.tired_of)]
        # what joins the cart has to come from its restaurant, so that has to be among those found
        wide = bool(sort_by(text) or lines or unwanted)
        want = {"query": food or None, "sort_by": sort_by(text), "limit": 20 if wide else 5}
        # six rolls on the bill, and "what if we get pav bhaji?": six of those
        plates = next((line["quantity"] for line in lines if line["dish_id"] == instead_of), 1)
        said.append(await _find_and_add(desk, want, amount or plates, keep_cart, instead_of, unwanted))
        keep_cart = True  # the second dish joins the first one's cart
    return " ".join(said) or phrases.cart_now(desk.hands.cart, desk.memory.hinglish)


async def _other_cards(desk: Desk, text: str) -> str:
    """ "Too expensive", about the dishes on screen: some that cost less than all of them."""
    spice, prices = [d["spice_level"] for d in desk.memory.offered], [d["price"] for d in desk.memory.offered]
    limits = {
        _CHEAPER: {"max_price": min(prices) - 1, "sort_by": "price"},
        "milder": {"max_spice": max(min(spice) - 1, 0)},
        "spicier": {"min_spice": min(max(spice) + 1, 5)},
    }
    want = {name: value for wish in _wishes(text) for name, value in limits[wish].items()}
    names, found = [set(split_words(d["name"])) for d in desk.memory.offered], {}
    asked = {
        word
        for who, said in desk.history
        if who == "user"
        for word in split_words(" ".join(food_words(said)))
    }
    same = " ".join(sorted(word for word in asked if all(word in name for name in names)))
    for kind in dict.fromkeys([same, ""]):  # after "chicken biryani", the less spicy ones have chicken too
        found = (await desk.hands.use("search_restaurants", want | {"query": kind or None}, desk.heard)).data
        if found["exact_match"] and found["restaurants"]:
            break
    if not found["exact_match"] or not found["restaurants"]:
        return phrases.reason(found["message"])
    options = different_dishes(found["restaurants"])
    desk.offer(options)
    return phrases.choices(len(options), desk.memory.hinglish)


async def _show_each(desk: Desk, foods: list[str], text: str) -> str:
    """ "Masala dosa or idli, which is cheaper?": the best of each, and first the one that they ask for."""
    best, said = [], []
    for food in foods:
        found = (await desk.hands.use("search_restaurants", {"query": food}, desk.heard)).data
        if found["exact_match"]:
            best += different_dishes(found["restaurants"], 1)
        else:
            said.append(phrases.reason(found["message"]))
    best.sort(key=lambda dish: -dish["rating"])
    place, field, which = best_by(text, best) or (0, "rating", max)
    desk.offer([*best[place : place + 1], *best[:place], *best[place + 1 :]])
    if len(best) > 1:
        said.append(phrases.the_best(best[place], field, which is max, desk.memory.hinglish))
    elif best:
        said.append(phrases.choices(1, desk.memory.hinglish))
    return " ".join(said)


async def _refine(desk: Desk, text: str) -> str:
    """ "Under 200", "lol no, something normal", with a dish on the bill: about that dish, never one more on top."""
    lines, hinglish = desk.hands.cart["lines"], desk.memory.hinglish
    if sort_by(text) and len(lines) == 1 and not desk.asked_for(lines[0]["name"]):
        # "the best rated one", in place of what Genie chose
        return await _get(desk, text, [("", None)], None)
    may_cost_more = desk.may_cost_more and not desk.memory.table  # "budget is 1500", and six plates for 644
    if listen(text) != Heard() and _still_fits(desk, quantity(text)) and not may_cost_more:
        return phrases.fits_already(lines, hinglish)
    if says_go(text) and not desk.may_cost_more:
        # "ok leave that, place the order" is no plain yes, so the bill once more
        desk.hands.cart_changed = True
        return ""
    says_how = listen(text) != Heard() or sort_by(text)
    if (total := listen(text).max_total) and len(lines) == 1 < lines[0]["quantity"]:
        # three plates, and "under 400 total": that is for all of them
        desk.memory.heard["max_price"] = total // lines[0]["quantity"]
    if says_how and len(lines) == 1 and desk.asked_for(name := base_name(lines[0]["name"])):
        found = (await desk.hands.use("search_restaurants", {"query": name}, desk.heard)).data
        if found["exact_match"] and found["restaurants"]:
            # "butter chicken", and then "from a place rated 4+": still butter chicken
            return await _get(desk, text, [(name.lower(), None)], quantity(text))
    found = (await desk.hands.use("search_restaurants", {"sort_by": sort_by(text)}, desk.heard)).data
    have = {base_name(line["name"]) for line in lines}
    others = [d for d in different_dishes(found["restaurants"], 6) if base_name(d["name"]) not in have]
    if not others:
        return phrases.reason(found["message"])
    desk.offer(others[:3], lines[-1]["dish_id"])
    if not found["exact_match"]:
        return phrases.offer(phrases.reason(found["message"]), hinglish)
    return phrases.choices(len(others[:3]), hinglish)


def _still_fits(desk: Desk, many: int | None = None) -> bool:
    """Whether the last dish meets everything that was said since, also `many` of it."""
    heard, cart = desk.heard, desk.hands.cart
    line, none = cart["lines"][-1], float("inf")
    total = cart["total"] + line["unit_price"] * ((many or line["quantity"]) - line["quantity"])
    return (
        line["unit_price"] <= (heard.max_price or none)
        and total <= (heard.max_total or none)
        and (cart["eta_minutes"] or 0) <= (heard.max_eta or none)
        and (heard.min_spice or 0) <= line["spice_level"]
        and line["spice_level"] <= (5 if heard.max_spice is None else heard.max_spice)
        and not heard.min_rating  # a bill does not say how a restaurant is rated
    )


async def _anything_but(desk: Desk, unwanted: str, many: int) -> str:
    lines = desk.hands.cart["lines"]
    if lines and not cuisine_named(unwanted) and not desk.on_bill(unwanted) and _still_fits(desk):
        return phrases.fits_already(lines, desk.memory.hinglish)  # "make sure there is no egg in it"
    kitchen, words = cuisine_named(unwanted), set(split_words(unwanted))
    found = (await desk.hands.use("search_restaurants", {"limit": 20}, desk.heard, many)).data

    def fine(dish: dict, cuisine: str) -> bool:
        if kitchen:
            return cuisine != kitchen
        return not words & set(split_words(f"{dish['name']} {cuisine}"))

    places = [r | {"dishes": [d for d in r["dishes"] if fine(d, r["cuisine"])]} for r in found["restaurants"]]
    if not (dishes := different_dishes(places)):
        return phrases.reason(found["message"])
    if lines:  # what they do not want may be on the bill: they choose what replaces it
        desk.offer(dishes, lines[-1]["dish_id"])
        return phrases.choices(len(dishes), desk.memory.hinglish)
    return await _add(desk, dishes[0], many)


def turned_down(message: str) -> list[set[str]]:
    """'biryani, but not chicken or mutton' -> [{'chicken'}, {'mutton'}]"""
    foods = re.split(r"\b(?:or|and|aur|ya|nor)\b|[,/&]", not_wanted(message.lower()))
    return [words for food in foods if (words := set(split_words(food)) - FILLER)]


def _without(found: dict, unwanted: Sequence, food: str | None) -> dict:
    """What was found, without the dishes that they do not want."""
    places = [
        place | {"dishes": [d for d in place["dishes"] if not is_turned_down(d["name"], unwanted)]}
        for place in found["restaurants"]
    ]
    # "biryani, but not from tiffin express 76"
    left = [place for place in places if place["dishes"] and not is_turned_down(place["name"], unwanted)]
    if food and not left and found["exact_match"]:  # "dosa but not masala"
        found = found | {"message": phrases.all_have(food, unwanted)}
    return found | {"restaurants": left}


def is_turned_down(name: str, unwanted: list[set[str]]) -> bool:
    return any(words <= set(split_words(name)) for words in unwanted)


def _has_that_name(found: dict, query: str | None) -> bool:
    """A Mysore Masala Dosa inside the budget is not the "masala dosa" that was asked for."""
    best = base_name(found["restaurants"][0]["dishes"][0]["name"])
    return not query or set(split_words(best)) == set(split_words(query))


async def _find_and_add(
    desk: Desk, want: dict, many: int, keep_cart: bool, instead_of: str | None, unwanted: Sequence = ()
) -> str:
    joins, found, first = bool(desk.hands.cart["lines"]) and keep_cart, {}, None
    for each in _limits(desk, many):
        found = (
            await desk.hands.use("search_restaurants", want | {"max_price": each}, desk.heard, many)
        ).data
        found = _without(found, unwanted, want["query"]) if unwanted and found.get("restaurants") else found
        if found.get("exact_match") and found["restaurants"]:
            first = first or found
            if _has_that_name(found, want.get("query")):
                break
    else:  # inside the usual budget, if no dish is called exactly that
        found = first or found
    if not found.get("exact_match") or not found["restaurants"]:
        # when it joins others, the rest of the order is in the cart already, so no new choice to make
        return (
            phrases.reason(found["message"])
            if joins
            else await _offer(desk, found, phrases.reason(found["message"]), many, instead_of)
        )
    here = [r for r in found["restaurants"] if r["restaurant_id"] == desk.hands.cart_restaurant]
    places = here if here and not instead_of else found["restaurants"]
    if want.get("sort_by") == "rating":  # the search looks at the restaurants' ratings, they mean the dish
        places = sorted(places, key=lambda r: -r["dishes"][0]["rating"])
    place = places[0]
    dish = place["dishes"][0] | {"restaurant_id": place["restaurant_id"], "restaurant_name": place["name"]}
    if joins and not here:
        desk.offer([dish])
        return phrases.other_restaurant(dish, desk.memory.hinglish)
    if dish["dish_id"] == instead_of:
        desk.hands.cart_changed = True  # the bill is the answer
        return ""
    if place not in here:
        return await _add(desk, dish, many, start_new_cart=True)
    return await _add(desk, dish, many, replace_dish_id=instead_of)


async def _as_many_as_fit(desk: Desk, food: str, limit: int) -> str:
    """ "How many idlis can I get for 500?": of the cheapest ones, because that is the most."""
    look = {"query": food, "sort_by": "price", "max_price": limit}
    found = (await desk.hands.use("search_restaurants", look, desk.heard)).data
    if not found["exact_match"] or not found["restaurants"]:
        return await _offer(desk, found, phrases.reason(found["message"]), 1)
    [dish] = different_dishes(found["restaurants"], 1)
    many = min(limit // dish["price"], MAX_QUANTITY)
    said = await _add(desk, dish, many)
    line = desk.line(dish["dish_id"])
    return phrases.how_many_fit(line, many, limit, desk.memory.hinglish) if line else said


def kinds_of(text: str) -> tuple[int, str] | None:
    """'three different snacks' -> (3, 'street food')"""
    many, kind = all_different(text) or (0, "")
    kitchen = next((kitchen for meal, kitchen in FOOD_FOR.items() if meal in kind), "")
    food = " ".join(food_words(kind)) or kitchen
    return (many, food) if many > 1 and food else None


async def _one_of_each(desk: Desk, many: int, kind: str) -> str | None:
    """ "Three different snacks": one plate of each, from one restaurant. None when nobody has two of them."""
    look = {"query": kind, "limit": 5}
    found = (await desk.hands.use("search_restaurants", look, desk.heard)).data
    words = set() if cuisine_named(kind) else set(split_words(kind))
    most = desk.heard.max_total or math.inf
    fits: list[tuple[list[dict], str]] = []
    for place in found["restaurants"] if found["exact_match"] else []:
        menu = await desk.hands.use("get_menu", {"restaurant_id": place["restaurant_id"]}, desk.heard)
        there = [d for d in menu.data["dishes"] if d["can_order"] and words <= set(split_words(d["name"]))]
        for best_first in (lambda d: -d["rating"], lambda d: d["price"]):  # the best ones, if they fit
            each: dict[str, dict] = {}
            for dish in sorted(there, key=best_first):
                each.setdefault(base_name(dish["name"]), dish)
            plates = list(each.values())[:many]
            if len(plates) > 1 and sum(dish["price"] for dish in plates) <= most:
                fits.append((plates, place["name"]))
                break
    if not fits:
        return None
    plates, name = max(fits, key=lambda fit: len(fit[0]))
    if no := await _fill_cart(desk, [(dish, 1) for dish in plates]):
        return no
    said = phrases.picked_together([(dish, 1) for dish in plates], name, desk.memory.hinglish)
    return (
        said if len(plates) == many else f"{said} {phrases.only_so_many(len(plates), desk.memory.hinglish)}"
    )


async def _order_together(desk: Desk, named: list[tuple[str, int | None]]) -> str:
    """Several dishes in one message: order from the one restaurant that has the most of them."""
    places: dict[str, dict] = {}
    notes, close = [], {}
    for food, amount in named:
        query = {"query": food, "limit": 20}
        found = (await desk.hands.use("search_restaurants", query, desk.heard, amount or 1)).data
        if not found.get("exact_match"):
            notes.append(phrases.reason(found["message"]))
            close = close or (found if found.get("restaurants") else {})
            continue
        for r in found["restaurants"]:
            place = places.setdefault(r["restaurant_id"], {"name": r["name"], "has": {}})
            place["has"][food] = (r["dishes"][0], amount or 1)
    if not places:
        return await _offer(desk, close, " ".join(notes), 1)

    def how_good(place: dict) -> tuple:
        return len(place["has"]), sum(dish["rating"] for dish, _ in place["has"].values())

    best, hinglish = max(places.values(), key=how_good), desk.memory.hinglish
    if no := await _fill_cart(desk, list(best["has"].values())):
        return no
    known = {food for place in places.values() for food in place["has"]}
    if elsewhere := [food for food, _ in named if food in known and food not in best["has"]]:
        notes.append(phrases.not_on_menu(best["name"], elsewhere, hinglish))
    return " ".join([phrases.picked_together(list(best["has"].values()), best["name"], hinglish), *notes])


# ------------------------------------------------------------ a meal for a group

Plate = tuple[dict, int, Diet | None]  # a dish, for how many, and the diet they all have


async def _serve(desk: Desk, everybody: Party, message: str) -> str:
    """ "1000 rupees, 4 people, one is jain": a plate for each from one restaurant, inside the budget."""
    foods = food_words(message)
    groups: list[tuple[Diet | None, int]] = list(everybody.diets.items())
    if rest := everybody.people - sum(everybody.diets.values()):
        groups.append((None, rest))
    tables, nothing, wait = [], None, desk.heard.max_eta
    waits = [wait, None] if wait and not listen(message).max_eta else [wait]  # "in 30 minutes", for one dish
    for minutes, each in product(waits, _limits(desk, everybody.people)):
        desk.memory.heard["max_eta"] = minutes
        found, nothing = await _tables(desk, groups, foods, everybody.people, each)
        tables = found or tables
        if any(map(_is_a_meal, found)):
            break
    desk.memory.heard["max_eta"] = wait
    if nothing and not tables:
        return await _offer(desk, nothing, phrases.reason(nothing["message"]), 1)
    if not tables:
        return phrases.nowhere_for_all(desk.memory.hinglish)
    plates = max(tables, key=_how_good)
    if no := await _fill_cart(desk, [(dish, many) for dish, many, _ in plates]):
        return no
    desk.memory.table = asdict(everybody)
    place, hinglish = desk.hands.cart["restaurant_name"], desk.memory.hinglish
    said = phrases.for_everybody(plates, everybody.people, place, hinglish)
    return said if foods or _is_a_meal(plates) else f"{phrases.only_desserts(hinglish)} {said}"


def _limits(desk: Desk, plates: int) -> list[int | None]:
    """What one plate may cost. When they named no limit, first what fits their usual budget, and then anything."""
    usual, said = desk.user.default_budget, desk.heard.max_total or desk.heard.max_price
    fits = usual and usual >= plates and not said
    return (
        [usual // plates, 2 * usual // plates, None] if fits else [None]
    )  # and not far above it, if it has to be


async def _tables(
    desk: Desk, groups: list[tuple[Diet | None, int]], foods: list[str], people: int, each: int | None
) -> tuple[list[list[Plate]], dict | None]:
    """The meals that single restaurants can serve to all of these people, or the search that found nothing for some."""
    menus: dict[str, dict] = {}  # restaurant id -> for each diet, the dishes that fit
    for diet, _ in groups:
        theirs = [food for food in foods if not diet or not MEAT & set(split_words(food))]
        want = {"query": " and ".join(theirs) or None, "diet": diet, "limit": 20, "max_price": each}
        found = (await desk.hands.use("search_restaurants", want, desk.heard, people)).data
        if not found.get("exact_match") or not found["restaurants"]:
            return [], found
        for r in found["restaurants"]:
            dishes = [dish | {"cuisine": r["cuisine"]} for dish in r["dishes"]]
            menus.setdefault(r["restaurant_id"], {})[diet] = dishes
    if desk.hands.cart["lines"] and len(menu := menus.get(desk.hands.cart_restaurant, {})) == len(groups):
        for diet, _ in groups:  # "can one of them be veg?": the other plates stay as they are
            stays = [
                d for d in _on_the_bill(desk, diet, people) if not foods or any(map(is_in(d["name"]), foods))
            ]
            menu[diet] = stays + menu[diet]
    return [_plates(menu, groups) for menu in menus.values() if len(menu) == len(groups)], None


def is_in(name: str) -> Callable[[str], bool]:
    words = set(split_words(name))
    return lambda food: set(split_words(food)) <= words


def _on_the_bill(desk: Desk, diet: Diet | None, people: int) -> list[dict]:
    """The dishes in the cart that these people may have, and that everybody can still pay for."""
    each = (desk.heard.max_total or math.inf) / people
    fits = (
        line
        for line in desk.hands.cart["lines"]
        if line["unit_price"] <= each and not problems(line, diet or "nonveg", [])
    )
    return [line | {"rating": 5, "cuisine": "", "stays": True} for line in fits]


def _plates(menu: dict[Diet | None, list[dict]], groups: list[tuple[Diet | None, int]]) -> list[Plate]:
    """Who gets what: no dish twice if there are others, and two different ones for three people or more."""
    plates: list[Plate] = []
    for diet, many in groups:
        taken = {base_name(dish["name"]) for dish, _, _ in plates}
        dishes = {base_name(dish["name"]): dish for dish in reversed(menu[diet])}  # the best of each name
        others = [dish for name, dish in reversed(dishes.items()) if name not in taken] or menu[diet]
        if diet is None and len(groups) > 1:  # next to vegetarians, the rest gets meat if there is some
            others = [dish for dish in others if dish["veg_type"] == "nonveg"] or others
        stay = [dish for dish in others if dish.get("stays")]
        first, *more = stay[:many][:2] or others[: 2 if many > 2 else 1]
        half = many // 2 if more else 0
        plates += [(first, many - half, diet), *((dish, half, diet) for dish in more)]
    return plates


def _how_good(plates: list[Plate]) -> tuple:
    """What is on the bill already, a meal and no dessert, something of their own for everybody, meat for those who
    may, and then the ratings."""
    stays = any(dish.get("stays") for dish, _, _ in plates)
    different = {base_name(dish["name"]) for dish, _, _ in plates}
    meat = any(dish["veg_type"] == "nonveg" for dish, _, diet in plates if diet is None)
    ratings = sum(dish["rating"] * many for dish, many, _ in plates)
    return stays, _is_a_meal(plates), len(different) == len(plates), meat, ratings


def _is_a_meal(plates: list[Plate]) -> bool:
    return plates[0][0]["cuisine"] != "Desserts"


# ------------------------------------------------------------ small steps


async def _fill_cart(desk: Desk, dishes: list[tuple[dict, int]]) -> str | None:
    """Put these in the cart, and take out what was there. Returns the reason when a tool refuses one."""
    many: Counter[str] = Counter()  # one dish can be for vegetarians and for the others
    for dish, amount in dishes:
        many[dish["dish_id"]] += amount
    for line in desk.hands.cart["lines"]:
        many.setdefault(line["dish_id"], 0)
    for dish_id, amount in sorted(many.items(), key=lambda dish: dish[1] == 0):  # what goes comes last
        change = {"dish_id": dish_id, "quantity": amount, "mode": "set", "start_new_cart": True}
        if amount or desk.line(dish_id):
            outcome = await desk.hands.use("add_to_cart", change, desk.heard)
            if not outcome.ok:
                return phrases.for_people(outcome.data["message"])
    return None


async def _add(desk: Desk, dish: dict, many: int, **instead) -> str:
    change = {"dish_id": dish["dish_id"], "quantity": many, **instead}
    outcome = await desk.hands.use("add_to_cart", change, desk.heard)
    if not outcome.ok:
        return phrases.for_people(outcome.data["message"])
    if len(outcome.data["lines"]) > 1:
        return phrases.cart_now(outcome.data, desk.memory.hinglish)
    return phrases.picked(dish, many, desk.memory.hinglish)


async def _replace_lost(desk: Desk, message: str, dish: str) -> str:
    """ "I'm allergic to peanuts, get me a dosa": the dosa if there is one, else something like the lost dish."""
    many = quantity(message) or desk.memory.many or 1
    if not food_words(message) and not desk.asked_for(dish):
        # Genie had chosen it, so Genie chooses again, and "something sweet" stays something sweet
        was_from = {"restaurant_id": desk.hands.before["restaurant_id"]}
        kitchen = (
            (await desk.hands.use("get_menu", was_from, desk.heard)).data["restaurant"]["cuisine"].lower()
        )
        found = (await desk.hands.use("search_restaurants", {"query": kitchen}, desk.heard, many)).data
        return await _get(desk, "", [(kitchen if found["exact_match"] else "", None)], many)
    for food in [*food_words(message), dish]:
        found = (await desk.hands.use("search_restaurants", {"query": food}, desk.heard)).data
        if found.get("exact_match"):
            break
    return await _offer(desk, found, "", many)


def _others(found: dict, on_bill: set[str]) -> list[dict]:
    dishes = different_dishes(found.get("restaurants", []), 6)
    return [dish for dish in dishes if base_name(dish["name"]) not in on_bill][:3]


async def _offer(desk: Desk, found: dict, why: str, many: int, instead_of: str | None = None) -> str:
    """Nothing fits exactly: say why, and show up to three dishes that do fit the rules."""
    on_bill = {base_name(line["name"]) for line in desk.hands.cart["lines"]}
    options = _others(found, on_bill)
    if not options:  # look again with the same rules but without the dish name
        found = (await desk.hands.use("search_restaurants", {}, desk.heard, many)).data
        options = _others(found, on_bill)
    if not options:
        reasons = [why] if phrases.nearest_told(why) else [why, phrases.reason(found["message"])]
        return phrases.nothing_fits(" ".join(dict.fromkeys(filter(None, reasons))), desk.memory.hinglish)
    desk.offer(options, instead_of)
    return phrases.offer(why, desk.memory.hinglish)
