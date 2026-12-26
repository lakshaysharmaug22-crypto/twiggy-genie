"""Changes of the bill that leave nothing to choose: "make it two", "one less", "remove the vada", "just the dosa".

Code does them at once, with or without a model. A model needs a second or two for them and uses up free quota, and
once it wrote "I've removed the biryani for you" with the biryani still in the cart.
"""

import re

from app.genie import phrases
from app.genie.amounts import COUNT, NUMBER_WORDS, is_number, more, quantity, without_people
from app.genie.desk import Desk
from app.genie.foods import DIET_WORDS, ON_MENUS, dishes_named, food_words, not_wanted
from app.genie.words import (
    AROUND_YES,
    SMALL_TALK,
    YES,
    adds,
    asks_about_it,
    listen,
    ordinal,
    points_back,
    without_rules,
)
from app.services.catalog import CUISINE_WORDS, FILLER, SPICY_WORDS, closest_spelling, split_words

REMOVE = re.compile(  # also "cancel the vada pav", but not "cancel the order"
    r"\b(?:(?:remove|delete|drop|skip)\b|leave out|take (?:[a-z]+ ){0,3}(?:out|off|away)|get rid of|minus|hata ?o|hata do|nikal do|chh?odo|"
    r"rehne do|mat (?:dena|dalna|bhejna)|(?<=\w )nahi chahiye|hold (?:the|my)|(?:is|are) not needed|"
    r"cancel (?!(?:the |my |this |that |last )*(?:order|it|that|this|kar\w*)\b)(?=\w))"
)
EVERYTHING = re.compile(
    r"\b(?:remove|delete|clear|empty|cancel|take out|hata do|hatao)\b.*\b(?:everything|all|sab|both|cart)\b|"
    r"\b(?:sab|cart) (?:kuch )?(?:hata do|hatao|khaali)\b|\bstart (?:over|again|a?fresh)\b|"
    r"^\W*(?:reset|new (?:order|cart)|forget everything)\W*$|"
    r"^\W*(?:please )?(?:empty|clear)(?: (?:it|that|out))*\W*(?:please)?\W*$"
)
START_WITH = re.compile(
    r"\bstart (?:over|again|a?fresh)(?: (?:with|and (?:get|order|add)))?[,:]? (?=\w)", re.I
)
_ONLY_THE = re.compile(  # "just the dosa then", "remove everything except the dosa"
    r"\b(?:just|only|sirf) (?:the|that|this)\b|\beverything (?:except|but)\b|\bkeep (?:just|only)\b"
)
_ONLY = {"just", "only", "sirf"}
_ALL = re.compile(r"\b(?:both|each|everything|dono)\b")
_A_BIT_LESS = re.compile(  # "reduce it a bit"
    r"\W*(?:(?:ok|okay|please|can you|let's|then|hmm)\W+)*(?:(?:reduce|decrease|cut(?: down)?)(?: (?:it|that|them|this|the (?:quantity|amount|food|order)))?"
    r"(?: (?:by )?(?:a bit|a little|slightly|some))?|(?:a bit|a little) less(?: food)?)(?: please| then)?\W*"
)
# "make the biryani two", but not "make me two biryanis"
_AMOUNT_OF = re.compile(r"\b(?:make|change|set) (?!me\b)")
_KNOWN = set(
    split_words(
        """
        make change set it them that this those these to just only sirf remove delete drop skip leave take out off hata hatao nikal
        add more less fewer kam another plate portion serving then but instead actually oh wait sorry no not quantity x double
        everything all cart clear empty start over again afresh sab one too much many enough ll d ve re m s gimme lemme with wahi
        nahi nahin hi aur chhodo chodo rehne keep except
        arrive arriving deliver delivery fast quick soon time cancel lot bit
        said increase reduce decrease bump up down extra get rid away plus minus triple dena dalna bhejna mat dono
        nobody want wants need needs needed scrap ditch about mind changed also check was were right correct better
        first 1st second 2nd third 3rd last without don t dont forget anymore any hold little cut slightly some amount
        mean meant said say saying
        """
    )
) | {
    word
    for words in (NUMBER_WORDS, YES, AROUND_YES, FILLER, SMALL_TALK)
    for w in words
    for word in split_words(w)
}
_NEXT_PART = re.compile(  # "ek aur" is one more, and so is "and one for my wife"
    r"(?<=\S)\s*(?:[,;!]|\.(?!\d)|\band\b|(?<!\bek )\baur\b(?!\W*$)|\bthen\b)+\s*"
)


def first_part(message: str) -> tuple[str, str]:
    """'make it 2 and add a vada' -> 'make it 2', 'add a vada'."""
    pieces = [piece for piece in _NEXT_PART.split(message.lower(), maxsplit=1) if piece.strip()]
    return (pieces[0], pieces[1] if len(pieces) > 1 else "") if pieces else ("", "")


# "Swap the jain one for idli", at a table with a Jain: about that plate, and no rule for the others
THEIR_PLATE = re.compile(
    r"\bthe (?:jain|veg(?:etarian)?)(?: (?:person|guest|friend|colleague))?(?:'s)? ?(?:one|plate|dish|meal|food)\b"
)
WHOSE = re.compile(r"\b(mine|for me)\b|\b(?:his|hers|theirs|for (?:him|her|my \w+))\b")


def line_meant(text: str, lines: list[dict]) -> dict | None:
    """The line that a message means: the one it names, "the second one", or the last one when it names no food."""
    in_cart = {word for line in lines for word in split_words(line["name"])}
    words = set(closest_spelling(split_words(text), in_cart))
    score, line = max(
        ((len(words & set(split_words(x["name"]))), x) for x in lines), key=lambda s: s[0], default=(0, None)
    )
    if score:
        return line
    if (place := ordinal(text)) is not None:
        return (lines[place:] or [None])[0]
    if len(lines) == 2 and (whose := WHOSE.search(text)):
        # "a biryani for me and a dosa for my wife", and then "make mine two"
        return lines[0] if whose[1] else lines[1]
    return lines[-1] if lines and not food_words(text) else None


def takes_it_off(text: str) -> bool:
    """ "Take it off", with no dish in it."""
    return bool(REMOVE.search(text)) and not food_words(text) and ordinal(text) is None


_THAT_KIND_OF = {  # "remove the cheaper one"
    r"cheap(?:er|est)?|less expensive": (min, "unit_price"),
    r"costl(?:y|ier|iest)|(?:more |most )?expensive|pric(?:y|ey|ier|iest)|dearer": (max, "unit_price"),
    r"spic(?:y|ier|iest)|hot(?:ter|test)?": (max, "spice_level"),
    r"mild(?:er|est)?|less spicy": (min, "spice_level"),
}


def which_goes(message: str, lines: list[dict]) -> str | None:
    """'remove the cheaper one' -> 'remove the pani puri'. It once swapped the dearer one for something cheaper."""
    text = message.lower()
    if len(lines) < 2 or not REMOVE.search(text) or food_words(text):
        return None
    for words, (best, field) in _THAT_KIND_OF.items():
        if re.search(rf"\bthe (?:{words}) (?:one|dish)\b", text):
            return f"remove the {best(lines, key=lambda line: line[field])['name'].lower()}"
    return None


_SHOULD_BE = re.compile(
    rf"\b{COUNT} of (?:them|these|those) (?:should|must|has to|have to|needs? to|to) be (?:an? |the |with )?([a-z ]+?)\W*(?:(?:please|instead|then)\W*)*$"
)
_NOT_THAT = re.compile(
    r"\W*(?:(?:no|wait|actually|ok|okay|oh|sorry)\W+)*(?:cancel|scrap|forget|leave|skip|remove) (?:that|it|this)\W+"
    r"(?:(?:and|then|just)\W+)*(?:(?:get|give|make|i want|i'll have|i'd like|order)(?: me| it)? )?([a-z ]+?)\W*"
)


def instead(message: str, lines: list[dict]) -> str | None:
    """'cancel that, dabeli' -> 'dabeli instead', and 'one of them should be mutton' -> 'swap one of them for mutton'."""
    text = message.lower()
    if (some := _SHOULD_BE.search(text)) and food_words(some[2]):
        return f"swap {some[1]} of them for {some[2]}"
    found = _NOT_THAT.fullmatch(text) if len(lines) == 1 else None
    return f"{found[1]} instead" if found and food_words(found[1]) and "instead" not in text else None


_ONE_DISLIKES = re.compile(
    rf"\b{COUNT} of (?:them|us|my \w+|the \w+) (?:hates?|dislikes?|(?:doesn't|does not|don't|do not|won't|can't) (?:like|want|eat|have)|(?:is|are) (?:bored|tired|sick) of) "
    r"(?:the )?([a-z]+(?: [a-z]+)?)\W*$"
)


def dislikes(message: str, lines: list[dict]) -> int:
    """'one of them hates vada', with three vada pavs on the bill -> 1"""
    found = _ONE_DISLIKES.search(message.lower().replace("’", "'"))
    if not found or len(lines) > 1 or not food_words(found[2]):
        return 0
    there = set(split_words(" ".join(food_words(found[2])))) <= set(split_words(lines[0]["name"]))
    return quantity(f"just {found[1]}") or 0 if there else 0


_MAKE_ONE = re.compile(
    r"\W*(?:(?:ok|okay|and|please|can you|could you|actually|then)\W+)*make (the [a-z]+(?: [a-z]+)? one|mine|his|hers) "
    r"(?:an? |the |with )?([a-z ]+?)\W*(?:(?:please|instead|then)\W*)*"
)


def makes_one(message: str, lines: list[dict]) -> str | None:
    """'make the veg one paneer' -> 'swap the veg one for paneer'. It once came on top."""
    found = _MAKE_ONE.fullmatch(message.lower()) if len(lines) > 1 else None
    return f"swap {found[1]} for {found[2]}" if found and food_words(found[2]) else None


def amounts(message: str, lines: list[dict]) -> list[tuple[dict, int]] | None:
    """Which lines change and to how many: 'make it two', 'one less', 'remove the vada', 'just the dosa'.

    None when the message says anything else, so that it goes to the model or the planner.
    """
    text = message.lower()
    if len(lines) == 1:
        text = re.sub(r"\b(?:of )?the (?:first|1st)(?: one)?\b", "", text).strip()  # "2 of the first"
    line = line_meant(text, lines)
    about_more = len(dishes_named(text)) > 1 or says_more(without_people(text), lines)
    if line is None or about_more or asks_about_it(text):  # "is this enough for two?" changes nothing
        return None
    names_it = food_words(text) or not_wanted(text)
    said = set(split_words(text))
    rest = said - _ONLY - AROUND_YES - YES - {"actually", "no", "oh"}
    just_that = said & _ONLY and rest <= set(split_words(line["name"]))  # "dosa only"
    if names_it and (_ONLY_THE.search(text) or just_that):
        return [(other, 0) for other in lines if other is not line]
    if EVERYTHING.search(text) and not names_it:
        return [(line, 0) for line in lines]
    if _A_BIT_LESS.fullmatch(text) and any(line["quantity"] > 1 for line in lines):
        return [(line, max(line["quantity"] - 1, 1)) for line in lines]
    if len(lines) > 1 and (unwanted := not_wanted(text)) and (gone := line_meant(unwanted, lines)):
        # "no vada". With one dish on the bill, and with "something else", that asks for another one
        return None if said & {"else", "different", "other"} else [(gone, 0)]
    those = lines if _ALL.search(text) and not names_it else [line]  # "2 of each"
    changes = [(each, _new_amount(text, each["quantity"])) for each in those]
    if any(many is None for _, many in changes):
        return None
    after = {line["dish_id"]: line["quantity"] for line in lines} | {
        each["dish_id"]: many for each, many in changes
    }
    total = sum(line.get("unit_price", 0) * after[line["dish_id"]] for line in lines)
    # "3 plates, but the total should be under 700" may need another dish, so it is more than an amount
    return changes if total <= (listen(text).max_total or total) else None


_TOO_DEAR = re.compile(
    r"\b(?:too|so|very|quite|really|bit|bahut|zyada) (?:costly|expensive|pricey|much|high|meh[ae]?ng[aie])\b"
)


_NO_DISH = re.compile(  # "actually no rice", "and skip the rice"
    r"^\W*(?:(?:actually|ok|okay|no|wait|sorry|oh|and|but|also|hmm+|please|then)\W+)*(?:no (?:more |need (?:for|of) )?|skip |leave out |without |drop |forget |minus )(?:the )?"
    r"(rice|paneer|fish|chicken|mutton|aloo)\W*(?:please|then|thanks|today|now)?\W*$"
)


def takes_one_off(message: str, lines: list[dict]) -> str | None:
    """ "Actually no rice", after a rogan josh with rice, is about that rice and no rule for the rest of the chat."""
    if not (dish := _NO_DISH.search(message.lower())):
        return None
    named = [line for line in lines if dish[1] in split_words(line["name"])]
    return f"remove the {dish[1]}" if len(named) == 1 < len(lines) else None


def only_complains(text: str) -> bool:
    """ "Too much", "that's too expensive", and nothing else."""
    return bool(
        re.fullmatch(
            rf"\W*(?:(?:it|that|this|they|those|these)(?:'s| is| are)? )?{_TOO_DEAR.pattern}(?: food)?\W*",
            text,
        )
    )


def fewer_instead(complaint: str, rest: str, lines: list[dict]) -> list[tuple[dict, int]] | None:
    """ "Too costly, one is fine", with two on the bill, asks for one of them and not for another dish."""
    if not _TOO_DEAR.search(complaint) or not (changes := amounts(rest, lines)):
        return None
    return changes if all(many < line["quantity"] for line, many in changes) else None


def _new_amount(text: str, now: int) -> int | None:
    if times := re.search(r"\b(double|triple)\b", text):
        return now * (2 if times[1] == "double" else 3)
    if extra := more(text):
        return max(now + extra, 0)
    if REMOVE.search(text):
        return 0
    # "2 masala dosas", with one on the bill, is how many they want. "Add 2 masala dosas" is not.
    sets_it = points_back(text) or _AMOUNT_OF.search(text) or not adds(text)
    return quantity(f"just {text}" if is_number(text) else text) if sets_it else None


def says_more(text: str, dishes: list[dict]) -> bool:
    """Whether there is a word in it that is neither known here nor in the name of one of these dishes."""
    names = {
        word for dish in dishes for word in split_words(f"{dish['name']} {dish.get('restaurant_name', '')}")
    }
    unknown = [word for word in split_words(text) if not word.isdigit() and word not in _KNOWN | names]
    return any(word not in _KNOWN | names for word in closest_spelling(unknown, (_KNOWN | names) & ON_MENUS))


def understood(message: str) -> bool:
    """Whether the rules know every word of it: then they can answer about as well as a model."""
    words = set(split_words(without_people(without_rules(message))))
    return words <= _KNOWN | ON_MENUS | DIET_WORDS | SPICY_WORDS | CUISINE_WORDS.keys()


PUT_BACK = re.compile(
    r"\bundo\b|\b(?:put|add|bring|get|change|switch) (?:it|that|them|the [a-z]+(?: [a-z]+)?) back\b|\bwapas (?:dal|daal|add|rakh)\w*|"
    r"\b(?!(?:food|it|that|order|meal|everything) )[a-z]+ (?:one )?(?:was|were) (?:right|better|fine|ok(?:ay)?)\W*$|"  # "mutton was right"
    r"\bgo back\b(?! to (?:the )?(?:menu|start|options|list|other|others|beginning)\b)|\bprevious (?:one|version|cart|dish)\b"
)


BOTH = re.compile(
    r"\W*(?:(?:no|nah|nahi|wait|actually|sorry|ok|okay|hmm+|i (?:want|wanted|meant|said|need)|give me|get me)\W+)*(?:both|dono)(?: of them)?\W*(?:(?:please|pls|chahiye)\W*)?"
)


def taken_off(desk: Desk) -> list[tuple[dict, int]]:
    """What the last change took off: "vada pav", "no wait, pav bhaji", and then "no, both"."""
    there = {line["dish_id"] for line in desk.hands.cart["lines"]}
    return [(line, line["quantity"]) for line in desk.memory.before if line["dish_id"] not in there]


async def put_back(desk: Desk, message: str) -> str:
    """The cart as it was before the last change, also when the model made that change: "no, go back to the biryanis"."""
    old = {line["dish_id"]: line["quantity"] for line in desk.memory.before}
    gone = [line for line in desk.memory.before if line not in desk.hands.cart["lines"]]
    many = quantity(message) if len(gone) == 1 else None  # "add it back, but only one"
    said = await change_amounts(desk, [(line, many or line["quantity"]) for line in gone])
    new = [line for line in desk.hands.cart["lines"] if line["dish_id"] not in old]
    back = all(desk.line(line["dish_id"]) for line in gone)  # unless they are allergic to it now
    return await change_amounts(desk, [(line, 0) for line in new]) if back and new else said


async def change_amounts(desk: Desk, changes: list[tuple[dict, int]]) -> str:
    for line, amount in changes:
        change = {"dish_id": line["dish_id"], "quantity": amount, "mode": "set", "start_new_cart": True}
        outcome = await desk.hands.use("add_to_cart", change, desk.heard)
        if not outcome.ok:
            return phrases.for_people(outcome.data["message"])
    desk.hands.cart_changed = True  # "just the dosa" may change nothing, and the bill is still the answer
    return phrases.cart_now(desk.hands.cart, desk.memory.hinglish)
