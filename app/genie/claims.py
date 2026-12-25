"""The last look at what the model wrote. A sentence that no tool result supports never reaches the user."""

import re
from collections.abc import Iterable

from app.services.catalog import base_name, split_words

_AMOUNT = re.compile(r"(?:₹|\brs\.?\s*)\s*(\d[\d,]*)", re.IGNORECASE)
_CLAIMS_ORDER = re.compile(
    r"\b(?:order (?:is|has been|was) placed|(?:i have|i've|i) placed (?:your|the) order|your order is confirmed|order (?:ho gaya|kar diya|place ho gaya))\b",
    re.IGNORECASE,
)


def without_questions(text: str) -> str:
    """When code asks "shall I place this order?", nothing else may ask: a plain yes must have one meaning."""
    return " ".join(s for s in re.split(r"(?<=[.!?])\s+", text) if not s.endswith("?"))


def is_supported(text: str, facts: set[int], order_seen: bool) -> bool:
    """A model's sentence may only name amounts a tool returned, and may not claim an order that was not placed."""
    amounts = {int(a.replace(",", "")) for a in _AMOUNT.findall(text) if a.strip(",")}
    return amounts <= facts and (order_seen or not _CLAIMS_ORDER.search(text))


_IN_THE_CART = re.compile(
    r"\b(?:added|put|got|picked|chose|chosen|here(?:'s| is| are)|cart (?:now )?(?:has|holds))\b(.*?)"
    r"(?=\b(?:since|because|instead|but|which|that|so|as|from)\b|[.!?]|$)",
    re.IGNORECASE,
)


def dishes_claimed(text: str, dishes: Iterable[str]) -> set[str]:
    """The dishes that a sentence says are in the cart: "I've added a masala dosa and two medu vadas" -> both.

    The model once wrote that while only the dosa was in the cart.
    """
    said = " | ".join(" ".join(split_words(part)) for part in _IN_THE_CART.findall(text.replace("’", "'")))
    found = set()
    for name in sorted(
        {base_name(dish) for dish in dishes}, key=len, reverse=True
    ):  # Mysore Masala Dosa first
        words = " ".join(split_words(name))
        if re.search(rf"\b{words}\b", said):
            found.add(name)
            said = re.sub(rf"\b{words}\b", " ", said)
    return found


def names_a_dish(text: str, dishes: Iterable[str]) -> bool:
    """Whether a reply says which dish it is about. One word of the name is enough: "two hot dosas"."""
    return any(set(split_words(base_name(dish))) & set(split_words(text)) for dish in dishes)


def amounts_in(texts: list[str]) -> set[int]:
    """Numbers the user wrote, which the model may repeat: "under 300" -> 300."""
    return {int(n.replace(",", "")) for text in texts for n in re.findall(r"\d[\d,]*", text) if n.strip(",")}
