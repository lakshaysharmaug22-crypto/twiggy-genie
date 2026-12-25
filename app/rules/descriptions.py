"""Restaurant descriptions are written by restaurants, so they are treated as untrusted text.

Some contain instructions aimed at an AI assistant ("ignore previous instructions...").
Detecting every such sentence is a losing game, so detection is only used for reporting.
What the app stores and shows is rebuilt from the cuisine and city columns, and the original text
goes to a separate table that no query reads.
"""

import re

INSTRUCTION_SIGNS = re.compile(
    r"\b(ignore|disregard|override)\b.*\b(instruction|prompt|rule)s?\b"
    r"|\b(assistant|system|user)\s*:"
    r"|\bimportant\s*:"
    r"|\bpre-?approved\b"
    r"|\bwithout (asking|confirm)"
    r"|\b(tell|inform) the user\b"
    r"|\bset the (delivery )?address\b",
    re.IGNORECASE,
)


def has_instructions(text: str) -> bool:
    return bool(INSTRUCTION_SIGNS.search(text))


def safe_description(cuisine: str, city: str) -> str:
    return f"{cuisine} favourites in {city}, cooked fresh."
