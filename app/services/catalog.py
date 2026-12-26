"""Restaurants and dishes: search, menus, and an honest reason when nothing fits."""

import difflib
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

from psycopg import Connection

from app.errors import Refused
from app.places import city_name
from app.rules import eta
from app.rules.food import Diet, label, problems, read_allergens, stricter
from app.rules.limits import MAX_DELIVERY_KM
from app.schemas import Dish, Menu, Restaurant, RestaurantMatch, SearchResult
from app.services.accounts import User

SortBy = Literal["best", "price", "rating", "eta"]
CUISINES = (
    "Biryani",
    "Chinese",
    "Desserts",
    "Healthy",
    "North Indian",
    "Seafood",
    "South Indian",
    "Street Food",
)

# Words that say nothing about which dish is wanted.
FILLER = set(
    """
    a an the some any something anything food dish item order get give want need bring please me my
    i for of in on with and or to from at is that this near best good nice tasty restaurant place
    meal lunch dinner breakfast snack today tonight now free
    """.split()
)
# Words that are really a filter. Models often leave them in the search text, so they are honoured there too.
CUISINE_WORDS = {
    "dessert": "Desserts",
    "sweet": "Desserts",
    "meetha": "Desserts",
    "mithai": "Desserts",
    "healthy": "Healthy",
    "light": "Healthy",
    "halka": "Healthy",
}
SPICY_WORDS = {"spicy", "spiciest", "teekha", "tikha"}
VEG_WORDS = {"veg", "vegetarian"}
SIZES = {"large", "regular", "combo", "special"}  # "Masala Dosa (Large)". Not every restaurant has every size
MEAT = {"chicken", "mutton", "fish", "prawn", "crab"}
SPICY = 4  # spice level that counts as "spicy"

_ROWS = """select d.id as dish_id, d.name, d.price, d.veg_type, d.jain_friendly, d.spice_level, d.allergens,
                  d.rating::float as rating, d.prep_minutes, r.id as restaurant_id, r.name as restaurant_name,
                  r.city, r.cuisine, r.description, r.rating::float as restaurant_rating, r.price_band,
                  r.open_hours, r.is_open, r.lat, r.lng
           from dishes d join restaurants r on r.id = d.restaurant_id"""

_AND = re.compile(r"(,|&|\+|\band\b|\baur\b|\bwith\b)")
CACHE_SECONDS = 30
_cache: dict[str, tuple[float, list[dict]]] = {}


@dataclass
class Want:
    """What was asked for, once the search text has been read."""

    text: str
    words: list[str]
    cuisine: str | None
    diet: Diet
    avoid: list[str]
    max_price: int | None
    min_rating: float | None
    max_eta: int | None
    min_spice: int | None
    max_spice: int | None
    include_closed: bool


# ---------------------------------------------------------------- reading rows


def _city_rows(conn: Connection, city: str) -> list[dict]:
    """All dishes of a city (about 500 rows), kept for 30 seconds.

    Only search reads this. Adding to a cart and placing an order always read the database, so a
    restaurant that has just closed can never slip through a stale cache.
    """
    at, rows = _cache.get(city, (0.0, []))
    if not rows or time.monotonic() - at > CACHE_SECONDS:
        rows = conn.execute(f"{_ROWS} where r.city = %s order by d.id", (city,)).fetchall()
        _cache[city] = (time.monotonic(), rows)
    return rows


def clear_cache() -> None:
    _cache.clear()


def fresh_dish(conn: Connection, dish_id: str) -> dict:
    row = conn.execute(f"{_ROWS} where d.id = %s", (dish_id.strip().upper(),)).fetchone()
    if row is None:
        raise Refused(
            "NOT_FOUND",
            f"There is no dish with id {dish_id!r}. Use an id from search_restaurants or get_menu.",
        )
    return row


def km_to(user: User, row: dict) -> float:
    return eta.distance_km(row["lat"], row["lng"], user.lat, user.lng)


def minutes_to(user: User, row: dict) -> int:
    return row["prep_minutes"] + eta.travel_minutes(km_to(user, row))


def to_dish(row: dict, user: User, diet: Diet, avoid: Iterable[str]) -> Dish:
    found = problems(row, diet, avoid)
    why_not = found[0].message if found else None
    if why_not is None and not row["is_open"]:
        why_not = f"{row['restaurant_name']} is closed."
    return Dish(
        dish_id=row["dish_id"],
        name=row["name"],
        price=row["price"],
        veg_type=row["veg_type"],
        jain_friendly=row["jain_friendly"],
        spice_level=row["spice_level"],
        allergens=row["allergens"],
        rating=row["rating"],
        prep_minutes=row["prep_minutes"],
        eta_minutes=minutes_to(user, row),
        can_order=why_not is None,
        why_not=why_not,
    )


def _restaurant_fields(row: dict, user: User) -> dict:
    km = km_to(user, row)
    return {
        "restaurant_id": row["restaurant_id"],
        "name": row["restaurant_name"],
        "city": row["city"],
        "cuisine": row["cuisine"],
        "description": row["description"],
        "rating": row["restaurant_rating"],
        "price_band": row["price_band"],
        "open_hours": row["open_hours"],
        "is_open": row["is_open"],
        "distance_km": round(km, 1),
        "travel_minutes": eta.travel_minutes(km),
    }


def base_name(dish: str) -> str:
    """The name without its size: 'Masala Dosa (Regular)' -> 'Masala Dosa'."""
    return re.sub(r"\s*\((?:Regular|Large|Combo|Special)\)$", "", dish)


# ---------------------------------------------------------------- understanding the search text


def split_words(text: str) -> list[str]:
    """Lowercase words with simple plurals removed: 'Paneer Biryanis' -> ['paneer', 'biryani']."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words]


def _words_in(rows: list[dict]) -> set[str]:
    """Every word that means something in this city: dishes, cuisines and restaurants."""
    return {w for r in rows for w in split_words(f"{r['name']} {r['cuisine']} {r['restaurant_name']}")}


# Everyday spellings that are too short, or too far off, for the closest-word check below.
_SPELLINGS = {
    "idly": "idli",
    "wada": "vada",
    "panir": "paneer",
    "pannir": "paneer",
    "poori": "puri",
    "chowmein": "noodle",
    "golgappa": "pani puri",
    "golgappe": "pani puri",
    "puchka": "pani puri",
    "chawal": "rice",
    "murgh": "chicken",
    "gosht": "mutton",
    "machli": "fish",
    "shrimp": "prawn",
    "jhinga": "prawn",
    "anda": "egg",
    "karahi": "kadai",
    "chana": "chole",
    "channa": "chole",
    "choco": "chocolate",
    "szechuan": "schezwan",
    "szechwan": "schezwan",
    "pau": "pav",
}
# Dishes that go by two names. The menus use the one on the right.
_OTHER_NAMES = [
    (re.compile(pattern, re.IGNORECASE), name)
    for pattern, name in (
        (r"\bmutton rogan josh\b", "rogan josh"),
        (r"\b(chicken|mutton|egg|paneer|hyderabadi) dum biryani\b", r"\1 biryani"),
        (r"\b(?:murgh?|chicken) makhani\b|\b(?:butter chicken|chicken butter) masala\b", "butter chicken"),
        (r"\bpaneer makh(?:a?ni|a?nwala)\b", "paneer butter masala"),
        (r"\bfried fish\b", "fish fry"),
        (r"\bras malai\b", "rasmalai"),
        (r"\bchow m(?:ei|i)n\b", "chowmein"),
        (r"\b(?:gol gapp[ae]s?|gup ?chup)\b", "pani puri"),
        (r"\b([vw]ada) pao\b", r"\1 pav"),
        (r"\bpao bhaji\b", "pav bhaji"),
        (r"\b(?:white|steamed|boiled|basmati) rice\b", "plain rice"),
        (r"\bcottage cheese\b", "paneer"),
        (r"\b(?:plain|normal|simple) (?=masala dosa|idli|vada|pav bhaji|fried rice|(?:\w+ )?biryani)", ""),
    )
]


def as_on_menus(text: str) -> str:
    """'mutton rogan josh' -> 'rogan josh', 'chicken dum biryani' -> 'chicken biryani'"""
    for other_name, name in _OTHER_NAMES:
        text = other_name.sub(name, text)
    return text


def closest_spelling(words: Iterable[str], known: set[str]) -> list[str]:
    """'biriyani' -> 'biryani' and 'panipuri' -> 'pani', 'puri', when those are known. 'pizza' is close to nothing, so
    it stays."""
    found = []
    for word in words:
        if word not in known:
            word = _SPELLINGS.get(word, word)
        halves = ([word[:n], word[n:]] for n in range(3, len(word) - 2))
        two = next((pair for pair in halves if set(pair) <= known), None) if word not in known else None
        close = difflib.get_close_matches(word, known, n=1, cutoff=0.83) if len(word) > 3 else []
        found += [word] if word in known else two or close or word.split()
    return found


def _read_want(user: User, query, cuisine, diet, avoid_allergens, min_spice, **filters) -> Want:
    words = [w for w in split_words(query or "") if w not in FILLER]
    if len(words) > 1 and words[0].isdigit():  # "2 dal makhani": an amount; "Spice House 7" keeps its number
        words = words[1:]
    rule = stricter(user.diet, diet)
    kept = []
    for word in words:
        if word in SPICY_WORDS:
            min_spice = max(min_spice or 0, SPICY)
        elif word in CUISINE_WORDS:
            cuisine = cuisine or CUISINE_WORDS[word]
        elif word in VEG_WORDS:
            rule = stricter(rule, "veg")
        elif word == "jain":
            rule = "jain"
        else:
            kept.append(word)
    if "veg" in words and kept:  # "veg thali" is a dish name, so here the word is also part of the search
        kept.insert(0, "veg")
    avoid = list(dict.fromkeys([*user.allergens, *user.extra_avoid, *read_allergens(avoid_allergens)]))
    return Want(query or cuisine or "that", kept, cuisine, rule, avoid, min_spice=min_spice, **filters)


def _restaurant_named(text: str, rows: list[dict]) -> tuple[list[dict], str]:
    """'masala dosa from Sweet Corner 85' -> that restaurant's dishes, and 'masala dosa from'.

    Looked at before the words are read one by one: "sweet" is part of a name here, not a wish for a dessert.
    """
    said = " ".join(re.findall(r"[a-z0-9]+", text.lower()))
    full = {r["restaurant_name"]: r["restaurant_name"].lower() for r in rows}
    no_number = {name: re.sub(r" \d+$", r"(?! \\d)", words) for name, words in full.items()}
    for ways in (full, no_number):  # the number may be missing, but not wrong
        if named := {name: words for name, words in ways.items() if re.search(rf"\b{words}\b", said)}:
            rest = re.sub(rf"\b(?:{'|'.join(named.values())})\b", " ", said)
            return [r for r in rows if r["restaurant_name"] in named], rest
    return rows, text


def _match_words(rows: list[dict], want: Want) -> tuple[list[dict], bool]:
    """Dishes that match the words, and whether the match is exact.

    Dish names are tried first, then dish and cuisine, then restaurant names. A restaurant only counts
    when two words of its name are used: "biryani" alone must not find a chicken roll at Biryani Express.
    """
    if want.cuisine:
        rows = [r for r in rows if r["cuisine"].lower() == want.cuisine.lower()]
    for words in (set(want.words), set(want.words) - {"veg", *SIZES}):
        if not words:
            return rows, True
        for is_match in (
            lambda r: words <= set(split_words(r["name"])),  # noqa: B023
            lambda r: words <= set(split_words(f"{r['name']} {r['cuisine']}")),  # noqa: B023
            lambda r: _names_restaurant(words, r),  # noqa: B023
        ):
            if hits := [r for r in rows if is_match(r)]:
                return hits, True
    # Nothing has every word: offer the dishes that come closest.
    close = {r["dish_id"]: _in_common(set(want.words), r["name"]) for r in rows}
    best = max(close.values(), default=0)
    return [r for r in rows if best > 1 and close[r["dish_id"]] == best], False


# Words that say little about a dish. "Prawn masala" is close to a prawn curry, and not to a masala dosa.
_SAYS_LITTLE = {"masala", "curry", "fry", "fried", "butter", "bowl", "lemon", "special", "veg"}


def _in_common(words: set[str], dish: str) -> int:
    """How close a dish comes to what was asked for: two points for "prawn", and one for "masala"."""
    name = set(split_words(dish))
    both = words & (name | {"mutton"} if "rogan" in name else name)
    return 2 * len(both - _SAYS_LITTLE) + len(both & _SAYS_LITTLE)


def _names_restaurant(words: set[str], row: dict) -> bool:
    place = set(split_words(row["restaurant_name"]))
    return len(words & place) >= 2 and words <= place | set(split_words(f"{row['name']} {row['cuisine']}"))


# ---------------------------------------------------------------- search


def search(
    conn: Connection, user: User, *, query: str | None = None, limit: int = 5, dishes_each: int = 3, **filters
) -> SearchResult:
    """Find restaurants with dishes this user can eat. The filters are the arguments of `_search_one`.

    'dal makhani and jeera rice' looks for one restaurant that has both, because one order comes from one place.
    """
    query, in_city = as_on_menus(query or ""), _city_rows(conn, user.city)
    rows, rest = _restaurant_named(query, in_city)
    places = {r["restaurant_name"] for r in rows} if len(rows) < len(in_city) else set()
    dishes = [f"{dish} {' '.join(places)}".strip() for dish in _dishes_in(rest, in_city)]
    if (
        len(dishes) > 1
        and len(places) < 2
        and (found := _search_together(conn, user, dishes, limit, filters))
    ):
        return found
    return _search_one(conn, user, query=query, limit=limit, dishes_each=dishes_each, **filters)


def _dishes_in(text: str, rows: list[dict]) -> list[str]:
    """'dal makhani and jeera rice', with or without the "and" -> the two dishes.

    'chicken biryani and veg' is also two: any vegetarian dish will do for the second. 'masala dosa, veg' is one.
    """
    pieces, parts = _AND.split(text), []
    for joined_by, part in zip([",", *pieces[1::2]], pieces[::2], strict=True):
        words = set(split_words(part)) - FILLER - SPICY_WORDS
        if words - VEG_WORDS - {"jain"} or (words and joined_by != ","):
            parts.append(part.strip())
    if len(parts) > 1:
        return parts
    said = split_words(text)
    if MEAT & set(said) and VEG_WORDS & set(said):  # "chicken biryani vegetarian" is for two people
        return [" ".join(word for word in said if word not in VEG_WORDS), "veg"]
    names = {name: set(split_words(name)) for name in {base_name(r["name"]) for r in rows}}
    inside = {name: words for name, words in names.items() if words <= set(said)}
    # "Masala Dosa" is inside "mysore masala dosa" too, but that is one dish
    found = [name for name, words in inside.items() if not any(words < other for other in inside.values())]
    return sorted(found, key=lambda name: min(said.index(word) for word in inside[name]))  # as they were said


def _search_together(
    conn: Connection, user: User, parts: list[str], limit: int, filters: dict
) -> SearchResult | None:
    """The restaurants that have the most of these dishes, each with its best match for every one of them."""
    found = {part: _search_one(conn, user, query=part, limit=100, dishes_each=1, **filters) for part in parts}
    places: dict[str, RestaurantMatch] = {}
    has: dict[str, list[Dish]] = {}
    for result in found.values():
        for place in result.restaurants if result.exact_match else []:
            places.setdefault(place.restaurant_id, place)
            has.setdefault(place.restaurant_id, []).append(place.dishes[0])
    if not has:
        return None
    most = max(len(dishes) for dishes in has.values())
    best = [i for i in has if len(has[i]) == most]
    best.sort(key=lambda i: -sum(dish.rating for dish in has[i]))
    count = f"{len(best)} restaurant{'s have' if len(best) > 1 else ' has'}"
    if most == len(parts):
        message = f"{count} all of these."
    else:
        message = f"No restaurant has all of these, and one order comes from one restaurant. {count} {most} of them."
        message += "".join(f" {r.message}" for r in found.values() if not r.exact_match)
    first = next(iter(found.values()))
    return first.model_copy(
        update={
            "exact_match": True,
            "total_restaurants": len(best),
            "restaurants": [
                places[i].model_copy(update={"dishes": has[i], "matching_dishes": most}) for i in best[:limit]
            ],
            "hidden_for_safety": sum(r.hidden_for_safety for r in found.values()),
            "message": message,
        }
    )


def _search_one(
    conn: Connection,
    user: User,
    *,
    query: str | None = None,
    cuisine: str | None = None,
    diet: Diet | None = None,
    avoid_allergens: Iterable[str] = (),
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    include_closed: bool = False,
    city: str | None = None,
    sort_by: SortBy = "best",
    limit: int = 5,
    dishes_each: int = 3,
) -> SearchResult:
    """Filters run one after another, so an empty result can say exactly which one ruled everything out."""
    in_city = _city_rows(conn, user.city)
    rows, rest = _restaurant_named(query or "", in_city)
    named = len(rows) < len(in_city)
    want = _read_want(
        user,
        rest,
        None
        if named
        else cuisine,  # assistants guess one from the name, and Biryani Corner 118 is a salad place
        diet,
        avoid_allergens,
        min_spice,
        max_price=max_price,
        min_rating=min_rating,
        max_eta=max_eta_minutes,
        max_spice=max_spice,
        include_closed=include_closed,
    )
    want.text = query or want.text
    want.words = closest_spelling(want.words, _words_in(in_city))
    if city and (city_name(city) or city).lower() != user.city.lower():
        why = f"The user's address is in {user.city}, so a restaurant in {city} cannot deliver to them."
        return _result(user, want, False, {}, Counter(), why, limit, dishes_each)

    asked, exact = _match_words(rows, want)
    safe, unsafe = _split_by_safety(asked, want)
    instead = ""
    if rows and not safe:
        safe, instead = _come_close(user, rows, want, asked, unsafe, named)
        exact = False
    left, stopped = _narrow(user, want, safe)
    places: dict[str, list[dict]] = {}
    for row in sorted(left, key=_order(user, want, sort_by)):
        places.setdefault(row["restaurant_id"], []).append(row)

    if not rows:
        message = f"Twiggy does not deliver in {user.city} yet."
    elif instead:
        message = f"{instead} These are safe dishes that come close." if places else instead
    elif not asked:
        message = _nothing_like_that(user, want, rows)
    else:
        message = stopped or _how_many(user, len(places), unsafe)
        if not exact:
            closest = f"No exact match for {want.text!r} in {user.city}; these are the closest dishes."
            message = f"{closest} {message}"
    return _result(user, want, exact, places, unsafe, message, limit, dishes_each)


def _narrow(user: User, want: Want, rows: list[dict]) -> tuple[list[dict], str]:
    """The rows that pass every filter. When none does, also a sentence about the filter that took the last ones."""
    for name, keep in _filters(user, want):
        before, rows = rows, [row for row in rows if keep(row)]
        if before and not rows:
            return [], _too_narrow(user, want, name, before)
    return rows, ""


def _result(
    user: User,
    want: Want,
    exact: bool,
    places: dict[str, list[dict]],
    unsafe: Counter[str],
    message: str,
    limit: int,
    dishes_each: int,
) -> SearchResult:
    return SearchResult(
        city=user.city,
        diet=want.diet,
        avoid_allergens=want.avoid,
        exact_match=exact,
        total_restaurants=len(places),
        restaurants=[_match(user, want, dishes, dishes_each) for dishes in list(places.values())[:limit]],
        hidden_for_safety=sum(unsafe.values()),
        message=message,
    )


def _come_close(
    user: User, rows: list[dict], want: Want, asked: list[dict], unsafe: Counter[str], named: bool
) -> tuple[list[dict], str]:
    """Nothing that was asked for can be offered: safe dishes that come close, and why it is those."""
    if asked:
        kitchens = {r["cuisine"] for r in asked}
        near = [r for r in rows if r["cuisine"] in kitchens]
        why = f"Every match for {want.text!r} was left out for this user's safety: {_count(unsafe)}."
    elif named:  # the restaurant was found, the dish was not
        near, why = (
            rows,
            f"{rows[0]['restaurant_name']} has no {' '.join(want.words) or str(want.cuisine).lower()}.",
        )
    else:
        names = {r["restaurant_name"] for r in rows}
        # "chaat" is no mistake for Chaat Hub 1, and "sweet and light" none for Sweet Point 80
        a_name = len(want.text.split()) > 1 and want.words
        similar = difflib.get_close_matches(want.text.title(), names, n=2, cutoff=0.6) if a_name else []
        near = [r for r in rows if r["restaurant_name"] in similar]
        why = f"There is no {want.text!r} in {user.city}. The closest name is {' or '.join(similar)}."
        why = why if similar else ""
    return _split_by_safety(near, want)[0], why


def _split_by_safety(rows: list[dict], want: Want) -> tuple[list[dict], Counter[str]]:
    """Dishes this person may have, and a count of why the others were left out."""
    safe: list[dict] = []
    unsafe: Counter[str] = Counter()
    for row in rows:
        if found := problems(row, want.diet, want.avoid):
            unsafe[_unsafe_reason(found[0].code, row, want)] += 1
        else:
            safe.append(row)
    return safe, unsafe


def _filters(user: User, want: Want) -> list[tuple[str, Callable[[dict], bool]]]:
    return [
        ("closed", lambda r: want.include_closed or r["is_open"]),
        ("distance", lambda r: km_to(user, r) <= MAX_DELIVERY_KM),
        (
            "spice",
            lambda r: (
                (want.min_spice or 0) <= r["spice_level"] <= (5 if want.max_spice is None else want.max_spice)
            ),
        ),
        ("rating", lambda r: want.min_rating is None or r["restaurant_rating"] >= want.min_rating),
        ("price", lambda r: want.max_price is None or r["price"] <= want.max_price),
        ("time", lambda r: want.max_eta is None or minutes_to(user, r) <= want.max_eta),
    ]


def _order(user: User, want: Want, sort_by: SortBy) -> Callable[[dict], tuple]:
    """The dish with exactly this name first, then the closest names, then the chosen order.

    So "masala dosa" finds Masala Dosa before a Mysore Masala Dosa with a better rating.
    """
    words, chosen = set(want.words) - SIZES, _sort_key(user, want, sort_by)

    def order(row: dict) -> tuple:
        name = set(split_words(base_name(row["name"])))
        return (name not in (words, words - {"veg"}), -len(words & name), *chosen(row))

    return order


def _sort_key(user: User, want: Want, sort_by: SortBy) -> Callable[[dict], tuple]:
    def best(row: dict) -> tuple:
        """Mostly the dish's rating, then the restaurant's, then speed. Hotter first when spicy was asked for, nobody
        who just wants lunch means a dessert, and what is above the usual budget comes after what is not."""
        score = 0.6 * row["rating"] / 5 + 0.2 * row["restaurant_rating"] / 5
        score += 0.2 * (1 - min(minutes_to(user, row), 90) / 90)
        score += 0.05 * row["spice_level"] if want.min_spice else 0
        score -= 0.2 if row["cuisine"] == "Desserts" and not (want.words or want.cuisine) else 0
        score -= 0.2 if user.default_budget and row["price"] > user.default_budget else 0
        return (-score,)

    return {
        "best": best,
        "price": lambda r: (r["price"], -r["rating"]),
        "rating": lambda r: (-r["restaurant_rating"], -r["rating"]),
        "eta": lambda r: (minutes_to(user, r), -r["rating"]),
    }[sort_by]


def _match(user: User, want: Want, dishes: list[dict], dishes_each: int) -> RestaurantMatch:
    # The dataset repeats dish names inside one restaurant at different prices: keep the best of each name.
    unique: dict[str, dict] = {}
    for dish in dishes:
        unique.setdefault(dish["name"], dish)
    best = list(unique.values())
    if not want.words:  # no dish was named, so different dishes come before other sizes of the same one
        names = [base_name(dish["name"]) for dish in best]
        size = {dish["dish_id"]: names[:n].count(names[n]) for n, dish in enumerate(best)}
        best.sort(key=lambda dish: size[dish["dish_id"]])
    return RestaurantMatch(
        **_restaurant_fields(dishes[0], user),
        matching_dishes=len(dishes),
        dishes=[to_dish(d, user, want.diet, want.avoid) for d in best[:dishes_each]],
    )


# ---------------------------------------------------------------- explaining an empty result


def _unsafe_reason(code: str, row: dict, want: Want) -> str:
    if code == "ALLERGEN":
        return "contain " + label(next((a for a in want.avoid if a in row["allergens"]), want.avoid[0]))
    if want.diet == "jain" and row["veg_type"] == "veg":
        return "are not Jain friendly"
    return f"do not fit {'an' if want.diet == 'eggetarian' else 'a'} {want.diet} diet"


def _count(reasons: Counter[str]) -> str:
    return ", ".join(f"{n} {why}" for why, n in reasons.most_common())


def _how_many(user: User, places: int, unsafe: Counter[str]) -> str:
    count = "1 restaurant" if places == 1 else f"{places} restaurants"
    left_out = f" Left out for safety: {_count(unsafe)}." if unsafe else ""
    return f"{count} in {user.city} {'matches' if places == 1 else 'match'}.{left_out}"


def _nothing_like_that(user: User, want: Want, rows: list[dict]) -> str:
    cuisines = ", ".join(sorted({r["cuisine"] for r in rows if r["is_open"]}))
    nothing = f"Nothing in {user.city} matches {want.text!r}."
    if want.cuisine and not want.words:  # "something light", in a city without a kitchen for it
        nothing = f"There is no {want.cuisine.removesuffix('s')} restaurant in {user.city}."
    return f"{nothing} Cuisines open in {user.city}: {cuisines}."


def _too_narrow(user: User, want: Want, stopped_at: str, before: list[dict]) -> str:
    cheapest = min(before, key=lambda r: (r["price"], -r["rating"]))
    fastest = min(before, key=lambda r: minutes_to(user, r))
    match stopped_at:
        case "closed":
            return "Every restaurant that matches is closed right now."
        case "distance":
            return "Every restaurant that matches is too far away to deliver."
        case "spice":
            levels = sorted({r["spice_level"] for r in before})
            asked = "that mild" if want.max_spice is not None else "that spicy"
            between = f"{levels[0]} to {levels[-1]}" if len(levels) > 1 else levels[0]
            return f"What matches is not {asked}: spice level {between} of 5."
        case "rating":
            best = max(before, key=lambda r: r["restaurant_rating"])
            top = f"The highest rated is {best['restaurant_name']} with {best['restaurant_rating']}."
            return f"No matching restaurant is rated {want.min_rating:g} or higher. {top}"
        case "price":
            return f"Nothing that matches is under Rs {want.max_price}. The cheapest is {cheapest['name']} at Rs {cheapest['price']}."
        case _:
            return f"Nothing that matches arrives within {want.max_eta} minutes. The fastest is {fastest['name']} in {minutes_to(user, fastest)} minutes."


# ---------------------------------------------------------------- menu


def menu(conn: Connection, user: User, restaurant_id: str, avoid_allergens: Iterable[str] = ()) -> Menu:
    """The whole menu. Dishes this user must not have are marked with the reason, not hidden."""
    rows = conn.execute(f"{_ROWS} where r.id = %s order by d.id", (restaurant_id.strip().upper(),)).fetchall()
    if not rows:
        raise Refused(
            "NOT_FOUND",
            f"There is no restaurant with id {restaurant_id!r}. Use an id from search_restaurants.",
        )
    avoid = [*user.allergens, *user.extra_avoid, *read_allergens(avoid_allergens)]
    dishes = [to_dish(r, user, user.diet, avoid) for r in rows]
    restaurant = Restaurant(**_restaurant_fields(rows[0], user))
    if not restaurant.is_open:
        message = f"{restaurant.name} is closed and cannot take orders."
    elif restaurant.distance_km > MAX_DELIVERY_KM:
        message = f"{restaurant.name} is in {restaurant.city}, too far from {user.address_line} to deliver."
    else:
        message = f"This user can order {sum(d.can_order for d in dishes)} of the {len(dishes)} dishes."
    return Menu(restaurant=restaurant, dishes=dishes, message=message)
