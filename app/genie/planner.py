"""Genie without a model: plain rules that choose dishes with the same tools.

It takes over when Gemini has no quota left, is down, or has no key, so the site keeps taking orders.
It understands less than the model does and says so, and it can never break a rule, because the rules are in the tools.
"""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass

from app.genie import phrases
from app.genie.foods import dishes_named, food_words
from app.genie.quick import REMOVE, amounts, line_meant
from app.genie.tools import Hands, different_dishes
from app.genie.words import (
    Heard,
    Party,
    adds,
    asks_about_it,
    clauses,
    cuisine_named,
    eat_differently,
    is_number,
    listen,
    party,
    points_back,
    quantity,
)
from app.services.accounts import User
from app.services.catalog import base_name, closest_spelling, split_words

_SWAP = re.compile(
    r"\b(?:swap|replace|change|badal do|badlo)\b(?:\s+(?:the|my))?\s*(.*?)\s*\b(?:for|with|to|se)\b\s*(.*)"
)
_MAKE_IT = re.compile(r"\bmake (?:it|that|this) (?:an? |the )?(.+)|^(.+) instead\b")  # "make it mutton"
_NO_RATHER = re.compile(  # "actually no, chicken"
    r"^(?:(?:lol|ha(?:ha)+|hmm+|oh|arre|yaar|ugh|eww?)\W+)*(?:actually|no|nahi|wait)\b\W*(?:no\b\W*)?(.+)$"
)
_CHEAPER = re.compile(r"\b(?:cheaper|cheapest|less expensive|sast[aei])\b")
_SHOW = re.compile(
    r"\b(?:show|dikhao|list|options|choices|menu|compare|closest|which (?:restaurants?|places?|dish(?:es)?)|"
    r"what (?:else )?(?:do (?:they|you)|can i)|do (?:you|they) (?:have|sell|serve)|available|milega|milta hai)\b"
)
_ANOTHER = re.compile(
    r"\b(?:something|anything) (?:else|different)\b|\bkuch aur\b|\bnot (?:this|that)(?: one)?\b|"
    r"\b(?:don'?t|do not) (?:like|want) (?:this|that|it|these|them|any)\b|"
    r"\bwhat else (?:can|could|should) (?:i|we)\b"
)
_BUT_NOT = re.compile(  # "not in the mood for biryani, get me something else"
    r"\b(?:not in the mood for|(?:anything|everything) (?:but|except)|except|(?:bored|tired|sick) of)\s+(.+?)"
    r"(?=\s*(?:[,.;!?]|$|\b(?:but|so|get|give|something|anything|today|tonight)\b))"
)
_NOT_THAT_KITCHEN = re.compile(  # "not south indian please"
    r"\b(?:no|not|don'?t want|bored of) ((?:north|south) indian|chinese|seafood|street food|desserts?)\b"
)
_TWO_OF_US = re.compile(
    r"\bme and my (?:wife|husband|girlfriend|boyfriend|gf|bf|partner|mom|mum|dad|mother|father|friend|brother|sister|roommate)\b"
)
# Something to eat is wanted, and no dish is named: then the best dish that fits is an answer.
_ANYTHING = re.compile(
    r"\b(?:something|anything|some|kuch|food|khana|eat|hungry|bhook\w*|meal|lunch|dinner|breakfast|snack|surprise|"
    r"choose|decide|pick|recommend|suggest|order|craving|delicious|tasty)\b"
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
_ORDER_BY = {
    "price": re.compile(r"\b(?:cheap|cheapest|lowest price|sast[aei])\b"),
    "eta": re.compile(r"\b(?:fastest|quickest|asap|jaldi|hurry|rush)\b"),
    "rating": re.compile(r"\b(?:top|best|highest) rated\b"),
}


def changes_asked_for(message: str, lines: list) -> int:
    """At least how many changes of the cart a message needs: 'a dosa and 2 naans' -> 2."""
    dishes = max(len(dishes_named(message)), 2 if eat_differently(message) else 1)
    return max(dishes, len(clauses(message)) if lines else 1)


def wants_other_dish(text: str) -> bool:
    """ "Swap it", "something milder": the answer is on the menu of the restaurant that is in the cart."""
    swaps = (_ANOTHER, _SWAP, _MAKE_IT, _NO_RATHER)
    return bool(_wishes(text)) or any(pattern.search(text) for pattern in swaps)


def wants_food(text: str) -> bool:
    return bool(_ANYTHING.search(text)) or listen(text) != Heard()


def sort_by(text: str) -> str | None:
    return next((name for name, words in _ORDER_BY.items() if words.search(text)), None)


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
        if everybody := party(message):
            return await self.serve(everybody, message)
        # "Add a vada and swap the dosa" is two edits. With an empty cart it is one order, looked up together.
        parts = clauses(message) if self.lines else [message]
        return " ".join([await self._do(part) for part in parts])

    async def _do(self, message: str) -> str:
        text = message.lower()
        if self.lines and (changes := amounts(text, self.lines)) is not None:
            for line, amount in changes:
                change = {"dish_id": line["dish_id"], "quantity": amount, "mode": "set"}
                await self.hands.use("add_to_cart", change, self.heard)
            return phrases.cart_now(self.hands.cart, self.hinglish)
        if self.lines and _ANOTHER.search(text) and not food_words(text):
            return await self._show_choices("", instead_of=self.lines[-1]["dish_id"])
        if _SHOW.search(text) and not _wishes(text):
            return await self._show_choices(text)
        if self.lines and asks_about_it(text) and not _wishes(text):
            return phrases.about_cart(self.hands.cart, self.hinglish)
        if self.lines and (said := await self._edit(text)):
            return said
        many = quantity(text)
        if not self.lines and self.offered and many and points_back(text):
            return await self._add(self.offered[0], many)
        return await self._order(text, many)

    # ------------------------------------------------------------ changing the cart

    async def _edit(self, text: str) -> str | None:
        """Swap one dish for another. None when the message is about something else."""
        swap = _SWAP.search(text)
        if swap and not is_number(swap[2]):
            return await self._swap(swap[1], swap[2], text)
        if (new := _MAKE_IT.search(text)) and food_words(wanted := new[1] or new[2]):
            return await self._swap("", wanted, text)
        if _wishes(text) and not food_words(text):
            return await self._swap("", text, text)
        if (rather := _NO_RATHER.search(text)) and food_words(rather[1]) and not adds(text):
            return await self._swap("", rather[1], text)
        gone = [food for food in food_words(text) if REMOVE.search(text) and not line_meant(food, self.lines)]
        return phrases.not_in_cart(gone[0], self.hands.cart, self.hinglish) if gone else None

    async def _swap(self, old: str, new: str, text: str) -> str:
        """'Swap the paneer for something less spicy': find the line, then the best other dish on the same menu."""
        line = line_meant(old, self.lines)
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
            sorry = phrases.nothing_to_swap(line, place, " ".join(sorted(wanted)), self.hinglish)
            if wanted:
                return await self._offer_elsewhere({"query": " ".join(food_words(new))}, line, sorry)
            less = {"max_price": line["unit_price"] - 1, "sort_by": "price"}
            return await self._offer_elsewhere(less, line, sorry) if cheaper else sorry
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

    async def _offer_elsewhere(self, want: dict, line: dict, sorry: str) -> str:
        """No paneer at the dosa place: show who has some. Another restaurant means a new cart, so the user picks."""
        found = (await self.hands.use("search_restaurants", want, self.heard)).data
        options = different_dishes(found["restaurants"]) if found["exact_match"] else []
        if not options:
            return sorry
        self.show(options, line["dish_id"])
        return phrases.elsewhere(sorry, self.hinglish)

    # ------------------------------------------------------------ finding dishes

    async def _show_choices(self, text: str, instead_of: str | None = None) -> str:
        """'What else do they have?' shows dishes from the cart's restaurant, 'show me dosas' from any."""
        foods = " ".join(food_words(text))
        if self.lines and not foods:
            menu = await self.hands.use("get_menu", {"restaurant_id": self.hands.cart_restaurant}, self.heard)
            in_cart = {base_name(line["name"]) for line in self.lines}
            limit = self.heard.max_price or self.heard.max_total or math.inf
            new = [
                d
                for d in menu.data["dishes"]
                if d["can_order"] and d["price"] <= limit and base_name(d["name"]) not in in_cart
            ]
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
        if _TWO_OF_US.search(text) and not many:
            many = 2
        if not dishes_named(text) and not wants_food(text) and not many:
            return phrases.lost(self.hinglish)
        named = dishes_named(text)[:4] or [("", None)]
        if len(named) == 1 or all(amount is None for _, amount in named):
            named = [(food, many) for food, _ in named]  # "for four people" is about every dish
        if len(named) > 1 and not self.lines:
            return await self._order_together(named)
        keep_cart = bool(self.lines) and adds(text)
        if but_not := _BUT_NOT.search(text) or _NOT_THAT_KITCHEN.search(text):
            return await self._anything_but(but_not[1], many or 1)
        if self.lines and not keep_cart and not dishes_named(text):
            return await self._refine(text)
        said = []
        for food, amount in named:
            want = {"query": food or None, "sort_by": sort_by(text)}
            said.append(await self._find_and_add(want, amount or 1, keep_cart))
            keep_cart = True  # the second dish joins the first one's cart
        return " ".join(said)

    async def _refine(self, text: str) -> str:
        """ "Under 200", "lol no, something normal", with a dish on the bill: about that dish, never one more on top."""
        line, wants = self.lines[-1], {"sort_by": sort_by(text)}
        if listen(text) != Heard() and self._still_fits(line):
            return phrases.fits_already(line, self.hinglish)
        found = (await self.hands.use("search_restaurants", wants, self.heard)).data
        have = {base_name(line["name"]) for line in self.lines}
        others = [d for d in different_dishes(found["restaurants"], 6) if base_name(d["name"]) not in have]
        if not others:
            return _reason(found)
        self.show(others[:3], line["dish_id"])
        if not found["exact_match"]:
            return phrases.offer(_reason(found), self.hinglish)
        return phrases.choices(len(others[:3]), self.hinglish)

    def _still_fits(self, line: dict) -> bool:
        heard, cart = self.heard, self.hands.cart
        return (
            line["unit_price"] <= (heard.max_price or math.inf)
            and cart["total"] <= (heard.max_total or math.inf)
            and (cart["eta_minutes"] or 0) <= (heard.max_eta or math.inf)
            and (heard.min_spice or 0) <= line["spice_level"]
            and line["spice_level"] <= (5 if heard.max_spice is None else heard.max_spice)
        )

    async def _anything_but(self, unwanted: str, many: int) -> str:
        kitchen, words = cuisine_named(unwanted), set(split_words(unwanted))
        found = (await self.hands.use("search_restaurants", {"limit": 20}, self.heard, many)).data

        def fine(dish: dict, cuisine: str) -> bool:
            if kitchen:
                return cuisine != kitchen
            return not words & set(split_words(f"{dish['name']} {cuisine}"))

        places = [
            r | {"dishes": [d for d in r["dishes"] if fine(d, r["cuisine"])]} for r in found["restaurants"]
        ]
        if not (dishes := different_dishes(places)):
            return _reason(found)
        if self.lines:  # what they do not want may be on the bill, so they choose what comes in its place
            self.show(dishes, self.lines[-1]["dish_id"])
            return phrases.choices(len(dishes), self.hinglish)
        return await self._add(dishes[0], many)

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

    async def serve(self, everybody: Party, text: str) -> str:
        """ "Dinner for 6, two of us are vegetarian": a plate for each from one restaurant, inside the budget."""
        foods, people = food_words(text), everybody.people
        places: dict[str, list[tuple[dict, int, str | None]]] = {}
        for diet, many in everybody.diets.items():
            want = {"query": " and ".join(foods) or None, "diet": diet, "limit": 20}
            found = (await self.hands.use("search_restaurants", want, self.heard, people)).data
            if not found.get("exact_match") or not found["restaurants"]:
                return await self._offer(found, _reason(found), 1)
            for r in found["restaurants"]:
                places.setdefault(r["restaurant_id"], []).append((r["dishes"][0], many, diet))
        for_all = [place for place, plates in places.items() if len(plates) == len(everybody.diets)]
        if rest := people - sum(everybody.diets.values()):
            for_all = await self._add_the_rest(places, for_all, rest, foods, people)
        if not for_all:
            return phrases.nowhere_for_all(self.hinglish)
        plates = places[for_all[0]]
        for n, (dish, many, _) in enumerate(plates):
            change = {"dish_id": dish["dish_id"], "quantity": many, "start_new_cart": n == 0}
            outcome = await self.hands.use("add_to_cart", change, self.heard)
            if not outcome.ok:
                return phrases.for_people(outcome.data["message"])
        return phrases.for_everybody(plates, people, self.hands.cart["restaurant_name"], self.hinglish)

    async def _add_the_rest(
        self, places: dict, for_all: list[str], rest: int, foods: list, people: int
    ) -> list:
        """A dish for those who eat everything: another one than the vegetarians get, and with meat if there is some."""
        limit = self.heard.max_price or (self.heard.max_total or 0) // people or math.inf
        words, best = set(split_words(" ".join(foods))), []
        for place in for_all[:3]:
            menu = (await self.hands.use("get_menu", {"restaurant_id": place}, self.heard)).data
            taken = {base_name(dish["name"]) for dish, _, _ in places[place]}
            fits = [d for d in menu["dishes"] if d["can_order"] and d["price"] <= limit]
            fits = [
                d for d in fits if words <= set(split_words(d["name"])) and base_name(d["name"]) not in taken
            ]
            if fits:
                dish = max(fits, key=lambda d: (d["veg_type"] == "nonveg", d["rating"]))
                places[place].append((dish, rest, None))
                best.append((dish["veg_type"] == "nonveg", place))
                if dish["veg_type"] == "nonveg":
                    break
        return [place for _, place in sorted(best, reverse=True)]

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
