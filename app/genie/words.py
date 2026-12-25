"""Reads the parts of a message that decide money and safety, in English and Hinglish.

Limits, allergies, diets and "yes" are read here with plain patterns, never by the model. A model that
misreads "no peanuts" can hurt someone; a pattern is testable and gives the same answer every time.
Everything else in the message is the model's job.
"""

import difflib
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from app.places import INDIA
from app.rules.food import ALLERGEN_WORDS, OTHER_FOODS, Diet, read_allergens, stricter
from app.services.catalog import CUISINE_WORDS, FILLER, SPICY, SPICY_WORDS, split_words

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "dozen": 12, "ek": 1, "teen": 3, "char": 4, "paanch": 5, "panch": 5,
    "oru": 1, "ondu": 1, "rendu": 2, "eradu": 2, "moonu": 3, "mooru": 3, "moodu": 3,  # Tamil, Kannada, Telugu
}  # fmt: skip
HINGLISH_WORDS = set(
    """
    hai hain mujhe mujhko chahiye kuch karo kardo kar dedo mein ke ka ki ko se nahi nahin haan bhai
    yaar khana accha acha achha bhook lagi mangwao mangao bina kam zyada teekha tikha andar aur wala
    wali abhi jaldi kya theek thik bhej bhejo dikhao batao hatao hata lao chahta chahti khaana
    meetha aadha krdo ek teen paanch pe dena lena
    """.split()
)


# A typing mistake in one of these changes what happens: "no penuts", "chnge it".
_IMPORTANT = """
    make change remove cancel order something without under allergic allergy vegetarian spicy peanut peanuts gluten dairy
    cashew double swap instead
""".split()


_PICTURES = {
    "🍕": "pizza", "🍔": "burger", "🍜": "noodles", "🍝": "pasta", "🍚": "rice", "🥗": "salad", "🍗": "chicken", "🍤": "prawns",
    "🦐": "prawns", "🐟": "fish", "🦀": "crab", "🍰": "dessert", "🍨": "dessert", "🍮": "dessert", "🌶": "spicy", "☕": "coffee",
    "👍": "yes", "✅": "yes", "👌": "yes", "👎": "no", "❌": "no",
}  # fmt: skip


def without_pictures(message: str) -> str:
    """'🌶️ dosa 👍🏽' -> 'spicy dosa yes'."""
    for picture, word in _PICTURES.items():
        message = message.replace(picture, f" {word} ")
    return " ".join(re.sub(r"[\ufe0f\u200d\U0001f3fb-\U0001f3ff]", " ", message).split())


def correct_typing(message: str) -> str:
    """'mke it 2, no penuts' -> 'make it 2, no peanuts'. Only for the words above, and never for "makes" or "changed"."""

    def fix(word: re.Match) -> str:
        typed = "dairy" if word[0].lower() == "diary" else word[0].lower()
        close = difflib.get_close_matches(
            typed, [w for w in _IMPORTANT if w[0] == typed[0]], n=1, cutoff=0.84
        )
        return close[0] if close and (typed == close[0] or not typed.startswith(close[0][:-1])) else word[0]

    return re.sub(r"[A-Za-z]{3,}", fix, message)


@dataclass
class Heard:
    """What one message says about limits and safety. None or empty means it did not say."""

    max_total: int | None = None
    max_price: int | None = None
    max_eta: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    diet: Diet | None = None
    avoid: list[str] = field(default_factory=list)


# ------------------------------------------------------------ limits

_NOT_TIME = r"(?!\s*(?:min|mins|minute|minutes|hour|hours|hr|hrs|km|star|stars|people|log|plate|plates)\b)"
_RUPEES = r"(?:₹|rs\.?|inr|rupees?)?\s*(\d[\d,]*)\b" + _NOT_TIME
_LIMIT_BEFORE = re.compile(
    r"\b(?:under|below|less than|within|up ?to|max(?:imum)?(?: of)?|at most|not more than|no more than|cheaper than|"
    r"budget(?: is| of|:)?|limit(?: is| of|:)?)\s*" + _RUPEES
)
_LIMIT_AFTER = re.compile(
    r"(?:₹|rs\.?)?\s*(\d[\d,]*)\s*(?:₹|rs\.?|rupees?|rupaye|rupay|rupaiye|/-)?\s*"
    r"(?:se kam|ke andar|ke under|ke niche|ke neeche|tak|max\b|or less|or under|budget)"
)
_MINUTES = re.compile(r"\b(\d{1,3})\s*(?:min|mins|minute|minutes)\b")
_HALF_HOUR = re.compile(r"\b(?:half an? hour|half hour|aadha ghanta|aadhe ghante)\b")
_ONE_HOUR = re.compile(r"\b(?:an hour|one hour|1 hour|1 hr|ek ghanta|ek ghante)\b")
_BY_CLOCK = re.compile(r"\b(?:by|before) (\d{1,2})(?:[:.](\d{2}))? ?(am|pm|o'?clock)\b")
_BAJE_TAK = re.compile(r"\b(\d{1,2})(?:[:.](\d{2}))? ?(baje) (?:tak|se pehle)\b")
_LONGEST_WAIT = 180  # minutes; no delivery takes that long, so a later time is no limit
_EACH = re.compile(r"^\s*(?:rs\.?|rupees?)?\s*(?:each|per (?:plate|dish|person|head)|a plate)\b")
_MILD = re.compile(
    r"\b(?:(?:not|nothing|non|no)[ -]?(?:too |so |very |that |really )?spicy|(?:no|without|less) spice|mild|bland|"
    r"(?:can't|cannot|don't|do not|doesn't) (?:eat|handle|take|like|want) (?:\w+ )?spic[ey]|"
    r"(?:kam|bina) (?:teekha|tikha|mirchi?)|(?:teekha|tikha|spicy|mirchi?) (?:nahi|nahin|mat|na ho))\b"
)
_LESS_SPICY = re.compile(r"\bless spicy\b")
# "I have 200 rupees", "a 200 rupee lunch": money without a word like "under" is a limit as well.
_ANY_MONEY = re.compile(
    r"(?<!above )(?<!over )(?<!more than )(?<!at least )"
    r"(?:(?:₹|\brs\.?|\binr)\s*(\d[\d,]*)|\b(\d[\d,]*)\s*(?:₹|rs\b|rupees?|rupaye|rupay|rupaiye|bucks))"
)


def _rupees(text: str) -> tuple[int, int] | None:
    """The amount and where it ends, for whichever way of saying a limit appears."""
    match = _LIMIT_BEFORE.search(text) or _LIMIT_AFTER.search(text) or _ANY_MONEY.search(text)
    if not match:
        return None
    amount = next(group for group in match.groups() if group)
    return int(amount.replace(",", "")), match.end()


def _minutes_until(clock: re.Match, now: datetime) -> int | None:
    """'by 8 pm' at half past seven -> 30. Without am or pm it is the next time a clock shows that hour."""
    hour, minute, half = int(clock[1]) % 12, int(clock[2] or 0), clock[3]
    hours = {"am": [hour], "pm": [hour + 12]}.get(half, [hour, hour + 12])
    wait = min((h * 60 + minute - now.hour * 60 - now.minute) % (24 * 60) for h in hours)
    return max(wait, 1) if wait <= _LONGEST_WAIT else None


# ------------------------------------------------------------ allergies and diet

_ALLERGEN = "|".join(
    sorted(
        (re.escape(w) for words in (*ALLERGEN_WORDS.values(), OTHER_FOODS) for w in words),
        key=len,
        reverse=True,
    )
)
_THING = rf"(?:any |the |tree[ -])?(?:{_ALLERGEN})s?"
_LIST = rf"{_THING}(?:\s*(?:,|and|or|&|aur|ya)\s*(?:no |any )?{_THING})*"
_AVOID_BEFORE = re.compile(
    rf"\b(?:no|without|avoid|skip|bina|not? (?:eat|have)|"
    rf"(?:can't|cannot|can not|don't|do not|doesn't|does not) (?:eat|have|like|want))\s+({_LIST})\b"
)
_AVOID_AFTER = re.compile(rf"\b({_THING})\s*-?\s*(?:free|nahi|nahin|mat)\b")
_HAS_ALLERGY = re.compile(
    rf"\b({_THING})\s*-?\s*(?:allergy|allergies|allergic|intolerant|intolerance|se allergy)\b"
)
_ALLERGIC_TO = re.compile(r"\b(?:allergic to|allergy to|allergy of|intolerant to)\b")
_JOINERS = {",", "&", "and", "or", "aur", "ya"}
_SENTENCE_GOES_ON = set(
    """
    . ! ? ; get give order i im me want need please find show make suggest so but can could would today
    tonight kuch bhai for in with because since when instead a my we he she it you what which something
    anything nothing have has had is are do does now too also though please only just hai hoon
    """.split()
)


def _allergic_to(text: str) -> tuple[list[str], str]:
    """The foods after "allergic to", and the text without them. Any food counts, even one restaurants do not label.

    'i am allergic to mustard and sesame, get me a dosa' -> ['mustard', 'sesame'], 'i am , , get me a dosa'
    """
    foods: list[str] = []
    while found := _ALLERGIC_TO.search(text):
        items: list[list[str]] = [[]]
        end = found.end()
        for token in re.finditer(r"[a-z]+|[,&.!?;]", text[found.end() :]):
            if token[0] in _SENTENCE_GOES_ON:
                break
            if token[0] in _JOINERS:
                items.append([])
            elif token[0] not in ("any", "the", "all"):
                items[-1].append(token[0])
            end = found.end() + token.end()
        foods += [" ".join(words) for words in items if words]
        text = f"{text[: found.start()]}, {text[end:]}"
    return foods, text


_PERSON = r"(?:i am|i'm|im|we are|we're|main|mai|hum|i eat|i only eat|only|pure|strictly)"
_ONION_OR_GARLIC = r"(?:onions?|pyaa?z|garlic|lehsun|lahsun)"
_DIETS: list[tuple[re.Pattern, Diet, list[str]]] = [
    (re.compile(r"\bvegan\b"), "veg", ["dairy"]),
    (re.compile(r"\bjain\b"), "jain", []),
    # Neither onion nor garlic is what Jain food means on a menu.
    (
        re.compile(
            rf"\b(?:no|without|bina) {_ONION_OR_GARLIC}\W*(?:and |or |aur |ya )?(?:no |without |bina )?{_ONION_OR_GARLIC}"
        ),
        "jain",
        [],
    ),
    (re.compile(r"\begg?itarian\b"), "eggetarian", []),
    (re.compile(r"\beggless\b"), "veg", ["egg"]),
    (re.compile(r"(?<!non )(?<!non-)\b(?:vegetarian|shakahari)\b"), "veg", []),
    # "veg" alone is often part of a dish name (veg biryani), so it needs a person or a meal next to it.
    (
        re.compile(rf"\b{_PERSON} (?:a )?veg\b|\bveg (?:food|khana|meal|dinner|lunch|only|hoon|hu)\b"),
        "veg",
        [],
    ),
]


# "She is vegetarian, I want chicken biryani": that diet is for her dish only, and the model picks one for each.
_FOR_SOMEONE_ELSE = re.compile(
    r"\b(?:she|he|they|wife|husband|mom|mum|mother|dad|father|friends?|kids?|son|daughter|brother|sister|girlfriend|"
    r"boyfriend|roommate|colleague|(?:one|two|some) of (?:us|them))(?:'s| is| are| eats?)? (?:a |an |pure |only )*"
    r"(?:veg|vegetarian|vegan|jain|eggetarian)\b"
)
_MEAT = re.compile(r"\b(?:chicken|mutton|fish|prawns?|crab|egg|rogan josh|non ?-?veg)\b")


def eat_differently(message: str) -> bool:
    text = _AVOID_BEFORE.sub(
        " ", message.lower().replace("’", "'")
    )  # "so no chicken" is not a wish for chicken
    return bool(_FOR_SOMEONE_ELSE.search(text) and _MEAT.search(_FOR_SOMEONE_ELSE.sub(" ", text)))


@dataclass(frozen=True)
class Party:
    """People who eat together, and how many of them eat only one kind of food."""

    people: int
    diets: dict[Diet, int]


_KIND = r"(vegetarian|veg|jain|eggetarian)s?\b"  # a vegan needs more than a diet, so that counts for all
_SOME_EAT = re.compile(
    rf"\b(\d{{1,2}}|{'|'.join(NUMBER_WORDS)})(?: (?:of|us|them|my|the|friends?|guests?|people|log|colleagues?))*"
    rf"(?: (?:is|are|eats?)(?: (?:a|pure|only|strictly))* {_KIND}|(?<=\d) {_KIND}(?= ?(?:$|[,.;!?&]|and\b|aur\b|\d)))"
)


def party(message: str) -> Party | None:
    """'dinner for 4, one of us is jain' -> 4 people, 1 of them Jain. None when everybody can eat the same."""
    diets: dict[Diet, int] = {}
    for match in _SOME_EAT.finditer(message.lower().replace("’", "'")):
        kind = (match[2] or match[3]).replace("vegetarian", "veg")
        diets[kind] = diets.get(kind, 0) + (NUMBER_WORDS.get(match[1]) or int(match[1]))
    people = quantity(message) or 0
    return Party(people, diets) if diets and people > sum(diets.values()) else None


_WHICH_ONE = re.compile(r"(?:(?:and|so|ok|okay)\W+)*which (?:one|dish|of (?:them|these|those))\b")


def listen(message: str, now: datetime | None = None) -> Heard:
    """Pull every limit and safety rule out of one message.

    "Is it spicy?" asks about the dish and does not wish for a spicy one, so such a question sets no limit. An
    allergy counts wherever it is mentioned.
    """
    everything = " ".join(message.lower().replace("’", "'").split())
    text = " ".join(
        s for s in re.split(r"(?<=[.?!])\s+", everything) if not asks_about_it(s) and not _WHICH_ONE.match(s)
    )
    heard = Heard()

    if amount := _rupees(text):
        rupees, end = amount
        if _EACH.match(text[end:]):
            heard.max_price = rupees
        else:
            heard.max_total = rupees
    if minutes := _MINUTES.search(text):
        heard.max_eta = int(minutes[1])
    elif _HALF_HOUR.search(text):
        heard.max_eta = 30
    elif _ONE_HOUR.search(text):
        heard.max_eta = 60
    elif clock := _BY_CLOCK.search(text) or _BAJE_TAK.search(text):
        heard.max_eta = _minutes_until(clock, now or datetime.now(INDIA))

    if _MILD.search(text):
        heard.max_spice = 1
    elif not _LESS_SPICY.search(text) and SPICY_WORDS & set(split_words(text)):
        heard.min_spice = SPICY

    several = eat_differently(text) or party(text)
    for pattern, diet, also_avoid in _DIETS:
        if pattern.search(text) and not several:
            heard.diet = stricter(diet, heard.diet)
            heard.avoid.extend(also_avoid)

    named = [m[1] for p in (_AVOID_BEFORE, _AVOID_AFTER) for m in p.finditer(text)]
    named += [m[1] for m in _HAS_ALLERGY.finditer(everything)]
    things = [
        re.sub(r"^(?:any|the|no)\s+", "", t.strip())
        for n in named
        for t in re.split(r",|&|\band\b|\bor\b|\baur\b|\bya\b", n)
    ]
    things += _allergic_to(everything)[0]
    heard.avoid.extend(a for a in read_allergens(things) if a not in heard.avoid)
    if heard.diet == "jain":  # Jain friendly dishes have neither, so there is nothing left to warn about
        heard.avoid = [a for a in heard.avoid if a not in ("onion", "garlic")]
    return heard


_PEOPLE = re.compile(
    rf"\bfor (?:the )?(?:\d{{1,2}}|{'|'.join(NUMBER_WORDS)}|office|family|friends|us|me)\b(?:\s+(?:people|persons|friends|log))?"
)


def without_rules(message: str) -> str:
    """The message with every phrase `listen` understood taken out. What remains is about the food itself."""
    text = _allergic_to(" ".join(message.lower().replace("’", "'").split()))[1]
    for pattern in (
        _AVOID_BEFORE,
        _AVOID_AFTER,
        _HAS_ALLERGY,
        _LIMIT_BEFORE,
        _LIMIT_AFTER,
        _ANY_MONEY,
        _MINUTES,
        _HALF_HOUR,
        _ONE_HOUR,
        _BY_CLOCK,
        _BAJE_TAK,
        _PEOPLE,
    ):
        text = pattern.sub(
            " ; ", text
        )  # not a comma, because "biryani, no chicken, mutton maybe" is one dish
    return text


# Words around "I am vegetarian and allergic to nuts" that ask for nothing.
_ABOUT_A_PERSON = set(
    split_words(
        """
        i'm im am we're are is has have having had been a an the my our me and or but with to of from please also too btw
        by way fyi note that just only strictly pure severe severely mild slight very really allergy allergies
        allergic allergen intolerant intolerance person family wife husband kid son daughter child mom mum dad friend
        guest vegetarian veg jain vegan eggetarian eggless eat don't can't cannot do not never any all no hi hello hey
        main mai mujhe hum hoon hu hun hain hai se bhi ko sirf
        """
    )
)


def only_names_rules(message: str) -> bool:
    """ "I'm vegetarian and allergic to nuts": something to remember, and no food asked for yet."""
    heard = listen(message)
    if heard != Heard(diet=heard.diet, avoid=heard.avoid) or heard == Heard():
        return False
    return set(split_words(without_rules(message))) <= _ABOUT_A_PERSON


# ------------------------------------------------------------ yes and no

YES = set(
    """
    yes yess yesss y yeah yea yep yup ya sure ok okay okey k confirm confirmed perfect done proceed great cool
    fine alright absolutely definitely correct haan han haa ji bilkul pakka
    """.split()
)
_YES_PHRASES = re.compile(
    r"\b(?:go (?:ahead|for it)|place (?:it|the order|order|my order)|order (?:it|kar ?do|karo)|do it|let's (?:do (?:it|this)|go)|"
    r"(?:get|send|book|take) it|"
    r"(?:sounds|looks|all) good|(?:sounds|looks) great|please do|of course|that works|works for me|"
    r"(?:theek|thik|sahi) hai|kar ?do|mangwa (?:do|lo|dijiye)|mangwao|bhej ?(?:do|dijiye))\b"
)
AROUND_YES = set(
    """
    please thanks thank you it the my this order place get send book take now go ahead for do sounds looks good theek thik sahi
    hai kar kardo karo of course that that's it's works me all right again abhi bhai yaar i am i'm and
    also is let's mangwa mangwao lo dijiye bhej bhejdo yahi
    """.split()
)
_NO = re.compile(
    r"^(?:(?:actually|ok(?:ay)?|oh|hmm+|sorry|no|wait)\W+)*"
    r"(?:no|nope|nah|nahi|nahin|cancel(?: it| that| the order)?|stop|wait|not now|don't|do not|never ?mind|nvm|"
    r"leave it|forget it|nothing|kuch nahi|mat karo|rehne do|chhodo|chodo)"
    r"[\s.!]*(?:please|thanks|thank you)?[\s.!]*$"
)


def is_yes(message: str) -> bool:
    """True only for a plain yes. "Yes but make it two" is an edit, so it is not a yes to the old preview.

    Every word has to be known here. A missed yes costs one more message; a wrong one would place an order.
    """
    words = re.findall(r"[a-z']+|\d+", message.lower())
    if words == ["why", "not"]:
        return True
    if not words or words[0] == "is" or "?" in message:  # "is it ok?" asks something
        return False
    agrees = bool(YES & set(words)) or bool(_YES_PHRASES.search(" ".join(words)))
    return agrees and all(w in YES or w in AROUND_YES for w in words)


_THANKS = re.compile(
    r"^(?:(?:ok(?:ay)?|great|perfect|cool|nice|yes|haan|theek hai|acch?a)\W+)?"
    r"(?:thanks?(?: a lot| you)?|thank you(?: so much| very much)?|thx|ty|shukriya|dhanyavaa?d)\b"
    r"(?:\W+(?:genie|bhai|yaar|bye|a lot|so much))?\W*$"
)


def is_thanks(message: str) -> bool:
    return bool(_THANKS.match(message.strip().lower()))


def is_cancel(message: str) -> bool:
    """ "Cancel", "cancel it": a no while a bill is waiting for an answer, and an order to cancel otherwise."""
    return bool(re.search(r"(?<!\bif i )(?<!\bif we )\bcancel\b", message.lower()))


_ASKS = re.compile(
    r"^(?:(?:so|and|but|wait|ok|okay|aur)\W+)*(?:"
    r"(?:is|are|does|will|can|has) (?:it|this|that|they|these|those|the|my)\b|"
    r"(?:how|what|when|which)\b(?! about\b).*\b(?:it|this|that|they|these|those|cart|bill|total|order)\b|"
    r"how [a-z]+ is (?:the|my)\b|what(?:'s| is) in (?:the|my)\b|"
    r"(?:kitn[aei]|kab)\b|kya (?:yeh?|woh?|is(?:me(?:in)?)?)\b|(?:yeh?|woh?|isme(?:in)?)\b.*\bkya\b)"
)
_ANYTHING_LIKE_IT = re.compile(r"\b(?:there|anything|something|(?:do|have) you|you (?:have|got))\b")


def asks_about_it(message: str) -> bool:
    """ "Is it spicy?", "will this take long?", "kitna hua?": about a dish or bill they see, not a wish for one."""
    text = message.strip().lower()
    return bool(_ASKS.search(text)) and not _ANYTHING_LIKE_IT.search(text)


def asks_for_help(message: str) -> bool:
    return bool(
        re.search(
            r"\b(?:what can you do|(?:who|what) are you|how (?:does (?:this|it)|do you) work)\b|^help(?: me)?\W*$",
            message.strip().lower(),
        )
    )


def is_greeting(message: str) -> bool:
    return bool(
        re.match(
            r"^(?:hi+|hello|hey+|namaste|namaskar|good (?:morning|afternoon|evening))\b",
            message.strip().lower(),
        )
    )


def is_no(message: str) -> bool:
    return bool(_NO.match(" ".join(message.lower().replace("’", "'").split())))


# ------------------------------------------------------------ is there anything to act on?

SMALL_TALK = set(
    """
    hungry eat eating nice good great tasty yummy delicious special whatever else different new
    hello hi hey namaste favourite favorite can could would will should like love have having got
    let lets just really very quickly soon kuch accha acha achha khana khaana bhook lagi lag rahi
    raha hai hain mujhe mujhko chahiye do dedo de karo kar kardo mangwa mangao mangwao manga bhej
    bhejo bhejna bhejdo yaar bhai aaj abhi wala wali lao khilao krdo we us you your u pls plz thing things looking
    feel feeling craving mood am are be recommend suggest suggestion choose pick decide help what
    which here there menu options available popular famous specials feed bored tired usual stuff
    sa si na batao bolo zara thoda venum beku kavali
    """.split()
)
# The user hands over the choice. That is an answer, not a vague request, so it is acted on.
_YOUR_CALL = re.compile(
    r"\b(?:surprise me|you (?:choose|decide|pick)|your choice|anything is fine|kuch bhi|dealer's choice)\b"
)
_POINTS_BACK = re.compile(
    r"\b(?:(?:make|change|set) (?:it|that|them|this)|double (?:it|that)|(?:the )?same (?:thing|one|again)?|swap (?:it|that|this)|"
    r"remove (?:it|that|this)|one more|another one|(?:two|three|2|3) of (?:it|that|those|them)|isko|usko|iska)\b"
)


def points_back(message: str) -> bool:
    """ "Make it two" only makes sense when there is an "it"."""
    return bool(_POINTS_BACK.search(message.lower()))


_OTHER_SCRIPT = re.compile(r"[^\W\d_a-zA-Z\u0900-\u097f]")  # Tamil, Kannada, Bengali and so on


def is_vague(message: str) -> bool:
    """True when nothing in the message says what kind of food is wanted.

    Limits and diets are not enough on their own to call it vague: "under 300" narrows the search, so
    it can be acted on. "Something nice" cannot. A script that is not read here may say anything.
    """
    text = message.lower()
    if _YOUR_CALL.search(text) or _OTHER_SCRIPT.search(text):
        return False
    heard = listen(message)
    if heard != Heard():
        return False
    words = [w for w in split_words(message) if w not in FILLER and w not in SMALL_TALK]
    return not any(w in CUISINE_WORDS or len(w) > 1 for w in words)


_COUNT = rf"(\d{{1,2}}|{'|'.join(NUMBER_WORDS)})"
_GUESTS = re.compile(  # and the one who writes eats too
    rf"\b{_COUNT} (?:friends?|guests?|cousins?|colleagues?|people) (?:are |is )?(?:coming|visiting|joining|over|dropping)\b|"
    rf"\b(?:me|i) and {_COUNT} (?:friends|guests|cousins|colleagues|others)\b"
)
_HOW_MANY = [
    re.compile(pattern)
    for pattern in (
        rf"\b(?:make|change|set) (?:it|that|them|the [a-z ]+?)\s+(?:to )?{_COUNT}\b",
        rf"\b(?:quantity |x ?){_COUNT}\b",
        rf"\b(?:only|just) {_COUNT}\W*$",
        rf"^(?:(?:actually|no|nahi|wait|sorry|oh|ok|okay|hmm+|make|sirf|bas|arre|yaar)\W+)+{_COUNT}(?: only| hi| please| plz)*\W*$",
        rf"\b{_COUNT} (?:is|are) (?:enough|fine|ok|okay)\b",
        rf"\b{_COUNT} ?x\b",
        rf"\bfor {_COUNT}\b(?!\s*(?:min|rupee|rs\b|hour|am\b|pm\b|baje|[:.]\d))",
        rf"\b(?:we are|we're|hum|(?:party|group|family) of) {_COUNT}\b",
        rf"\b{_COUNT}\s+(?:plates?|portions?|servings?|people|log|of (?:it|them|those|that|us))\b",
        # right after a word that asks for food: "just place 12 masala dosas", "and two naans"
        rf"(?:^|\b(?:order|get|add|want|need|send|bring|place|mangwao|mangwa|me|just|and|aur|bhai|please)\s+){_COUNT}"
        r"\s+(?!min|rupee|rs\b|hour|km\b|star|more\b)[a-z]",
    )
]
# In Hinglish "do" is two: "bhai do dosa bhejo". In English it is a verb, so what follows matters.
_DO_IS_TWO = re.compile(
    r"\bdo plate\b|(?:^|\b(?:bhai|yaar|mujhe|aur)\s+)do (?!it\b|you\b|that\b|not\b|this\b|the\b|we\b|they\b)[a-z]{3,}"
)


_DOZENS = [
    (re.compile(r"\bhalf (?:a )?dozen\b"), "6"),
    (re.compile(r"\ba (?:dozen|darjan)\b"), "12"),
    (re.compile(r"\ba couple of\b"), "2"),
]


def quantity(message: str) -> int | None:
    """How many: "10 paneer biryanis", "for two", "make it 3", "half a dozen". None when it is not said."""
    text = message.lower().strip()
    for words, number in _DOZENS:
        text = words.sub(number, text)
    if guests := _GUESTS.search(text):
        count = guests[1] or guests[2]
        return (NUMBER_WORDS.get(count) or int(count)) + 1
    for pattern in _HOW_MANY:
        if match := pattern.search(text):
            return NUMBER_WORDS.get(match[1]) or int(match[1])
    return 2 if re.search(r"\bdouble (?:it|that)\b", text) or _DO_IS_TWO.search(text) else None


_ORDINALS = {
    "first": 0, "1st": 0, "pehla": 0, "pehli": 0, "pehle": 0, "second": 1, "2nd": 1, "doosra": 1, "doosri": 1,
    "dusra": 1, "dusri": 1, "third": 2, "3rd": 2, "teesra": 2, "teesri": 2, "last": -1, "aakhri": -1,
}  # fmt: skip
_AROUND_CHOICE = set("the one ones option number wala wali dish plate plates portion portions x".split())
_BY_NUMBER = re.compile(r"\W*(?:(?:option|number|no) ?)?([1-3])\W*")  # "2", under three dishes to choose from


def which_option(message: str) -> int | None:
    """'the second one, two plates' -> 1. None when it says more than which one and how many."""
    if number := _BY_NUMBER.fullmatch(message.lower()):
        return int(number[1]) - 1
    words = re.findall(r"[a-z]+|\d+(?:st|nd|rd)?", message.lower())
    picks = {_ORDINALS[w] for w in words if w in _ORDINALS}
    rest = [w for w in words if w not in _ORDINALS and w not in _AROUND_CHOICE and w not in NUMBER_WORDS]
    if len(picks) != 1 or not all(w.isdigit() or w in YES or w in FILLER or w in SMALL_TALK for w in rest):
        return None
    return picks.pop()


def is_number(text: str) -> bool:
    """True for the "4" in "change it to 4", which sets an amount and does not swap a dish."""
    return bool(re.fullmatch(rf"(?:just |only )?{_COUNT}(?: plates?)?[.!]?", text.strip()))


# Where a second edit starts: "change it to 4 | add a medu vada".
_NEXT_EDIT = re.compile(
    r"\s*(?:,|\band\b|\baur\b|\bthen\b|\balso\b)+\s*"
    r"(?=(?:also |then )?(?:add|remove|delete|swap|replace|change|make|hata ?o|badlo)\b)"
)


def clauses(message: str) -> list[str]:
    return [part for part in _NEXT_EDIT.split(message.lower()) if part and part.strip()]


_MORE = re.compile(rf"\b{_COUNT} (?:[a-z]+ )?more\b|\b(?:another (?:one|plate)|ek aur)\b")
_FEWER = re.compile(
    rf"\b{_COUNT} (?:[a-z]+ )?(?:less|fewer|kam)\b|"
    rf"\b(?:remove|delete|drop|take out) {_COUNT}(?: (?:of )?[a-z]+(?: [a-z]+)?)?\W*$"  # "remove one vada" of three
)


def more(message: str) -> int | None:
    """How many to add to what is there: "add two more" -> 2, "one more" -> 1, "one less" -> -1."""
    text = message.lower()
    match, sign = _MORE.search(text), 1
    if not match:
        match, sign = _FEWER.search(text), -1
    if not match:
        return None
    count = next(filter(None, match.groups()), "one")
    return sign * (NUMBER_WORDS.get(count) or int(count))


_ADDS = re.compile(
    r"\b(?:add|also|bhi|along with|one more|as well|on the side|to (?:that|it|my (?:cart|order)))\b|\btoo\W*(?:please\W*)?$|"
    r"^(?:and|aur) (?:an?|some|one|two|ek|do|\d+)\b"
)


def adds(message: str) -> bool:
    """ "Add a gulab jamun too": what is in the cart has to stay."""
    return bool(_ADDS.search(message.lower()))


_USUAL = re.compile(r"\b(?:my |the )?usual\b|\b(?:hamesha|roz) (?:wala|wali)\b")
_LAST_ORDER = re.compile(
    r"\bsame (?:as|like) (?:last time|before|yesterday)\b|\b(?:the )?same (?:order |thing )?again\b|"
    r"\b(?:my |the )?(?:last|previous) (?:order|time)\b|\byesterday'?s (?:order|one|food|dinner|lunch)\b|"
    r"\b(?:repeat|re-?order)\b(?: (?:it|that|my|the)\b)?(?: last\b)?(?: order\b)?|\border (?:it|that|this) again\b|"
    r"\b(?:kal|pichl[ai]) (?:baar )?(?:wala|wali|jaisa)\b|\bpichl[ai] (?:baar|order)\b|\b(?:phir se )?wahi (?:wala|wali|phir)\b"
)
# "Cancel my last order", "bored of my usual": they name a past order and do not want it again.
_NOT_AGAIN = re.compile(
    r"\b(?:cancel|track|where|status|kahan|kaha)\b|\b(?:bored|tired|sick) of\b|\b(?:not|other than|except) (?:my |the )?usual\b"
)


def past_order(message: str) -> tuple[Literal["usual", "last"], str] | None:
    """Whether the message asks for "my usual" or "the same again", and what else it asks for.

    'same as last time but make it two' -> ('last', 'but make it two')
    """
    text = message.lower().replace("’", "'")
    if _NOT_AGAIN.search(text):
        return None
    for kind, pattern in (("usual", _USUAL), ("last", _LAST_ORDER)):
        if match := pattern.search(text):
            rest = f"{text[: match.start()]} {text[match.end() :]}"
            rest = " ".join(rest.split()).strip(" ,.!")
            nothing_else = is_vague(without_rules(rest)) and quantity(rest) is None
            return kind, "" if nothing_else else rest
    return None


# Lifts a diet that was only said in this chat. The profile still applies.
_NO_DIET = re.compile(
    r"\bi (?:do |also )?eat (?:chicken|mutton|meat|fish|eggs?|non ?-?veg|everything)\b|\bnot (?:a )?vegetarian\b|"
    r"\bnon ?-?veg (?:is )?(?:ok|okay|fine|chalega)\b|\bforget (?:the )?(?:veg|diet|jain)\b"
)


def lifts_diet(message: str) -> bool:
    return bool(_NO_DIET.search(message.lower()))


_CUISINES = {
    "chinese": "Chinese", "north indian": "North Indian", "south indian": "South Indian",
    "seafood": "Seafood", "street food": "Street Food", "desserts?": "Desserts",
}  # fmt: skip
_NOT_WANTED = (
    r"\b(?:no|not|don't|except|but|without|instead of|bored of|tired of|sick of|other than) (?:[a-z]+ ){0,2}"
)


def cuisine_named(message: str) -> str | None:
    """'chinese food, no peanuts' -> 'Chinese'. None for "anything but chinese", or when it names more than one."""
    text = message.lower().replace("’", "'")
    found = {cuisine: words for words, cuisine in _CUISINES.items() if re.search(rf"\b{words}\b", text)}
    if len(found) != 1 or re.search(_NOT_WANTED + "".join(found.values()), text):
        return None
    return next(iter(found))


def in_hinglish(message: str) -> bool:
    return len(HINGLISH_WORDS & set(re.findall(r"[a-z]+", message.lower()))) >= 1
