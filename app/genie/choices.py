"""Which of the dishes on screen is meant: "the second one", "the cheaper one", "the vada please"."""

import math
import re

from app.genie.amounts import COUNT, more, quantity
from app.genie.edits import line_meant, says_more
from app.genie.foods import dishes_named, food_words
from app.genie.words import (
    Heard,
    adds,
    any_will_do,
    leaves_it_to_you,
    listen,
    which_option,
    without_rules,
)
from app.rules.food import problems
from app.services.catalog import CUISINE_WORDS, base_name, split_words

# "The cheaper one", "which has the best rating?": the field, and whether the highest or the lowest is meant.
_BY = [
    (
        "rating",
        max,
        re.compile(
            r"\b(?:best|highest|top|better)\b(?:[ -]?(?:rat\w+|review\w*))?|\b(?:recommend|suggest)\b|"
            r"\b(?:would|do) you (?:pick|choose|take|prefer)\b|\bwhich (?:one )?would you (?:eat|have|order|go for)\b"
        ),
    ),
    ("price", max, re.compile(r"\b(?:most expensive|costliest|priciest)\b")),
    ("price", min, re.compile(r"\b(?:cheap(?:er|est)?|(?:least|less) expensive|lowest price|sast[aei])\b")),
    (
        "eta_minutes",
        min,
        re.compile(r"\b(?:fast(?:er|est)?|quick(?:er|est)?|soonest|(?:shortest|least|less) (?:time|wait))\b"),
    ),
    ("spice_level", max, re.compile(r"\b(?:spicier|spiciest|(?:most|more|the) spicy|hottest)\b")),
    ("spice_level", min, re.compile(r"\b(?:milder|mildest|the mild|(?:least|less) spicy)\b")),
]
_THE_ONE = re.compile(
    r"^\W*(?:the )?(?:best|top|highest|least|most|lowest) \w+\W*$|\bwhichever\b|"
    r"\b(?:the|that)\b.*\bone\b|\b(?:the|that) \w+est\b|\b(?:wala|wali)\b|^\W*\w+est(?: one)?\W*$"
)
_TAKE_IT = re.compile(  # "ok add it" with dishes on screen. With a bill on screen it is not a yes.
    r"^(?:(?:ok(?:ay)?|yes|yeah|fine|sure|great|cool|nice|lovely|perfect|sounds good|just)\W+)*(?:i'll |i want |let's )?(?:add|take|get|give|have|try|order|do|go (?:with|for))?"
    r"(?: me)? ?(?:it|that|this|one)(?: one)?(?: for (?:him|her|them|me|us))?"
    r"\W*(?:then|please)?\W*$|^(?!.*(?:n't|not)\b).*\bkeep (?:it|that|this|these|those|them)\W*$"
)
ASKS = re.compile(
    r"\?\s*$|\bkya\W*$|^(?:(?:so|and|but|wait|ok|okay)\W+)*"
    r"(?:(?:is|are|does|do (?:you|they|i|we)|will|can|any|kya|has|which|why)\b|(?:how|what|who|where|when)(?:'?s)?\b|tell me)"
)
_ASKS_FOR = re.compile(r"^(?:can|could|may) (?:i|we|you) (?:please )?(?:get|have|try|order|add|take|give)\b")

ELSE = set(
    "else other others another different more alternative alternatives none neither aur alag next".split()
)
THE_OTHER = re.compile(r"\bthe other(?: one| dish)?\W*(?:(?:please|then|instead|too|also|as well)\W*)*$")


_TURNS_DOWN = re.compile(  # "leave the vada" does not take it
    r"\W*(?:(?:ok|okay|no|please|actually)\W+)*(?:leave|forget|remove|delete|drop|reset|change the)\b"
)


_MAKE_IT_TWO = re.compile(  # "cute. two of those"
    rf"(?:.*\W)?(?:make (?:it|that) {COUNT}|{COUNT} of (?:those|them|these|that|it))\W*(?:then|please|pls)?\W*"
)


_FINE_WITH = re.compile(  # "I'm ok with nuts", about a dish that has them
    r"^\W*(?:(?:no|ok|yes|yeah)\W+)*(?:i'm|i am|we're|we are) (?:ok|okay|fine|good|cool) with (?!\d)[a-z ]{2,20}\W*$|"
    r"^\W*(?:that's|it's|nuts are|milk is) (?:ok|okay|fine|alright)(?: with (?:me|us))?\W*$"
)


_KEEPS = re.compile(  # "no, keep what I had"
    r"^\W*(?:(?:no|nah|nahi|ok|okay|actually|hmm+|then)\W+)*(?:i'll |let's |just )?(?:keep|stay with|stick (?:to|with)) "
    r"(?:it|mine|what (?:i|we) (?:had|have|picked|chose)|(?:this|that|the (?:old|same|current|previous)) (?:one|order|dish)|my (?:order|cart))\W*$"
)
_EARLIER_ONE = re.compile(  # "no, the first one was better", with other dishes on screen in place of the bill
    r"^\W*(?:(?:no|nah|nahi|ok|okay|actually|hmm+)\W+)*(?:the |that )?(?:first|old|previous|last|earlier|original)(?: one| dish)? "
    r"was (?:better|fine|good|right|ok|okay)\W*$"
)


_THAT_MANY = re.compile(  # "2 x Vada Pav, for ₹340. Shall I make it 2?", "ok get those"
    r"^(?:(?:ok(?:ay)?|yes|yeah|fine|sure|great|cool|nice|perfect|haan|then|so|just)\W+)*(?:i'll |i want |let's )?"
    r"(?:add|take|get|give|have|order|do|make it|send)?(?: me)? ?(?:them|those|these|that many|as many(?: as (?:that|possible|fit))?|itne|utne)(?: hi| all)?\W*(?:then|please|kar do|de do)?\W*$"
)


_FROM_THERE = re.compile(  # "Tiffin Express 76 has the best biryani", "order from there"
    r"^\W*(?:(?:ok|okay|yes|great|then|please|cool)\W+)*(?:(?:i'll|let's|i want to|can (?:i|we)) )?(?:order|get|take|have|buy|go with)(?: it| one| something| food)? "
    r"from (?:there|them|that (?:place|restaurant|one)|this (?:place|restaurant|one))\W*(?:then|please)?\W*$"
)


def takes_it(message: str) -> bool:
    return bool(_TAKE_IT.search(message.lower()))


def takes_what_is_there(message: str, lines: list[dict]) -> bool:
    """'fine, I'll take the paneer', with that paneer on the bill already. The model once added a second one."""
    text = re.sub(r"^\W*(?:(?:nah|nope|hmm+)\W+)+", "", message.lower())  # "nah, butter chicken it is"
    # "change the vada", "everyone eats chicken"
    another = (ELSE | {"change", "replace", "swap", "everyone", "everybody"}) & set(
        re.findall(r"[a-z]+", text)
    )
    named = dishes_named(text)
    how_many = quantity(text) or any(amount for _, amount in named)  # "dosa 2, vada 3"
    asks_for_more = adds(text) or how_many or more(text) or ASKS.search(text) or another
    if re.search(
        r"\bnot (?:that|this|it)\b(?! spicy)", text
    ):  # "not that, something with paneer", under a paneer
        return False
    names_it = named and all(line_meant(food, lines) for food, _ in named)
    return (
        takes_it(text)
        or any_will_do(text)
        or bool((_FINE_WITH.search(text) and not named) or _KEEPS.search(text) or _EARLIER_ONE.search(text))
        or bool(len(lines) == 1 and which_option(text) in (0, -1) and not quantity(text))  # "the first one"
        or bool(names_it and not asks_for_more and not says_more(text, lines))
    )


def of_those(text: str, offered: list[dict]) -> list[dict]:
    """The dishes on screen that a question is about: only the biryanis in "which biryani is the best?"."""
    foods = set(split_words(" ".join(food_words(text))))
    return [dish for dish in offered if foods <= set(split_words(dish["name"]))]


def best_by(text: str, offered: list[dict]) -> tuple[int, str, object] | None:
    """Where the best dish is, by which field, and whether that is its highest or lowest value."""
    for field, best, words in _BY:
        if offered and words.search(text):
            values = [dish[field] for dish in offered]
            return values.index(best(values)), field, best
    return None


def first_choice(offered: list[dict]) -> int:
    """What a "yes" takes: the dish that the last question was about, or else the first one."""
    return next((at for at, dish in enumerate(offered) if dish.get("asked_about")), 0)


def choice(message: str, offered: list[dict]) -> int | None:
    """Which of the dishes on screen is meant: 'the second one' -> 1, 'the vada please' or 'the cheaper one' ->
    wherever that is. None for a question, and for a message that says more than which one and how many."""
    text = re.sub(r"\s+(?:too|also|as well)\W*$", "", message.lower().replace("’", "'").strip())
    if not offered or _TURNS_DOWN.match(text) or _EARLIER_ONE.search(text):
        return None
    if takes_it(text) or leaves_it_to_you(text) or _MAKE_IT_TWO.fullmatch(text):
        return first_choice(offered)
    only_how_many = (quantity(text) or more(text)) and not says_more(text, offered) and not food_words(text)
    if _FROM_THERE.search(text) and len({dish["restaurant_id"] for dish in offered}) == 1:
        return first_choice(offered)
    that_many = _THAT_MANY.search(text) and "?" not in text
    if len(offered) == 1 and (THE_OTHER.search(text) or only_how_many or that_many):
        return 0  # "get 3", of the one dish on screen
    if (
        only_how_many and which_option(text) is None
    ):  # "Dabeli is the cheapest. Would you like it?", "ok get 2"
        return next((at for at, dish in enumerate(offered) if dish.get("asked_about")), None)
    if ASKS.search(text) and not _ASKS_FOR.search(text):
        return None
    option = which_option(text)
    if option is not None:
        return option if option < len(offered) else None
    foods = set(split_words(" ".join(food_words(text))))
    if foods - CUISINE_WORDS.keys():
        return _by_name(foods, offered) if not says_more(text, offered) else None
    if found := best_by(text, offered) if _THE_ONE.search(text) else None:
        return found[0]
    return _one_that_fits(text, offered) if re.search(r"\bone\b", text) else None


def _by_name(foods: set[str], offered: list[dict]) -> int | None:
    """The one card with this name, or else the one card of this restaurant: Dosa Point sells khichdi too."""
    for names in (
        [dish["name"] for dish in offered],
        [f"{dish['name']} {dish['restaurant_name']}" for dish in offered],
    ):
        if named := [n for n, name in enumerate(names) if foods <= set(split_words(name))]:
            # "the fried rice", with egg fried rice from three places on screen, is the first of them
            return named[0] if len({base_name(offered[n]["name"]) for n in named}) == 1 else None
    return None


def _one_that_fits(text: str, offered: list[dict]) -> int | None:
    """'one without nuts please', 'the veg one' -> the first that is."""
    heard, kind = listen(text), re.search(r"\b(?:veg|jain) one\b", text)
    if (heard == Heard() and not kind) or says_more(
        re.sub(r"\b(?:veg|jain)\b", "", without_rules(text)), offered
    ):
        return None
    fits = (
        n
        for n, dish in enumerate(offered)
        if not problems(dish, heard.diet or (kind and kind[0].split()[0]) or "nonveg", heard.avoid)
        and dish["price"] <= (heard.max_price or heard.max_total or math.inf)
        and (heard.min_spice or 0) <= dish["spice_level"]
        and dish["spice_level"] <= (5 if heard.max_spice is None else heard.max_spice)
        and dish["rating"] >= (heard.min_rating or 0)
    )
    return next(fits, None)
