"""Diet and allergen rules. Pure functions: no database, no model, so they are easy to test and to trust.

`problems` is the single check that decides whether someone may eat a dish. Search, menu, cart,
preview and order placement all call it.
"""

import re
from collections.abc import Iterable
from typing import Literal, NamedTuple

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]

# From least to most strict. Used to combine a profile with a request like "keep it jain today".
STRICTNESS: list[Diet] = ["nonveg", "eggetarian", "veg", "jain"]

ALLOWED_TYPES: dict[Diet, set[str]] = {
    "nonveg": {"veg", "egg", "nonveg"},
    "eggetarian": {"veg", "egg"},
    "veg": {"veg"},
    "jain": {"veg"},  # and the dish must also be marked jain friendly
}

DIET_WORDS: dict[str, Diet] = {
    "veg": "veg",
    "vegetarian": "veg",
    "pure veg": "veg",
    "jain": "jain",
    "eggetarian": "eggetarian",
    "eggitarian": "eggetarian",
    "nonveg": "nonveg",
    "non veg": "nonveg",
    "nonvegetarian": "nonveg",
    "non vegetarian": "nonveg",
}

# The seven allergens the dataset records.
KNOWN_ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")

ALLERGEN_WORDS: dict[str, tuple[str, ...]] = {
    "dairy": (
        *("dairy", "milk", "lactose", "cheese", "butter", "ghee", "cream", "curd", "yogurt", "yoghurt"),
        *("dahi", "doodh", "khoya", "mawa", "malai", "buttermilk", "whey", "casein"),
    ),
    "gluten": (
        *("gluten", "wheat", "barley", "rye", "semolina", "celiac", "coeliac"),
        *("maida", "atta", "sooji", "suji", "rava", "gehu", "gehun"),
    ),
    "soy": ("soy", "soya", "soybean", "tofu"),
    "peanut": ("peanut", "peanut butter", "groundnut", "moongphali", "mungfali", "nut", "nuts"),
    "tree_nut": (
        *("tree nut", "treenut", "cashew", "cashew nut", "cashewnut", "almond", "walnut", "pistachio"),
        *("hazelnut", "pecan", "pine nut", "macadamia"),
        *("kaju", "badam", "akhrot", "pista", "dry fruit", "dryfruit", "nut", "nuts"),
    ),
    "egg": ("egg", "anda", "ande"),
    "shellfish": ("shellfish", "prawn", "shrimp", "crab", "lobster", "crustacean", "jhinga", "seafood"),
}


# Foods people also ask to leave out. Restaurants do not label these, so only the dish name can be checked.
OTHER_FOODS = (
    *("onion", "garlic", "mushroom", "mustard", "sesame", "coconut", "corn", "rice", "paneer", "aloo"),
    *("fish", "chicken", "mutton", "beef", "pork"),
)

# Words people put around an allergen: "severe peanut allergy", "no dairy products please", "none".
_AROUND = set(
    """
    a an the all any every no non not none nothing nil na nahi my and or of to in with for free based
    contain containing allergy allergie allergic allergen intolerant intolerance product item food dish
    thing stuff kind type severe severely mild slight very really strictly please now too also only just
    anything something im is are
    """.split()
)


class Problem(NamedTuple):
    code: str
    why: str  # "contains peanut"
    message: str  # the full sentence


def as_list(value: object) -> object:
    """'peanut, milk' and null are accepted where a list of allergens is expected."""
    return re.split(r"[,;]", value) if isinstance(value, str) else value or []


def read_diet(text: str) -> Diet:
    """'Non-Veg' -> 'nonveg'. Unknown words raise: guessing a diet is not safe."""
    key = re.sub(r"[\s_-]+", " ", text.strip().lower())
    if key not in DIET_WORDS:
        raise ValueError(f"Unknown diet {text!r}. Use veg, jain, eggetarian or nonveg.")
    return DIET_WORDS[key]


def stricter(a: Diet, b: Diet | None) -> Diet:
    """The stricter of two diets. A request can tighten a profile, never loosen it."""
    return a if b is None else max(a, b, key=STRICTNESS.index)


def _plain(text: str) -> str:
    """Lowercase words with single spaces, simple plurals removed: 'Tree-Nuts' -> 'tree nut'."""
    words = re.findall(r"[a-z]+", text.lower())
    return " ".join(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words)


_MEANS: dict[str, list[str]] = {}
for _allergen, _words in ALLERGEN_WORDS.items():
    for _word in {_plain(w) for w in _words}:
        _MEANS.setdefault(_word, []).append(_allergen)
_MEANS["seafood"].append("fish")  # nobody labels fish, so dish names are checked for it
# Longest first, so "tree nut" is not also read as "nut".
_KNOWN = re.compile(rf"\b(?:{'|'.join(sorted(_MEANS, key=len, reverse=True))})\b")


def read_allergens(names: Iterable[str]) -> list[str]:
    """Map what people write ('peanuts', 'severe milk allergy', 'nuts') to dataset allergens.

    A food the dataset does not record ('fish', 'mustard') is kept as it is, and `problems` then
    looks for it in dish names.
    """
    found: list[str] = []
    for name in names:
        phrase = _plain(name)
        found += [allergen for term in _KNOWN.findall(phrase) for allergen in _MEANS[term]]
        rest = [w for w in _KNOWN.sub(" ", phrase).split() if w not in _AROUND]
        if _KNOWN.search(phrase):  # "peanut and mustard" is two; in "cow milk" the rest is only a detail
            found += [w for w in rest if w in OTHER_FOODS]
        elif rest:
            found.append(" ".join(rest))
    return list(dict.fromkeys(found))


def unrecorded(allergens: Iterable[str]) -> list[str]:
    """Allergens the dataset says nothing about, so Twiggy cannot promise they are absent."""
    return list(dict.fromkeys(a for a in allergens if a not in KNOWN_ALLERGENS))


def label(allergen: str) -> str:
    return allergen.replace("_", " ")


def problems(dish: dict, diet: Diet, avoid: Iterable[str]) -> list[Problem]:
    """Why this person must not be given this dish. An empty list means it is fine."""
    found = []
    name, name_words = dish["name"], set(_plain(dish["name"]).split())
    for allergen in avoid:
        if allergen in dish["allergens"]:
            found.append(
                Problem(
                    "ALLERGEN",
                    f"contains {label(allergen)}",
                    f"{name} contains {label(allergen)}, which is on the allergy list.",
                )
            )
        elif allergen not in KNOWN_ALLERGENS and not name_words.isdisjoint(allergen.split()):
            found.append(
                Problem(
                    "ALLERGEN",
                    f"has {allergen} in its name",
                    f"{name} has {allergen} in its name, which is on the allergy list.",
                )
            )
    if dish["veg_type"] not in ALLOWED_TYPES[diet]:
        why = {"egg": "contains egg", "nonveg": "is non-veg"}[dish["veg_type"]]
        found.append(Problem("DIET", why, f"{name} {why}, and the diet is {diet}."))
    elif diet == "jain" and not dish["jain_friendly"]:
        found.append(Problem("DIET", "is not Jain friendly", f"{name} is not Jain friendly."))
    return found
