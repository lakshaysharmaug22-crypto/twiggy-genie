"""Genie without a model: plain rules that use the same tools.

It takes over when Gemini has no quota left, is down, or has no key, so the site keeps taking orders.
It understands less than the model does, but it can never break a rule, because the rules are in the tools.
"""

import re

from app.genie import phrases
from app.genie.tools import Hands, Outcome
from app.genie.words import Heard, listen, more, points_back, quantity, without_rules
from app.services.catalog import CUISINE_WORDS, FILLER, base_name, split_words

_REMOVE = re.compile(r"\b(?:remove|delete|drop|take out|hata ?o|hata do|nikal do)\b")
_SWAP = re.compile(
    r"\b(?:swap|replace|change|badal do|badlo)\b(?:\s+(?:the|my))?\s*(.*?)\s*\b(?:for|with|to|se)\b\s*(.*)"
)
_LESS_SPICY = re.compile(r"\b(?:less spicy|milder|kam teekha|kam tikha|not (?:so |too )?spicy)\b")
_TRACK = re.compile(r"\b(?:track|where is|where's|status|kahan|kaha)\b.*\b(?:order|food|khana)\b|\btrack\b")
_CANCEL = re.compile(r"\bcancel\b.*\border\b|\border\b.*\bcancel\b")
_AMOUNT_OF = re.compile(r"\bmake the\b")  # "make the biryani two"
_USUAL = re.compile(r"\b(?:usual|same as last time|last order|pichli baar|hamesha wala|wahi wala)\b")
_ORDER_ID = re.compile(r"\bTWG-[A-Z0-9]{8}\b", re.IGNORECASE)

_ORDER_BY = {
    "price": re.compile(r"\b(?:cheap|cheapest|lowest price|sasta)\b"),
    "eta": re.compile(r"\b(?:fastest|quickest|asap|jaldi)\b"),
    "rating": re.compile(r"\b(?:top|best|highest) rated\b"),
}

_AND = re.compile(r",|\+|&|\band\b|\baur\b|\bwith\b")
_ADDING = re.compile(r"\b(?:add|also|bhi|along with|one more)\b")
# Words around a dish that are not part of its name.
_NOT_FOOD = set(
    """
    less spicy more extra mild teekha tikha kam zyada vegetarian veg jain vegan eggless eggetarian
    order something nice add also make it them those these this one two three four five six seven eight
    nine ten dozen double plate portion serving arrive arrives that they he she we our us
    kuch chahiye mujhe karo kar kardo do de dedo mangwao mangao mein ke ka ki aur bhi wala wali lao khana
    hai hoon hu main mai haan theek thik bhai yaar abhi jaldi isko usko iska
    recommend whatever want would like can could please usual rupaye rupee today surprise choose decide
    pick fine anything show find search look looking hungry am im but so actually instead then than
    have has got feel feeling only just really very quick quickly fast within each
    remove delete drop take out hata hatao nikal swap replace change badal badlo cart
    oh wait hey hi hello hmm m s re ve ll sorry forgot btw by way yes yeah okay ok no not nahi
    you your u here there menu options available thing try eat eating feed hungry starving craving
    kid kids child mom dad wife husband friend friends boss office family guests people party team colleague
    wants wanted needs needed good great best top rated highest lowest price bucks money pay
    cheapest cheap sasta sabse fastest quickest asap last time previous again
    mil sakta sakte milega milta kya koi jo mere paas sirf batao dikhao
    """.split()
)


def dishes_named(message: str) -> list[tuple[str, int | None]]:
    """The dishes in a message, each with its own amount: 'two dosas and a coffee' -> dosas 2, coffee None."""
    dishes = []
    for part in _AND.split(without_rules(message)):
        words = [w for w in re.findall(r"[a-z0-9]+", part) if _is_food(w)]
        if (
            len(words) > 1 and words[0].isdigit()
        ):  # a leading number is an amount, "Spice House 7" keeps its 7
            words = words[1:]
        if words and not (len(words) == 1 and words[0].isdigit()):
            dishes.append((" ".join(words), quantity(part.strip())))
    return dishes


def _is_food(word: str) -> bool:
    forms = {word, *split_words(word)}  # as written, and without a plural s
    return bool(forms & CUISINE_WORDS.keys()) or not forms & (_NOT_FOOD | FILLER)


def food_words(message: str) -> list[str]:
    return [food for food, _ in dishes_named(message)]


async def work(
    hands: Hands,
    message: str,
    heard: Heard,
    cart: dict,
    usual_id: str | None,
    hinglish: bool,
    offered: list[dict],
    show,
    lost: list[str],
) -> str:
    """Do what the message asks and return what to say.

    `show` puts dishes on screen as options. `lost` names dishes that just had to leave the cart.
    """
    text = message.lower()
    lines = cart["lines"]
    many = quantity(message)
    foods = food_words(message)

    if _CANCEL.search(text) or _TRACK.search(text):
        tool = "cancel_order" if _CANCEL.search(text) else "track_order"
        order_id = _ORDER_ID.search(message)
        outcome = await hands.use(tool, {"order_id": order_id[0].upper()} if order_id else {})
        return phrases.for_people(outcome.data["message"])

    if lines:
        if swap := _SWAP.search(text):
            return await _swap(hands, swap[1], swap[2], text, heard, lines, hinglish)
        if _LESS_SPICY.search(text) and not foods:
            return await _swap(hands, "", text, text, heard, lines, hinglish)
        if (extra := more(text)) and (line := _which_line(text, lines)):
            return await _set_amount(hands, line, line["quantity"] + extra, heard, hinglish)
        new_amount = 0 if _REMOVE.search(text) else many
        only_a_number = not foods and listen(message) == Heard()  # "do plate kar do"
        if new_amount == 0 or (many and (points_back(text) or _AMOUNT_OF.search(text) or only_a_number)):
            if line := _which_line(text, lines):
                return await _set_amount(hands, line, new_amount, heard, hinglish)
            return phrases.not_in_cart(foods[0], hands.cart, hinglish)
    elif offered and many and points_back(text):
        return await _add(hands, offered[0], many, heard, hinglish)

    if _USUAL.search(text) and usual_id:
        outcome = await hands.use(
            "add_to_cart", {"dish_id": usual_id, "quantity": many or 1, "start_new_cart": True}, heard
        )
        return _after_adding(outcome, hinglish)

    if lost:  # "I'm allergic to peanuts, get me a dosa": the dosa if there is one, else something like before
        for food in [*foods, base_name(lost[0])]:
            found = await hands.use("search_restaurants", {"query": food}, heard)
            if found.ok and found.data["exact_match"]:
                break
        return await _offer(hands, found.data, "", many or 1, heard, hinglish, show)

    named = dishes_named(message)[:4] or [("", None)]
    if len(named) == 1 or all(amount is None for _, amount in named):
        named = [(food, many) for food, _ in named]  # "for four people" is about every dish
    if len(named) > 1 and not lines and (said := await _find_together(hands, named, heard, hinglish)):
        return said
    keep_cart = bool(lines) and bool(_ADDING.search(text))
    order_by = next((name for name, words in _ORDER_BY.items() if words.search(text)), None)
    said = []
    for food, amount in named:
        want = {"query": food or None, "sort_by": order_by}
        said.append(await _find_and_add(hands, want, amount or 1, heard, lines, hinglish, show, keep_cart))
        lines, keep_cart = hands.cart["lines"], True  # the second dish joins the first one's cart
    return " ".join(said)


# ------------------------------------------------------------ finding


async def _find_and_add(
    hands: Hands,
    want: dict,
    many: int,
    heard: Heard,
    lines: list[dict],
    hinglish: bool,
    show,
    keep_cart: bool,
) -> str:
    found = await hands.use("search_restaurants", want, heard, many)
    data = found.data
    if found.ok and data["restaurants"] and data["exact_match"]:
        best, same_place = _best(data, lines, hands)
        if lines and keep_cart and not same_place:
            show([best])
            return phrases.other_restaurant(best, hinglish)
        return await _add(hands, best, many, heard, hinglish, replaces_cart=bool(lines) and not same_place)
    if lines and keep_cart:  # the rest of the order is in the cart already, so no new choice to make
        return _reason(data)
    return await _offer(hands, data, _reason(data), many, heard, hinglish, show)


async def _find_together(
    hands: Hands, named: list[tuple[str, int | None]], heard: Heard, hinglish: bool
) -> str | None:
    """Several dishes in one message: order from the one restaurant that has the most of them."""
    places: dict[str, dict] = {}
    notes = []
    for food, amount in named:
        found = await hands.use("search_restaurants", {"query": food, "limit": 20}, heard, amount or 1)
        if not found.ok or not found.data["exact_match"]:
            notes.append(_reason(found.data))
            continue
        for r in found.data["restaurants"]:
            place = places.setdefault(r["restaurant_id"], {"name": r["name"], "has": {}})
            place["has"][food] = (r["dishes"][0], amount or 1)
    if not places:
        return None
    best = max(
        places.values(), key=lambda p: (len(p["has"]), sum(dish["rating"] for dish, _ in p["has"].values()))
    )
    for dish, amount in best["has"].values():
        added = await hands.use("add_to_cart", {"dish_id": dish["dish_id"], "quantity": amount}, heard)
        if not added.ok:
            return phrases.for_people(added.data["message"])
    known = {food for p in places.values() for food in p["has"]}
    if elsewhere := [food for food, _ in named if food in known and food not in best["has"]]:
        notes.append(phrases.not_on_menu(best["name"], elsewhere, hinglish))
    return " ".join([phrases.picked_together(list(best["has"].values()), best["name"], hinglish), *notes])


def _reason(data: dict) -> str:
    """Why nothing was found, without the list of cuisines a model would use to search again."""
    return phrases.for_people(data["message"]).split(" Cuisines open")[0]


async def _offer(hands: Hands, data: dict, why: str, many: int, heard: Heard, hinglish: bool, show) -> str:
    """Nothing fits exactly: say why, and show up to three dishes that do fit the rules."""
    options = _different_dishes(data.get("restaurants", []))
    if not options:  # look again with the same rules but without the dish name
        found = await hands.use("search_restaurants", {}, heard, many)
        options = _different_dishes(found.data.get("restaurants", []))
        if not options:
            return f"{why} {_reason(found.data)}".strip()
    show(options)
    return phrases.offer(why, hinglish)


def _different_dishes(restaurants: list[dict], count: int = 3) -> list[dict]:
    """Options worth choosing between: no two with the same name."""
    options: dict[str, dict] = {}
    for rank in range(3):
        for r in restaurants:
            for d in r["dishes"][rank : rank + 1]:
                place = {"restaurant_id": r["restaurant_id"], "restaurant_name": r["name"]}
                options.setdefault(base_name(d["name"]), d | place)
    return list(options.values())[:count]


def _best(data: dict, lines: list[dict], hands: Hands) -> tuple[dict, bool]:
    """The top match, and whether it is from the restaurant already in the cart, which comes first."""
    dishes = [
        d | {"restaurant_name": r["name"], "restaurant_id": r["restaurant_id"]}
        for r in data["restaurants"]
        for d in r["dishes"]
    ]
    here = [d for d in dishes if lines and d["restaurant_id"] == hands.cart_restaurant]
    return (here or dishes)[0], bool(here)


async def _add(
    hands: Hands, dish: dict, many: int, heard: Heard, hinglish: bool, replaces_cart: bool = False
) -> str:
    outcome = await hands.use(
        "add_to_cart", {"dish_id": dish["dish_id"], "quantity": many, "start_new_cart": replaces_cart}, heard
    )
    if not outcome.ok:
        return phrases.for_people(outcome.data["message"])
    return phrases.picked(dish, many, hinglish) + (phrases.new_cart(hinglish) if replaces_cart else "")


# ------------------------------------------------------------ changing the cart


def _which_line(text: str, lines: list[dict]) -> dict | None:
    """The line a message means: the one it names, or the last one when it names no food at all."""
    words = set(split_words(text))
    score, line = max(((len(words & set(split_words(x["name"]))), x) for x in lines), key=lambda s: s[0])
    if score:
        return line
    return None if food_words(text) else lines[-1]


async def _set_amount(hands: Hands, line: dict, amount: int, heard: Heard, hinglish: bool) -> str:
    outcome = await hands.use(
        "add_to_cart", {"dish_id": line["dish_id"], "quantity": amount, "mode": "set"}, heard
    )
    return _after_adding(outcome, hinglish)


async def _swap(
    hands: Hands, old: str, new: str, text: str, heard: Heard, lines: list[dict], hinglish: bool
) -> str:
    """'Swap the paneer for something less spicy': find the line, then the best other dish on the same menu."""
    line = _which_line(old, lines)
    if line is None:
        return phrases.not_in_cart(food_words(old)[0], hands.cart, hinglish)
    menu = await hands.use("get_menu", {"restaurant_id": hands.cart_restaurant}, heard)
    place = menu.data["restaurant"]["name"]
    choices = [
        d for d in menu.data["dishes"] if d["can_order"] and base_name(d["name"]) != base_name(line["name"])
    ]
    if _LESS_SPICY.search(text):
        choices = [d for d in choices if d["spice_level"] < line["spice_level"]]
    if wanted := set(split_words(" ".join(food_words(new)))):
        choices = [d for d in choices if wanted <= set(split_words(d["name"]))]
    if not choices:
        return phrases.nothing_to_swap(line, place, " ".join(sorted(wanted)), hinglish)
    no_dearer = [d for d in choices if d["price"] <= line["unit_price"]]
    best = max(no_dearer, key=lambda d: d["rating"]) if no_dearer else min(choices, key=lambda d: d["price"])
    outcome = await hands.use(
        "add_to_cart",
        {
            "dish_id": best["dish_id"],
            "quantity": line["quantity"],
            "mode": "set",
            "replace_dish_id": line["dish_id"],
        },
        heard,
    )
    return (
        phrases.swapped(line, best, hinglish) if outcome.ok else phrases.for_people(outcome.data["message"])
    )


def _after_adding(outcome: Outcome, hinglish: bool) -> str:
    return (
        phrases.cart_now(outcome.data, hinglish)
        if outcome.ok
        else phrases.for_people(outcome.data["message"])
    )
