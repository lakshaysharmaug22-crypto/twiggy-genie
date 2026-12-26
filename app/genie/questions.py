"""Questions with one right answer, such as "what's the total?" or "are there nuts in it?".

Code answers them from the data, at once and without a model. Every question stands right above its answer.
"""

import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace

from app.genie import phrases
from app.genie.amounts import COUNT, SOMEONE, how_many_for
from app.genie.choices import ASKS, ELSE, THE_OTHER, best_by, of_those
from app.genie.claims import without_questions
from app.genie.desk import Desk
from app.genie.edits import EVERYTHING, REMOVE, THEIR_PLATE, line_meant
from app.genie.foods import dishes_named, food_words, not_wanted
from app.genie.tools import different_dishes
from app.genie.words import (
    Heard,
    asks_about_it,
    asks_for_help,
    is_cancel,
    is_no,
    is_yes,
    listen,
    ordinal,
    several_options,
)
from app.rules.food import KNOWN_ALLERGENS, OTHER_FOODS, Diet, read_allergens, stricter, unrecorded
from app.rules.limits import MAX_QUANTITY
from app.services.catalog import CUISINE_WORDS, base_name, split_words

_FREE_ONES = re.compile(r"\b[a-z]+[ -]free (?:ones?|options?|versions?|things?)\b")  # "gluten free ones?"
_IN_THEM = re.compile(r"\bin (?:it|this|that|them|these|those)\b")  # "is there gluten in it?"


@dataclass
class Scene:
    """What a question can be about: the cart, the dishes on screen, and the restaurant they talked about last."""

    text: str
    lines: list[dict]
    offered: list[dict]
    place: str | None = None

    @property
    def _dishes(self) -> list[str]:
        """The dishes it names, without "nuts" or "dessert"."""
        no_dish = {*CUISINE_WORDS, "fried", "grilled"}  # "is it fried?"
        return [f for f in food_words(self.text) if unrecorded(read_allergens([f])) and f not in no_dish]

    @property
    def about_cart(self) -> bool:
        """Every dish it names is in the cart: "is the dosa spicy?" with a dosa in it, "does it have nuts?"."""
        there = [set(split_words(line["name"])) for line in self.lines]
        return bool(there) and all(
            any(set(split_words(food)) <= name for name in there) for food in self._dishes
        )

    @property
    def cards(self) -> list[dict]:
        """The dishes on screen that it is about: "does the first one have milk?", "is the vada spicy?", or all of them:
        "are these jain?"."""
        place, named = ordinal(self.text), self._dishes
        if place is not None:
            return self.offered[place:][:1]
        if not named:  # with a bill on screen, "is it spicy?" is about that
            about_all = asks_about_it(self.text) or _FREE_ONES.search(self.text) or _IN_THEM.search(self.text)
            return self.offered if not self.lines and about_all else []
        words = {word for food in named for word in split_words(food)}
        cards = [card for card in self.offered if words <= set(split_words(card["name"]))]
        return cards if len(cards) == 1 else []

    @property
    def _other_words(self) -> list[str]:
        """Without the dishes' own names: "is the butter chicken nut free?" asks about nuts, not about butter."""
        names = {word for line in self.lines for word in split_words(line["name"])}
        return [word for word in split_words(self.text) if word not in names]

    @property
    def allergens(self) -> list[str]:
        """The allergens it asks about, of those that restaurants label."""
        return [a for a in read_allergens([" ".join(self._other_words)]) if a in KNOWN_ALLERGENS]

    @property
    def not_labelled(self) -> list[str]:
        """And the foods that nobody labels, such as onion."""
        return [food for food in OTHER_FOODS if food in self._other_words]


def asked_about(scene: Scene) -> list[dict]:
    """The cards that a question is about. "Is the rogan josh ok for him?", and then "2 of those" means that one."""
    cards = scene.cards if ASKS.search(scene.text) else []
    for card in scene.offered:
        card["asked_about"] = cards == [card]
    return cards


Answer = Callable[[Desk, Scene], Awaitable[str]]
_QUESTIONS: list[tuple[Callable[[Scene], object], Answer]] = []


def _when(asked: Callable[[Scene], object]) -> Callable[[Answer], Answer]:
    """Ties a question to the function that answers it. The first one below that fits is the one."""

    def tie(answer: Answer) -> Answer:
        _QUESTIONS.append((asked, answer))
        return answer

    return tie


def question(
    message: str, lines: list[dict], offered: list[dict], place: str | None = None
) -> tuple[Answer, Scene] | None:
    """What answers a message without a model, or None when it needs a search, a choice or a model."""
    scene = Scene(message.lower().replace("’", "'").strip(), lines, offered, place)
    return next(((answer, scene) for asked, answer in _QUESTIONS if asked(scene)), None)


# ---- about an order

_CANCEL = re.compile(r"\bcancel\b.*\border\b|\border\b.*\bcancel\b")
_ABOUT_CANCELLING = re.compile(
    r"\b(?:how (?:do|can|to|much|long)|what if|what happens|when (?:do|can)|is it possible|kaise)\b.*\bcancel|\bcancel kaise\b|\b(?:too late|possible|able|allowed|time) to cancel\b|\bstill (?:be )?cancel|\b(?:can|could|may) i\b.*\bcancel|\bcancellation\b"
)
_LAST = re.compile(
    r"\bwhat (?:did|have) (?:i|we) (?:just |last )?order(?:ed)?\b|\bwhat was (?:my|our|the) (?:last |previous )?order\b|"
    r"\bdid (?:i|we) (?:spend|pay|have|get|eat) last time\b|\bwhat do (?:i|we) (?:usually|normally|always) (?:order|get|eat|have)\b|\b(?:what|how much) did (?:i|we) (?:spend|pay)\b|\b(?:order history|(?:my|past|previous) orders)\b"
)
_TRACK = re.compile(
    r"\b(?:track|where is|where's|wheres|status|kahan|kaha)\b.*\b(?:order|food|khana|rider|delivery)\b|\btrack\b|"
    r"\b(?:order|food|khana|rider|delivery)\b.*\b(?:kahan|kaha|status)\b|"
    r"\b(?:order|khana|food) (?:kab|nahi|abhi tak)\b.*\b(?:aa\w*|pahunch\w*)\b|"
    r"\b(?:order|food|delivery|khana) is (?:[a-z]+ )?late\b|^\W*status\W*$|\border (?:id|number|confirmed|placed)\b|\bon (?:the|its) way\b|\bpicked up\b|\bdid you (?:place|send) it\b|"
    r"\b(?:hasn't|has not|not) arrived\b|\btime left\b"
)
_MY_ORDER = re.compile(r"\b(?:show|view|see|check|what(?:'?s| is) in)\b.*\border\b")
_CHANGE_IT = re.compile(
    r"\b(?:change|edit|modify|update|add [a-z ]+ to) (?:my |the )?order\b|\b(?:change|edit|add)\b.*\bafter (?:(?:i|we) )?order(?:ing|ed)?\b|"
    r"\b(?:placed|made|ordered)\b.*\b(?:ago|already|earlier)\b.*\b(?:add|change|edit)\b|"
    rf"^\W*(?:(?:actually|wait|oh|sorry|no)\W+)+(?:(?:make (?:it|that)|get|i want|i need) )?{COUNT}(?: (?:plates?|of (?:it|them|those)))?\W*$"
)
_WHERE = re.compile(  # about the order, when there is nothing else on screen
    r"\bwhere(?:'s| is) (?:it|my|the)\b|^(?:(?:why|so|it's|its|it|is|that's|very|too|really|already|still|omg|ugh)?\W*)*late\b\W*(?:again|now|already)?\W*$|"
    r"^\W*(?:is it |it's |it is )?delayed\b|\b(?:order|food|delivery) (?:is |got |was )?delayed\b|\bstill waiting\b|\bnot (?:here|arrived|come)\b|"
    r"\bwas it (?:cancell?ed|placed|ordered)\b|\bdid (?:it|my order) (?:go through|get)\b|"
    r"\bhow (?:long|soon|much longer|many min\w*)\b|\bwhen (?:will|does|is) (?:it|my)\b|\bkab (?:tak )?\w+ga\b|\bkitn[aei] (?:time|der)\b"
)
_ORDER_ID = re.compile(r"\bTWG-[A-Z0-9]{8}\b", re.IGNORECASE)


async def _about_order(desk: Desk, tool: str, scene: Scene) -> str:
    order_id = _ORDER_ID.search(scene.text)
    outcome = await desk.hands.use(tool, {"order_id": order_id[0].upper()} if order_id else {})
    return phrases.for_people(outcome.data["message"])


@_when(lambda s: _ABOUT_CANCELLING.search(s.text))
async def how_to_cancel(desk: Desk, scene: Scene) -> str:
    """ "How do I cancel later?" asks something. It once cancelled the order."""
    return phrases.how_to_cancel(desk.memory.hinglish)


@_when(lambda s: _CANCEL.search(s.text) or (is_cancel(s.text) and not s.lines and not s.offered))
async def cancel(desk: Desk, scene: Scene) -> str:
    return await _about_order(desk, "cancel_order", scene)


@_when(
    lambda s: (
        _CHANGE_IT.search(s.text)
        and (not (s.lines or s.offered) or " after " in s.text)
        and not food_words(s.text)
    )
)
async def change_the_order(desk: Desk, scene: Scene) -> str:
    return phrases.no_changes(desk.memory.hinglish)


_COST_WHAT = re.compile(r"\bhow much (?:did (?:that|it|this) cost|was (?:that|it))\b")


@_when(
    lambda s: (
        _LAST.search(s.text)
        or (not s.lines and not s.offered and (_MY_ORDER.search(s.text) or _COST_WHAT.search(s.text)))
    )
)
async def last_order(desk: Desk, scene: Scene) -> str:
    outcome = await desk.hands.use("track_order")
    if not outcome.ok:
        return outcome.data["message"]
    return phrases.last_order(outcome.data, desk.memory.hinglish)


@_when(
    lambda s: (
        _TRACK.search(s.text)
        or (not s.lines and not s.offered and _WHERE.search(s.text) and not food_words(s.text))
    )
)
async def track(desk: Desk, scene: Scene) -> str:
    return await _about_order(desk, "track_order", scene)


# ---- about a restaurant, Genie, or the profile

_OPEN = re.compile(
    r"\b(?:open|closed|khul[aie]|band|tell me about|what kind of|how (?:is|good)|any good|details|describe|description)\b"
)
# every restaurant here has a name like Sweet Corner 85
_PLACE = re.compile(
    r"\b(?!you\b)[a-z]+ (?!(?:open|under|below|within|around|about|for|at|than|over|above|only|to|is|rs|max|upto|of|and|or|in)\b)"
    r"[a-z]+ \d{1,3}\b(?! ?(?:hours?|hrs?|x)\b)"
)
_ANYONE_OPEN = re.compile(
    r"\b(?:any(?:thing|one|body|where)|(?:which|what|any) (?:restaurants?|places?|kitchens?))\b.*\b(?:open|closed)\b|"
    r"\b(?:who|what)(?:'?s| is) (?:still )?open\b|\bkuch khul[aie]\b|\bhow many (?:restaurants?|places?)\b|"
    r"\bare you (?:guys |still )*open\b|\bdo you deliver (?:at night|late|now|on \w+days?|24)\b"
)
_KITCHENS = re.compile(
    r"\b(?:what|which)(?: (?:all|other|kinds?|types?|sorts?|of))* (?:cuisines?|kitchens?|food)\b.*\b(?:have|get|there|available|order|serve)\b"
)
_THERE = re.compile(r"\b(?:there|their|they|wahan)\b")
_MY_PROFILE = re.compile(
    r"^(?!.*\bcan (?:i|we|he|she) (?:eat|have|order|get)\b)(?:"
    r"\b(?:what|which|kya)\b.*\b(?:my|mera|meri) (?:address|budget|diet|allerg\w+|profile)\b|"
    r"\bwhere (?:will|do|are|is) (?:you|it|this|they) (?:be )?(?:deliver\w*|going|sen[dt])\b|"
    r"^\W*(?:(?:and|so|what(?:'?s| is)|which|my|the|delivery)\W+)*address\W*$|\bam i allergic\b|\bdo i have (?:any )?allerg\w+\b)"
)


@_when(lambda s: _OPEN.search(s.text) and _PLACE.search(s.text))
async def is_open(desk: Desk, scene: Scene) -> str:
    name = _PLACE.search(scene.text)[0]
    look = {"query": name, "include_closed": True, "limit": 3}
    found = (await desk.hands.use("search_restaurants", look, desk.heard)).data
    place = next((r for r in found["restaurants"] if r["name"].lower() == name), None)
    desk.memory.place = place and place["restaurant_id"]
    return phrases.is_open(place, name, desk.user.city, desk.memory.hinglish)


@_when(lambda s: _ANYONE_OPEN.search(s.text))
async def who_is_open(desk: Desk, scene: Scene) -> str:
    found = (await desk.hands.use("search_restaurants", {"limit": 20}, desk.heard)).data
    desk.offer(different_dishes(found["restaurants"]))
    return phrases.open_now(found["total_restaurants"], found["city"], desk.memory.hinglish)


@_when(lambda s: _KITCHENS.search(s.text) and not food_words(s.text))
async def what_kitchens(desk: Desk, scene: Scene) -> str:
    found = (await desk.hands.use("search_restaurants", {"limit": 20}, desk.heard)).data
    desk.offer(different_dishes(found["restaurants"]))
    return phrases.kitchens({r["cuisine"] for r in found["restaurants"]}, found["city"], desk.memory.hinglish)


@_when(lambda s: s.place and not s.lines and _THERE.search(s.text) and not food_words(s.text))
async def what_is_good_there(desk: Desk, scene: Scene) -> str:
    return _show(desk, await _best_of(desk, scene.place, set()), None)


_ITS_MENU = re.compile(
    r"\bwhat(?:'s| is| does| do| else)?\b.*\b(?:have|serve|sell|on (?:the|their) menu)\b|\bmenu\b"
)


@_when(
    lambda s: (
        s.offered and ordinal(s.text) is not None and _ITS_MENU.search(s.text) and not food_words(s.text)
    )
)
async def menu_of_that_one(desk: Desk, scene: Scene) -> str:
    """ "What does the first one have?", with three restaurants' dishes on screen."""
    if not (card := scene.offered[ordinal(scene.text) :][:1]):
        return _show(desk, scene.offered, desk.memory.instead_of)
    desk.memory.place = card[0]["restaurant_id"]
    return _show(desk, await _best_of(desk, card[0]["restaurant_id"], set()), desk.memory.instead_of)


@_when(
    lambda s: asks_for_help(s.text) and listen(s.text) == Heard()
)  # "I have 300 for two, what can you do?" orders
async def help_me(desk: Desk, scene: Scene) -> str:
    return phrases.help_text(desk.memory.hinglish)


@_when(lambda s: _MY_PROFILE.search(s.text))
async def my_profile(desk: Desk, scene: Scene) -> str:
    return phrases.about_you(desk.user, desk.memory.hinglish)


# ---- about what is on screen

_AROUND_ELSE = (
    set(
        """
        no nah nope nahi hmm ok okay actually yaar lol ugh sorry but i don't dont do not like want this that it these those them
        any of one show give find get me something anything some choice choices option options dish dishes what are there have
        without skip forget except than i've had tried already before yesterday last week recently
        you got is please plz then can see kuch dikhao batao chahiye they the a feeling really into craving meh ye yeh wo woh
        kya hai h hain thoda accha acha achha ate night morning today lunch dinner evening convinced impressed boring bored yuck ew eww gross nothing special too so bit kinda sounds looks that's it's
        """.split()
    )
    | ELSE
)
_DISLIKE = re.compile(
    r"^\W*(?:(?:no|nah|nope|that's|thats|that is|this is|it's)\W+)*not (?:this|that|these|those|them|it)(?: ones?)?\W*$|"
    r"\b(?:don'?t|do not) (?:like|want) (?:this|that|it|these|them|any)\b|\b(?:had|tried|ate) (?:this|that|it|these|them)\b|"
    r"\bnot (?:really )?(?:feeling|into|craving) (?:it|this|that|these|those)\b|\b(?:boring|bored|yuck|eww?|gross|nothing special)\b|^\W*(?:hmm+\W+)?meh\W*$|\b(?:yeh?|woh?) nahi\b"
)


_WANTS_IT = re.compile(
    r"\b(?:order|get|want|give|send)\b.*\b(?:but|and|then)\b"
)  # "order dabeli but remove the peanuts"
_CHANGE = re.compile(
    r"^\W*(?:(?:please|can you|ok)\W+)*(?:change|replace|swap) (?:the |my |that |this )?[a-z]+(?: [a-z]+)?\W*$"
)
_LEFT_OUT = re.compile(r"\b(?:without|skip|no|not(?! (?:fried|grilled))|forget|leave out)\b")


_ASKS_WHY = re.compile(r"\b(?:why|kyu?n)\b")
_REASON = re.compile(r",\s*(?:because|since|as|i|we|he|she|they|my \w+|every(?:one|body))\b[^,]*$")


def _only_not(scene: Scene) -> str:
    """'ok without coffee then' -> 'coffee', with a bill on screen and when the message says nothing else. A reason
    may follow: "no bhel puri, everyone's sick of it". The model once swapped a vada pav for that."""
    unwanted, text = not_wanted(scene.text), scene.text
    if (why := _REASON.search(text)) and not food_words(why[0]):
        text = text[: why.start()]
    around = set(re.findall(r"[a-z']+", text.replace(unwanted, "")))
    return unwanted if scene.lines and around <= _AROUND_ELSE else ""


_NOT_FOR_THEM = re.compile(  # "my wife doesn't like it", "he is allergic to it"
    rf"^\W*(?:(?:but|no|sorry|hmm+|oh|wait)\W+)*(?:(?:my|the|our) {SOMEONE}s?|s?he|they|i)(?: (?:doesn't|does not|don't|do not|didn't|won't|will not|can't)"
    r" (?:really )?(?:like|want|eat|have)|(?:'s|'m| is| am| are) allergic to) (?:it|this|that)\W*$"
)


def _wants_another(scene: Scene) -> bool:
    """Nothing but that: "something else", "any other options?", "nah i don't like that", "no dosa"."""
    if _NOT_FOR_THEM.search(scene.text):
        return True
    if unwanted := _only_not(scene):
        return line_meant(unwanted, scene.lines) is not None
    words = set(re.findall(r"[a-z']+", scene.text))
    if _CHANGE.search(scene.text) and scene.about_cart:  # "change the vada"
        return True
    return words <= _AROUND_ELSE and bool(words & ELSE or _DISLIKE.search(scene.text))


_NONE = re.compile(
    r"^\W*(?:(?:so|oh|ok|okay|really|what|wait|there's|is there)\W+)*no (?:any )?([a-z]+(?: [a-z]+)?)\?"
)


def goes_without(message: str, last_reply: str, lines: list[dict]) -> str:
    """ "No coffee? Fine, order", after "nothing matches 'coffee'": that question has its answer, so the rest counts.
    So does the rice in "no naan? then rice". And "no curd?" is no allergy to dairy then."""
    if not (asks := _NONE.match(message.lower())):
        return message
    rest, last, is_rule = message[asks.end() :].strip(), last_reply.lower(), listen(asks[0]) != Heard()
    not_there = f"matches '{asks[1]}'" in last
    if not not_there and (is_rule or asks[1] not in last):  # "no nuts?"
        return message
    if re.search(r"allerg|intoler|can't|cannot|avoid", rest.lower()):  # "no curd? I can't have it"
        return message
    if (instead := food_words(rest)) and not not_wanted(rest):
        there = lines and all(line_meant(food, lines) for food in instead)
        return rest if there else f"add {' and '.join(instead)}"
    if is_yes(rest) and re.search(r"\b(?:order|place|send|ship|book|go)\b", rest.lower()):
        return rest
    if not_there and (is_rule or is_yes(rest) or is_no(rest)):  # "no coffee? leave it" keeps the bill
        return "" if is_yes(rest) or is_no(rest) else rest
    return message


@_when(lambda s: (none := _NONE.search(s.text)) and food_words(none[1]) and not line_meant(none[1], s.lines))
async def is_there_none(desk: Desk, scene: Scene) -> str:
    """ "No chai?", after "nothing matches 'chai'". It once brought two veg biryanis for that."""
    look = {"query": " ".join(food_words(_NONE.search(scene.text)[1]))}
    found = (await desk.hands.use("search_restaurants", look, desk.heard)).data
    if found["exact_match"] and found["restaurants"]:
        return _show(desk, different_dishes(found["restaurants"]), None)
    if not scene.lines:
        desk.offer(scene.offered or different_dishes(found["restaurants"]), desk.memory.instead_of)
    return phrases.none_here(found["message"], bool(desk.memory.offered), desk.memory.hinglish)


@_when(
    lambda s: (
        not s.lines
        and not _ASKS_WHY.search(s.text)
        and (
            (REMOVE.search(s.text) and not _WANTS_IT.search(s.text))
            or (EVERYTHING.search(s.text) and not food_words(s.text))
            or _CART.search(s.text)
            or _TOTAL.search(s.text)
        )
    )
)
async def nothing_there(desk: Desk, scene: Scene) -> str:
    said = phrases.cart_now(desk.hands.cart, desk.memory.hinglish)
    if _TOTAL.search(scene.text) and desk.past.last_order:  # "bill please", after an order
        return f"{said} {await last_order(desk, scene)}"
    return said


@_when(
    lambda s: (
        (gone := _only_not(s))
        and _LEFT_OUT.search(s.text)
        and not line_meant(gone, s.lines)
        and not s.allergens
    )
)
async def not_in_it(desk: Desk, scene: Scene) -> str:
    [gone] = dishes_named(_only_not(scene))[:1]
    return phrases.not_in_cart(gone[0], desk.hands.cart, desk.memory.hinglish)


@_when(
    lambda s: (
        len(s.offered) > 1
        and ASKS.search(s.text)
        and best_by(s.text, of_those(s.text, s.offered))
        and listen(s.text)
        == Heard()  # "what do you recommend for someone who hates spicy food?" needs a new search
    )
)
async def which_is_best(desk: Desk, scene: Scene) -> str:
    those = of_those(scene.text, scene.offered)
    place, field, best = best_by(scene.text, those)
    dish = those[place]
    others = [d | {"asked_about": False} for d in scene.offered if d is not dish]
    dish = dish | {"asked_about": True}
    desk.offer([dish, *others], desk.memory.instead_of)  # first now, because a "yes" takes the first one
    return phrases.the_best(dish, field, best is max, desk.memory.hinglish)


@_when(lambda s: len(s.offered) > 1 and several_options(s.text, len(s.offered)))
async def several_cards(desk: Desk, scene: Scene) -> str:
    """ "Both", "the first two": in the cart if one restaurant has them, because one order comes from one."""
    cards = [scene.offered[place] for place in several_options(scene.text, len(scene.offered))]
    if len({card["restaurant_id"] for card in cards}) > 1:
        desk.offer(scene.offered, desk.memory.instead_of)
        return phrases.one_at_a_time(desk.memory.hinglish)
    for card in cards:
        change = {"dish_id": card["dish_id"], "quantity": 1, "mode": "set", "start_new_cart": True}
        outcome = await desk.hands.use("add_to_cart", change, desk.heard)
        if not outcome.ok:
            return phrases.for_people(outcome.data["message"])
    return phrases.cart_now(desk.hands.cart, desk.memory.hinglish)


@_when(lambda s: s.offered and THE_OTHER.search(s.text))
async def the_others(desk: Desk, scene: Scene) -> str:
    return _show(desk, scene.offered, desk.memory.instead_of)


@_when(lambda s: (s.lines or s.offered) and _wants_another(s))
async def something_else(desk: Desk, scene: Scene) -> str:
    """Dishes that are neither in the cart nor on screen: from the cart's restaurant if it has more, or else from any."""
    seen = {base_name(dish["name"]) for dish in [*scene.lines, *scene.offered]}
    instead_of = (line_meant(scene.text, scene.lines) or scene.lines[-1])["dish_id"] if scene.lines else None
    diet = next(iter((desk.memory.table or {}).get("diets", {})), None)
    diet = diet if len(scene.lines) > 1 and THEIR_PLATE.search(scene.text) else None
    if diet:  # "change the jain one", at a table with a Jain: theirs is the first line, and it stays Jain
        instead_of = scene.lines[0]["dish_id"]
    if scene.lines and (here := await _best_of(desk, desk.hands.cart_restaurant, seen, diet=diet)):
        return _show(desk, here, instead_of)
    found = (await desk.hands.use("search_restaurants", {"limit": 20}, desk.heard)).data
    places = [
        r | {"dishes": [d for d in r["dishes"] if base_name(d["name"]) not in seen]}
        for r in found["restaurants"]
    ]
    return _show(desk, different_dishes(places), instead_of)


_WITH_IT = re.compile(
    r"\bgo(?:es)? (?:well |good |nicely )?with (?:it|this|that|them)\b|\b(?:something|anything) with (?:it|this|that)\b|\badd (?:something|one more thing|another thing)(?: else| more)?(?=\W*(?:$|please\b|for\b))|\bshould i (?:add|get|order) (?:something|anything)\b"
)


@_when(lambda s: s.lines and _WITH_IT.search(s.text) and not _asks_about_another(s))
async def goes_with_it(desk: Desk, scene: Scene) -> str:
    """ "What goes well with this?": more from the same kitchen, and a tap adds it."""
    have = {base_name(line["name"]) for line in scene.lines}
    return _show(desk, await _best_of(desk, desk.hands.cart_restaurant, have), None)


_SURE = re.compile(
    r"^\W*(?:(?:are )?you |for )?(?:sure|certain|really|real|serious|seriously|pakka|sach)(?: about (?:it|that|this))?\W*\?\W*$"
)


@_when(lambda s: _SURE.search(s.text))
async def are_you_sure(desk: Desk, scene: Scene) -> str:
    """ "Sure?", after "the restaurant lists no egg in it": the same answer once more."""
    if desk.memory.on_screen:
        desk.offer(desk.memory.offered, desk.memory.instead_of)
    said = without_questions(desk.history[-1][1]) if desk.history else ""
    return phrases.sure(said, desk.memory.hinglish)


# ---- about what is in the cart. `check` prints the bill again under the answer.

_CART = re.compile(
    r"\b(?:show|view|see|open|check|what(?:'?s| is) in)\b.*\b(?:cart|order)\b|\bwhat did you (?:pick|choose|add|get)\b|"
    r"\bwhat(?:'?s| is) left\b|\bwho (?:gets|has|is getting) what\b|\bwhat(?:'?s| is| does| do) (?:each|every)(?: ?(?:person|one|body)| of us| of them)? (?:getting|gets?|having|has|have)\b|\brepeat (?:my |the )?order details\b|\bread (?:it|that|(?:my |the )?order) back\b"
)
_TOTAL = re.compile(
    r"^(?:(?:so|and|ok|what(?:'?s| is))\W+)*(?:the |my )?(?:(?:final|grand|full|whole|exact) )?(?:total|bill|amount)\b(?! of)"
)
_BILL = re.compile(  # the total and the time are on it
    r"\btotal\b|\b(?:delivery|arrival) time\b|\bwhat(?:'?s| is) (?:the |its |your )?(?:price|cost|rate)(?: again| now| please)*\W*$|^(?:the |and )?(?:price|cost)\W*$|^(?:the |my )?(?:(?:final|full|whole|exact) )?(?:bill|amount)\b|\b(?:how much|what)\b.*\b(?:cost|pay|owe|bill)\b|\bhow much (?:is|are|for) (?:it|this|that|all|everything|both|these|those|them|the two)\b|"
    r"\bkitn[aei] (?:hua|huye?|ho ?gaya|hoga|k[aei] (?:hai|h|hain)\b|ka hai|paisa|paise|rupaye|time|der)\b|^(?:(?:so|ok|okay|and)\W+)*how (?:much|many rupees|fast|quick|soon)(?: now| then| in all| in total| altogether| so far)*\W*$|\bhow (?:long|many min\w*)\b|"
    r"\bkab (?:tak )?(?:aa\w+|pahunch\w*|mil\w+|deliver\w*)\b|\bin time\b|\b(?:within|in|over|above|under) (?:my|the) budget\b|"
    r"\b(?:when )?(?:will|does|can) (?:it|this|they|(?:the |my )?food) (?:reach|come(?! with)|arrive|get here|be here)\b|"
    r"\bhow much (?:did you say|was (?:it|that))\b"
)
_SOONER = re.compile(
    r"\b(?:faster|quicker|sooner)\b|\b(?:fastest|quickest) you\b|\b(?:too|so) (?:long|slow)\b|\bcan't wait (?:that|so|this) long\b|"
    r"\b(?:thoda|aur|zyada) jaldi\b|\bjaldi (?:aa|mil|bhej|ho|pahunch)\w*\b|^\W*(?:fast|quick(?:ly)?|asap|jaldi|hurry(?: up)?)\W*$"
)
_PER_HEAD = re.compile(
    r"\bper (?:head|person|kid|child|guest|friend)\b|\bsplit\b|\b(?:pay|owe|cost|much)\b.*\beach\b|\bek (?:ka|bande ka) kitna\b"
)
_ONE_PLATE = re.compile(  # "how much is one?", with ten of them on the bill
    r"\bhow much (?:is|for) (?:just )?(?:one|a|1)(?: plate| piece)?\W*$|\b(?:price|cost) (?:of|for) (?:one|1)\W*$|\bper (?:plate|piece)\b|"
    r"\bek (?:plate )?(?:ka|ke|kitne) (?:kitna|kitne|ka)\W*$|"
    r"\bwhich (?:one |dish )?(?:is |costs? )?(?:the )?(?:more |most )?(?:costl\w+|expensive|pric(?:ey|ier|iest))\b"
)
_WHOSE = re.compile(  # "which one is the jain one?"
    r"\b(?:which\b.*|what\b.*\bfor the )\b(jain|veg|vegetarian|non[ -]?veg)\b"
)
_WHY = re.compile(
    r"\b(?:good|nice|decent|reliable|trusted) (?:restaurant|place|kitchen)\b|\bis (?:that|this|the) (?:restaurant|place|kitchen) (?:any |really )?(?:good|nice|ok|okay|clean|reliable)\b|\bdo you (?:really )?recommend (?:it|this|that)\b|\bwhy (?:is )?(?:this|that|it|you|did you|do you|have you)\b|^why\W*$|\b(?:yeh?|yahi) (?:hi )?kyu?n?\b|\bkyu?n (?:yeh?|yahi)\b|"
    r"\b(?:what(?:'?s| is) the|how is the|hows the) (?:rating|review)|\bpopular\b|\bwhich (?:one )?would you (?:eat|pick|choose|have|get|order|take)\b|\b(?:how many|any|the|good) reviews?\b|\bpeople (?:say|think|like|order\w*|have ordered|start|usually|normally)\b|\bis (?:this|that|it) (?:really )?(?:the (?:one|best|top|highest)\b|(?:well |highly )?rated|(?:any )?good\b(?! for)|worth it)"
)
_HOW_FAR = re.compile(
    r"\bhow (?:far|close|near)\b|\bdistance\b|\bwho (?:makes|made|cooks|sells) (?:it|this)\b|\bkitn[ai] (?:door|dur)\b|\bwhere is (?:the |this |that )?(?:restaurant|place|it from)\b|"
    r"\bwhat(?:'?s| is) (?:the |that )?(?:restaurant|place)(?:'s)? (?:called|name)\b|\bname of the (?:restaurant|place)\b|"
    r"\b(?:which|what) (?:restaurant|place|kitchen) (?:is|makes) (?:it|this|that)\b|^\W*(?:and )?(?:from )?(?:which|what) (?:restaurant|place)\W*$"
)
_IN_IT = re.compile(
    r"\b(?:it|this|that|these|they|first one|contains?|safe|is there|are there|isme(?:in)?|is mein|yeh?|toh? nahi|(?:ok|okay|fine) for|right(?=\W*$)|"
    r"can (?:i|he|she|they|my \w+) (?:eat|have))\b"
)
_FACT = re.compile(
    r"\btell me (?:more |something )?about (?:it|this|that|these)\b|\bincluded\b|\bdescribe (?:it|this|that)\b|"
    r"\b(?:(?:ok|okay|fine|good|alright|safe) for|spic\w+|teekha|tikha|fried|grilled|baked|veg|vegetarian|vegan|jain|meat|in it|inside|ingredients?|"
    r"kya hai (?:yeh?|woh?)|(?:yeh?|woh?) kya hai|is ?me(?:in)? kya)\b"
)
_ELSEWHERE = re.compile(
    r"\b(?:different|another|other|not (?:from )?(?:this|that)) (?:restaurants?|places?|kitchens?)\b"
    r"|\b(?:kisi aur|dusre|doosre|dusri|doosri) (?:restaurant|jagah)\b"
)


@_when(lambda s: len(s.lines) == 1 and how_many_for(s.text) and not _asks_about_another(s))
async def how_many_fit(desk: Desk, scene: Scene) -> str:
    """ "How many can I get for 400?" A yes to the answer takes that many, and then the bill asks for its own yes."""
    [line], limit = scene.lines, how_many_for(scene.text)
    many = min(limit // line["unit_price"], MAX_QUANTITY)
    if many and many != line["quantity"]:
        [dish] = await _on_menu(desk, [line])
        place = {
            "restaurant_id": desk.hands.cart_restaurant,
            "restaurant_name": desk.hands.cart["restaurant_name"],
        }
        desk.offer([dish | place], line["dish_id"])
        desk.memory.many = many
    return phrases.how_many_fit(line, many, limit, desk.memory.hinglish)


_ONLY_THAT = re.compile(
    r"\bhow much (?:is|for|would be)(?: just| only)? (?:the |one |a )?(?!it\b|this\b|that\b|all\b)[a-z]+"
)


@_when(
    lambda s: (
        len(s.lines) > 1
        and _ONLY_THAT.search(s.text)
        and not listen(s.text).max_price
        and len(food_words(s.text)) == 1
        and s.about_cart
    )
)
async def that_plate(desk: Desk, scene: Scene) -> str:
    """ "How much for only the paneer?", with rice next to it. It once swapped the paneer for another."""
    return phrases.one_plate([line_meant(scene.text, scene.lines)], desk.memory.hinglish)


@_when(lambda s: s.lines and _ONE_PLATE.search(s.text))
async def one_plate(desk: Desk, scene: Scene) -> str:
    return phrases.one_plate(scene.lines, desk.memory.hinglish)


@_when(lambda s: s.lines and _PER_HEAD.search(s.text) and not listen(s.text).max_price)
async def per_head(desk: Desk, scene: Scene) -> str:
    plates = sum(line["quantity"] for line in scene.lines)
    people = desk.memory.table["people"] if desk.memory.table else plates
    return phrases.per_head(desk.hands.cart, people, desk.memory.hinglish)


@_when(lambda s: s.lines and _CART.search(s.text) and not _WHOSE.search(s.text) and not food_words(s.text))
async def the_cart(desk: Desk, scene: Scene) -> str:
    return phrases.cart_now(desk.hands.cart, desk.memory.hinglish)


@_when(lambda s: s.lines and _SOONER.search(s.text) and not food_words(s.text))
async def sooner(desk: Desk, scene: Scene) -> str:
    """ "That's too slow": what arrives before it, or that nothing does."""
    minutes, hinglish = desk.hands.cart["eta_minutes"], desk.memory.hinglish
    want = {"max_eta_minutes": minutes - 1, "sort_by": "eta"}
    found = (await desk.hands.use("search_restaurants", want, desk.heard)).data
    if not found["exact_match"] or not found["restaurants"]:
        return phrases.nothing_sooner(hinglish)
    desk.offer(different_dishes(found["restaurants"]), scene.lines[-1]["dish_id"])
    return phrases.sooner(minutes, hinglish)


_CHEAPEST = re.compile(
    r"^\W*(?:(?:so|and|but|hmm+|ok|okay|wait)\W+)*is (?:it|this|that) (?:really )?(?:the |your )?(?:cheapest|lowest)\b"
)


@_when(lambda s: s.lines and _CHEAPEST.search(s.text) and not _asks_about_another(s))
async def is_it_the_cheapest(desk: Desk, scene: Scene) -> str:
    """It once took that question for a wish, and swapped the paneer for chole bhature."""
    line = scene.lines[-1]
    name = base_name(line["name"])
    look = {"query": name, "sort_by": "price", "limit": 1}
    found = (await desk.hands.use("search_restaurants", look, desk.heard)).data
    [least] = different_dishes(found["restaurants"], 1) or [line | {"price": line["unit_price"]}]
    if least["price"] >= line["unit_price"]:
        return phrases.the_cheapest(name, desk.memory.hinglish)
    desk.offer([least], line["dish_id"])
    return phrases.the_best(least, "price", False, desk.memory.hinglish)


def _asks_about_another(scene: Scene) -> bool:
    """ "Crab sounds fancy, how much is it?", with a prawn curry on the bill."""
    return any(line_meant(food, scene.lines) is None for food in food_words(scene.text))


@_when(
    lambda s: (
        s.about_cart
        and _BILL.search(s.text)
        and listen(s.text).max_total is None
        and not _asks_about_another(s)
    )
)
async def the_bill(desk: Desk, scene: Scene) -> str:
    desk.hands.cart_changed = True  # makes `check` print it
    limit, total = desk.heard.max_total or desk.user.default_budget, desk.hands.cart["total"]
    if "budget" in scene.text and limit and total <= limit:  # above it, the bill says so itself
        return phrases.in_budget(total, limit, desk.memory.hinglish)
    return ""


@_when(lambda s: s.about_cart and _WHOSE.search(s.text))
async def whose(desk: Desk, scene: Scene) -> str:
    kind = _WHOSE.search(scene.text)[1]
    return phrases.whose(await _on_menu(desk, scene.lines), kind, desk.memory.hinglish)


@_when(lambda s: s.about_cart and _WHY.search(s.text))
async def why(desk: Desk, scene: Scene) -> str:
    [dish] = await _on_menu(desk, [line_meant(scene.text, scene.lines) or scene.lines[-1]])
    return phrases.why(dish, desk.user, desk.heard, desk.memory.hinglish)


@_when(lambda s: s.lines and _HOW_FAR.search(s.text))
async def how_far(desk: Desk, scene: Scene) -> str:
    menu = await desk.hands.use("get_menu", {"restaurant_id": desk.hands.cart_restaurant}, desk.heard)
    return phrases.how_far(menu.data["restaurant"], desk.memory.hinglish)


_HAS_MEAT = re.compile(  # "does it have chicken in it?", with an egg biryani on the bill
    r"\b(?:(?:does|has|is) (?:it|this|that)|(?:do|are) (?:they|these|those))\b.*\b(?:meat|chicken|mutton|fish|beef|pork)\b|"
    r"\b(?:meat|chicken|mutton|fish|beef|pork) in (?:it|this|that|there|them|these|those)\b"
)


@_when(lambda s: (s.lines or s.offered) and _HAS_MEAT.search(s.text))
async def has_meat(desk: Desk, scene: Scene) -> str:
    return phrases.labels(scene.lines or scene.offered)


_SAME_PLACE = re.compile(
    r"\b(?:from|in|at) (?:the |a |just )?(?:same|one|single) (?:place|restaurant|kitchen|shop|outlet)\b"
)


@_when(lambda s: s.lines and _SAME_PLACE.search(s.text) and not food_words(s.text))
async def same_place(desk: Desk, scene: Scene) -> str:
    return phrases.same_place(desk.hands.cart["restaurant_name"], desk.memory.hinglish)


_HOURS = re.compile(
    r"\b(?:opening |closing )?(?:hours|timings?)\b|\b(?:open|closed|close|closing)\b.*\b(?:till|until|late|now|when)\b|"
    r"\b(?:when|till|until|still|kab)\b.*\b(?:open|close|closes|closing|khul\w*|band)\b|"
    r"\b(?:is|are) (?:it|this|that|they|the (?:restaurant|place|kitchen)) (?:open|closed)\b"
)


@_when(lambda s: s.lines and ASKS.search(s.text) and _HOURS.search(s.text))
async def hours(desk: Desk, scene: Scene) -> str:
    menu = await desk.hands.use("get_menu", {"restaurant_id": desk.hands.cart_restaurant}, desk.heard)
    return phrases.hours(menu.data["restaurant"], desk.memory.hinglish)


_IT = re.compile(
    r"\b(?:does|has|is) (?:it|this|that)\b|\bin (?:it|this|that)\b|\bis ?me(?:in)?\b|\bhai (?:kya|na)\b"
)
_NOT_FOR_JAINS = {"onion", "garlic", "aloo"}
_PRICE = re.compile(r"\b(?:how much|price|cost)\b")  # "crab sounds fancy, how much is it?"
_LOOKS_FOR = re.compile(  # "anything with egg in it?" and "is there any chicken without dairy?" want a dish
    r"^\W*(?:is|are) there (?:any|some)\b(?!.*\bin (?:it|this|that|these|those)\b)|"
    r"^\W*(?:(?:is there|do you have|have you got|got) )?(?:anything|something)\b|^\W*(?:got|do you have)\b"
)


@_when(
    lambda s: (
        s.not_labelled
        and ASKS.search(s.text)
        and not _LOOKS_FOR.search(s.text)
        and ((s.lines and _IT.search(s.text)) or ((s.about_cart or s.offered) and _IN_IT.search(s.text)))
    )
)
async def nobody_labels_that(desk: Desk, scene: Scene) -> str:
    jain = scene.lines and all(line["jain_friendly"] for line in scene.lines)
    if jain and set(scene.not_labelled) <= _NOT_FOR_JAINS:
        return phrases.jain_friendly(len(scene.lines), desk.memory.hinglish)
    return phrases.not_labelled(scene.not_labelled, desk.memory.hinglish)


_HOW_LONG = re.compile(r"\bhow (?:long|soon|fast|many min\w*)\b|\bkitn[aei] (?:time|der|minute)\b")
_ON_THE_CARD = re.compile(
    r"^\W*(?:and|aur|what about|how about)\b.*\?|\b(?:how much|price|cost|rat(?:ed|ings?))\b"
)


@_when(
    lambda s: (
        s.cards
        and ASKS.search(s.text)
        and (s.allergens or _FACT.search(s.text) or _ON_THE_CARD.search(s.text) or _HOW_LONG.search(s.text))
    )
)
async def about_the_cards(desk: Desk, scene: Scene) -> str:
    """Said by code, because whether a dish has nuts in it is no question for a model."""
    if scene.allergens and desk.memory.refused and _IN_THEM.search(scene.text) and desk.history:
        return without_questions(desk.history[-1][1])  # "it" is the vada pav that was left out, and no card
    cards = asked_about(scene)
    if _HOW_LONG.search(scene.text):
        return phrases.how_long(cards, desk.memory.hinglish)
    if scene.allergens:
        return phrases.contains(cards, scene.allergens, desk.memory.hinglish)
    return phrases.labels(cards)


@_when(
    lambda s: (
        s.about_cart
        and ASKS.search(s.text)
        and _IN_IT.search(s.text)
        and s.allergens
        and not _LOOKS_FOR.search(s.text)
        and not _PRICE.search(s.text)
    )
)
async def contains(desk: Desk, scene: Scene) -> str:
    """ "Are there nuts in it?" If so, dishes without them are one tap away. The model once
    wrote that it takes the dish out, and left it in."""
    said = phrases.contains(scene.lines, scene.allergens, desk.memory.hinglish)
    has_it = next((line for line in scene.lines if set(scene.allergens) & set(line["allergens"])), None)
    if has_it is None:
        return said
    menu = await _best_of(desk, desk.hands.cart_restaurant, {base_name(has_it["name"])}, scene.allergens)
    if not menu:
        return said
    [same] = await _on_menu(desk, [has_it])
    place = {
        "restaurant_id": desk.hands.cart_restaurant,
        "restaurant_name": desk.hands.cart["restaurant_name"],
    }
    desk.offer([*menu[:2], same | place], has_it["dish_id"])  # a mere "ok" takes the safe one
    return f"{said} {phrases.without_it(len(menu[:2]), desk.memory.hinglish)}"


@_when(
    lambda s: (
        s.about_cart
        and (asks_about_it(s.text) or re.search(r"\btell me\b|\bincluded\b", s.text))
        and _FACT.search(s.text)
    )
)
async def facts(desk: Desk, scene: Scene) -> str:
    return phrases.labels(scene.lines)


@_when(lambda s: s.about_cart and _ELSEWHERE.search(s.text))
async def elsewhere(desk: Desk, scene: Scene) -> str:
    """ "I want it from a different restaurant": the same dish, from the best other place that has it."""
    line, here = line_meant(scene.text, scene.lines) or scene.lines[-1], desk.hands.cart_restaurant
    name = base_name(line["name"])
    found = (await desk.hands.use("search_restaurants", {"query": name, "limit": 20}, desk.heard)).data
    others = [r for r in found.get("restaurants", []) if found["exact_match"] and r["restaurant_id"] != here]
    if not others:
        return phrases.only_here(name, desk.hands.cart["restaurant_name"], desk.memory.hinglish)
    place = max(others, key=lambda r: r["dishes"][0]["rating"])
    dish = place["dishes"][0] | {"restaurant_name": place["name"]}
    change = {"dish_id": dish["dish_id"], "quantity": line["quantity"], "start_new_cart": True}
    outcome = await desk.hands.use("add_to_cart", change, desk.heard)
    if not outcome.ok:
        return phrases.for_people(outcome.data["message"])
    return phrases.picked(dish, line["quantity"], desk.memory.hinglish)


# ---- what those answers look up


async def _best_of(
    desk: Desk,
    restaurant_id: str,
    but_not: set[str],
    without: list[str] | None = None,
    diet: Diet | None = None,
) -> list[dict]:
    """The best-rated dishes of one restaurant that this user may eat and pay."""
    heard = replace(desk.heard, diet=stricter(diet, desk.heard.diet)) if diet else desk.heard
    menu = (await desk.hands.use("get_menu", {"restaurant_id": restaurant_id}, heard)).data
    limit, wait = desk.heard.max_price or desk.heard.max_total or math.inf, desk.heard.max_eta or math.inf
    fits = [
        dish
        for dish in sorted(menu["dishes"], key=lambda d: -d["rating"])
        if dish["can_order"] and dish["price"] <= limit and base_name(dish["name"]) not in but_not
        if dish["eta_minutes"] <= wait
        if not set(without or ()) & set(dish["allergens"])
    ]
    return different_dishes([menu["restaurant"] | {"dishes": fits}])


async def _on_menu(desk: Desk, lines: list[dict]) -> list[dict]:
    """The dishes in the cart with everything the menu says about them, such as the rating."""
    menu = await desk.hands.use("get_menu", {"restaurant_id": desk.hands.cart_restaurant}, desk.heard)
    dishes = {dish["dish_id"]: dish for dish in menu.data["dishes"]}
    return [dishes[line["dish_id"]] for line in lines]


def _show(desk: Desk, dishes: list[dict], instead_of: str | None) -> str:
    desk.offer(dishes, instead_of)
    hinglish = desk.memory.hinglish
    return phrases.choices(len(dishes), hinglish) if dishes else phrases.nothing_else(hinglish)
