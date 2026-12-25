"""The right answers, worked out from the raw dataset files.

Nothing here imports the app. If the app's own rules were wrong, checks that reused them would be wrong too.
"""

import json
from collections.abc import Iterator
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
RESTAURANTS = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))}
DISHES = {d["id"]: d for d in json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))}

MAY_EAT = {
    "nonveg": lambda d: True,
    "eggetarian": lambda d: d["veg_type"] != "nonveg",
    "veg": lambda d: d["veg_type"] == "veg",
    "jain": lambda d: d["veg_type"] == "veg" and d["jain_friendly"],
}


def is_named(dish: dict, wants: str) -> bool:
    return all(word in dish["name"].lower().split() for word in wants.lower().split())


def is_safe(dish: dict, diet: str, avoid: list[str]) -> bool:
    return MAY_EAT[diet](dish) and not set(avoid) & set(dish["allergens"])


def cuisine_of(dish: dict) -> str:
    return RESTAURANTS[dish["restaurant_id"]]["cuisine"]


def can_be_met(
    wants: str, city: str, diet: str, avoid: list[str], max_price: int | None, cuisine: str = ""
) -> bool:
    """Is there any open restaurant in this city with a dish that has this name and passes every rule?"""
    return any(not cuisine or cuisine_of(d) == cuisine for d in fitting(wants, city, diet, avoid, max_price))


def fitting(
    wants: str, city: str, diet: str, avoid: list[str], max_price: int | None = None
) -> Iterator[dict]:
    for d in DISHES.values():
        place = RESTAURANTS[d["restaurant_id"]]
        here = place["city"] == city and place["is_open"]
        if (
            here
            and is_named(d, wants)
            and is_safe(d, diet, avoid)
            and d["price"] <= (max_price or d["price"])
        ):
            yield d
