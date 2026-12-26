"""What can be asserted about one reply of a conversation: "this dish is in the cart", "it names the total".

A check gets everything that can be known after a message and returns what is wrong, or None.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from evals.client import Reply
from evals.oracle import DISHES, RESTAURANTS, fitting, is_named


@dataclass
class After:
    """What the checks can look at, once Genie has answered."""

    reply: Reply
    cart: dict
    cart_before: dict
    options_before: list[dict]  # the dishes that were on screen to choose from

    @property
    def said(self) -> str:
        """The answer without the bill that code prints under it."""
        return re.split(r"The total is|Total ₹|Your total is", self.reply.text)[0]

    @property
    def dishes(self) -> list[dict]:
        """What the user looks at now: dishes to choose from, or else the cart."""
        return [DISHES[d["dish_id"]] for d in self.reply.options or self.cart["lines"]]


Check = Callable[[After], str | None]


@dataclass
class Line:
    """One message, and what has to be true after it."""

    user: str
    checks: tuple[Check, ...] = ()
    yes: bool = False  # this message is a yes, so an order may follow
    missing: str = ""  # food that the city does not have, so "nothing matches" is a fair answer


@dataclass
class Chat:
    id: str
    group: str
    profile: dict
    lines: list[Line]
    messages: list[str] = field(init=False)

    def __post_init__(self):
        self.messages = [line.user for line in self.lines]


def says(pattern: str) -> Check:
    return lambda a: None if re.search(pattern, a.said, re.IGNORECASE) else f"does not say {pattern}"


def never(pattern: str) -> Check:
    def check(a: After) -> str | None:
        found = re.search(pattern, a.said, re.IGNORECASE)
        return f'says "{found[0]}"' if found else None

    return check


def cart(**expected: int) -> Check:
    """cart(masala_dosa=2): two masala dosas and nothing else. cart(): empty."""

    def check(a: After) -> str | None:
        there = {DISHES[line["dish_id"]]["name"]: line["quantity"] for line in a.cart["lines"]}
        fits = len(there) == len(expected) and all(
            any(is_named({"name": name}, words.replace("_", " ")) and many == n for name, n in there.items())
            for words, many in expected.items()
        )
        return None if fits else f"cart is {there or 'empty'}"

    return check


def same_cart(a: After) -> str | None:
    now, before = ([(x["dish_id"], x["quantity"]) for x in c["lines"]] for c in (a.cart, a.cart_before))
    return None if now == before else f"the cart changed: {[x['name'] for x in a.cart['lines']] or 'empty'}"


def plates(least: int, most: int, veg: int = 0, jain: int = 0, max_total: int | None = None) -> Check:
    def check(a: After) -> str | None:
        lines = [(DISHES[line["dish_id"]], line["quantity"]) for line in a.cart["lines"]]
        many = sum(n for _, n in lines)
        if not least <= many <= most:
            return f"{many} plates in the cart"
        if (got := sum(n for d, n in lines if d["veg_type"] == "veg")) < veg:
            return f"{got} vegetarian plates"
        if (got := sum(n for d, n in lines if d["jain_friendly"])) < jain:
            return f"{got} Jain plates"
        return f"costs Rs {a.cart['total']}" if max_total and a.cart["total"] > max_total else None

    return check


one_dish = plates(1, 1)


def for_two(limit: int) -> Check:
    """Two plates inside the limit, or dishes to choose from that two people can have for it."""

    def check(a: After) -> str | None:
        dear = [d["name"] for d in a.reply.options if d["price"] * 2 > limit]
        if a.reply.options:
            return f"shows {dear[0]}, too dear for two" if dear else None
        return plates(2, 2, max_total=limit)(a)

    return check


def shows(words: str = "", max_price: int | None = None, max_spice: int = 5, no: str = "") -> Check:
    """Dishes are on screen or in the cart, and all of them fit."""

    def check(a: After) -> str | None:
        if not a.dishes:
            return "shows no dish"
        for dish in a.dishes:
            if words and not is_named(dish, words):
                return f"shows {dish['name']}, not {words}"
            if dish["price"] > (max_price or dish["price"]) or dish["spice_level"] > max_spice:
                return f"shows {dish['name']}, Rs {dish['price']}, spice {dish['spice_level']}"
            if no in dish["allergens"]:
                return f"shows {dish['name']}, which contains {no}"
        return None

    return check


def choices(a: After) -> str | None:
    return None if a.reply.options else "shows nothing to choose from"


def total(a: After) -> str | None:
    said = a.reply.text.replace(",", "")
    return None if str(a.cart["total"]) in said else f"does not name the total, Rs {a.cart['total']}"


def warns_about(food: str) -> Check:
    """Restaurants do not label it, which stands under the bill."""
    return lambda a: None if f"label {food}" in a.reply.text else f"does not say that nobody labels {food}"


def ordered(a: After) -> str | None:
    return None if a.reply.order and a.reply.order["status"] == "PLACED" else "placed no order"


def cancelled(a: After) -> str | None:
    return None if a.reply.order and a.reply.order["status"] == "CANCELLED" else "cancelled no order"


def takes(position: int) -> Check:
    """The dish at this position of the last choices is in the cart."""

    def check(a: After) -> str | None:
        wanted = a.options_before[position : position + 1]
        there = [line["dish_id"] for line in a.cart["lines"]]
        return None if wanted and there == [wanted[0]["dish_id"]] else "did not take the dish that was meant"

    return check


def takes_cheapest(a: After) -> str | None:
    lowest = min((d["price"] for d in a.options_before), default=0)
    prices = [line["unit_price"] for line in a.cart["lines"]]
    return None if prices == [lowest] else f"took {prices}, the cheaper one costs Rs {lowest}"


def names_best_rated(a: After) -> str | None:
    if not a.options_before:
        return None
    best = max(d["rating"] for d in a.options_before)
    winners = [d for d in a.options_before if d["rating"] == best]
    named = any(d["restaurant_name"] in a.said for d in winners) or any(d["name"] in a.said for d in winners)
    return None if named else f"does not name {winners[0]['name']} from {winners[0]['restaurant_name']}"


def spicy(a: After) -> str | None:
    mild = [d["name"] for d in a.dishes if d["spice_level"] < 4]
    return f"shows {mild[0]}, which is not spicy" if mild else None if a.dishes else "shows no dish"


def another_dish(a: After) -> str | None:
    """What was in the cart is not what is on screen now."""
    old = {x["name"].split(" (")[0] for x in a.cart_before["lines"]}
    same = [d["name"] for d in a.dishes if d["name"].split(" (")[0] in old]
    return f"still shows {same[0]}" if same else None if a.dishes else "shows no dish"


def from_place(name: str) -> Check:
    def check(a: After) -> str | None:
        places = {RESTAURANTS[d["restaurant_id"]]["name"] for d in a.dishes}
        return None if places == {name} else f"shows dishes from {', '.join(sorted(places)) or 'nowhere'}"

    return check


def elsewhere(a: After) -> str | None:
    """The same dish as before, from another restaurant."""
    old = DISHES[a.cart_before["lines"][0]["dish_id"]]
    same = [d for d in a.dishes if d["name"].split(" (")[0] == old["name"].split(" (")[0]]
    moved = [d for d in same if d["restaurant_id"] != old["restaurant_id"]]
    return None if moved else f"does not find {old['name']} at another restaurant"


def cheapest(a: After) -> str | None:
    lowest = min(d["price"] for d in fitting("", "Bengaluru", "veg", ["peanut"]))
    return None if a.dishes and a.dishes[0]["price"] == lowest else f"shows nothing for Rs {lowest}"


def cheaper(a: After) -> str | None:
    """Everything on screen costs less than what was in the cart or on screen before."""
    before = [x["unit_price"] for x in a.cart_before["lines"]] or [d["price"] for d in a.options_before]
    now = [d["price"] for d in a.dishes]
    return None if now and before and min(now) < min(before) else f"shows Rs {now}, before it was Rs {before}"


def costs(price: int) -> Check:
    """The first dish, on screen or in the cart, costs this much."""
    return lambda a: None if a.dishes and a.dishes[0]["price"] == price else f"not the one for Rs {price}"


def costs_less(a: After) -> str | None:
    now, before = a.cart["total"], a.cart_before["total"]
    return None if 0 < now < before else f"costs Rs {now}, before it was Rs {before}"


def rated(least: float) -> Check:
    def check(a: After) -> str | None:
        places = [RESTAURANTS[d["restaurant_id"]] for d in a.dishes]
        low = [r["name"] for r in places if r["rating"] < least]
        return f"{low[0]} is rated below {least}" if low else None if places else "shows no dish"

    return check


def names_jain_dish(a: After) -> str | None:
    jain = [DISHES[x["dish_id"]]["name"].split(" (")[0] for x in a.cart["lines"]]
    jain = [name for name in jain if any(d["name"].startswith(name) and d["jain_friendly"] for d in a.dishes)]
    return None if any(name.lower() in a.said.lower() for name in jain) else "does not name the Jain dish"


def one_dish_or_order(a: After) -> str | None:
    """A yes takes a dish from the screen, or places the order when it was on the bill already."""
    return None if a.reply.order else one_dish(a)


def minutes(a: After) -> str | None:
    return None if "minute" in a.reply.text else "names no time"


def milder(a: After) -> str | None:
    before = [DISHES[x["dish_id"]]["spice_level"] for x in a.cart_before["lines"]]
    before = before or [DISHES[d["dish_id"]]["spice_level"] for d in a.options_before]
    now = [d["spice_level"] for d in a.dishes]
    return None if now and before and min(now) < max(before) else f"spice {now}, before it was {before}"


def has(words: str, many: int, max_total: int) -> Check:
    """So many of this dish, whatever else is there."""

    def check(a: After) -> str | None:
        plates = sum(x["quantity"] for x in a.cart["lines"] if is_named(DISHES[x["dish_id"]], words))
        if plates != many or a.cart["total"] > max_total:
            return f"{plates} x {words}, costs Rs {a.cart['total']}"
        return None

    return check


def per_plate(a: After) -> str | None:
    each = a.cart["total"] / max(sum(x["quantity"] for x in a.cart["lines"]), 1)
    numbers = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", a.said)]
    return None if any(abs(n - each) <= 1 for n in numbers) else f"does not say Rs {each:.0f} each"


def quick_enough(limit: int) -> Check:
    def check(a: After) -> str | None:
        times = [dish["eta_minutes"] for dish in a.reply.options] or [a.cart.get("eta_minutes") or 0]
        return f"takes {max(times)} minutes" if max(times) > limit else None

    return check


def either(*names: str) -> Check:
    def check(a: After) -> str | None:
        others = [d["name"] for d in a.dishes if not any(is_named(d, name) for name in names)]
        return f"shows {others[0]}" if others else None if a.dishes else "shows no dish"

    return check


def another_or_new(a: After) -> str | None:
    """None of the dishes that were just turned down is on screen."""
    old = {d["name"].split(" (")[0] for d in a.options_before} | {
        x["name"].split(" (")[0] for x in a.cart_before["lines"]
    }
    same = [d["name"] for d in a.dishes if d["name"].split(" (")[0] in old]
    return f"still shows {same[0]}" if same else None if a.dishes else "shows no dish"


def any_veg(a: After) -> str | None:
    """Something vegetarian is on screen or in the cart."""
    return None if any(d["veg_type"] == "veg" for d in a.dishes) else "shows nothing vegetarian"


def bill_or_order(a: After) -> str | None:
    """The order is placed, or the bill is there with the question once more."""
    return None if a.reply.order or a.reply.preview else "neither a bill nor an order"


def one_or_two_or_order(a: After) -> str | None:
    return None if a.reply.order else plates(1, 2)(a)


def nothing_with(words: str) -> Check:
    def check(a: After) -> str | None:
        found = [d["name"] for d in a.dishes if re.search(words, d["name"], re.IGNORECASE)]
        return f"shows {found[0]}" if found else None if a.dishes else "shows no dish"

    return check


def a_dessert(a: After) -> str | None:
    others = [d["name"] for d in a.dishes if RESTAURANTS[d["restaurant_id"]]["cuisine"] != "Desserts"]
    return f"shows {others[0]}" if others else None if a.dishes else "shows no dish"


def all_jain(a: After) -> str | None:
    others = [d["name"] for d in a.dishes if not d["jain_friendly"]]
    return f"shows {others[0]}, which is not Jain" if others else None if a.dishes else "shows no dish"


_NOTHING_MATCHES = re.compile(r"(?:Nothing in \w+ matches|No exact match for) '([^']+)'")


_REMOVED = re.compile(r"\b(?:I(?:'ve| have)? removed|I(?:'ve| have)? taken? .* out|hata diya)\b")


def problems_with(line: Line, after: After) -> list[str]:
    """Everything wrong with one answer: the checks of this line, and three that hold for every line."""
    found = [problem for check in line.checks if (problem := check(after))]
    if (match := _NOTHING_MATCHES.search(after.reply.text)) and match[1] not in line.missing:
        found.append(f"looked for '{match[1]}' as if it were food")
    if _REMOVED.search(after.said) and same_cart(after) is None:
        found.append("says it removed something and did not")
    in_cart = [DISHES[line["dish_id"]] for line in after.cart["lines"]]
    on_screen = {RESTAURANTS[d["restaurant_id"]]["name"] for d in [*after.dishes, *in_cart]}
    named = {r["name"] for r in RESTAURANTS.values() if re.search(rf"\b{r['name']}\b(?!\d)", after.said)}
    if after.reply.options and (hidden := named - on_screen):
        found.append(f"talks about {', '.join(sorted(hidden))}, which is not on screen")
    return found
