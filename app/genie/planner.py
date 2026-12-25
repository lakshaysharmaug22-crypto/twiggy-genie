"""Genie without a model: plain rules that use the same tools.

It takes over when Gemini has no quota left, is down, or has no key, so the site keeps taking orders.
It understands less than the model does, but it can never break a rule, because the rules are in the tools.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from app.genie import phrases
from app.genie.tools import Hands, Outcome
from app.genie.words import (
    NUMBER_WORDS,
    SMALL_TALK,
    Heard,
    adds,
    asks_about_it,
    asks_for_help,
    clauses,
    eat_differently,
    is_cancel,
    is_number,
    listen,
    more,
    points_back,
    quantity,
    without_rules,
)
from app.rules.food import read_allergens, unrecorded
from app.services.accounts import User
from app.services.catalog import CUISINE_WORDS, FILLER, base_name, closest_spelling, split_words

_REMOVE = re.compile(r"\b(?:remove|delete|drop|take out|hata ?o|hata do|nikal do)\b")
_EVERYTHING = re.compile(
    r"\b(?:remove|delete|clear|empty|take out|hata do|hatao)\b.*\b(?:everything|all|sab|cart)\b|"
    r"\b(?:sab|cart) (?:kuch )?(?:hata do|hatao|khaali)\b|\bstart (?:over|again|afresh)\b"
)
_SWAP = re.compile(
    r"\b(?:swap|replace|change|badal do|badlo)\b(?:\s+(?:the|my))?\s*(.*?)\s*\b(?:for|with|to|se)\b\s*(.*)"
)
_MAKE_IT = re.compile(r"\bmake (?:it|that|this) (?:an? |the )?(.+)|^(.+) instead\b")  # "make it mutton"
_CHEAPER = re.compile(r"\b(?:cheaper|cheapest|less expensive|sasta)\b")
_SHOW = re.compile(
    r"\b(?:show|dikhao|list|options|choices|menu|which (?:restaurants?|places?|dish(?:es)?)|what (?:else )?do (?:they|you))\b"
)
_ANOTHER = re.compile(
    r"\b(?:something|anything) (?:else|different)\b|\bkuch aur\b|\bnot (?:this|that)(?: one)?\b"
)
_BUT_NOT = re.compile(  # "not in the mood for biryani, get me something else"
    r"\b(?:not in the mood for|(?:anything|everything) (?:but|except)|except|(?:bored|tired|sick) of)\s+(.+?)"
    r"(?=\s*(?:[,.;!?]|$|\b(?:but|so|get|give|something|anything|today|tonight)\b))"
)
_ABOUT_ME = re.compile(
    r"\b(?:what|which|kya)\b.*\b(?:my|mera|meri) (?:address|budget|diet|allerg\w+|profile)\b"
)
# "Something milder": what the new dish must be, next to the one it replaces.
_WISHES: list[tuple[str, re.Pattern, Callable[[dict, dict], bool]]] = [
    (
        "milder",
        re.compile(r"\b(?:less spicy|milder|kam teekha|kam tikha|not (?:so |too )?spicy)\b"),
        lambda new, old: new["spice_level"] < old["spice_level"],
    ),
    (
        "spicier",
        re.compile(r"\b(?:spicier|more spicy|(?:aur|zyada) (?:teekha|tikha))\b"),
        lambda new, old: new["spice_level"] > old["spice_level"],
    ),
    ("cheaper", _CHEAPER, lambda new, old: new["price"] < old["unit_price"]),
]
_TRACK = re.compile(r"\b(?:track|where is|where's|status|kahan|kaha)\b.*\b(?:order|food|khana)\b|\btrack\b")
_CANCEL = re.compile(r"\bcancel\b.*\border\b|\border\b.*\bcancel\b")
_AMOUNT_OF = re.compile(r"\b(?:make|change|set) the\b")  # "make the biryani two"
_ORDER_ID = re.compile(r"\bTWG-[A-Z0-9]{8}\b", re.IGNORECASE)
_ORDER_BY = {
    "price": re.compile(r"\b(?:cheap|cheapest|lowest price|sasta)\b"),
    "eta": re.compile(r"\b(?:fastest|quickest|asap|jaldi|hurry|rush)\b"),
    "rating": re.compile(r"\b(?:top|best|highest) rated\b"),
}
_AND = re.compile(r",|\+|&|\band\b|\baur\b|\bwith\b")
_TIMES = re.compile(r"x\d{0,2}|\d{1,2}x")  # "x3", "3x"

# Words around a dish that are not part of its name, on top of ordinary small talk.
_NOT_FOOD = (SMALL_TALK - {"special", "specials"} | NUMBER_WORDS.keys()) | set(
    """
    less spicy more extra mild teekha tikha kam zyada vegetarian veg jain vegan eggless eggetarian add also
    make it them those these this double plate portion serving arrive arrives that they he she ka ki aur bhi
    theek thik jaldi isko usko iska main mai please usual rupaye rupee today surprise fine show find search
    look get but so actually instead then than only quick fast within each remove delete drop take out hata
    hatao nikal swap replace change badal badlo cart oh wait sorry forgot btw by way yes yeah okay ok no not
    nahi colleague wants wanted needs needed best top rated highest lowest price bucks money pay cheapest
    cheap sasta sabse fastest quickest asap last time previous again repeat yesterday kal wahi mil sakta
    sakte milega milta koi jo mere paas sirf batao dikhao s re ve ll m same how much many long when will
    does did cost costs total bill cheaper expensive there other option start over afresh clear empty
    everything all sab spicier spiciest most least very deliver delivery home another too small big little
    bit open near nearby who which restaurants place places choice list their hurry rush filling different
    half couple mood till until kid kids child mom dad wife husband friend friends boss office family guests
    people party team toddler baby mein chalega chalo her hers him his their theirs ours
    """.split()
)


def dishes_named(message: str) -> list[tuple[str, int | None]]:
    """The dishes in a message, each with its own amount: 'two dosas and a coffee' -> dosas 2, coffee None."""
    dishes = []
    for part in _AND.split(without_rules(message)):
        words = [w for w in re.findall(r"[a-z0-9]+", part) if _is_food(w)]
        if len(words) > 1 and words[0].isdigit():  # an amount in front; "Spice House 7" keeps its 7
            words = words[1:]
        if words and not (len(words) == 1 and words[0].isdigit()):
            dishes.append((" ".join(words), quantity(part.strip())))
    return dishes


def changes_asked_for(message: str, lines: list) -> int:
    """At least how many changes of the cart a message needs: 'a dosa and 2 naans' -> 2, 'clear it' -> every line."""
    if _EVERYTHING.search(message.lower()):
        return len(lines)
    dishes = max(len(dishes_named(message)), 2 if eat_differently(message) else 1)
    return max(dishes, len(clauses(message)) if lines else 1)


def _is_food(word: str) -> bool:
    forms = {word, *split_words(word)}  # as written, and without a plural s
    if forms & CUISINE_WORDS.keys():
        return True
    return not forms & (_NOT_FOOD | FILLER) and not _TIMES.fullmatch(word)


def food_words(message: str) -> list[str]:
    return [food for food, _ in dishes_named(message)]


@dataclass
class Planner:
    """Handles one message. Every method does something with the tools and returns what to say about it."""

    user: User
    hands: Hands
    heard: Heard
    hinglish: bool
    offered: list[dict]  # the dishes last shown as options
    show: Callable[..., None]  # puts dishes on screen as options, maybe instead of one in the cart

    @property
    def lines(self) -> list[dict]:
        return self.hands.cart["lines"]

    async def work(self, message: str, lost: list[str]) -> str:
        """`lost` names dishes that just had to leave the cart, because of a rule heard in this message."""
        if lost:
            return await self._replace_lost(message, base_name(lost[0]))
        # "Make it four and add a vada" is two edits. With an empty cart it is one order, looked up together.
        parts = clauses(message) if self.lines else [message]
        return " ".join([await self._do(part) for part in parts])

    async def _do(self, message: str) -> str:
        text = message.lower()
        cancel = _CANCEL.search(text) or (is_cancel(text) and not self.lines)
        nothing_here = not self.lines and not self.offered  # so "how long will it take?" is about an order
        if cancel or _TRACK.search(text) or (nothing_here and asks_about_it(text) and self._in_cart(text)):
            order_id = _ORDER_ID.search(message)
            outcome = await self.hands.use(
                "cancel_order" if cancel else "track_order",
                {"order_id": order_id[0].upper()} if order_id else {},
            )
            return phrases.for_people(outcome.data["message"])
        if asks_for_help(text):
            return phrases.help_text(self.hinglish)
        if _ABOUT_ME.search(text):
            return phrases.about_you(self.user, self.hinglish)
        if _SHOW.search(text) and not _wishes(text):
            return await self._show_choices(text)
        if self.lines and _ANOTHER.search(text) and not food_words(text):
            return await self._show_choices("", instead_of=self.lines[-1]["dish_id"])
        if self.lines and asks_about_it(text) and not _wishes(text) and self._in_cart(text):
            return phrases.about_cart(self.hands.cart, self.hinglish)
        if self.lines and (said := await self._edit(text)):
            return said
        many = quantity(text)
        if not self.lines and self.offered and many and points_back(text):
            return await self._add(self.offered[0], many)
        return await self._order(text, many)

    def _in_cart(self, text: str) -> bool:
        """Whether a question is about the cart: "is the dosa spicy?" with a dosa in it, "does it have nuts?"."""
        dishes = [
            food
            for food in food_words(text)
            if unrecorded(read_allergens([food])) and food not in CUISINE_WORDS  # nuts, healthy
        ]
        return not dishes or (bool(self.lines) and self._line(" ".join(dishes)) is not None)

    # ------------------------------------------------------------ changing the cart

    async def _edit(self, text: str) -> str | None:
        """Swap, remove, or set an amount. None when the message is about something else."""
        foods, many = food_words(text), quantity(text)
        if _EVERYTHING.search(text):
            for line in self.lines:
                await self._set_amount(line, 0)
            return None if foods else phrases.cart_now(self.hands.cart, self.hinglish)
        swap = _SWAP.search(text)
        if swap and not is_number(swap[2]):
            return await self._swap(swap[1], swap[2], text)
        if (new := _MAKE_IT.search(text)) and food_words(wanted := new[1] or new[2]):
            return await self._swap("", wanted, text)
        if _wishes(text) and not foods:
            return await self._swap("", text, text)
        if (extra := more(text)) and (line := self._line(text)):
            return await self._set_amount(line, max(line["quantity"] + extra, 0))
        only_a_number = not foods and listen(text) == Heard()  # "do plate kar do"
        new_amount = 0 if _REMOVE.search(text) else many
        if new_amount == 0 or (many and (points_back(text) or _AMOUNT_OF.search(text) or only_a_number)):
            if line := self._line(text):
                return await self._set_amount(line, new_amount)
            return phrases.not_in_cart(foods[0], self.hands.cart, self.hinglish)
        return None

    def _line(self, text: str) -> dict | None:
        """The line a message means: the one it names, or the last one when it names no food at all."""
        words = set(closest_spelling(split_words(text), _words_in(self.lines)))
        score, line = max(
            ((len(words & set(split_words(x["name"]))), x) for x in self.lines), key=lambda s: s[0]
        )
        if score:
            return line
        return None if food_words(text) else self.lines[-1]

    async def _set_amount(self, line: dict, amount: int) -> str:
        return self._cart_now(
            await self.hands.use(
                "add_to_cart", {"dish_id": line["dish_id"], "quantity": amount, "mode": "set"}, self.heard
            )
        )

    async def _swap(self, old: str, new: str, text: str) -> str:
        """'Swap the paneer for something less spicy': find the line, then the best other dish on the same menu."""
        line = self._line(old)
        if line is None:
            return phrases.not_in_cart(food_words(old)[0], self.hands.cart, self.hinglish)
        menu = await self.hands.use("get_menu", {"restaurant_id": self.hands.cart_restaurant}, self.heard)
        cheaper = bool(_CHEAPER.search(text))  # then a smaller portion of the same dish is fine as well
        choices = [
            d
            for d in menu.data["dishes"]
            if d["can_order"]
            and (cheaper or base_name(d["name"]) != base_name(line["name"]))
            and d["dish_id"] != line["dish_id"]
        ]
        choices = [d for d in choices if not wish_not_met(text, d, line)]
        if wanted := set(closest_spelling(split_words(" ".join(food_words(new))), _words_in(choices))):
            choices = [d for d in choices if wanted <= set(split_words(d["name"]))]
        if not choices:
            place = menu.data["restaurant"]["name"]
            return phrases.nothing_to_swap(line, place, " ".join(sorted(wanted)), self.hinglish)
        no_dearer = [d for d in choices if d["price"] <= line["unit_price"]]
        if cheaper:
            same = set(split_words(line["name"]))
            best = max(choices, key=lambda d: (len(same & set(split_words(d["name"]))), -d["price"]))
        elif no_dearer:
            best = max(no_dearer, key=lambda d: d["rating"])
        else:
            best = min(choices, key=lambda d: d["price"])
        outcome = await self.hands.use(
            "add_to_cart",
            {
                "dish_id": best["dish_id"],
                "quantity": quantity(new) or line["quantity"],
                "mode": "set",
                "replace_dish_id": line["dish_id"],
            },
            self.heard,
        )
        if not outcome.ok:
            return phrases.for_people(outcome.data["message"])
        return phrases.swapped(line, best, self.hinglish)

    # ------------------------------------------------------------ finding dishes

    async def _show_choices(self, text: str, instead_of: str | None = None) -> str:
        """'What else do they have?' shows dishes from the cart's restaurant, 'show me dosas' from any."""
        foods = " ".join(food_words(text))
        if self.lines and not foods:
            menu = await self.hands.use("get_menu", {"restaurant_id": self.hands.cart_restaurant}, self.heard)
            in_cart = {base_name(line["name"]) for line in self.lines}
            new = [d for d in menu.data["dishes"] if d["can_order"] and base_name(d["name"]) not in in_cart]
            places = [menu.data["restaurant"] | {"dishes": sorted(new, key=lambda d: -d["rating"])}]
        else:
            found = (await self.hands.use("search_restaurants", {"query": foods or None}, self.heard)).data
            if not found["exact_match"]:
                return await self._offer(found, _reason(found), 1)
            places = found["restaurants"]
        options = different_dishes(places)
        self.show(options, instead_of)
        return (
            phrases.choices(len(options), self.hinglish) if options else phrases.nothing_else(self.hinglish)
        )

    async def _order(self, text: str, many: int | None) -> str:
        named = dishes_named(text)[:4] or [("", None)]
        if len(named) == 1 or all(amount is None for _, amount in named):
            named = [(food, many) for food, _ in named]  # "for four people" is about every dish
        if len(named) > 1 and not self.lines:
            return await self._order_together(named)
        keep_cart = bool(self.lines) and adds(text)
        order_by = next((name for name, words in _ORDER_BY.items() if words.search(text)), None)
        if but_not := _BUT_NOT.search(text):
            return await self._anything_but(set(split_words(but_not[1])), many or 1)
        said = []
        for food, amount in named:
            want = {"query": food or None, "sort_by": order_by}
            said.append(await self._find_and_add(want, amount or 1, keep_cart))
            keep_cart = True  # the second dish joins the first one's cart
        return " ".join(said)

    async def _anything_but(self, unwanted: set[str], many: int) -> str:
        found = (await self.hands.use("search_restaurants", {"limit": 20}, self.heard, many)).data
        for place in found["restaurants"]:
            place["dishes"] = [
                d
                for d in place["dishes"]
                if not unwanted & set(split_words(f"{d['name']} {place['cuisine']}"))
            ]
        if not any(place["dishes"] for place in found["restaurants"]):
            return _reason(found)
        dish, same_place = self._best(found)
        return await self._add(dish, many, replaces_cart=bool(self.lines) and not same_place)

    async def _find_and_add(self, want: dict, many: int, keep_cart: bool) -> str:
        found = (await self.hands.use("search_restaurants", want, self.heard, many)).data
        joins = bool(self.lines) and keep_cart
        if found.get("exact_match") and found["restaurants"]:
            dish, same_place = self._best(found)
            if joins and not same_place:
                self.show([dish])
                return phrases.other_restaurant(dish, self.hinglish)
            return await self._add(dish, many, replaces_cart=bool(self.lines) and not same_place)
        if joins:  # the rest of the order is in the cart already, so no new choice to make
            return _reason(found)
        return await self._offer(found, _reason(found), many)

    async def _order_together(self, named: list[tuple[str, int | None]]) -> str:
        """Several dishes in one message: order from the one restaurant that has the most of them."""
        places: dict[str, dict] = {}
        notes, close = [], {}
        for food, amount in named:
            query = {"query": food, "limit": 20}
            found = (await self.hands.use("search_restaurants", query, self.heard, amount or 1)).data
            if not found.get("exact_match"):
                notes.append(_reason(found))
                close = close or (found if found.get("restaurants") else {})
                continue
            for r in found["restaurants"]:
                place = places.setdefault(r["restaurant_id"], {"name": r["name"], "has": {}})
                place["has"][food] = (r["dishes"][0], amount or 1)
        if not places:
            return await self._offer(close, " ".join(notes), 1)

        def how_good(place: dict) -> tuple:
            return len(place["has"]), sum(dish["rating"] for dish, _ in place["has"].values())

        best = max(places.values(), key=how_good)
        for dish, amount in best["has"].values():
            added = await self.hands.use(
                "add_to_cart", {"dish_id": dish["dish_id"], "quantity": amount}, self.heard
            )
            if not added.ok:
                return phrases.for_people(added.data["message"])
        known = {food for place in places.values() for food in place["has"]}
        if elsewhere := [food for food, _ in named if food in known and food not in best["has"]]:
            notes.append(phrases.not_on_menu(best["name"], elsewhere, self.hinglish))
        return " ".join(
            [phrases.picked_together(list(best["has"].values()), best["name"], self.hinglish), *notes]
        )

    async def _replace_lost(self, message: str, dish: str) -> str:
        """ "I'm allergic to peanuts, get me a dosa": the dosa if there is one, else something like the lost dish."""
        for food in [*food_words(message), dish]:
            found = (await self.hands.use("search_restaurants", {"query": food}, self.heard)).data
            if found.get("exact_match"):
                break
        return await self._offer(found, "", quantity(message) or 1)

    async def _offer(self, found: dict, why: str, many: int) -> str:
        """Nothing fits exactly: say why, and show up to three dishes that do fit the rules."""
        options = different_dishes(found.get("restaurants", []))
        if not options:  # look again with the same rules but without the dish name
            found = (await self.hands.use("search_restaurants", {}, self.heard, many)).data
            options = different_dishes(found.get("restaurants", []))
            if not options:
                return " ".join(dict.fromkeys(filter(None, [why, _reason(found)])))
        self.show(options)
        return phrases.offer(why, self.hinglish)

    def _best(self, found: dict) -> tuple[dict, bool]:
        """The top match, and whether it is from the restaurant already in the cart, which comes first."""
        dishes = [
            d | {"restaurant_name": r["name"], "restaurant_id": r["restaurant_id"]}
            for r in found["restaurants"]
            for d in r["dishes"]
        ]
        here = [d for d in dishes if self.lines and d["restaurant_id"] == self.hands.cart_restaurant]
        return (here or dishes)[0], bool(here)

    async def _add(self, dish: dict, many: int, replaces_cart: bool = False) -> str:
        outcome = await self.hands.use(
            "add_to_cart",
            {"dish_id": dish["dish_id"], "quantity": many, "start_new_cart": replaces_cart},
            self.heard,
        )
        if not outcome.ok:
            return phrases.for_people(outcome.data["message"])
        return phrases.picked(dish, many, self.hinglish)

    def _cart_now(self, outcome: Outcome) -> str:
        if not outcome.ok:
            return phrases.for_people(outcome.data["message"])
        return phrases.cart_now(outcome.data, self.hinglish)


def _wishes(text: str) -> list[str]:
    return [wish for wish, pattern, _ in _WISHES if pattern.search(text)]


def wish_not_met(message: str, new: dict, old: dict) -> str | None:
    """'cheaper' when someone asked for something cheaper than `old` and `new` is not."""
    return next(
        (w for w, pattern, fits in _WISHES if pattern.search(message.lower()) and not fits(new, old)), None
    )


def _reason(found: dict) -> str:
    """Why nothing was found, without the list of cuisines a model would use to search again."""
    return phrases.for_people(found["message"]).split(" Cuisines open")[0]


def _words_in(dishes: list[dict]) -> set[str]:
    return {word for dish in dishes for word in split_words(dish["name"])}


def different_dishes(restaurants: list[dict], count: int = 3) -> list[dict]:
    """Options worth choosing between: no two with the same name."""
    options: dict[str, dict] = {}
    for rank in range(max((len(r["dishes"]) for r in restaurants), default=0)):
        for r in restaurants:
            for d in r["dishes"][rank : rank + 1]:
                place = {"restaurant_id": r["restaurant_id"], "restaurant_name": r["name"]}
                options.setdefault(base_name(d["name"]), d | place)
    return list(options.values())[:count]
