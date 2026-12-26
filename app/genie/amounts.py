"""Reads how many: plates of a dish, and people who eat together.

"Three hungry friends" are four people, because the one who writes eats too. The model once ordered one plate for them.
"""

import re
from dataclasses import dataclass

from app.rules.food import Diet

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "dozen": 12, "ek": 1, "teen": 3, "char": 4, "paanch": 5, "panch": 5,
    "oru": 1, "ondu": 1, "rendu": 2, "eradu": 2, "moonu": 3, "mooru": 3, "moodu": 3,  # Tamil, Kannada, Telugu
}  # fmt: skip
COUNT = rf"(\d{{1,2}}|{'|'.join(NUMBER_WORDS)})"


def _number(word: str) -> int:
    return NUMBER_WORDS.get(word) or int(word)


# ------------------------------------------------------------ people

SOMEONE = (
    r"(?:wife|husband|partner|girlfriend|boyfriend|gf|bf|mom|mum|mummy|mother|dad|papa|father|son|daughter|kid|child|"
    r"brother|sister|friend|roommate|flatmate|colleague|cousin|grandma|grandpa|grandmother|grandfather|neighbou?r|boss|"
    r"uncle|aunt|guest|toddler|nephew|niece|spouse|teammate|classmate)"
)
_COMPANY = (
    r"(?:friends|guests|cousins|colleagues|roommates|others|buddies)"  # the one who writes eats with them
)
_SOMEBODY = re.compile(
    rf"(?:\b(?:my|and|a|for) |[,.;] ?|^){SOMEONE}\b|\bmy (?P<two>(?:grand)?parents)\b|"
    rf"(?P<for_them>\bfor (?:my )?)?\b{COUNT} (?:[a-z]+ ){{0,2}}(?P<many>{_COMPANY}|kids|children|brothers|sisters|sons|daughters)\b"
)
_AND_ME = re.compile(
    r"\b(?:me|i|us|we|myself)\s*(?:,|&|\+|\band\b|\baur\b)|(?:,|&|\+|\band|\baur) (?:me|i)\b(?=\W*(?:$|for\b|under\b))|"
    rf"\b{SOMEONE} (?:and|&|aur) (?:i|me)\b(?!')|\bwith (?=(?:my |a )?(?:{COUNT} )?(?:[a-z]+ )?(?:{SOMEONE}|{_COMPANY})\b)|"
    r"\b(?:coming|visiting|joining|over|dropping|staying)\b"
)
_ALL_OF_US = re.compile(
    rf"\b{COUNT} (?:of us|people|persons?|log(?:on)?|band[ae]|members|adults|pax|ladies|guys)\b|"
    rf"\b(?:we are|we're|hum|(?:party|group|family|team|gang|bunch|table) (?:of|for)) {COUNT}\b|"
    rf"\b(?:for|feeds?|serves?) {COUNT}\b(?!\s*(?:min|rupee|rs\b|hour|am\b|pm\b|baje|[:.]\d|(?:[a-z]+ ){{0,2}}{_COMPANY}))"
)


_KIDS_TOO = re.compile(  # "2 adults and a toddler"
    rf"\badults?\b.*?\b(?:{COUNT}|an?) (?:kids?|child(?:ren)?|toddlers?|bab(?:y|ies)|teens?|teenagers?)\b"
)


_WANTS = r"(?:wants?|gets?|eats?|likes?|has|have|(?:will|'ll|would|'d) (?:have|like|take))"
_EACH_THEIR_OWN = re.compile(
    rf"\bfor (?:me|my)\b.* for (?:me|my|her|him)\b|\b(?:she|he|{SOMEONE}) ?{_WANTS} .*\b(?:i|she|he|{SOMEONE}) ?{_WANTS} |"
    rf"\bi ?{_WANTS} .*\b(?:she|he|{SOMEONE}) ?{_WANTS} "
)
_SHARE = re.compile(rf"\b{COUNT} for (?:me|my|her|him|them|mom|mum|dad|papa)\b")


def each_their_own(message: str) -> bool:
    """ "She wants idli and I want dosa": one of each, and not two."""
    return bool(_EACH_THEIR_OWN.search(message.lower().replace("’", "'")))


def theirs_first(message: str) -> bool:
    """ "My wife wants pani puri and I want vada pav" names her dish first."""
    text = message.lower().replace("’", "'")
    mine = re.search(
        r"\bfor me\b|\bmine\b|\bi(?:'ll have|'d like| (?:want|would like|like|will have|take|need))\b", text
    )
    theirs = re.search(rf"\bfor (?:my|her|him)\b|\b(?:s?he|{SOMEONE}) ?{_WANTS}", text)
    return bool(mine and theirs and theirs.start() < mine.start())


_WHOSE_DAY = re.compile(  # "my kid's birthday, 8 kids" are eight, and the kid is one of them
    r"\bmy [a-z]+(?:'?s)? (?:birthday|b'?day|party|wedding|anniversary|place|house|home)\b"
)


def _company(text: str) -> int | None:
    """'dinner for me, my wife and two kids' -> 4. None when nobody eats with somebody else, or each has a dish of
    their own: "a dosa for me and an idli for my brother"."""
    if _EACH_THEIR_OWN.search(text):
        return None
    text = _WHOSE_DAY.sub(" ", text)
    people, with_me, counted = 0, bool(_AND_ME.search(text)), False
    for who in _SOMEBODY.finditer(text):
        if who["many"]:
            people, counted = people + _number(who[3]), True
            with_me = with_me or bool(re.fullmatch(_COMPANY, who["many"]) and not who["for_them"])
        else:
            people += 2 if who["two"] else 1
            counted = counted or bool(who["two"] and text[: who.start()].endswith("for "))
    return people + with_me if people and (with_me or counted) else None


# ------------------------------------------------------------ amounts

_SAME_AS = [
    (re.compile(r"\bhalf (?:a )?dozen\b"), "6"),
    (re.compile(r"\ba (?:dozen|darjan)\b"), "12"),
    (re.compile(r"\ba couple of\b"), "2"),
    (re.compile(r"(?<=[a-z]), double(?=\W*$)"), " make it 2"),
    # "your top 3 chicken dishes" are three to choose from
    (
        re.compile(
            rf"\b(?:top|best) {COUNT}\b|\b{COUNT} (?:[a-z]+ ){{0,2}}(?:dishes|options|choices|ideas|suggestions|places|restaurants)\b"
        ),
        " ",
    ),
    (re.compile(rf"\b{COUNT} (?:is|are) too (?:much|many)\b\W*"), "make it "),  # "3 is too much, 2"
    (
        re.compile(
            r"\b(?:for )?(?:both|the two) of (?:us|them)\b|\b(?:hum|un) dono\b|\bfor both\b(?! (?:the|these|those|dishes))"
        ),
        "for 2",
    ),
]
_HOW_MANY = [
    re.compile(pattern)
    for pattern in (
        rf"\b(?:make|change|set) (?!sure)(?:[a-z]+ ){{1,4}}?(?:to )?{COUNT}\b",
        rf"\b(?:quantity |x ?){COUNT}\b",
        rf"\b(?:only|just) {COUNT}\W*$",
        r"^(?:(?:actually|but|no|nahi|wait|sorry|oh|ok|okay|hmm+|cool|nice|great|perfect|awesome|yum|yes|yeah|sure|fine|haan|"
        r"i|we|i'll|we'll|said|want|need|have|should|be|let's|do|can|could|make|get|give|me|"
        r"take|order|send|go|with|increase|reduce|decrease|bump|it|up|down|to|then|sirf|bas|arre|yaar|confirm)\W+)+"
        rf"{COUNT}(?: only| hi| please| plz| then)*\W*$",
        rf"\b{COUNT} (?:is|are|was|were) (?:enough|fine|ok|okay|right|correct|good|better|perfect)\b",
        rf"\b{COUNT} ?x\b",
        rf"[a-z][,.!] ?{COUNT}(?: (?:only|please|pls|plz|then|each|will do))*\W*$",  # "too many, 5", "sounds nice, 1 pls"
        # but "one of them can't eat gluten" is no amount
        rf"\b{COUNT}\s+(?:plates?|portions?|servings?|of (?:it|this|these|those|that|each|both|the (?:first|second|third|last))|of them(?=\W*$|\W*(?:please|then|and)\b))\b",
        # right after a word that asks for food: "just place 12 masala dosas", "and two naans", "order 100 biryanis"
        r"(?:^|\b(?:order|get|add|want|need|mean|meant|said|send|bring|place|mangwao|mangwa|me|just|and|aur|bhai|please|ok|okay|then|yes|haan)\s+)"
        rf"({COUNT[1:-1]}|\d{{3}}(?! (?:k[aei]|wal[aei]|mein|me|tak|se|worth|gm|grams?|ml|k?cal\w*|or|under)\b))"
        r"\s+(?!min|rupee|rs\b|hour|km\b|star|(?:to|more|for|of|is|are|with|without|options?|choices|ideas|dishes)\b)[a-z]",
    )
]
# In Hinglish "do" is two: "bhai do dosa bhejo". In English it is a verb, so what follows matters.
_DO_IS_TWO = re.compile(
    r"\bdo plate\b|(?:^|\b(?:bhai|yaar|mujhe|aur)\s+)do (?!it\b|you\b|that\b|not\b|this\b|the\b|we\b|they\b)[a-z]{3,}"
)


_SO_MANY_OF_THEM = re.compile(  # "the kids are hungry, 3 of them"
    rf"\b(kids|children|{_COMPANY}|people)\b[^.!?]*\b{COUNT} of them\b(?=\W*(?:$|[,.;!?]|and\b|please\b))"
)


def people(message: str) -> int | None:
    """How many eat together: "dinner for 4", "me and 2 friends". Not "3 plates"."""
    text = message.lower().replace("’", "'")
    guests = None if _ALL_OF_US.search(text) else _SO_MANY_OF_THEM.search(text)
    if guests and guests[2] not in ("one", "1"):
        return _number(guests[2]) + bool(re.fullmatch(_COMPANY, guests[1]))
    if everybody := _ALL_OF_US.search(text):
        kids = _KIDS_TOO.search(text)
        return _number(next(filter(None, everybody.groups()))) + (_number(kids[1] or "one") if kids else 0)
    return 2 if re.search(r"\b(?:we|us) both\b|\bboth of us\b", text) else _company(text)


def quantity(message: str) -> int | None:
    """How many plates: "10 paneer biryanis", "for two", "make it 3", "me and 2 friends". None when it is not said."""
    text = message.lower().replace("’", "'").strip()
    text = re.sub(
        r"\b(the|that|this) ([a-z]+) one\b", r"\1 \2", text
    )  # "change the jain one" names no amount
    for words, number in _SAME_AS:
        text = words.sub(number, text)
    if len(shares := _SHARE.findall(text)) > 1:  # "one for me and one for my wife"
        return sum(map(_number, shares))
    if _ALL_OF_US.search(text):
        return people(text)
    about_food = _SOMEBODY.sub(" , ", text)  # "and two kids" is not an amount of kids
    for pattern in _HOW_MANY:
        if match := pattern.search(about_food):
            return _number(match[1])
    if company := people(text):
        return company
    return 2 if re.search(r"\bdouble (?:it|that)\b", text) or _DO_IS_TWO.search(text) else None


_MORE = re.compile(
    r"^\W*(?:(?:and|add|ok|an?|one)\W+)*(?:another|extra) (?!restaurant|place|option|dish|thing|kind|type|kitchen|round)[a-z]+(?: [a-z]+)?\W*$|"
    rf"\b{COUNT} (?:[a-z]+ )?more\b(?! (?:thing|question|time|min|sec))|\b{COUNT} (?:[a-z]+ ){{0,3}}aur\W*$|^(?:and|aur|plus) {COUNT} for (?:my|her|him)\b|"
    rf"\banother(?: one| plate|(?= for\b)|\W*$)|\bek aur\b|\bone (?:for (?:him|her|them|my [a-z]+) )?(?:too|as well|also)\b|^(?:(?:yes|yeah|ok|okay|and|please)\W+)*(?:add|plus) {COUNT}\W*$|\b{COUNT} extra\W*$|\ban extra(?: one)?\W*$"
)
_ONE_JOINS = re.compile(
    rf"\W*(?:(?:wait|oh|also|and|actually|ok|okay|btw|so)\W+)*(?:(?:my|a|the) {SOMEONE}|s?he)(?: is| will(?: be)?|'s|'ll(?: be)?)?(?: also)? "
    r"(?:eating|joining|hungry|coming|eat|join|come|wants? (?:one|some|it|the same))(?: (?:too|as well|also|us|with us|with me|over))*\W*"
)


def one_joins(message: str) -> bool:
    """ "Wait, my mom is eating too": one more plate."""
    return bool(_ONE_JOINS.fullmatch(message.lower().replace("’", "'")))


_ONE_LEAVES = re.compile(
    rf"\W*(?:(?:wait|oh|and|but|actually|ok|okay|btw|so|sorry)\W+)*(?:(?:my|the) {SOMEONE}|s?he)(?:'s| is| has| just)* "
    r"(?:(?:isn't|is not|not|won't be|no longer) (?:coming|joining|eating|hungry)|skipping|leaving|left|cancel\w*|dropped out|backed out|"
    r"can't (?:come|make it)|won't (?:come|join|eat)|doesn't want (?:one|any|it|food)|already ate|ate already)"
    r"(?: (?:it|lunch|dinner|breakfast|food|this|today|now|anymore))*(?:\W+(?:so |then )?(?:only|just) (?:mine|me|one|for me|one for me))?\W*"
)
_ONLY_MINE = re.compile(
    r"\W*(?:(?:ok|okay|so|no|actually|then|now)\W+)*(?:only|just) (?:mine|me|for me|one for me)(?: now| then| please)*\W*"
)


def one_leaves(message: str) -> bool:
    """ "He's skipping lunch, so only mine": one plate less."""
    return bool(_ONE_LEAVES.fullmatch(message.lower().replace("’", "'")))


def only_mine(message: str) -> bool:
    return bool(_ONLY_MINE.fullmatch(message.lower()))


_SOME_OF_THEM = re.compile(
    rf"\b(?:(?:swap|change|replace) (?=(?:\w+)(?: plates?| of (?:them|those|these))? (?:for|with|to|by)\b)|(?=\w+ of (?:them|these|those|it)\b)){COUNT}\b"
)


def some_of_them(message: str) -> int | None:
    """'swap one of them for something mild' -> 1"""
    found = _SOME_OF_THEM.search(message.lower())
    return _number(found[1]) if found else 1 if re.search(r"\b(?:mine|his|hers)\b", message.lower()) else None


_FEWER = re.compile(
    rf"\b{COUNT} (?:[a-z]+ )?(?:less|fewer|kam)\b|"
    rf"\b(?:remove|delete|drop|take (?:out|off|away)|cancel|minus|get rid of) {COUNT}(?: (?:of )?(?:the )?[a-z]+(?: [a-z]+)?)?\W*$|"
    rf"\btake {COUNT} (?:[a-z]+ ){{0,3}}(?:off|away|out)\b|\b{COUNT} hata\w*"  # "take one rice off", of two
)


def more(message: str) -> int | None:
    """How many to add to what is there: "add two more" -> 2, "one more" -> 1, "one less" -> -1."""
    for pattern, sign in ((_MORE, 1), (_FEWER, -1)):
        if match := pattern.search(message.lower()):
            return sign * _number(next(filter(None, match.groups()), "one"))
    return None


_EAT_MILD = re.compile(
    rf"\b{COUNT}(?: (?:of (?:us|them|these|those)|persons?|people|guests?|friends?|kids?|log))? (?:\w+n't|does not|do not|cannot) "
    r"(?:eat|like|have|handle|take|do|want)(?: (?:too|very|any|so))? spic[ey]\b"
)


_ONE_EATS_MILD = re.compile(  # "the toddler can't have spicy", "she doesn't like it too spicy"
    rf"\b(?:(?:the|my|our|his|her) {SOMEONE}|s?he) (?:\w+n't|does not|cannot|can not) (?:eat|like|have|handle|take|do|want)"
    r"(?: (?:it|that|this|too|very|any|so|much|anything|food))* spic[ey]\b|"
    rf"\b(?:(?:the|my|our|his|her) {SOMEONE}|s?he)(?:'d| would)? (?:wants?|needs?|prefers?|likes?)(?: (?:something|it|hers|his|one|food|only|to eat))*"
    r" (?:not (?:too |so |that )?spicy|less spicy|milder|mild|non[- ]?spicy)\b"
)


def eat_mild(message: str) -> int:
    """'one of us can't eat spicy' -> 1"""
    text = message.lower().replace("’", "'")
    found = _EAT_MILD.search(text)
    return _number(found[1]) if found else 1 if _ONE_EATS_MILD.search(text) else 0


def is_number(text: str) -> bool:
    """True for the "4" in "change it to 4", which sets an amount and does not swap a dish."""
    return bool(re.fullmatch(rf"(?:just |only )?{COUNT}(?: plates?)?[.!]?", text.strip()))


_FOR_MONEY = re.compile(  # but "how many for 10 people?" asks about plates
    r"\bhow many\b(?! (?:calories|k?cals?|people|persons?|pieces|minutes|mins))"
    r".*\b(?:for|in|under|within|with|below)\b (?:just |only )?(?:rs\.? ?|₹ ?|inr ?)?(\d{2,5})\b"
    r"(?! ?(?:people|persons?|of us|guests?|kids|friends|min\w*|pieces?|log|k?m|g|grams?)\b)|"
    r"\b(\d{2,5}) ?(?:rs|rupees?|rupaye)? ?(?:mein|me|main) (?:[a-z]+ ){0,2}?kitn[ei]\b|"
    r"\bkitn[ei]\b.*?\b(\d{2,5}) ?(?:rs|rupees?|rupaye)? ?(?:mein|me|main)\b"
)


def how_many_for(message: str) -> int | None:
    """'how many can I get for 400?' -> 400"""
    found = _FOR_MONEY.search(message.lower())
    return int(next(filter(None, found.groups()))) if found else None


_OF_KINDS = r"(?:kinds?|types?|varieties|sorts?) of"
_AFTER_IT = r"(?:please|pls|for|under|within|in|below|max|without|no|and|or|with)\b"
_ALL_DIFFERENT = re.compile(
    r"^\W*(?:(?:ok|hey|hi|bhai|please|can|could|you|i|we|i'd|want|need|like|get|give|order|show|let's|have|me|us|some)\W+)*"
    rf"{COUNT} (?:(?:different|diff|separate|alag alag|alag)(?: {_OF_KINDS})?|{_OF_KINDS}) "
    rf"((?:(?!{_AFTER_IT})[a-z]+\W*){{1,3}})(?:(?!and\b|or\b|with\b){_AFTER_IT}[^,;]*)?$"
)


def all_different(message: str) -> tuple[int, str] | None:
    """'three different snacks please' -> (3, 'snacks'). It once brought three plates of dabeli for that. None when it
    says more: "two different dishes, one spicy and one mild"."""
    found = _ALL_DIFFERENT.search(re.sub(r"\bdo (?=alag\b)", "2 ", message.lower().replace("’", "'")))
    return (_number(found[1]), re.sub(r"\W+", " ", found[2]).strip()) if found else None


def without_people(message: str) -> str:
    """The message without the parts that say who eats, so that a "friend" is not taken for a dish."""
    return _SOMEBODY.sub(" ; ", _ALL_OF_US.sub(" ; ", _SO_MANY_OF_THEM.sub(" ; ", message)))


# ------------------------------------------------------------ people who eat differently


@dataclass(frozen=True)
class Party:
    """People who eat together, and how many of them eat only one kind of food."""

    people: int
    diets: dict[Diet, int]


_KIND = r"(vegetarian|veg|jain|eggetarian)s?\b"  # a vegan needs more than a diet, so that counts for all
_SOME_EAT = re.compile(
    rf"\b{COUNT}(?: (?:of|us|them|my|the|friends?|guests?|people|log|colleagues?|guys?|kids?|cousins?|roommates?))*"
    rf"(?: (?:is|are|be|eats?)(?: (?:a|pure|only|strictly))* {_KIND}|(?: (?:banda|bande|log|jan[ae]|dost))? {_KIND}(?= (?:khat[aei]|hai|hain|hi khat[aei])\b)| (?:\w+n't|do(?:es)? not) eat (?:meat|non ?-?veg)\b| (?=vegetarian){_KIND}| {_KIND}(?= (?:meals?|people|persons?)\b)|(?<=\d) {_KIND}(?=(?: (?:meals?|plates?|people|food|wal[ei]|log))?(?: ?(?:$|[,.;!?&]|and\b|aur\b|\d))))"
)


_TWO_GROUPS = re.compile(  # "two veg two non veg". Of dishes it would be "two veg biryanis and ..."
    rf"\b(?:{COUNT} {_KIND}\W*(?:(?:and|&|aur|n)\W+)?{COUNT} non ?-?veg|{COUNT} non ?-?veg\W*(?:(?:and|&|aur|n)\W+)?{COUNT} {_KIND})\b"
    r"(?=\W*(?:$|[,.;!?]|(?:people|persons?|log|please|under|for|budget|max|total|keep|we)\b))"
)
_EAT_MEAT = re.compile(rf"\b{COUNT} (?:non ?-?veg|chicken|mutton|fish)\b")  # "3 veg meals and 1 chicken"
_A_MIX = re.compile(  # "of veg and non veg", "half of us are veg"
    r"\b(?:mix|both|some|half)\b.*\bveg\b.*\bnon ?-?veg\b|\bhalf (?:of )?(?:us|them|the \w+) (?:are |is |eat )?(?:only )?veg"
)


_ONE_KIND = re.compile(  # "we are 4, one vegan, one jain"
    rf"\b({'|'.join(NUMBER_WORDS)}) (?=(?:vegetarian|veg|jain|eggetarian|vegan)s?\W*(?:$|[,.;&]|(?:and|aur|the|rest|budget|under|max)\b))"
)


def _with_digits(message: str) -> str:
    """In a message that says how many they are, "one jain" is a person: 'we are 4, one vegan' -> 'we are 4, 1 veg'. The
    rule against dairy that comes with a vegan is heard for everybody."""
    text = message.lower().replace("’", "'")
    if not _ALL_OF_US.search(text):
        return text
    return re.sub(r"(?<=\d )vegan(?=s?\b)", "veg", _ONE_KIND.sub(lambda found: f"{_number(found[1])} ", text))


def _some_eat(message: str) -> dict[Diet, int]:
    diets: dict[Diet, int] = {}
    message = _with_digits(message)
    if groups := _TWO_GROUPS.search(message.lower()):
        many, kind = (groups[1], groups[2]) if groups[1] else (groups[5], groups[6])
        return {kind.replace("vegetarian", "veg"): _number(many)}
    for match in _SOME_EAT.finditer(message.lower().replace("’", "'")):
        kind = next(filter(None, match.groups()[1:]), "veg").replace("vegetarian", "veg")
        diets[kind] = diets.get(kind, 0) + _number(match[1])
    return diets


def party(message: str, plates: int = 0) -> Party | None:
    """'dinner for 4, one of us is jain' -> 4 people, 1 of them Jain. None when everybody can eat the same.

    With five plates on the bill, "one of them is jain" is about five people."""
    message = _with_digits(message)
    diets, people = _some_eat(message), quantity(_SOME_EAT.sub(" ", message)) or plates
    if diets and (others := _EAT_MEAT.search(message.lower())):  # "3 veg and 2 non veg"
        people = sum(diets.values()) + _number(others[1])
    if not diets and people > 1 and _A_MIX.search(message.lower()):
        diets = {"veg": people // 2}
    return Party(people, diets) if diets and people > sum(diets.values()) else None


_ONE_MORE_PERSON = (
    r"(?:(?:vegetarian|veg|jain|eggetarian)s?|people|persons?|friends?|guests?|colleagues?|log|band[ae]|dost)"
)
_THEY_COME = re.compile(
    rf"\b{COUNT} more (?={_ONE_MORE_PERSON}\b|(?:is |are |has |have |just )*(?:join|com|came)\w*)(?:{_KIND})?"
)
_THEY_GO = re.compile(
    rf"\b{COUNT} (?:(?:person|friend|guest|of (?:us|them)|of (?:the|my|our) (?:(veg|vegetarian|jain)\w* )?(?:[a-z]+ ){{0,2}}?(?=[a-z]+n't\b|is\b|are\b|can|has|have|just|dropped|backed|bailed|cancel)) ?)?"
    r"(?:less|fewer|left|(?:has |have |just )?(?:dropped out|backed out|bailed|cancell?ed)|(?:can't|cannot|won't|isn't|aren't|(?:is |are )?not) (?:come|coming|join\w*|make it))\b"
)


_SHE_IS = re.compile(r"\b(?:s?he|who)(?:'s| is| eats)(?: (?:only|a|pure))* (vegetarian|vegan|veg|jain)\b")


def one_of_two(message: str) -> bool:
    """ "Me and my husband, he is vegetarian"."""
    return people(message) == 2 and bool(_SHE_IS.search(message.lower().replace("’", "'")))


def joined(message: str, before: Party) -> Party | None:
    """'8 now, two more vegetarians joined', after a meal for 6 with 2 vegetarians -> 8 people, 4 of them vegetarian."""
    text = message.lower().replace("’", "'")
    people, diets = before.people, dict(before.diets)
    for who in _THEY_COME.finditer(text):
        people += _number(who[1])
        if who[2]:
            kind = who[2].replace("vegetarian", "veg")
            diets[kind] = diets.get(kind, 0) + _number(who[1])
    diets |= _some_eat(_THEY_GO.sub(" ", _THEY_COME.sub(" ", text)))  # "one of them is jain"
    if people == before.people + 1 and (new := _SHE_IS.search(text)):  # "one more person, she's vegan"
        kind = new[1].replace("vegetarian", "veg").replace("vegan", "veg")
        diets[kind] = before.diets.get(kind, 0) + 1
    for who in _THEY_GO.finditer(text):
        people -= _number(who[1])
        if who[2] and (kind := who[2].replace("vegetarian", "veg")) in diets:
            diets[kind] -= _number(who[1])
    for part in (_THEY_COME, _THEY_GO, _SOME_EAT):
        text = part.sub(" ", text)
    people = quantity(text) or people
    after = Party(people, {kind: many for kind, many in diets.items() if many > 0})
    return after if after != before and people >= max(2, sum(diets.values())) else None
