"""What code does at once, with or without a model: changes of an amount, and questions with one right answer.

"Make it two" and "what's the total?" leave nothing to choose. A model needs a second or two for them and uses up free
quota, and once it wrote "I've removed the biryani for you" with the biryani still in the cart.
"""

import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.genie import phrases
from app.genie.amounts import NUMBER_WORDS, is_number, more, quantity, without_people
from app.genie.desk import Desk
from app.genie.foods import DIET_WORDS, ON_MENUS, dishes_named, food_words, not_wanted
from app.genie.tools import different_dishes
from app.genie.words import (
    AROUND_YES,
    SMALL_TALK,
    YES,
    Heard,
    adds,
    any_will_do,
    asks_about_it,
    asks_for_help,
    is_cancel,
    leaves_it_to_you,
    listen,
    points_back,
    which_option,
    without_rules,
)
from app.rules.food import KNOWN_ALLERGENS, OTHER_FOODS, problems, read_allergens, unrecorded
from app.services.catalog import (
    CUISINE_WORDS,
    FILLER,
    SPICY_WORDS,
    base_name,
    closest_spelling,
    split_words,
)

# ------------------------------------------------------------ changes of an amount

REMOVE = re.compile(  # also "cancel the vada pav", but not "cancel the order"
    r"\b(?:remove|delete|drop|skip|leave out|take out|hata ?o|hata do|nikal do|chh?odo|rehne do|"
    r"cancel (?!(?:the |my |this |that |last )*(?:order|it|that|this)\b)(?=\w))"
)
_EVERYTHING = re.compile(
    r"\b(?:remove|delete|clear|empty|take out|hata do|hatao)\b.*\b(?:everything|all|sab|cart)\b|"
    r"\b(?:sab|cart) (?:kuch )?(?:hata do|hatao|khaali)\b|\bstart (?:over|again|afresh)\b|"
    r"^\W*(?:please )?(?:empty|clear)(?: (?:it|that|out))*\W*(?:please)?\W*$"
)
_ONLY_THE = re.compile(  # "just the dosa then", "remove everything except the dosa"
    r"\b(?:just|only|sirf) (?:the|that|this)\b|\beverything (?:except|but)\b|\bkeep (?:just|only)\b"
)
_AMOUNT_OF = re.compile(
    r"\b(?:make|change|set) (?!me\b)"
)  # "make the biryani two", but not "make me two biryanis"
_KNOWN = set(
    split_words(
        """
        make change set it them that this those these to just only sirf remove delete drop skip leave take out off hata hatao nikal
        add more less fewer kam another plate portion serving then but instead actually oh wait sorry no not quantity x double
        everything all cart clear empty start over again afresh sab one too much many enough ll d ve re m s gimme lemme with wahi
        nahi nahin hi aur chhodo chodo rehne keep except
        arrive arriving deliver delivery fast quick soon time cancel lot bit
        """
    )
) | {
    word
    for words in (NUMBER_WORDS, YES, AROUND_YES, FILLER, SMALL_TALK)
    for w in words
    for word in split_words(w)
}
_NEXT_PART = re.compile(  # "ek aur" is one more, and so is "and one for my wife"
    r"(?<=\S)\s*(?:[,.;!]|\band\b|\baur\b(?!\W*$)|\bthen\b)+\s*"
)


def first_part(message: str) -> tuple[str, str]:
    """'make it 2 and add a vada' -> 'make it 2', 'add a vada'."""
    pieces = [piece for piece in _NEXT_PART.split(message.lower(), maxsplit=1) if piece.strip()]
    return (pieces[0], pieces[1] if len(pieces) > 1 else "") if pieces else ("", "")


def line_meant(text: str, lines: list[dict]) -> dict | None:
    """The line that a message means: the one it names, or the last one when it names no food at all."""
    in_cart = {word for line in lines for word in split_words(line["name"])}
    words = set(closest_spelling(split_words(text), in_cart))
    score, line = max(
        ((len(words & set(split_words(x["name"]))), x) for x in lines), key=lambda s: s[0], default=(0, None)
    )
    if score:
        return line
    return lines[-1] if lines and not food_words(text) else None


def amounts(message: str, lines: list[dict]) -> list[tuple[dict, int]] | None:
    """Which lines change and to how many: 'make it two', 'one less', 'remove the vada', 'just the dosa'.

    None when the message says anything else, so that it goes to the model or the planner.
    """
    text = message.lower()
    line = line_meant(text, lines)
    says_more = len(dishes_named(text)) > 1 or _says_more(without_people(text), lines)
    if line is None or says_more or asks_about_it(text):  # "is this enough for two?" changes nothing
        return None
    if _ONLY_THE.search(text) and (food_words(text) or not_wanted(text)):
        return [(other, 0) for other in lines if other is not line]
    if _EVERYTHING.search(text):
        return [(line, 0) for line in lines]
    if extra := more(text):
        return [(line, max(line["quantity"] + extra, 0))]
    many = 0 if REMOVE.search(text) else quantity(f"just {text}" if is_number(text) else text)
    # "2 masala dosas", with one on the bill, is how many they want. "Add 2 masala dosas" is not.
    sets_it = many == 0 or points_back(text) or _AMOUNT_OF.search(text) or not adds(text)
    return [(line, many)] if many is not None and sets_it else None


def _says_more(text: str, dishes: list[dict]) -> bool:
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


async def change_amounts(desk: Desk, changes: list[tuple[dict, int]]) -> str:
    for line, amount in changes:
        change = {"dish_id": line["dish_id"], "quantity": amount, "mode": "set"}
        outcome = await desk.hands.use("add_to_cart", change, desk.heard)
        if not outcome.ok:
            return phrases.for_people(outcome.data["message"])
    desk.hands.cart_changed = True  # "just the dosa" may change nothing, and the bill is still the answer
    return phrases.cart_now(desk.hands.cart, desk.memory.hinglish)


# ------------------------------------------------------------ which dish on screen

# "The cheaper one", "which has the best rating?": the field, and whether the highest or the lowest is meant.
_BY = [
    (
        "rating",
        max,
        re.compile(
            r"\b(?:best|highest|top|better)\b(?:[ -]?(?:rat\w+|review\w*))?|\b(?:recommend|suggest)\b|"
            r"\b(?:would|do) you (?:pick|choose|take|prefer)\b"
        ),
    ),
    ("price", min, re.compile(r"\b(?:cheap(?:er|est)?|(?:least|less) expensive|lowest price|sast[aei])\b")),
    ("eta_minutes", min, re.compile(r"\b(?:fast(?:er|est)?|quick(?:er|est)?|soonest)\b")),
    ("spice_level", max, re.compile(r"\b(?:spicier|spiciest|(?:most|more|the) spicy|hottest)\b")),
    ("spice_level", min, re.compile(r"\b(?:milder|mildest|the mild|(?:least|less) spicy)\b")),
]
_THE_ONE = re.compile(
    r"\b(?:the|that)\b.*\bone\b|\b(?:the|that) \w+est\b|\b(?:wala|wali)\b|^\W*\w+est(?: one)?\W*$"
)
_TAKE_IT = re.compile(  # "ok add it" with dishes on screen. With a bill on screen it is not a yes.
    r"^(?:(?:ok(?:ay)?|yes|yeah|fine|sure|great|cool|nice|lovely|perfect|sounds good)\W+)*(?:i'll |i want |let's )?(?:add|take|get|give|have|try|order|do|go (?:with|for))?"
    r"(?: me)? ?(?:it|that|this|one)(?: one)?(?: for (?:him|her|them|me|us))?"
    r"\W*(?:then|please)?\W*$|^(?!.*(?:n't|not)\b).*\bkeep (?:it|that|this)\W*$"
)
_ASKS = re.compile(
    r"\?\s*$|\bkya\W*$|^(?:(?:so|and|but|wait|ok|okay)\W+)*"
    r"(?:(?:is|are|does|do (?:you|they|i|we)|will|can|any|kya|has|which|why)\b|(?:how|what|who|where|when)(?:'?s)?\b|tell me)"
)
_ASKS_FOR = re.compile(r"^(?:can|could|may) (?:i|we|you) (?:please )?(?:get|have|try|order|add|take|give)\b")


THE_OTHER = re.compile(r"\bthe other(?: one| dish)?\W*(?:please|then|instead)?\W*$")


def takes_it(message: str) -> bool:
    return bool(_TAKE_IT.search(message.lower()))


def takes_what_is_there(message: str, lines: list[dict]) -> bool:
    """'fine, I'll take the paneer', with that paneer on the bill already. The model once added a second one."""
    text = message.lower()
    another = _ELSE & set(re.findall(r"[a-z]+", text))  # "not that one, something else with paneer"
    asks_for_more = adds(text) or quantity(text) or more(text) or _ASKS.search(text) or another
    names_it = food_words(text) and all(line_meant(food, lines) for food in food_words(text))
    return (
        takes_it(text)
        or any_will_do(text)
        or bool(names_it and not asks_for_more and not _says_more(text, lines))
    )


def _of_those(text: str, offered: list[dict]) -> list[dict]:
    """The dishes on screen that a question is about: only the biryanis in "which biryani is the best?"."""
    foods = set(split_words(" ".join(food_words(text))))
    return [dish for dish in offered if foods <= set(split_words(dish["name"]))]


def _best_by(text: str, offered: list[dict]) -> tuple[int, str, object] | None:
    """Where the best dish is, by which field, and whether that is its highest or lowest value."""
    for field, best, words in _BY:
        if offered and words.search(text):
            values = [dish[field] for dish in offered]
            return values.index(best(values)), field, best
    return None


def choice(message: str, offered: list[dict]) -> int | None:
    """Which of the dishes on screen is meant: 'the second one' -> 1, 'the vada please' or 'the cheaper one' ->
    wherever that is. None for a question, and for a message that says more than which one and how many."""
    text = message.lower().replace("’", "'").strip()
    if not offered:
        return None
    if takes_it(text) or leaves_it_to_you(text):
        return 0
    if len(offered) == 1 and (THE_OTHER.search(text) or (quantity(text) and not _says_more(text, offered))):
        return 0  # "get 3", of the one dish on screen
    if _ASKS.search(text) and not _ASKS_FOR.search(text):
        return None
    option = which_option(message)
    if option is not None:
        return option if option < len(offered) else None
    foods = set(split_words(" ".join(food_words(text))))
    if foods - CUISINE_WORDS.keys():
        named = [
            n
            for n, dish in enumerate(offered)
            if foods <= set(split_words(f"{dish['name']} {dish['restaurant_name']}"))
        ]
        return named[0] if len(named) == 1 and not _says_more(text, offered) else None
    if found := _best_by(text, offered) if _THE_ONE.search(text) else None:
        return found[0]
    return _one_that_fits(text, offered) if re.search(r"\bone\b", text) else None


def _one_that_fits(text: str, offered: list[dict]) -> int | None:
    """'one without nuts please', 'the veg one' -> the first that is."""
    heard = listen(text)
    if heard == Heard() or _says_more(without_rules(text), offered):
        return None
    fits = (
        n
        for n, dish in enumerate(offered)
        if not problems(dish, heard.diet or "nonveg", heard.avoid)
        and dish["price"] <= (heard.max_price or heard.max_total or math.inf)
        and (heard.min_spice or 0) <= dish["spice_level"]
        and dish["spice_level"] <= (5 if heard.max_spice is None else heard.max_spice)
    )
    return next(fits, None)


# ------------------------------------------------------------ questions with one right answer


@dataclass
class Scene:
    """What a question can be about: the cart, the dishes on screen, and the restaurant they talked about last."""

    text: str
    lines: list[dict]
    offered: list[dict]
    place: str | None = None

    @property
    def about_cart(self) -> bool:
        """Every dish it names is in the cart: "is the dosa spicy?" with a dosa in it, "does it have nuts?"."""
        foods = [
            f for f in food_words(self.text) if unrecorded(read_allergens([f])) and f not in CUISINE_WORDS
        ]
        return bool(self.lines) and all(line_meant(food, self.lines) for food in foods)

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
_LAST = re.compile(
    r"\bwhat (?:did|have) (?:i|we) (?:just |last )?order(?:ed)?\b|\bwhat was (?:my|our|the) (?:last |previous )?order\b|"
    r"\bdid (?:i|we) (?:spend|pay|have|get|eat) last time\b"
)
_TRACK = re.compile(
    r"\b(?:track|where is|where's|wheres|status|kahan|kaha)\b.*\b(?:order|food|khana|rider|delivery)\b|\btrack\b|"
    r"\b(?:order|food|khana|rider|delivery)\b.*\b(?:kahan|kaha|status)\b|"
    r"\b(?:order|khana|food) (?:kab|nahi|abhi tak)\b.*\b(?:aa\w*|pahunch\w*)\b"
)
_WHERE = re.compile(  # about the order, when there is nothing else on screen
    r"\bwhere(?:'s| is) (?:it|my|the)\b|\b(?:late|delayed|still waiting)\b|\bnot (?:here|arrived|come)\b|"
    r"\bhow (?:long|soon|much longer)\b|\bwhen (?:will|does|is) (?:it|my)\b|\bkab (?:tak )?\w+ga\b|\bkitn[ae] (?:time|der)\b"
)
_ORDER_ID = re.compile(r"\bTWG-[A-Z0-9]{8}\b", re.IGNORECASE)


async def _about_order(desk: Desk, tool: str, scene: Scene) -> str:
    order_id = _ORDER_ID.search(scene.text)
    outcome = await desk.hands.use(tool, {"order_id": order_id[0].upper()} if order_id else {})
    return phrases.for_people(outcome.data["message"])


@_when(lambda s: _CANCEL.search(s.text) or (is_cancel(s.text) and not s.lines and not s.offered))
async def cancel(desk: Desk, scene: Scene) -> str:
    return await _about_order(desk, "cancel_order", scene)


@_when(lambda s: _LAST.search(s.text))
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

_OPEN = re.compile(r"\b(?:open|closed|khul[aie]|band)\b")
_PLACE = re.compile(r"\b[a-z]+ [a-z]+ \d{1,3}\b")  # every restaurant here has a name like Sweet Corner 85
_ANYONE_OPEN = re.compile(
    r"\b(?:any(?:thing|one|body|where)|(?:which|what|any) (?:restaurants?|places?|kitchens?))\b.*\b(?:open|closed)\b|"
    r"\b(?:who|what)(?:'?s| is) (?:still )?open\b|\bkuch khul[aie]\b"
)
_THERE = re.compile(r"\b(?:there|their|they|wahan)\b")
_MY_PROFILE = re.compile(
    r"\b(?:what|which|kya)\b.*\b(?:my|mera|meri) (?:address|budget|diet|allerg\w+|profile)\b|"
    r"\bwhere (?:will|do|are|is) (?:you|it|this|they) (?:be )?(?:deliver\w*|going|sen[dt])\b"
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


@_when(lambda s: s.place and not s.lines and _THERE.search(s.text) and not food_words(s.text))
async def what_is_good_there(desk: Desk, scene: Scene) -> str:
    return _show(desk, await _best_of(desk, scene.place, set()), None)


@_when(lambda s: asks_for_help(s.text))
async def help_me(desk: Desk, scene: Scene) -> str:
    return phrases.help_text(desk.memory.hinglish)


@_when(lambda s: _MY_PROFILE.search(s.text))
async def my_profile(desk: Desk, scene: Scene) -> str:
    return phrases.about_you(desk.user, desk.memory.hinglish)


# ---- about what is on screen

_ELSE = set(
    "else other others another different more alternative alternatives none neither aur alag next".split()
)
_AROUND_ELSE = (
    set(
        """
        no nah nope nahi hmm ok okay actually yaar lol ugh sorry but i don't dont do not like want this that it these those them
        any of one show give find get me something anything some choice choices option options dish dishes what are there have
        without skip forget except than i've had tried already before
        you got is please plz then can see kuch dikhao batao chahiye they the a
        """.split()
    )
    | _ELSE
)
_DISLIKE = re.compile(
    r"\b(?:don'?t|do not) (?:like|want) (?:this|that|it|these|them|any)\b|\b(?:had|tried) (?:this|that|it|these|them)\b"
)


_LEFT_OUT = re.compile(r"\b(?:without|skip|no|forget|leave out)\b")


def _only_not(scene: Scene) -> str:
    """'ok without coffee then' -> 'coffee', with a bill on screen and when the message says nothing else."""
    unwanted = not_wanted(scene.text)
    around = set(re.findall(r"[a-z']+", scene.text.replace(unwanted, "")))
    return unwanted if scene.lines and around <= _AROUND_ELSE else ""


def _wants_another(scene: Scene) -> bool:
    """Nothing but that: "something else", "any other options?", "nah i don't like that", "no dosa"."""
    if unwanted := _only_not(scene):
        return line_meant(unwanted, scene.lines) is not None
    words = set(re.findall(r"[a-z']+", scene.text))
    return words <= _AROUND_ELSE and bool(words & _ELSE or _DISLIKE.search(scene.text))


@_when(lambda s: not s.lines and (REMOVE.search(s.text) or _EVERYTHING.search(s.text)))
async def nothing_to_remove(desk: Desk, scene: Scene) -> str:
    return phrases.cart_now(desk.hands.cart, desk.memory.hinglish)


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
    lambda s: len(s.offered) > 1 and _ASKS.search(s.text) and _best_by(s.text, _of_those(s.text, s.offered))
)
async def which_is_best(desk: Desk, scene: Scene) -> str:
    those = _of_those(scene.text, scene.offered)
    place, field, best = _best_by(scene.text, those)
    dish = those[place]
    others = [d for d in scene.offered if d is not dish]
    desk.offer([dish, *others], desk.memory.instead_of)  # first now, because a "yes" takes the first one
    return phrases.the_best(dish, field, best is max, desk.memory.hinglish)


@_when(lambda s: s.offered and THE_OTHER.search(s.text))
async def the_others(desk: Desk, scene: Scene) -> str:
    return _show(desk, scene.offered, desk.memory.instead_of)


@_when(lambda s: (s.lines or s.offered) and _wants_another(s))
async def something_else(desk: Desk, scene: Scene) -> str:
    """Dishes that are neither in the cart nor on screen: from the cart's restaurant if it has more, or else from any."""
    seen = {base_name(dish["name"]) for dish in [*scene.lines, *scene.offered]}
    instead_of = scene.lines[-1]["dish_id"] if scene.lines else None
    if scene.lines and (here := await _best_of(desk, desk.hands.cart_restaurant, seen)):
        return _show(desk, here, instead_of)
    found = (await desk.hands.use("search_restaurants", {"limit": 20}, desk.heard)).data
    places = [
        r | {"dishes": [d for d in r["dishes"] if base_name(d["name"]) not in seen]}
        for r in found["restaurants"]
    ]
    return _show(desk, different_dishes(places), instead_of)


# ---- about what is in the cart. `check` prints the bill again under the answer.

_CART = re.compile(r"\b(?:show|view|see|open|check|what(?:'?s| is) in)\b.*\b(?:cart|order)\b")
_BILL = re.compile(  # the total and the time are on it
    r"\btotal\b|^(?:the |my )?bill\b|\b(?:how much|what)\b.*\b(?:cost|pay|owe|bill)\b|\bhow much (?:is|for) (?:it|this|that|all|everything)\b|"
    r"\bkitn[aei] (?:hua|huye?|ho ?gaya|hoga|ka hai|paisa|paise|rupaye|time|der)\b|^how much\W*$|\bhow long\b|"
    r"\b(?:when )?(?:will|does) (?:it|this|they|(?:the |my )?food) (?:reach|come|arrive|get here|be here)\b|"
    r"\b(?:fastest|quickest) you\b"
)
_PER_HEAD = re.compile(
    r"\bper (?:head|person|kid|child|plate|guest|friend)\b|\bsplit\b|\b(?:pay|owe|cost|much)\b.*\beach\b|\bek (?:ka|bande ka) kitna\b"
)
_WHOSE = re.compile(r"\bwhich\b.*\b(jain|veg|vegetarian|non[ -]?veg)\b")  # "which one is the jain one?"
_WHY = re.compile(
    r"\bwhy (?:is )?(?:this|that|it|you|did you|do you|have you)\b|^why\W*$|\b(?:yeh?|yahi) (?:hi )?kyu?n?\b|\bkyu?n (?:yeh?|yahi)\b|"
    r"\b(?:what(?:'?s| is) the|how is the|hows the) (?:rating|review)|\bis (?:this|that|it) (?:the one|(?:any )?good\b(?! for)|worth it)"
)
_HOW_FAR = re.compile(
    r"\bhow (?:far|close|near)\b|\bdistance\b|\bkitn[ai] (?:door|dur)\b|\bwhere is (?:the |this |that )?(?:restaurant|place|it from)\b"
)
_IN_IT = re.compile(
    r"\b(?:it|this|that|these|they|contains?|safe|is there|are there|isme(?:in)?|is mein|yeh?|(?:ok|okay|fine) for|right(?=\W*$)|"
    r"can (?:i|he|she|they|my \w+) (?:eat|have))\b"
)
_FACT = re.compile(
    r"\b(?:(?:ok|okay|fine|good|alright|safe) for|spic\w+|teekha|tikha|veg|vegetarian|vegan|jain|meat|in it|inside|ingredients?)\b"
)
_ELSEWHERE = re.compile(
    r"\b(?:different|another|other) (?:restaurants?|places?|kitchens?)\b"
    r"|\b(?:kisi aur|dusre|doosre|dusri|doosri) (?:restaurant|jagah)\b"
)


@_when(lambda s: s.lines and _PER_HEAD.search(s.text))
async def per_head(desk: Desk, scene: Scene) -> str:
    plates = sum(line["quantity"] for line in scene.lines)
    people = desk.memory.table["people"] if desk.memory.table else plates
    return phrases.per_head(desk.hands.cart, people, desk.memory.hinglish)


@_when(lambda s: s.lines and _CART.search(s.text) and not food_words(s.text))
async def the_cart(desk: Desk, scene: Scene) -> str:
    return phrases.cart_now(desk.hands.cart, desk.memory.hinglish)


@_when(lambda s: s.about_cart and _BILL.search(s.text) and listen(s.text).max_total is None)
async def the_bill(desk: Desk, scene: Scene) -> str:
    desk.hands.cart_changed = True  # makes `check` print it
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


@_when(
    lambda s: (
        (s.about_cart or s.offered) and _ASKS.search(s.text) and _IN_IT.search(s.text) and s.not_labelled
    )
)
async def nobody_labels_that(desk: Desk, scene: Scene) -> str:
    return phrases.not_labelled(scene.not_labelled, desk.memory.hinglish)


@_when(lambda s: s.about_cart and _ASKS.search(s.text) and _IN_IT.search(s.text) and s.allergens)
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


@_when(lambda s: s.about_cart and asks_about_it(s.text) and _FACT.search(s.text))
async def facts(desk: Desk, scene: Scene) -> str:
    return phrases.about_cart(desk.hands.cart, desk.memory.hinglish)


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
    desk: Desk, restaurant_id: str, but_not: set[str], without: list[str] | None = None
) -> list[dict]:
    """The best-rated dishes of one restaurant that this user may eat and pay."""
    menu = (await desk.hands.use("get_menu", {"restaurant_id": restaurant_id}, desk.heard)).data
    limit = desk.heard.max_price or desk.heard.max_total or math.inf
    fits = [
        dish
        for dish in sorted(menu["dishes"], key=lambda d: -d["rating"])
        if dish["can_order"] and dish["price"] <= limit and base_name(dish["name"]) not in but_not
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
