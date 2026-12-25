"""The last look at what the model wrote. A sentence that no tool result supports never reaches the user."""

import re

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


def amounts_in(texts: list[str]) -> set[int]:
    """Numbers the user wrote, which the model may repeat: "under 300" -> 300."""
    return {int(n.replace(",", "")) for text in texts for n in re.findall(r"\d[\d,]*", text) if n.strip(",")}
