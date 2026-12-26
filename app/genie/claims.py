"""The last look at what the model wrote. A sentence that no tool result supports never reaches the user."""

import re
from collections.abc import Iterable

from app.rules.food import KNOWN_ALLERGENS, read_allergens
from app.services.catalog import base_name, split_words

_AMOUNT = re.compile(r"(?:₹|\brs\.?\s*)\s*(\d[\d,]*)", re.IGNORECASE)
_CLAIMS_ORDER = re.compile(
    r"\b(?:order (?:is|has been|was) placed|(?:i have|i've|i) placed (?:your|the) order|your order is confirmed|order (?:ho gaya|kar diya|place ho gaya))\b",
    re.IGNORECASE,
)


_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_UNKNOWN = re.compile(  # health, how it is cooked, and money that goes back
    r"\b(?:diabet\w*|sugar|protein|calori\w*|carbs?|nutriti\w*|low[- ]fat|cholesterol|blood pressure|stomach|digest\w*|"
    r"fever|immunity|healthy (?:for|choice)|(?:is|are|it's|completely|perfectly) safe|fresh(?:ly)? (?:made|cooked|prepar\w+)|(?:made|cooked|prepar\w+) (?:it )?fresh(?:ly)?|"
    r"hygien\w*|preservatives?|halal|refund\w*|payment method)\b",
    re.IGNORECASE,
)
_SAYS_NO = re.compile(r"\b(?:can't|cannot|can not|don't|do not|doesn't|no)\b", re.IGNORECASE)


def says_why_not(text: str) -> bool:
    """Whether a reply says that something is not there, or what is in it that this user must not have."""
    no = re.search(r"\b(?:no|not|none|nothing|nahi|sorry|unfortunately|\w+n't|cannot)\b", text, re.IGNORECASE)
    return bool(no or set(read_allergens([text])) & set(KNOWN_ALLERGENS))


_WHEN = re.compile(  # ", and it'll be with you in about 20 minutes"
    r",?\s*(?:\b(?:and|which|that)\s+)?(?:\b(?:it|they)\b\s*)?(?:(?:is|are|will|should|'s|'ll|'re)\s+)*(?:\barriv\w+|"
    r"\bbe (?:there|here|with you|ready|deliver\w+|at your)|\bready|\bdeliver\w+|\bget(?:s|ting)? (?:here|to you))\b"
    r"[^.,!?]*?(?:\d+[- ]?min\w*|\b(?:quickly|soon|shortly|fast)\b)",
    re.IGNORECASE,
)


_IN_BUDGET = re.compile(
    r"(?:,|,? and|,? which (?:is|are)|,? that(?:'s| is| are))? (?:also |still |well |comfortably )?"
    r"(?:within|under|inside|in|fits?(?: into| in| within)?) (?:your|the) (?:\w+ )?(?:budget|limit)\b",
    re.IGNORECASE,
)


def without_questions(text: str) -> str:
    """When code asks "shall I place this order?", nothing else may ask: a plain yes must have one meaning."""
    return " ".join(s for s in _SENTENCE.split(text) if not s.endswith("?"))


def without_times(text: str) -> str:
    """The bill under it says when the food arrives, so ", arriving in 28 minutes" would be there twice."""
    cut = _WHEN.sub("", text.replace("’", "'"))
    return re.sub(r"([.!?])\s*[.!?](?=\s|$)", r"\1", cut) if cut != text else text


def without_budget_claims(text: str) -> str:
    """The model wrote "within your budget" above a bill that was over it."""
    return _IN_BUDGET.sub("", text)


def without_unknowns(text: str) -> str:
    """No tool knows this, so it would be made up: "good for your diabetes", "every order is freshly prepared"."""
    return " ".join(s for s in _SENTENCE.split(text) if not _UNKNOWN.search(s) or _SAYS_NO.search(s))


def is_supported(text: str, facts: set[int], order_seen: bool) -> bool:
    """A model's sentence may only name amounts a tool returned, and may not claim an order that was not placed."""
    amounts = {int(a.replace(",", "")) for a in _AMOUNT.findall(text) if a.strip(",")}
    return amounts <= facts and (order_seen or not _CLAIMS_ORDER.search(text))


_REMOVED = re.compile(
    r"\b(?:(?:i|we)(?:'ve| have)? (?:removed|taken out|took out|cleared|deleted)|(?:has|have) been removed|hata di\w+)\b",
    re.IGNORECASE,
)


def claims_removal(text: str) -> bool:
    """ "I've removed the biryani for you", it once wrote, with the biryani still in the cart."""
    return bool(_REMOVED.search(text.replace("’", "'")))


_IN_THE_CART = re.compile(  # in Hinglish the dishes come first: "2 Kadai Paneer add kar diye hain"
    r"\b(?:added|put|got|picked|chose|chosen|includ(?:e|es|ed|ing)|you (?:already )?have|here(?:'s| is| are)|cart (?:now )?(?:has|holds))\b(.*?)"
    r"(?=\b(?:since|because|instead|but|which|that|so|as|from)\b|[.!?]|$)|([^.!?]*?)\b(?:add kar|daal) d[ie]\w*",
    re.IGNORECASE,
)


def dishes_claimed(text: str, dishes: Iterable[str]) -> set[str]:
    """The dishes that a sentence says are in the cart: "I've added a masala dosa and two medu vadas" -> both.

    The model once wrote that while only the dosa was in the cart.
    """
    parts = [part for found in _IN_THE_CART.findall(text.replace("’", "'")) for part in found]
    said = " | ".join(" ".join(split_words(part)) for part in parts)
    found = set()
    # The longest names first, so that a Mysore Masala Dosa is not taken for a Masala Dosa too.
    for name in sorted({base_name(dish) for dish in dishes}, key=len, reverse=True):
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
