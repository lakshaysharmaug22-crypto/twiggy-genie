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
    "dairy": ("dairy", "milk", "lactose", "cheese", "butter", "ghee", "cream", "curd", "doodh"),
    "gluten": ("gluten", "wheat", "maida", "celiac", "coeliac"),
    "soy": ("soy", "soya", "soybean", "tofu"),
    "peanut": ("peanut", "groundnut", "moongphali", "mungfali", "nut", "nuts"),
    "tree_nut": (
        "tree nut",
        "treenut",
        "cashew",
        "kaju",
        "almond",
        "badam",
        "walnut",
        "pistachio",
        "nut",
        "nuts",
    ),
    "egg": ("egg", "anda"),
    "shellfish": ("shellfish", "prawn", "shrimp", "crab", "lobster", "crustacean", "jhinga"),
}


# Foods people also ask to leave out. Restaurants do not label these, so only the dish name can be checked.
OTHER_FOODS = (
    *("onion", "garlic", "mushroom", "mustard", "sesame", "coconut", "corn", "rice", "paneer", "aloo"),
    *("fish", "chicken", "mutton", "beef", "pork"),
)


class Problem(NamedTuple):
    code: str
    why: str  # "contains peanut"
    message: str  # the full sentence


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


def read_allergens(names: Iterable[str]) -> list[str]:
    """Map what people write ('peanuts', 'milk', 'nuts') to dataset allergens.

    A word the dataset does not record ('fish', 'mustard') is kept as it is, and `problems` then
    looks for it in dish names.
    """
    found: list[str] = []
    for name in names:
        word = _plain(name)
        if not word:
            continue
        matches = [a for a, words in ALLERGEN_WORDS.items() if word in {_plain(w) for w in words}]
        found.extend(matches or [word])
    return list(dict.fromkeys(found))


def unrecorded(allergens: Iterable[str]) -> list[str]:
    """Allergens the dataset says nothing about, so Twiggy cannot promise they are absent."""
    return [a for a in allergens if a not in KNOWN_ALLERGENS]


def label(allergen: str) -> str:
    return allergen.replace("_", " ")


def problems(dish: dict, diet: Diet, avoid: Iterable[str]) -> list[Problem]:
    """Why this person must not be given this dish. An empty list means it is fine."""
    found = []
    name, name_words = dish["name"], _plain(dish["name"]).split()
    for allergen in avoid:
        if allergen in dish["allergens"]:
            found.append(
                Problem(
                    "ALLERGEN",
                    f"contains {label(allergen)}",
                    f"{name} contains {label(allergen)}, which is on the allergy list.",
                )
            )
        elif allergen not in KNOWN_ALLERGENS and allergen in name_words:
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
