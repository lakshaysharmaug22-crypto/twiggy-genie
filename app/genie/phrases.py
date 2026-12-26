"""Sentences Genie says without a model. Anything about money or an order's state is always one of these."""

import re
from collections.abc import Iterable, Sequence

from app.genie.words import Heard
from app.rules.food import label, stricter
from app.rules.limits import SECOND_YES_ABOVE
from app.services.accounts import User
from app.services.catalog import base_name
from app.services.memory import PastDish, Usual


def rupees(amount: int) -> str:
    return f"₹{amount:,}"


def _and(names: Iterable[str]) -> str:
    """'a', 'b', 'c' -> 'a, b and c'."""
    *some, last = [*names] or [""]
    return f"{', '.join(some)} and {last}" if some else last


def ask_to_place(
    preview: dict,
    hinglish: bool,
    over_limit: int | None = None,
    not_labelled: Sequence[str] = (),
    limit: int | None = None,
    late: int | None = None,
) -> str:
    """Every fact the user should know before saying yes, then the question. `limit` is the one they gave for this
    order. Someone who says "I have 1000 today" need not hear that this is above their usual 500. `late` is how many
    minutes they wanted to wait, when it takes longer."""
    total, budget, place = (
        preview["total"],
        preview["cart"]["default_budget"],
        preview["cart"]["restaurant_name"],
    )
    eta, twice = preview["eta_minutes"], preview["needs_second_yes"]
    above, over_budget = [], preview["over_budget"] and not (limit and total <= limit)
    if hinglish:
        if over_limit:
            above.append(f"aapke bataye {rupees(over_limit)} se zyada")
        if over_budget:
            above.append(f"aapke {rupees(budget)} budget se {rupees(total - budget)} zyada")
        facts = [
            f"Total {rupees(total)}, lagbhag {eta} minute mein aa jayega.",
            f"Yeh aapke bataye {late} minute se zyada hai." if late else "",
            f"Yeh {' aur '.join(above)} hai." if above else "",
            f"{rupees(SECOND_YES_ABOVE)} se upar hai, isliye do baar confirm karna hoga." if twice else "",
            only_by_name(not_labelled, hinglish),
            f"{place} se order kar doon?",
        ]
    else:
        if over_limit:
            above.append(f"above the {rupees(over_limit)} you asked for")
        if over_budget:
            above.append(f"{rupees(total - budget)} above your usual {rupees(budget)} budget")
        facts = [
            f"The total is {rupees(total)} and it should arrive in about {eta} minutes.",
            f"That is longer than the {late} minutes you asked for." if late else "",
            f"That is {' and '.join(above)}." if above else "",
            f"It is also above {rupees(SECOND_YES_ABOVE)}, so I will ask you twice." if twice else "",
            only_by_name(not_labelled, hinglish),
            f"Shall I {'still ' if above or late else ''}place this order with {place}?",
        ]
    return " ".join(fact for fact in facts if fact)


def only_by_name(foods: Sequence[str], hinglish: bool) -> str:
    names = ", ".join(foods)
    if hinglish and names:
        return f"Restaurant {names} ka label nahi lagate, main sirf dish ke naam dekh sakta hoon. Unse pooch lijiye."
    if names:
        return f"Restaurants do not label {names}. I can only go by dish names, so please check with them."
    return ""


def costs_more(total: int, limit: int, hinglish: bool) -> str:
    """Dishes the user named cost more than their limit. Not a preview, so a yes here orders nothing yet."""
    if hinglish:
        return f"Yeh sab milakar {rupees(total)} ka hai, aapke {rupees(limit)} se zyada. Kuch hata doon, ya theek hai?"
    return f"Together that is {rupees(total)}, above your {rupees(limit)} limit. Should I take something out, or is that okay?"


def ask_again(total: int, hinglish: bool) -> str:
    if hinglish:
        return f"Ek baar aur confirm kar dijiye: total {rupees(total)} hai, {rupees(SECOND_YES_ABOVE)} se zyada. Pakka order kar doon?"
    return f"Just to be sure: this is {rupees(total)}, above {rupees(SECOND_YES_ABOVE)}. Do you still want me to place it?"


def try_again(hinglish: bool) -> str:
    if hinglish:
        return "Order lagate waqt kuch gadbad ho gayi. Dobara koshish karoon? Do baar order nahi lagega."
    return "Something went wrong while placing it. Shall I try again? It cannot be ordered twice."


def placed(order: dict, hinglish: bool) -> str:
    if hinglish:
        return f"Ho gaya! Order {order['order_id']} {order['restaurant_name']} ko chala gaya. Updates yahin aayenge."
    return f"Done! Order {order['order_id']} is with {order['restaurant_name']}. I will post updates here."


def dropped(cart: bool, hinglish: bool) -> str:
    if not cart:
        return (
            "Koi baat nahi. Bhook lage toh bataiye."
            if hinglish
            else "No problem. Tell me when you're hungry."
        )
    if hinglish:
        return "Theek hai, kuch order nahi kiya. Cart waisa hi hai, kya badalna hai?"
    return "Okay, nothing was ordered. Your cart is still here. What should I change?"


def out_of_date(hinglish: bool) -> str:
    return (
        "Woh preview purana ho gaya, yeh naya wala dekhiye."
        if hinglish
        else "That preview is out of date, so here is a fresh one."
    )


def which_one(quantity: int | None, hinglish: bool) -> str:
    """ "Make it two" with nothing to make two of."""
    how_many = {2: "Two", 3: "Three"}.get(quantity or 0, str(quantity) if quantity else "")
    if hinglish:
        return f"{quantity or ''} kya chahiye? Dish ka naam bataiye, main dhoondh leta hoon.".strip().capitalize()
    return (
        f"{how_many} of what? Tell me a dish and I will find it."
        if how_many
        else "Which dish do you mean? Tell me its name and I will find it."
    )


def hello(name: str, hinglish: bool) -> str:
    first = name.split()[0]
    return f"Namaste {first}!" if hinglish else f"Hi {first}!"


def noted(diet: str | None, avoid: Sequence[str], hinglish: bool) -> str:
    """ "I'm vegetarian and allergic to nuts": it is remembered, and nothing was asked for yet."""
    kinds = {"veg": "vegetarian", "eggetarian": "eggs but no meat", "nonveg": "anything"}
    kinds["jain"] = "Jain, yaani bina onion aur garlic" if hinglish else "Jain, so no onion or garlic"
    foods = [a.replace("_", " ") for a in avoid]
    if hinglish:
        return f"Theek hai, is chat mein yaad rakhunga: {', '.join(filter(None, [kinds.get(diet), *(f'{f} nahi' for f in foods)]))}."
    return f"Noted for this chat: {', '.join(filter(None, [kinds.get(diet), *(f'no {f}' for f in foods)]))}."


def how_to_cancel(hinglish: bool) -> str:
    if hinglish:
        return "Bas 'order cancel karo' boliye. Jab tak khana restaurant se nikla nahi hai, main cancel kar dunga."
    return "Just say 'cancel my order'. I can do that until the food leaves the restaurant."


def no_changes(hinglish: bool) -> str:
    if hinglish:
        return (
            "Order lagne ke baad badal nahi sakta. Khana nikalne tak cancel karke naya order kar sakte hain."
        )
    return "An order can't be changed once it is placed. You can cancel it until the food leaves the restaurant, and order again."


def about_you(user: User, hinglish: bool) -> str:
    """What the profile says, for "what is my budget?" when no model is there to answer."""
    facts = [user.diet, *(f"no {a.replace('_', ' ')}" for a in user.allergens)]
    facts.append(f"{rupees(user.default_budget)} budget" if user.default_budget else "no budget")
    if hinglish:
        return f"Aapki profile: {', '.join(facts)}. Delivery {user.address_line} par."
    return f"Your profile says: {', '.join(facts)}. I deliver to {user.address_line}."


def fits_already(lines: list[dict], hinglish: bool) -> str:
    name = base_name(lines[0]["name"]) if len(lines) == 1 else "Cart" if hinglish else "Your cart"
    return f"{name} is hisaab se theek hai." if hinglish else f"{name} fits that already."


def is_open(place: dict | None, name: str, city: str, hinglish: bool) -> str:
    if place is None:
        return (
            f"{city} mein {name.title()} nahi mila."
            if hinglish
            else f"I can't find {name.title()} in {city}."
        )
    what = f"{place['name']} ({place['cuisine']}, rated {place['rating']})"
    if hinglish:
        closed = f"abhi band hai, isliye order nahi ho sakta. Timing: {place['open_hours']}"
        return f"{what} {'abhi khula hai' if place['is_open'] else closed}."
    closed = f"is closed now and can't take orders. Its hours are {place['open_hours']}"
    return f"{what} {'is open now' if place['is_open'] else closed}."


def kitchens(cuisines: set[str], city: str, hinglish: bool) -> str:
    names = _and(sorted(cuisines))
    if hinglish:
        return f"{city} mein abhi yeh milta hai: {names}. Kaunsa chahiye?"
    return f"In {city} you can order {names} right now. Which one would you like?"


def hours(place: dict, hinglish: bool) -> str:
    now = (
        "khula"
        if place["is_open"] and hinglish
        else "open"
        if place["is_open"]
        else "band"
        if hinglish
        else "closed"
    )
    if hinglish:
        return f"{place['name']} abhi {now} hai. Timing: {place['open_hours']}."
    return f"{place['name']} is {now} now. Its hours are {place['open_hours']}."


def open_now(count: int, city: str, hinglish: bool) -> str:
    if hinglish:
        return f"{city} mein abhi {count} restaurant khule hain jahan aapke liye kuch hai. Kaunsa chahiye?"
    return f"{count} restaurants in {city} are open now and have something for you. Which one would you like?"


def nothing_else(hinglish: bool) -> str:
    return (
        "Wahan aapke liye aur kuch nahi hai." if hinglish else "They have nothing else that fits your rules."
    )


def sooner(minutes: int, hinglish: bool) -> str:
    if hinglish:
        return f"Isme lagbhag {minutes} minute lagenge. Yeh jaldi aayenge. Kaunsa chahiye?"
    return f"This order takes about {minutes} minutes. These arrive sooner. Which one would you like?"


def nothing_sooner(hinglish: bool) -> str:
    return (
        "Isse jaldi aapke liye kuch nahi aa sakta."
        if hinglish
        else "Nothing that fits your rules is quicker."
    )


def choices(count: int, hinglish: bool) -> str:
    if hinglish:
        return (
            "Yeh aapke liye theek hai. Chalega?"
            if count == 1
            else "Yeh aapke liye theek hain. Kaunsa chahiye?"
        )
    return (
        "This fits your rules. Would you like it?"
        if count == 1
        else "These fit your rules. Which one would you like?"
    )


def no_past_order(hinglish: bool) -> str:
    return "Aapka koi purana order nahi mila." if hinglish else "I can't find an earlier order of yours."


def once_more(dishes: Sequence[PastDish], hinglish: bool) -> str:
    names = _and(f"{d.quantity} x {d.name}" if d.quantity > 1 else d.name for d in dishes)
    return f"{names}, pehle jaisa." if hinglish else f"{names}, same as before."


def what_food(dishes: list[dict], usual: Usual | None, hinglish: bool) -> str:
    """The one clarifying question for "something nice", with real dishes to choose from."""
    names = list(dict.fromkeys(base_name(dish["name"]) for dish in dishes))[:3]
    if usual and usual.available:
        mine = "aapka usual" if hinglish else "your usual"
        names = [f"{mine} {base_name(usual.dish)} ({usual.restaurant})", *names[:2]]
    if hinglish:
        return "Kya khane ka mann hai? " + (", ".join(names) + ", ya kuch aur?" if names else "")
    return (
        f"What are you in the mood for: {', '.join(names)}, or something else?"
        if names
        else "What are you in the mood for?"
    )


def picked(dish: dict, quantity: int, hinglish: bool) -> str:
    many = f"{quantity} x " if quantity > 1 else ""
    if hinglish:
        return f"{many}{dish['name']} mila, {dish['restaurant_name']} se, rating {dish['rating']}."
    return f"I picked {many}{dish['name']} from {dish['restaurant_name']}, rated {dish['rating']}."


def picked_together(dishes: list[tuple[dict, int]], place: str, hinglish: bool) -> str:
    names = _and(f"{many} x {d['name']}" if many > 1 else d["name"] for d, many in dishes)
    return f"{names} {place} se mil gaya." if hinglish else f"I picked {names} from {place}."


def only_one_kind(hinglish: bool) -> str:
    return "Alag alag nahi mile." if hinglish else "I found only one kind."


def only_so_many(kinds: int, hinglish: bool) -> str:
    return f"Ek jagah {kinds} hi alag mile." if hinglish else f"One place has only {kinds} different ones."


def one_at_a_time(hinglish: bool) -> str:
    if hinglish:
        return "Yeh alag restaurants se hain, aur ek order ek hi restaurant se aata hai. Pehle kaunsa?"
    return "These come from different restaurants, and one order comes from one restaurant. Which one first?"


def all_have(food: str, unwanted: Sequence) -> str:
    """Said like the reasons that come from a tool, after "dosa but not masala"."""
    return (
        f"Every {food} I found has {' or '.join(' '.join(sorted(words)) for words in unwanted)} in its name."
    )


def none_here(message: str, cards: bool, hinglish: bool) -> str:
    """The answer to "no chai?" """
    said = reason(message)
    said = said if hinglish else f"No, {said[0].lower()}{said[1:]}"
    return offer(said, hinglish) if cards else said


def sure(said: str, hinglish: bool) -> str:
    """The answer to "sure?" is what was said before it, because nothing else is known."""
    if hinglish:
        return f"Haan. {said}" if said else "Haan, restaurant ne menu mein yahi likha hai."
    return f"Yes. {said}" if said else "Yes, that is what the restaurant's menu says."


def only_desserts(hinglish: bool) -> str:
    if hinglish:
        return "Sabki shartein milakar sirf meetha hi milta hai."
    return "Only desserts fit all of that."


def same_place(name: str, hinglish: bool) -> str:
    if hinglish:
        return f"Sab kuch {name} se hi aa raha hai. Ek order ek hi restaurant se aata hai."
    return f"Everything on this bill comes from {name}. One order always comes from one restaurant."


def new_cart(hinglish: bool) -> str:
    if hinglish:
        return "Naya cart shuru kiya hai, kyunki ek order ek hi restaurant se aata hai."
    return "This started a new cart, because one order comes from one restaurant."


def taken_out(removed: list[tuple[str, str]], hinglish: bool) -> str:
    """Said when a new allergy or diet rules out something already in the cart."""
    names = _and(name for name, _ in removed)
    if hinglish:
        return f"{names} cart se hata diya, kyunki yeh aapke liye theek nahi hai."
    whys = _and(dict.fromkeys(why for _, why in removed))
    return f"I took {names} out of your cart because it {whys}."


def why_jain(hinglish: bool) -> str:
    if hinglish:
        return "Jain friendly dishes mein pyaaz aur lehsun nahi hota, isliye main wahi dhoondta hoon."
    return "Jain friendly dishes have no onion or garlic, so I look for those."


def _dishes(cart: dict) -> str:
    return ", ".join(f"{line['quantity']} x {line['name']}" for line in cart["lines"])


CART_NOW = ("Your cart now has", "Cart mein ab")


def cart_now(cart: dict, hinglish: bool) -> str:
    if not cart["lines"]:
        return "Cart ab khaali hai." if hinglish else "Your cart is empty now."
    return f"Cart mein ab: {_dishes(cart)}." if hinglish else f"Your cart now has {_dishes(cart)}."


def how_long(dishes: list[dict], hinglish: bool) -> str:
    """ "How long do they take?", about the dishes on screen."""
    times = [
        f"{d['name']}: {'lagbhag' if hinglish else 'about'} {d['eta_minutes']} minute{'' if hinglish else 's'}"
        for d in dishes
    ]
    return ". ".join(times) + "."


def labels(dishes: list[dict]) -> str:
    """What the restaurants say about these dishes: "is it spicy?", "what's in it?"."""
    said = []
    for dish in dishes:
        contains = ", ".join(label(a) for a in dish["allergens"])
        kind = {"veg": "vegetarian", "egg": "with egg", "nonveg": "non-veg"}[dish["veg_type"]]
        kind = f"{kind}, Jain friendly" if dish["jain_friendly"] else kind  # "is it veg?"
        allergens = f"contains {contains}" if contains else "no labelled allergens"
        card = (
            f"{rupees(dish['price'])}, rated {dish['rating']}, " if "price" in dish else ""
        )  # not on a bill
        said.append(f"{dish['name']}: {card}{kind}, spice {dish['spice_level']} of 5, {allergens}.")
    return " ".join(said)


def not_labelled(foods: list[str], hinglish: bool) -> str:
    names = " or ".join(foods)
    if hinglish:
        return f"Restaurant {names} ka label nahi lagate, isliye pakka nahi keh sakta. Unse pooch lijiye."
    return f"Restaurants do not label {names}, so I can't say. Please check with them."


def jain_friendly(dishes: int, hinglish: bool) -> str:
    """ "Does it have potato?" about dishes that are all Jain friendly."""
    if hinglish:
        return f"Restaurant {'ise' if dishes == 1 else 'inhe'} Jain friendly batata hai, yaani bina pyaaz, lehsun aur aloo ke."
    return f"The restaurant calls {'it' if dishes == 1 else 'them'} Jain friendly, so no onion, garlic or potato."


def last_order(order: dict, hinglish: bool) -> str:
    """ "What did I order?" with the dishes in the answer, because an order number tells nobody anything."""
    place, total = order["restaurant_name"], rupees(order["total"])
    what = f"{_dishes(order)}, {place}, {total}" if hinglish else f"{_dishes(order)} from {place} for {total}"
    return f"{what}. {for_people(order['message'])}"


def contains(lines: list[dict], allergens: Sequence[str], hinglish: bool) -> str:
    """Never "it is safe": Twiggy only knows what the restaurant has put on the label."""
    having = {a: [line["name"] for line in lines if a in line["allergens"]] for a in allergens}
    said = [
        f"{_and(names)} {'mein' if hinglish else 'contains' if len(names) == 1 else 'contain'} {label(a)}"
        for a, names in having.items()
        if names
    ]
    absent = " or ".join(label(a) for a, names in having.items() if not names)
    if hinglish:
        said = [f"{one} hai." for one in said]
        said += [f"Label par {absent} nahi hai."] if absent else []
        return f"{' '.join(said)} Zyada allergy ho toh restaurant se bhi pooch lijiye."
    said = [f"{one}." for one in said]
    said += (
        [f"The restaurant lists no {absent} in {'any of these' if len(lines) > 1 else lines[0]['name']}."]
        if absent
        else []
    )
    return f"{' '.join(said)} If the allergy is serious, please ask the restaurant too."


def one_plate(lines: list[dict], hinglish: bool) -> str:
    prices = ", ".join(f"{line['name']} {rupees(line['unit_price'])}" for line in lines)
    return f"Ek plate: {prices}." if hinglish else f"One plate: {prices}."


def how_many_fit(line: dict, many: int, limit: int, hinglish: bool) -> str:
    """ "How many can I get for 400?" It asks, unless that is how many there are."""
    name, price, asks = line["name"], line["unit_price"], many and many != line["quantity"]
    if not many:
        return (
            f"Ek {name} {rupees(price)} ka hai, {rupees(limit)} mein nahi aayega."
            if hinglish
            else f"One {name} is {rupees(price)}, so {rupees(limit)} is not enough."
        )
    if hinglish:
        said = f"{rupees(limit)} mein {many} x {name} aayenge, {rupees(many * price)} mein."
        return f"{said} {many} kar doon?" if asks else said
    said = f"{rupees(limit)} gets you {many} x {name}, for {rupees(many * price)}."
    return f"{said} Shall I make it {many}?" if asks else said


def in_budget(total: int, limit: int, hinglish: bool) -> str:
    if hinglish:
        return f"{rupees(total)} aapke {rupees(limit)} ke budget mein hai."
    return f"{rupees(total)} is inside your {rupees(limit)} budget."


def per_head(cart: dict, people: int, hinglish: bool) -> str:
    each = rupees(round(cart["total"] / people))
    return f"{people} logon mein {each} ek ka." if hinglish else f"That is {each} each, for {people} people."


def how_far(place: dict, hinglish: bool) -> str:
    km, minutes = place["distance_km"], place["travel_minutes"]
    if hinglish:
        return f"{place['name']} {km} km door hai, rider ko lagbhag {minutes} minute lagte hain."
    return f"{place['name']} is {km} km away, about {minutes} minutes for the rider."


def without_it(count: int, hinglish: bool) -> str:
    """Under "Rasmalai contains tree nut", above dishes that do not."""
    if hinglish:
        return "Iske badle kuch aur chalega, ya yahi rakhoon?"
    return f"Would you like {'one of these' if count > 1 else 'this one'} without it, or keep what you have?"


def why(dish: dict, user: User, heard: Heard, hinglish: bool) -> str:
    """Why this dish: its rating, and which of the user's own rules it meets. The bill has the price and the time."""
    kinds = {"veg": "vegetarian", "jain": "Jain", "eggetarian": "no meat"}
    allergens = dict.fromkeys([*user.allergens, *heard.avoid])
    rules = ", ".join(
        filter(None, [kinds.get(stricter(user.diet, heard.diet)), *(f"no {label(a)}" for a in allergens)])
    )
    if hinglish:
        return f"{dish['name']} ki rating {dish['rating']} hai" + (
            f", aur aapke liye theek hai: {rules}." if rules else "."
        )
    return f"{dish['name']} is rated {dish['rating']} of 5" + (
        f" and fits your rules: {rules}." if rules else "."
    )


def whose(dishes: list[dict], kind: str, hinglish: bool) -> str:
    """ "Which one is the Jain one?" """
    fits = {
        "jain": lambda d: d["jain_friendly"],
        "veg": lambda d: d["veg_type"] == "veg",
        "vegetarian": lambda d: d["veg_type"] == "veg",
    }.get(kind, lambda d: d["veg_type"] == "nonveg")
    names = _and(dish["name"] for dish in dishes if fits(dish))
    kind = "Jain" if kind == "jain" else kind
    if hinglish:
        return f"{names} {kind} hai." if names else f"Cart mein {kind} kuch nahi hai."
    return (
        f"{names} {'are' if ' and ' in names else 'is'} {kind}."
        if names
        else f"Nothing in your cart is {kind}."
    )


def the_cheapest(name: str, hinglish: bool) -> str:
    return (
        f"Haan, isse sasta {name} abhi nahi hai."
        if hinglish
        else f"Yes, there is no cheaper {name} right now."
    )


def the_best(dish: dict, field: str, highest: bool, hinglish: bool) -> str:
    """ "Which of these has the best rating?" """
    best = {
        "rating": ("has the best rating", "ki rating sabse achhi hai", f"{dish['rating']} of 5"),
        "price": (
            f"is the {'most expensive' if highest else 'cheapest'}",
            f"sabse {'mehnga' if highest else 'sasta'} hai",
            rupees(dish["price"]),
        ),
        "eta_minutes": ("arrives first", "sabse jaldi aayega", f"about {dish['eta_minutes']} minutes"),
        "spice_level": (
            f"is the {'spiciest' if highest else 'mildest'}",
            f"sabse {'zyada' if highest else 'kam'} teekha hai",
            f"{dish['spice_level']} of 5",
        ),
    }
    english, hindi, value = best[field]
    if hinglish:
        return f"{dish['name']} ({dish['restaurant_name']}) {hindi}: {value}. Yeh chalega?"
    return f"{dish['name']} from {dish['restaurant_name']} {english}: {value}. Would you like it?"


def only_here(dish: str, place: str, hinglish: bool) -> str:
    if hinglish:
        return f"Abhi {dish} sirf {place} par hai. Cart waisa hi hai."
    return f"Right now only {place} has {dish} for you. Your cart is unchanged."


def lost(hinglish: bool) -> str:
    """No model answers and the patterns found nothing to act on. Better to say so than to guess."""
    if hinglish:
        return (
            "Yeh main samajh nahi paaya. Mera AI abhi break par hai, isliye simple order hi samajhta hoon, "
            "jaise 'masala dosa' ya '300 ke andar kuch teekha'."
        )
    return (
        "I didn't get that. My AI is taking a break, so right now I only follow simple orders, "
        "like 'masala dosa' or 'something spicy under 300'."
    )


def or_one_of_these(hinglish: bool) -> str:
    return "Ya inmein se kuch chuniye." if hinglish else "Or pick one of these."


def nowhere_for_all(hinglish: bool) -> str:
    if hinglish:
        return "Ek restaurant nahi mila jahan sabke liye kuch ho. Kisi ek ke liye bataiye, phir doosra order karenge."
    return "I found no single restaurant with something for everybody. Tell me one dish, and we can order the rest after it."


def for_everybody(dishes: list[tuple[dict, int, str | None]], people: int, place: str, hinglish: bool) -> str:
    """ "Dinner for six, two of us are vegetarian": who gets what."""
    kinds = {"veg": "vegetarian", "jain": "Jain", "eggetarian": "no meat"}
    names = _and(f"{many} x {d['name']}{f' ({kinds[diet]})' if diet else ''}" for d, many, diet in dishes)
    if hinglish:
        return f"{people} logon ke liye: {names}, {place} se."
    return f"For {people} people I picked {names} from {place}."


def welcome(hinglish: bool) -> str:
    return "Khushi hui! Kuch aur chahiye toh bataiye." if hinglish else "You're welcome. Enjoy your meal!"


def swapped(old: dict, new: dict, hinglish: bool) -> str:
    if old["name"] == new["name"]:  # a menu can have the same dish at two prices
        now, before = rupees(new["price"]), rupees(old["unit_price"])
        if hinglish:
            return f"{new['name']} {before} ki jagah {now} mein mil gaya."
        return f"I found the same {new['name']} for {now} instead of {before}."
    if hinglish:
        return f"{old['name']} hata kar {new['name']} daal diya, spice level {new['spice_level']}."
    said = f"I swapped {old['name']} for {new['name']}"
    if new["price"] != old["unit_price"]:
        said += f", {rupees(new['price'])} instead of {rupees(old['unit_price'])}"
    if new["spice_level"] != old["spice_level"]:
        said += f", spice level {new['spice_level']} instead of {old['spice_level']}"
    return f"{said}."


def nothing_to_swap(line: dict, place: str, wanted: str, cheaper: bool, hinglish: bool) -> str:
    if hinglish:
        return f"{place} mein aisa kuch nahi mila. Cart waisa hi hai."
    if wanted:
        return f"{place} has no {wanted} I can swap in. Your cart is unchanged."
    if cheaper:
        return f"{place} has nothing cheaper than {line['name']} at {rupees(line['unit_price'])}. Your cart is unchanged."
    return (
        f"{place} has nothing that fits better than {line['name']}: {rupees(line['unit_price'])}, "
        f"spice level {line['spice_level']}. Your cart is unchanged."
    )


def elsewhere(sorry: str, hinglish: bool) -> str:
    return f"{sorry} " + (
        "Doosre restaurants mein hai. Kaunsa chahiye?" if hinglish else "Other places do. Which one?"
    )


def not_in_cart(food: str, cart: dict, hinglish: bool) -> str:
    if hinglish:
        return f"Cart mein {food} nahi hai. Usmein {_dishes(cart)} hai."
    return f"There is no {food} in your cart. It has {_dishes(cart)}."


def not_on_menu(place: str, foods: list[str], hinglish: bool) -> str:
    names = " or ".join(foods)
    return f"Wahan {names} nahi milta." if hinglish else f"{place} has no {names}."


def for_people(message: str) -> str:
    """Tool messages are written for models. This keeps the facts and drops the instructions."""
    message = re.sub(r"; these are the closest dishes\..*", ".", message)
    for said, better in (
        ("this user's safety", "your safety"),
        ("This user can order", "You can order"),
        ("The user's address", "Your address"),
        ("the user's", "your"),
        ("deliver to them", "deliver to you"),
        ("which is on the allergy list", "which is on your allergy list"),
        ("Rs ", "₹"),
    ):
        message = message.replace(said, better)
    drop = r" (?:It cannot be added|Tell them|These are safe dishes that come close|Use an id from [^.]*|Call [^.]*|Change the cart or ask the user)\."
    return re.sub(drop, "", message)


def reason(message: str) -> str:
    """Why nothing was found, without the list of cuisines a model would use to search again."""
    return for_people(message).split(" Cuisines open")[0]


_NEAREST = re.compile(r"\bThe (cheapest|fastest|highest rated) is (.+?) (?:at ₹|in |with )\d")


def nearest_price(reply: str) -> int:
    """'The cheapest is Idli Sambar at ₹184.' -> 184"""
    found = re.search(r"\bThe cheapest is .+? at ₹([\d,]+)", reply)
    return int(found[1].replace(",", "")) if found else 0


def nearest_told(reply: str) -> str:
    """'Nothing that matches is under ₹150. The cheapest is Idli Sambar at ₹184.' -> 'cheapest Idli Sambar'"""
    found = _NEAREST.search(reply)
    return f"{found[1]} {found[2]}" if found else ""


def nothing_fits(why: str, hinglish: bool) -> str:
    """No dish at all is inside their limit. The nearest one costs more, so it needs a yes of its own."""
    if not nearest_told(why):
        return why
    return f"{why} " + ("Phir bhi wahi le loon?" if hinglish else "Shall I take that one anyway?")


def offer(why: str, hinglish: bool) -> str:
    return f"{why} " + ("Inmein se kuch chalega?" if hinglish else "Would one of these work instead?")


def other_restaurant(dish: dict, hinglish: bool) -> str:
    if hinglish:
        return f"{dish['name']} {dish['restaurant_name']} par milta hai, par ek order ek hi restaurant se aata hai. Naya cart shuru karoon?"
    return f"{dish['name']} is at {dish['restaurant_name']}, but one order comes from one restaurant. Shall I start a new cart with it?"


def asks_for_new_cart(reply: str) -> bool:
    return bool(re.search(r"\b(?:new|naya) cart\b[^.!?]*\?", reply, re.IGNORECASE))


def help_text(hinglish: bool) -> str:
    if hinglish:
        return "Batao kya khana hai, jaise '300 ke andar kuch teekha' ya 'do masala dosa'. Main dhoondhunga, cart banaunga, aur order se pehle poochunga."
    return "Tell me what you feel like, such as 'something spicy under 300' or 'two masala dosas'. I will find it, fill your cart and ask before ordering."
