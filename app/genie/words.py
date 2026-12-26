"""Reads the parts of a message that decide money and safety, in English and Hinglish.

Limits, allergies, diets and "yes" are read here with plain patterns, never by the model. A model that
misreads "no peanuts" can hurt someone; a pattern is testable and gives the same answer every time.
Everything else in the message is the model's job.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from app.genie.amounts import NUMBER_WORDS, SOMEONE, party, quantity, without_people
from app.places import INDIA
from app.rules.food import ALLERGEN_WORDS, KNOWN_ALLERGENS, OTHER_FOODS, Diet, read_allergens, stricter
from app.services.catalog import CUISINE_WORDS, FILLER, SPICY, SPICY_WORDS, split_words

HINGLISH_WORDS = set(
    """
    hai hain mujhe mujhko chahiye kuch karo kardo kar dedo mein ke ka ki ko se nahi nahin haan bhai
    yaar khana accha acha achha bhook lagi mangwao mangao bina kam zyada teekha tikha andar aur wala
    wali abhi jaldi kya theek thik bhej bhejo dikhao batao hatao hata lao chahta chahti khaana
    meetha aadha krdo ek teen paanch pe dena lena de toh bhi yeh woh koi aaj kitna kitni kitne milega
    """.split()
)


@dataclass
class Heard:
    """What one message says about limits and safety. None or empty means it did not say."""

    max_total: int | None = None
    max_price: int | None = None
    max_eta: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    min_rating: float | None = None
    diet: Diet | None = None
    avoid: list[str] = field(default_factory=list)


# ------------------------------------------------------------ limits

_NOT_MONEY = r"(?!\s*(?:min|mins|minutes?|hours?|hrs?|km|stars?|people|log|plates?|k?cal|cals|calories|grams?|gms?|%)(?:\b|$))"
_LIMIT_BEFORE = re.compile(  # "under 300", "not going above 300"; "for 300" and "around 300" need three digits
    r"\b(?:under|below|less than|lower than|within|up ?to|max(?:imum)?(?: of)?|at most|cheaper than|only have|"
    r"(?:budget|limit|total)(?: is|'s| of| to|:)?|(?:spend(?: (?:exactly|only|just|about|around))?|(?:stretch|keep|increase|raise|bump|push)(?: (?:it|that|the (?:budget|limit)|my (?:budget|limit)))?(?: up)? to(?= ?(?:₹|rs)? ?\d{3})|(?:go|going) (?:as high as|to)|afford)|"
    r"(?:not|no|nothing|never|\w+n't) (?:[a-z]+ ){0,4}(?:above|over|beyond|more than|exceed\w*|cross)|"
    r"(?:for|around|about|approx(?:imately)?|roughly|almost|i have(?: only)?|i've got)(?= ?(?:₹|rs)? ?\d{3}))\s*(?:₹|rs\.?|inr|rupees?)?\s*(\d[\d,]*)\b"
    + _NOT_MONEY
)
_LIMIT_AFTER = re.compile(
    r"(\d[\d,]*)\s*(?:₹|rs\.?|rupees?|rupaye|rupay|rupaiye|/-)?\s*"
    r"(?:se kam|ke andar|ke under|(?:ke|se) (?:niche|neeche)|se (?:zyada|jyada|upar) (?:nahi|nahin|mat)|tak|max(?:imum)?\b|at most|tops\b|"
    r"or (?:less|under|below)|(?:is my |ka |ki )?(?:budget|limit)|(?:in )?total\b)"
)
# "I have 200 rupees", "₹200 lunch", "300 mein kya milega": money without a word like "under" is a limit as well.
_ANY_MONEY = re.compile(
    r"(?<!above )(?<!over )(?<!more than )(?<!at least )"
    r"(?:(?:₹|\brs\.?|\binr)\s*(\d[\d,]*)|\b(\d[\d,]*)\s*(?:₹|rs\b|rupees?|rupaye|rupay|rupaiye|bucks)|\b(\d{3,4}) (?:mein|me|k[aei]|wal[aei]|worth)\b|"
    r"\b(?:sirf|paas|only) (\d{3,4}) hai\b|"
    r"\b(\d{3,4})(?= (?:for (?:\d|two|three|four|five|six|us|both)|each|per (?:plate|dish|person|head)|a plate)\b)|"
    r"^(?:(?:ok|okay|no|then|make it|and|maybe)\W+)*(\d{3,4})(?: (?:then|max|only|(?:is )?(?:also |still )?(?:fine|ok|okay|works?|possible)))*\W*$)"  # "150 then"
)
_FROM_TO = re.compile(  # "200 to 300 rupees", "20-30 minutes": the higher one is the limit
    r"\b(?:between \d{2,5} and|\d{2,5} ?(?:-|–|to)) ?(?=(?:₹|rs\.?)? ?\d{2,5}\b)"
)
_EACH = re.compile(r"^\s*(?:rs\.?|rupees?)?\s*(?:each|per (?:plate|dish|person|head)|a plate)\b")

_MINUTES = re.compile(r"\b(\d{1,3})(?:[\s-]*(?:min|mins|minute|minutes)|m)\b(?! (?:ago|back|pehle|late)\b)")
_HALF_HOUR = re.compile(r"\b(?:half an? hour|half hour|aadha ghanta|aadhe ghante)\b")
_ONE_HOUR = re.compile(r"\b(?:an hour|one hour|1 hour|1 hr|ek ghanta|ek ghante)\b")
_BY_CLOCK = re.compile(r"\b(?:by|before) (\d{1,2})(?:[:.](\d{2}))? ?(am|pm|o'?clock)\b")
_BAJE_TAK = re.compile(r"\b(\d{1,2})(?:[:.](\d{2}))? ?(baje) (?:tak|se pehle)\b")
_LONGEST_WAIT = 180  # minutes; no delivery takes that long, so a later time is no limit

_MILD = re.compile(
    r"\b(?:not|no|non|nothing|never|without|zero|hates?|avoid|nobody|(?:any|every)thing (?:but|except)|(?<!at )least|minimal|\w+n't)[ -]"
    r"(?:(?!but\b|and\b|just\b|only\b|something\b|problem\b|issue\b|minds?\b|hold\b|enough\b)[a-z']+ ){0,3}spic[ey]\w*|\b(?:mild|bland)\b|"
    r"\b(?:kam|bina) (?:tee?kh[aie]|tikh[aie]|mirchi?)|\b(?:tee?kh[aie]|tikh[aie]|spicy|mirchi?) (?:nahi|nahin|mat|na ho|kam)\b|"
    r"\blow spice\b|\bspic[ey]\w* is (?:a )?(?:no|not|bad|out)\b(?! (?:an? )?(?:problem|issue))|\b(?:spice|chill?i)[- ]free\b|\b(?:less|low) mirchi?\b|"
    r"\b(?:easy|light|sensitive|soft) (?:on|to|with) (?:the )?(?:spic\w+|chill?i(?:es)?|mirchi?|masala)\b|"
    r"\b(?:no|without|less|low) (?:red |green )?chill?i(?:es)?\b(?! (?:paneer|chicken))"
)
_A_BIT_SPICY = re.compile(
    r"\b(?:medium|moderately|mildly|slightly|semi|kinda|thoda|a (?:bit|little)|little)[ -]?(?:spicy|teekha|tikha)\b"
)
_LESS_SPICY = re.compile(r"\b(?:less|too) (?:spicy|spice|teekha|tikha)\b")  # than the dish they talk about
LESS_THAN_USUAL = 2  # the highest spice level when there is no dish to compare with
_RATED = re.compile(  # "rated 4.5 or above", "4+ stars"
    r"\b(?:rat(?:ed|ings?)|stars?)(?: (?:is|are|of|at|least|above|over|more|than|minimum|min|should|be))* ([1-5](?:\.\d)?)\b"
    r"(?:\+| (?:or|and) (?:above|more|up|higher|better))?|\b([1-5](?:\.\d)?) ?\+?[ -]?(?:stars?|rated|ratings?)\b|"
    r"^(?:(?:ok|okay|no|then)\W+)*([1-5]\.\d)\+?(?: (?:and|or) (?:above|more|up))?(?: then| is (?:fine|ok|good))?\W*$"  # "4.5 then"
)


NO_LIMIT = re.compile(  # "ok forget the budget"
    r"\b(?:forget|ignore|skip|never ?mind|leave) (?:about )?(?:the |my )?(?:budget|price limit|limit)\b|\bno (?:budget|price limit)\b|"
    r"\b(?:budget|price|money|cost) (?:doesn't|does not|isn't|is not|is no|no) (?:matter|an? (?:issue|problem)|issue|problem|bar)\b"
)


def _money(text: str) -> dict:
    """The highest price, for the whole order or for each plate."""
    match = _LIMIT_BEFORE.search(text) or _LIMIT_AFTER.search(text) or _ANY_MONEY.search(text)
    if not match:
        return {}
    amount = int(next(filter(None, match.groups())).replace(",", ""))
    if amount < 10 and not re.search(r"₹|\brs|\binr|\brup", match[0]):
        return {}  # "max 2" are two of something
    return {"max_price" if _EACH.match(text[match.end() :]) else "max_total": amount}


def _wait(text: str, now: datetime) -> dict:
    """The longest wait in minutes."""
    if minutes := _MINUTES.search(text):
        return {"max_eta": int(minutes[1])}
    if _HALF_HOUR.search(text):
        return {"max_eta": 30}
    if _ONE_HOUR.search(text):
        return {"max_eta": 60}
    clock = _BY_CLOCK.search(text) or _BAJE_TAK.search(text)
    return {"max_eta": _minutes_until(clock, now)} if clock else {}


def _minutes_until(clock: re.Match, now: datetime) -> int | None:
    """'by 8 pm' at half past seven -> 30. Without am or pm it is the next time a clock shows that hour."""
    hour, minute, half = int(clock[1]) % 12, int(clock[2] or 0), clock[3]
    hours = {"am": [hour], "pm": [hour + 12]}.get(half, [hour, hour + 12])
    wait = min((h * 60 + minute - now.hour * 60 - now.minute) % (24 * 60) for h in hours)
    return max(wait, 1) if wait <= _LONGEST_WAIT else None


_SPICE_LEVEL = re.compile(  # "spice level max 2", "at most 3 spicy"
    r"\bspic[ey]\w*(?: level)?(?P<how>(?: (?:is|of|at|should|be|to|max(?:imum)?|min(?:imum)?|up|most|least|not|no|more|less|than|under|below|above|over|around|about))*)"
    r" (?P<level>[0-5])\b(?! ?(?:plates?|min\w*|x|people)\b)(?: ?(?:/|out of) ?5)?(?P<after> (?:max(?:imum)?|or (?:less|more|under|below|above|higher|up)))?|"
    r"\b(?P<first>max(?:imum)?|at most|(?:not|no) more than|up ?to|at least|min(?:imum)?) (?P<number>[0-5]) spic[ey]\w*(?: level)?\b"
)


def _spice(text: str) -> dict:
    if said := _SPICE_LEVEL.search(text):
        level = int(said["level"] or said["number"])
        words = f"{said['how'] or ''}{said['after'] or ''} {said['first'] or ''}"
        if re.search(
            r"\b(?:least|min\w*|higher|or up|or more|above|over)\b|(?<!not )(?<!no )\bmore than\b", words
        ):
            return {"min_spice": level}
        exact = not re.search(r"\b(?:max\w*|most|less|under|below|up|more)\b", words)
        return {"max_spice": level} | ({"min_spice": level} if exact and level else {})
    if _A_BIT_SPICY.search(text):
        return {"min_spice": 2, "max_spice": 3}
    if _MILD.search(text):
        return {"max_spice": 1}
    if not _LESS_SPICY.search(text) and SPICY_WORDS & set(split_words(text)):
        return {"min_spice": SPICY}
    return {}


def _rating(text: str) -> dict:
    stars = _RATED.search(text)
    return {"min_rating": float(next(filter(None, stars.groups())))} if stars else {}


# ------------------------------------------------------------ allergies and diet


def _any_of(*lists) -> str:
    """The longest first, so that "peanut butter" is not read as "peanut"."""
    return "|".join(sorted((re.escape(word) for words in lists for word in words), key=len, reverse=True))


# "Peanuts and milk", "peanuts, also milk", "peanuts/milk", "peanuts or even milk"
_AND = (
    r"\s*(?:[,/&+;]|\b(?:and|or|nor|aur|ya|plus)\b)(?:\s*\b(?:and|or|nor|aur|ya|plus)\b)?"
    r"\s*(?:(?:also|even|probably|to|no|any|all|the)\s+){0,3}"
)
_ALLERGEN = rf"(?:{_any_of(*ALLERGEN_WORDS.values())})s?"
_THING = rf"(?:any |the |tree[ -])?(?:{_any_of(*ALLERGEN_WORDS.values(), OTHER_FOODS)})s?"
_ONE_MORE = rf"(?:{_ALLERGEN}|onions?|garlic)"
# "No milk eggs please" is a list too. "No nuts egg biryani" is not
FOOD_LIST = rf"{_THING}(?:{_AND}{_THING}|(?:\s+{_ONE_MORE})+(?=\s*(?:$|[,.;!?]|(?:please|pls|plz|thanks|and|or|aur|in|because|since)\b)))*"
# "Peanut and egg allergy". But "butter chicken, egg allergy" wants the chicken, so only what restaurants label counts.
_LIST_BEFORE = rf"(?:{_ONE_MORE}(?:{_AND}|\s+))*{_THING}"  # "peanut kaju nahi khata" was only cashews once
AVOIDS = (
    r"\b(?:no(?: traces? of)?|neither|nor|without|avoid(?:s|ing)?|hates?|dislikes?|not a (?:big )?fan of|quit|banned|skip|bina|minus|zero|hold|(?:leave|keep) out|away from|free (?:of|from)|"
    r"cut(?:ting)? out|g[ai]ve(?:n)? up|(?:sensitive|reacts?(?: badly)?|anaphylactic) to|(?:i'm|i am|he's|she's|is) off|"
    r"(?:nothing|none|not)(?: that| which)? (?:with|ha[sv]e?|contain\w*|include\w*)|"
    r"(?:\w+n't|cannot|not|never)(?: ever| really)? (?:(?:allowed|supposed)(?: to (?:eat|have))?|eats?|have|contain|include|like|want|"
    r"do|digest|tolerate|stand|take|put|add|use|give(?: me| us| him| her)?)|(?:have|has|got)(?: an?)? (?:issues?|problems?) with|"
    r"(?:hives|rash|sick|ill|break out|reactions?) (?:from|to)|dietary restrictions?:)"
)
_AVOID_BEFORE = re.compile(rf"{AVOIDS}\s+({FOOD_LIST})\b")
_ME = r"(?:me|him|her|us|my \w+)"
_AVOID_AFTER = re.compile(
    rf"\b({_LIST_BEFORE})\s*-?\s*(?:free|(?:(?:wal[aei]|bhi|bilkul|suit) )?(?:nahi|nahin|mat)|ke bina|not (?:allowed|ok|okay)|"
    rf"(?:is|are) (?:a )?(?:no|problem|off limits|(?:bad|not good|deadly|dangerous|poison) (?:for|to))|(?:doesn't|don't) (?:suit|agree)|"
    rf"(?:makes?|gives?) (?:me|him|her)(?! (?:happy|smile|hungry))|(?:bothers?|kills?|upsets?) {_ME}|(?:can|could|will|would|might) kill {_ME}|away from {_ME})\b|"
    rf"\b(?:keep|leave) ({FOOD_LIST}) (?:out|off|away)\b"
)
# "Does it have soy? I can't have that", "if it has soy, change it": a question that says no as well.
_ASKED_AND_REFUSED = re.compile(
    rf"\b(?:have|has|got|contains?|there|any|isme(?:in)?) ({FOOD_LIST})\b[^?]*\?\W*(?:[\w']+,? ){{0,3}}"
    rf"(?:(?:can't|cannot|don't|doesn't|won't)(?: \w+)? (?:it|that|them|those|any)|rather not|(?:hope|then) (?:no|not)|avoids?|"
    rf"nahi (?:kha|chal)\w*|something else|without (?:it|that|them))\b|"
    rf"\bif (?:it|this|that|there)(?: \w+){{0,2}} (?:has|have|is|contains?) (?:any )?({FOOD_LIST})\b"
)
SOMETHING_IN_IT = re.compile(rf"\b(?:have|has|contains?|there) {FOOD_LIST}(?=\W*\?|\W*$| in\b)")
_HAS_ALLERGY = re.compile(
    rf"\b({_LIST_BEFORE})\s*-?\s*(?:to my (?:allerg(?:y|ies)|profile)|allerg(?:y|ies|ic)(?! to\b)|intoleran(?:t|ce)|"
    rf"sensitiv(?:e|ity)|issues?|problems?|se (?:allergy|problem|dikkat|takleef|pareshani))\b|\b(?=(co?eliac)\b)"
)
_ALLERGIC = re.compile(r"(?<!not )(?<!no )\ballerg(?:ic|y|ies)\b")  # "does it have nuts? I'm allergic"
# "Peanut allergy, milk too"
_ALLERGIC_TOO = re.compile(
    rf"\ballerg(?:y|ies|ic)\s*(?:,|and|&|plus)\s*(?:(?:and |plus )?(?:also|even) ({FOOD_LIST})|({FOOD_LIST}) (?:too|as well|also))\b|"
    rf"\b(?:my \w+|he|she|i) to ({FOOD_LIST})\b"  # "I'm allergic to nuts and my son to eggs"
)
ALLERGIC_TO = re.compile(
    r"(?<!not )(?<!n't )(?<!never )\b(?:allergic to|allerg(?:y|ies) to|allergy of|intolerant to)\b:?|\ballergies:|(?:^|(?<=[.,;!?] )|(?<=\bmy ))allerg(?:y|ic):|"
    rf"\ballerg(?:y|ies) (?:is|are|include)(?: to)?(?= {_THING}\b)"
)
# "I'm allergic to peanuts. Also milk." is one list
_SAME_LIST = re.compile(
    rf"[.;!]\s*(?=(?:(?:and|also|plus|or|even|aur)\s+){{1,2}}(?:to\s+)?{_THING}\s*(?:$|[,.;!/&+]|(?:and|or|aur|too|also|as|please|bhi)\b)|"
    rf"{_ALLERGEN}\s*(?:$|[,.;!/&+]|(?:and|or|aur|too|also|as well|bhi)\b))"
)
JOINED = re.compile(r"[,&/+;]|\b(?:and|or|nor|aur|ya|plus|but also|as well as)\b(?: i (?:think|guess)\b)?")
# What may stand in a list of allergies without being a food: "both peanuts and all kinds of seafood, please"
_IN_A_LIST = set(
    """
    also too even both all any some the a an of to and or other kind kinds type types sort sorts thing things like such certain
    product products item items maybe probably mostly mainly sometimes severely badly really very especially bit please now
    though only just every
    """.split()
)
_LIST_ENDS = set(
    """
    get give order i im me want need find show make suggest so but not can could would for in with because since when instead
    my we he she it you what which something anything nothing kuch bhai have has had is are do does hai hoon
    """.split()
)


def _one_by_one(sentence: str) -> Iterator[tuple[int, str]]:
    """'peanuts and milk' -> (0, 'peanuts '), (11, ' milk')"""
    start = 0
    for joint in JOINED.finditer(sentence):
        yield start, sentence[start : joint.start()]
        start = joint.end()
    yield start, sentence[start:]


def _allergic_to(text: str) -> tuple[list[str], str]:
    """The foods after "allergic to", and the text without them. Any food counts, even one restaurants do not label.

    'i am allergic to mustard and kiwi, dinner for two' -> ['mustard', 'kiwi'], 'i am , , dinner for two'
    """
    foods: list[str] = []
    while found := ALLERGIC_TO.search(text):
        end = start = found.end()
        sentence = re.split(r"[.!?]", text[start:])[0]
        for place, item in _one_by_one(sentence):
            words = list(re.finditer(r"[a-z]+", item))
            stop = next((word for word in words if word[0] in _LIST_ENDS), None)
            named = [w[0] for w in words if w[0] not in _IN_A_LIST and (not stop or w.start() < stop.start())]
            ordinary = [word for word in named if word in _ORDINARY or re.fullmatch(r"\w+ly", word)]
            # "Food colouring" is something to avoid, though "food" is not
            no_food = ordinary and (foods or ordinary == named)
            if no_food and not only_foods_to_avoid(" ".join(named)):
                break  # "allergic to nuts, thanks"
            if named:
                foods.append(" ".join(named))
                end = start + place + (stop.start() if stop else len(item))
            if stop:
                break
        text = f"{text[: found.start()]}, {text[end:]}"
    return foods, text


_PERSON = r"(?:i am|i'm|im|we are|we're|main|mai|hum|i eat|i only eat|only|pure|strictly|prefers?)"
_ONION_OR_GARLIC = r"(?:onions?|pyaa?z|garlic|lehsun|lahsun)"
_DIETS: list[tuple[re.Pattern, Diet, list[str]]] = [
    (re.compile(r"\bvegan\b|\bplant[- ]based\b|\bno animal products?\b"), "veg", ["dairy"]),
    (re.compile(r"\bjain\b|\bno root veg|\bsaa?tt?vi[ck]\b"), "jain", []),
    # Restaurants do not label onion or garlic, but Jain food has neither. "Dosa without onion" is still about a dosa.
    (
        re.compile(
            rf"\b(?:no|without|bina) {_ONION_OR_GARLIC}\W*(?:and |or |aur |ya )?(?:no |without |bina )?{_ONION_OR_GARLIC}|"
            rf"\b(?:\w+n't|not|never|cannot) (?:eat|have|touch|like|want) (?:any )?{_ONION_OR_GARLIC}|\ballergic to {_ONION_OR_GARLIC}|"
            rf"\b{_ONION_OR_GARLIC} (?:(?:and |or |aur |ya )?{_ONION_OR_GARLIC} )?(?:nahi|nahin|mat) (?:kha|chal)|"
            rf"\b(?:something|anything|food|kuch|khana|meal|lunch|dinner|dish(?:es)?) (?:without|with no|bina) {_ONION_OR_GARLIC}|"
            rf"\b{_ONION_OR_GARLIC} (?:and |or |aur |ya )?{_ONION_OR_GARLIC} (?:nahi|nahin|mat)\b|\b{_ONION_OR_GARLIC}[- ]free\b|\bbina {_ONION_OR_GARLIC} (?:ke|ka|ki|wala)\b"
        ),
        "jain",
        [],
    ),
    (re.compile(r"\begg?[ei]tarians?\b"), "eggetarian", []),
    (re.compile(r"\beggless\b"), "veg", ["egg"]),
    (re.compile(r"(?<!non )(?<!non-)(?<!not )(?<!not a )\b(?:vegetarians?|shakahari)\b"), "veg", []),
    # "veg" alone is often part of a dish name (veg biryani), so it needs a person or a meal next to it.
    (re.compile(rf"\b{_PERSON} (?:a )?veg\b|\bveg (?:hoon|hu|hain)\b"), "veg", []),
    (
        re.compile(
            r"(?<!you )\b(?:never|cannot|not|\w+n't) (?:eat|touch|have) (?:any )?(?:red )?(?:meat|non ?-?veg)\b|"
            r"\b(?:non ?-?veg|meat) (?:nahi|nahin) kha"
        ),
        "veg",
        [],
    ),
]
# "Something veg", "no meat today": a wish for this meal, until they name a dish with meat. "I'm vegetarian" is a rule.
_SOMETHING_VEG = re.compile(
    r"(?<!(?<!\d)\d )(?<!one )(?<!ek )(?<!two )(?<!and )(?<!aur )(?<!the )(?<!non )(?<!non-)\bveg (?:food|khana|meal|dinner|lunch|only|please|pls|"
    r"options?|dish(?:es)?|items?|things?|stuff|wal[aei]|hi|today|tonight)\b|^\W*veg\W*$|"
    r"\b(?:something|anything|kuch|make it|all|going|want|sirf|only|just|but) (?:pure )?veg\b(?! (?:dum|biryani|hakka|noodles?|"
    r"manchurian|thali|fried|rice|rolls?|curry|pulao|pizza|burger|momos?|sandwich|salad|soup)\b)"
)
_NO_MEAT = re.compile(
    r"(?<!there )(?<!there's )(?<!have )(?<!got )(?<!why )(?<!you )\b(?:no|not|nothing|never|without|avoid|skip|cannot|\w+n't)"
    r"(?: (?:eat|touch|have|want|like|do|any|with|into|in the mood for|red))* (?:meat|non ?-?veg(?:etarian)?)\b|"
    r"\b(?:meat|non ?-?veg)[- ](?:free|nahi|nahin|mat)\b(?: kha\w*)?|\bmeatless\b"
)


# "I eat eggs but no meat", "vegetarian, but eggs are fine"
_EGGS_ARE_FINE = re.compile(
    r"(?<!n't )(?<!not )(?<!never )(?<!no )(?<!it )(?<!this )(?<!that )(?<!you )\b(?:eats?|have|only|plus|but|and|with)(?: (?:i|we|do|can|also|eat|the))* (?:eggs?|anda)\b(?! nahi)|"
    r"\b(?:eggs?|anda)(?: (?:is|are|also|bhi|toh?))* (?:ok|okay|fine|good|allowed|chalega|chalta|kha)"
)
_NO_CHICKEN = re.compile(r"\b(?:no|not|without) (?:chicken|mutton)\b|\b(?:chicken|mutton) (?:nahi|nahin)\b")


def _eggs_but_no_meat(text: str) -> bool:
    vegetarian = any(pattern.search(text) for pattern, diet, _ in _DIETS if diet == "veg")
    no_meat = (
        vegetarian or _NO_MEAT.search(text) or _NO_CHICKEN.search(text) or re.search(r"\bveg but\b", text)
    )
    return bool(no_meat and _EGGS_ARE_FINE.search(text))


# "She is vegetarian, I want chicken biryani": that diet is for her dish only, and the model picks one for each.
_MEAT = re.compile(
    r"\b(?:meat|chicken|mutton|(?:sea ?)?fish|seafood|prawns?|crab|eggs?|rogan josh|non ?-?veg)\b"
)
_FOR_SOMEONE_ELSE = re.compile(
    rf"\b(?:she|he|they|parents|family|{SOMEONE}s?|(?:one|two|some|\d) of (?:us|them))"
    r"(?:(?:'s|'ll| will| only)?(?: is| are| eats?| wants?| needs?| prefers?| gets?| have| takes?)? (?:a |an |pure |only |something |anything )*(?:veg|vegetarian|vegan|jain|eggetarian)\b|"
    rf" (?:doesn't|does not|don't|do not|can't|won't) (?:eat|like|have|want) (?:any )?{_MEAT.pattern})|"
    r"(?<!non )(?<!non-)\b(?:veg|vegetarian|vegan|jain)(?: [a-z]+){0,2} for (?:me|her|him|them|my [a-z]+)\b|"
    r"\b(?:and|aur|plus) (?:something|anything|one|1|ek|kuch) (?:pure )?(?:veg|vegetarian|vegan|jain)"
    r"(?= (?:dish|thing|item|one|too|also|please|for)\b|\W*$)"
)


# "I'm veg, he wants butter chicken": here the one who writes is the one with the diet
_I_AM_VEG = re.compile(
    r"\b(?:i'm|i am|i eat|i only eat|me) (?:only |a |pure |strictly )*(?:veg|vegetarian|vegan|jain|eggetarian)\b|"
    r"(?<!non )(?<!non-)\b(?:veg|vegetarian|vegan|jain)(?: [a-z]+){0,2} for me\b"
)
_THEY_ARE_NOT = re.compile(
    rf"\b(?:she|he|they|him|her|them|{SOMEONE}s?)(?:'s|'ll)?(?: (?:is|are|wants?|eats?|likes?|loves?|needs?|gets?|has|have|having|prefers?|"
    rf"takes?|will|would|like|a|an|some|the|only)){{0,4}} (?:(?!allerg|intoler)[a-z]+ ){{0,2}}?(?:{_MEAT.pattern}|meat eaters?|everything|anything)\b|"
    rf"\b(?:she|he|they|{SOMEONE}s?) (?:isn't|is not|aren't|are not)(?=\W*(?:$|[,.;!]))"
)


# "Not even eggs", "she can't stand chicken", "is there egg in it?" and "chicken nahi khata" wish for no meat.
_NO_WISH_FOR_MEAT = re.compile(
    rf"\b(?:not even|never|hates?|dislikes?|\w+n't(?! mind)|(?:is|are) there|does (?:it|this|that))\b[^.,;!?]*?{_MEAT.pattern}|"
    rf"{_MEAT.pattern}\W*(?:free|nahi|nahin|mat)\b|\bavoid\W+(?:and|or|nor|aur|ya) {_MEAT.pattern}(?! for\b)"
)


def only_foods_to_avoid(text: str) -> bool:
    """ "Milk", "eggs please": what may follow in "I'm allergic to nuts, milk ...", and no "make it quick"."""
    return any(food in KNOWN_ALLERGENS or food in OTHER_FOODS for food in read_allergens([text]))


def eat_differently(message: str) -> bool:
    # "so no chicken" is not a wish for chicken
    text = _AVOID_BEFORE.sub(" avoid ", message.lower().replace("’", "'"))
    rest = _NO_WISH_FOR_MEAT.sub(" ", _FOR_SOMEONE_ELSE.sub(" ", text))
    if _FOR_SOMEONE_ELSE.search(text) and _MEAT.search(rest):
        return True
    return bool(_I_AM_VEG.search(text) and _THEY_ARE_NOT.search(_NO_WISH_FOR_MEAT.sub(" ", text)))


_ONE_FOR_THEM = re.compile(
    r"\b(?:something|anything|one|(?:a )?dish) (?:pure )?(?:veg|vegetarian|vegan|jain)(?: \w+)? for (?:my \w+|her|him|them)\b"
)


def one_for_them(message: str) -> bool:
    """ "Something veg for my wife", with his chicken on the bill already."""
    return bool(_ONE_FOR_THEM.search(message.lower()))


def i_am_veg(message: str) -> bool:
    return bool(_I_AM_VEG.search(message.lower().replace("’", "'")))


def is_meat(food: str) -> bool:
    return bool(_MEAT.search(food))


def _wants_veg(text: str) -> bool:
    """ "Something veg". But "add something veg" is about one more dish, and "two of us eat no meat" about two plates."""
    veg = _SOMETHING_VEG.search(text) or _NO_MEAT.search(text)
    return bool(veg) and not adds(text) and not party(text)


def diet_for_now(message: str) -> bool:
    """Whether its diet ends as soon as they name meat: "something veg", "my wife is vegetarian". Not "I'm vegetarian"."""
    text = _FOR_SOMEONE_ELSE.sub(" ", message.lower().replace("’", "'"))
    return not _eggs_but_no_meat(text) and not any(pattern.search(text) for pattern, *_ in _DIETS)


def wants_meat(message: str) -> bool:
    text = _AVOID_BEFORE.sub(" ", message.lower().replace("’", "'"))
    return bool(_MEAT.search(text)) and not listen(message).diet


_ONE_BY_ONE = re.compile(
    rf"\b({_ONE_MORE})\s+(?={_ONE_MORE}\b)(?<!peanut )(?<!tree )(?<!cashew )"
)  # "milk eggs"


def _diet_and_allergies(wishes: str, everything: str) -> dict:
    """An allergy counts wherever it is mentioned, also in a question. A diet has to be a wish."""
    diet: Diet | None = None
    avoid: list[str] = []
    if eat_differently(wishes):
        wishes = _I_AM_VEG.sub(" ", _FOR_SOMEONE_ELSE.sub(" ", wishes))
    for pattern, kind, also_avoid in _DIETS:
        if kind == "jain" and _MEAT.search(wishes) and "jain" not in wishes:
            continue  # "chicken biryani, I don't eat garlic" still wants the chicken
        if pattern.search(wishes) and not party(wishes):
            diet = stricter(kind, diet)
            avoid.extend(also_avoid)
    if not diet and _wants_veg(wishes):
        diet = "veg"
    if _eggs_but_no_meat(wishes) and not party(wishes):
        diet = "eggetarian"
    named = [m[m.lastindex] for p in (_AVOID_BEFORE, _AVOID_AFTER) for m in p.finditer(wishes)]
    named += [
        next(filter(None, match.groups()))
        for pattern in (_HAS_ALLERGY, _ALLERGIC_TOO, _ASKED_AND_REFUSED)
        for match in pattern.finditer(everything)
    ]
    also = r"^(?:(?:also|even|probably|to|no|any|all|the)\s+)+"
    things = [
        re.sub(also, "", thing.strip())
        for foods in named
        for thing in JOINED.split(_ONE_BY_ONE.sub(r"\1, ", foods))
    ]
    avoid.extend(read_allergens([*things, *_allergic_to(everything)[0]]))
    if not avoid and _ALLERGIC.search(everything):
        avoid = [a for a in read_allergens([everything]) if a in KNOWN_ALLERGENS]
    if diet == "jain":  # Jain friendly dishes have neither, so there is nothing left to warn about
        avoid = [a for a in avoid if a not in ("onion", "garlic")]
    return {"diet": diet, "avoid": list(dict.fromkeys(avoid))}


# "Why is there no chicken?" forbids nothing. It wants chicken
_NONE_HERE = re.compile(
    rf"\b(?:do(?:n't)? you (?:not )?have|(?:why |is |are )*(?:there(?:'s| is| are)?|you have) no) (?=(?:{'|'.join(OTHER_FOODS)})\b(?![^.!?]*\b(?:in|right)\b)[^.!?]*(?:\?|$))"
)


def _on_one_line(message: str) -> str:
    text = _SAME_LIST.sub(", ", " ".join(message.lower().replace("’", "'").split()))
    return _NONE_HERE.sub(" ", text) if "?" in text or " you " in text else text


def listen(message: str, now: datetime | None = None, first: bool = False) -> Heard:
    """Pull every limit and safety rule out of one message.

    "Is it spicy?" asks about the dish and does not wish for a spicy one, so such a sentence is left out. `first` means
    that there is no dish yet, so "less spicy" is a limit and compares nothing.
    """
    everything = _on_one_line(message)
    sentences = re.split(r"(?<=[.?!])\s+", everything)
    # "butter chicken or kung pao, which is less spicy" asks, too
    sentences = [re.sub(r"(\bor\b.*)\bwhich (?:one |dish )?(?:is|has)\b.*", r"\1", s) for s in sentences]
    asks = [
        s
        for s in sentences
        if (asks_about_it(s) or _WHICH_ONE.match(s)) and not (_SPICE_LEVEL.search(s) and "?" not in s)
    ]
    wishes = " ".join(s for s in sentences if s not in asks)
    limits = re.sub(r"(?<=\d) ?ish\b", " tak", _FROM_TO.sub("", _SPICE_LEVEL.sub(" ", wishes)))  # "200ish"
    return Heard(
        **_money(limits),
        **_wait(limits, now or datetime.now(INDIA)),
        **({"max_spice": LESS_THAN_USUAL} if first and _LESS_SPICY.search(wishes) else _spice(wishes)),
        **_rating(wishes),
        **_diet_and_allergies(wishes, everything),
    )


_WHICH_ONE = re.compile(r"(?:(?:and|so|ok|okay)\W+)*which (?:one|dish|of (?:them|these|those))\b")
_UNDERSTOOD = (
    _SPICE_LEVEL,
    *(
        _AVOID_BEFORE,
        _AVOID_AFTER,
        _ALLERGIC_TOO,
        _HAS_ALLERGY,
        _MILD,
        _LIMIT_BEFORE,
        _LIMIT_AFTER,
        _ANY_MONEY,
        _NO_MEAT,
    ),
    *(_MINUTES, _HALF_HOUR, _ONE_HOUR, _BY_CLOCK, _BAJE_TAK, _RATED),
    re.compile(r"\bfor (?:the )?(?:office|family|friends|us|me)\b"),
    re.compile(
        r"\bi (?:do |also )?eat (?:eggs?|chicken|meat|everything)\b"
    ),  # says what they eat, and orders nothing
)


def without_rules(message: str) -> str:
    """The message with every phrase that was understood taken out. What remains is about the food itself."""
    text = _allergic_to(_on_one_line(message))[1]
    for pattern in _UNDERSTOOD:
        # not a comma, because "biryani, no chicken, mutton maybe" is one dish
        text = pattern.sub(" ; ", text)
    return without_people(text)


# Words around "I am vegetarian and allergic to nuts" that ask for nothing.
_ABOUT_A_PERSON = set(
    split_words(
        """
        i'm im am we're are is has have having had been a an the my our me and or but with to of from please also too btw
        by way fyi note that just only strictly pure severe severely mild slight very really allergy allergies
        allergic allergen intolerant intolerance person family wife husband kid son daughter child mom mum dad friend
        doctor told said says guest vegetarian veg jain vegan eggetarian eggless eat don't can't cannot do not never any all no hi hello hey
        main mai mujhe hum hoon hu hun hain hai se bhi ko sirf add profile list remember chahiye khata khati khate dena dalna chalega chalta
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
    yes yess y yeah yea yep yup ya sure ok okay okey k confirm confirmed perfect done proceed great cool
    fine alright absolutely definitely correct haan han haa ji bilkul pakka awesome kk okk okie yass sold deal
    sari seri sare chalega bhejo
    """.split()
)
_YES_PHRASES = re.compile(
    r"\b(?:go (?:ahead|for it)|place (?:it|the order|order|my order)|please order|order (?:it|this|that|please|pls|plz|kar ?do|karo)|do it|let's (?:do (?:it|this)|go)|"
    r"(?:get|send|book|take|give|ship)(?: me)? (?:it|this)|that's the one|^go(?: on)?$|^(?:order|send|ship)(?: now)?$|^checkout(?: now)?(?: please)?$|"
    r"(?:sounds|looks|all) good|(?:sounds|looks) great|please do|of course|that works|works for me|"
    r"^confirm|that's right|good to go|(?:theek|thik|sahi) hai|kar ?d[oe]|de ?(?:do|dijiye)|mangwa ?(?:do|de|lo|dijiye)|mangwao|bhej ?(?:do|de|dijiye))\b"
)
AROUND_YES = set(
    """
    please pls plz thanks thank you it the my this ye yeh order place get send book take give ship now go ahead for do sounds looks good theek thik sahi checkout
    hai kar kardo karo of course that that's it's works me all right again abhi bhai yaar i am i'm and
    anyway bas convinced haha hehe lol choice pick i'll we'll is let's to mangwa mangwao lo dijiye bhej bhejdo yahi wahi vahi then chalo on de nice lovely thing sir boss buddy
    """.split()
)
_NO = re.compile(
    r"^(?:(?:actually|ok(?:ay)?|oh|hmm+|sorry|no|wait|then)\W+)*"
    r"(?:no|nope|nah|nahi|nahin|cancel(?: it| that| this| the order| karo| kar ?do)?|stop|wait|not now|never ?mind|nvm|"
    r"(?:don't|do not)(?: (?:order|place|do|send)(?: (?:it|this|that|anything|the order))?(?: yet| now)?)?|nahi chahiye|(?:i(?:'ve| have)? )?changed my mind|"
    r"(?:leave|forget|skip|scrap) (?:it|this|that)|(?:fine|good) without (?:it|that)|nothing|no way|kuch nahi|mat karo|rehne do|chhodo|chodo)"
    r"[\s.!]*(?:please|thanks|thank you)?[\s.!]*$"
)


# Made only of words that a yes may have: "is it ok", "do i get it", "get it right", "i'm all good", "order it again"
_NOT_A_YES = re.compile(
    r"^is\b|\bdo i\b|\b(?:it|that|this) right\b|\b(?:i'm|i am) (?:all )?(?:good|right)\b(?! to go)|"
    r"\b(?:do|get|send|book|place|order|take|give|ship) (?:it|that|this|the order|my order) again\b"
)


_PLAINER = (  # "check out", "ok order it for her", "good, order"
    (r"\bcheck out\b", "checkout"),
    (r"\b(order|send|book|place)( it)? for (?:her|him|them|us|everyone)\b", r"\1\2"),
    (r"^\W*(?:good|cool|nice)(?:[,.!]+| then| so| now) ?(?=(?:order|send|place it|book|ship|go)\b)", "ok "),
)


def is_yes(message: str) -> bool:
    """True only for a plain yes. "Yes but make it two" is an edit, so it is not a yes to the old preview.

    Every word has to be known here. A missed yes costs one more message; a wrong one would place an order.
    """
    text = message.lower()
    for said, plainer in _PLAINER:
        text = re.sub(said, plainer, text)
    words = re.findall(r"[a-z']+|\d+", text)
    if not words or "?" in text or _NOT_A_YES.search(" ".join(words)):
        return False
    agrees = bool(YES & set(words)) or bool(_YES_PHRASES.search(" ".join(words)))
    return agrees and all(w in YES or w in AROUND_YES for w in words)


def says_go(message: str) -> bool:
    """ "Ok leave that, place the order" has a go in it, and more than a plain yes."""
    return bool(_YES_PHRASES.search(message.lower()))


_THANKS = re.compile(
    r"^(?:(?:ok(?:ay)?|great|perfect|cool|nice|yes|haan|theek hai|acch?a)\W+)?"
    r"(?:thanks?(?: a lot| you)?|thank you(?: so much| very much)?|thx|ty|shukriya|dhanyavaa?d|(?:good)?bye|good night|see (?:you|ya))\b"
    r"(?:\W+(?:genie|bhai|yaar|bye|a lot|so much|you(?:'re| are) [a-z ]+))?\W*$|"
    r"^(?:the |that )?(?:food|it|order|meal|dosa) was (?:so |really |very )?(?:great|good|amazing|delicious|tasty|nice|awesome|yummy|perfect)\W*$"
)


def is_thanks(message: str) -> bool:
    return bool(_THANKS.match(message.strip().lower()))


def is_cancel(message: str) -> bool:
    """ "Cancel", "cancel it": a no while a bill is waiting for an answer, and an order to cancel otherwise."""
    return bool(re.search(r"(?<!\bif i )(?<!\bif we )\bcancel\b", message.lower()))


_ASKS = re.compile(
    r"^(?:(?:so|and|but|wait|ok|okay|aur|hmm+|nice|great|first|tell me|before (?:that|i order)|(?:one|quick) (?:thing|question)|"
    r"(?:that |it )?(?:sounds|looks) \w+)\W+)*(?:"
    r"(?:is|are|does|will|can(?! \w+ be\b)|has) (?:it|this|that|they|these|those|the|my)\b|"  # "can it be milder?" is a wish
    r"(?:(?:is|are) (?:[a-z']+ ){1,4}?|how )(?:spicy|mild|hot|sweet|veg|vegetarian|vegan|jain|safe|ok|okay|good|big|enough|fresh|oily)\b|"
    r"(?:how|what|when|which)\b(?! about\b).*\b(?:it|this|that|they|these|those|cart|bill|total|order)\b|"
    r"how [a-z]+ is (?:the|my)\b|what(?:'s| is) in (?:the|my)\b|"
    r"(?:kitn[aei]|kab)\b|kya (?:hai )?(?:yeh?|woh?|is(?:me(?:in)?)?)\b|(?:yeh?|woh?|isme(?:in)?)\b.*\b(?:kya|kitn[aei])\b|"
    r"(?:how )?(?:spicy|spice) (?:level|rating)\b|safe (?:for|to eat)\b|"
    r"(?:it|that|this)(?:'s| is) (?:still |so |too |very |really )*(?:spicy|mild|veg|vegetarian|jain|healthy|good|fresh|big|enough|safe)\W*\?)"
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
            r"^(?:hi+|hello|hey+|heya|yo|sup|hola|namaste|namaskar|good (?:morning|afternoon|evening))\b",
            message.strip().lower(),
        )
    )


# "My mom is cooking after all, cancel it". Not "how do I cancel it" or "don't cancel it"
_CALLS_IT_OFF = re.compile(
    r"(?<!don't )(?<!not )(?<!\bi )(?<!\bto )\bcancel (?:it|that|this|(?:the|my) order)\W*(?:(?:please|thanks|now|then)\W*)*$"
)


_LEAVES = re.compile(
    r"\b(?:leave|forget) it\b|\bnever ?mind\b|\bnvm\b|\bnot now\b|\bno,? (?:thanks|thank you)\b|\brehne do\b"
)


def is_leaving(message: str) -> bool:
    """ "Ok leave it": they do not want another suggestion."""
    return is_no(message) and bool(_LEAVES.search(message.lower()))


def is_no(message: str) -> bool:
    text = " ".join(message.lower().replace("’", "'").split())
    return bool(_NO.match(text) or ("?" not in text and _CALLS_IT_OFF.search(text)))


# ------------------------------------------------------------ is there anything to act on?

SMALL_TALK = set(
    """
    hmm hm um uh oh ah ok okay well hungry eat eating nice good better great tasty yummy delicious special whatever else different new
    hello hi hey genie namaste favourite favorite can could would will should like love have having got
    let lets just really very quickly soon kuch accha acha achha khana khaana bhook lagi lag rahi
    raha hai hain mujhe mujhko chahiye do dedo de karo kar kardo mangwa mangao mangwao manga bhej
    bhejo bhejna bhejdo yaar bhai aaj abhi wala wali lao khilao krdo we us you your u pls plz thing things looking
    feel feeling craving mood am are be recommend suggest suggestion choose choice pick decide help what wow interesting lol haha
    which here there menu options available popular famous specials feed bored tired usual stuff
    sa si na batao bolo zara thoda venum beku kavali
    one everyone everybody all both them together share each enough team office family group party table people log aa keep total
    rahe feeding re rupee rupees rs bucks starter appetizer main course brunch evening morning afternoon yo sup hola
    hosting host kitty coming visiting logon liye ke ka ki myself leave change reset fresh forget said mean meant it as no fine start sorry
    mine his hers theirs he she him her them already ate guest idea clue hour
    another again trending bestseller chef most ordered random birthday anniversary celebration celebrate date night movie match picnic
    """.split()
)
# Words that end a list of allergies: "I'm allergic to nuts, dinner for two under 300"
_ORDINARY = (
    FILLER
    | SMALL_TALK
    | HINGLISH_WORDS
    | YES
    | AROUND_YES
    | set(NUMBER_WORDS)
    | {*CUISINE_WORDS, *SPICY_WORDS}
)
_ORDINARY |= set(
    """
    above actually alert also always anaphylactic approx around arriving asap bas below bro btw budget bus by careful cheap check
    cheapest danger dangerous delivered delivery epipen etc ever extra fast fyi highly honestly hospital hour idea ideas if
    immediately important indian kindly last less life lot max min mind mins minutes more nearby never nope north note noted
    out possible quick rated remember repeat rest roughly rush samjhe serious seriously similar snacks south star stars starving
    strict surprise tak than threatening time traces under up upto warning way within
    bad beware big cheers crispy crunchy day fancy filling handle online ordering pay plate plates portion portions premium
    pretty regards rich suggestions terrible value veg vegetarian vegan jain eggetarian non sirf
    """.split()
)
# The user hands over the choice. That is an answer, not a vague request, so it is acted on.
_YOUR_CALL = re.compile(
    r"\b(?:surprise me|(?<!would )(?<!do )(?<!did )you (?:choose|decide|pick)|your (?:choice|call|pick|favou?rite|suggestion|recommendation)|anything is fine|(?:does(?:n't| not)|don't) (?:matter|mind|care)|either(?: one)?(?: is fine)?|kuch bhi|dealer's choice|up to you|"
    r"what you(?:'d| would) (?:have|pick|get|order|eat)|"
    r"whatever (?:you (?:like|think|want|say|recommend|suggest|have|got)|you've got|is (?:there|available|(?:the )?(?:closest|nearest|most similar))))\b"
)


_ANY_WILL_DO = re.compile(
    r"\W*(?:(?:ok(?:ay)?|fine|sure|yeah|well)\W+)*(?:any(?:thing|one| one| of them)?|whatever|koi bhi)(?:\W+(?:ok(?:ay)?|fine|sure|then|works))*\W*"
)


def any_will_do(message: str) -> bool:
    """ "Any one", with dishes on screen. "Fine, whatever", with a bill."""
    return bool(_ANY_WILL_DO.fullmatch(message.lower()))


def leaves_it_to_you(message: str) -> bool:
    return bool(_YOUR_CALL.search(message.lower())) or any_will_do(message)


_POINTS_BACK = re.compile(
    r"\b(?:(?:make|change|set) (?:it|that|them|this)|double (?:it|that)|(?:the )?same (?:thing|one|again)?|swap (?:it|that|this)|"
    r"remove (?:it|that|this)|one more|another one|(?<!for )(?<!for the )(?:two|three|2|3) of (?:it|that|those|them)|isko|usko|iska)\b"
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


_ORDINALS = {
    "first": 0, "1st": 0, "pehla": 0, "pehli": 0, "pehle": 0, "second": 1, "2nd": 1, "doosra": 1, "doosri": 1, "middle": 1,
    "dusra": 1, "dusri": 1, "third": 2, "3rd": 2, "teesra": 2, "teesri": 2, "last": -1, "aakhri": -1,
}  # fmt: skip
_AROUND_CHOICE = set(
    "the one ones option number wala wali dish plate plates portion portions x ll with instead add cart".split()
)
# "2" or "I'll go with 3", under three dishes to choose from
_BY_NUMBER = re.compile(r"\W*(?:(?:ok|i'll|go with|pick|choose)\W+)*(?:(?:option|number|no) ?)?([1-3])\W*")


def ordinal(message: str) -> int | None:
    """'does the first one have milk?' -> 0, 'and the last one?' -> -1. None when it names none or several."""
    if number := re.search(r"\b(?:number|option) ?([1-3])\b", message.lower()):
        return int(number[1]) - 1
    places = {_ORDINALS[w] for w in re.findall(r"[a-z]+|\d+(?:st|nd|rd)", message.lower()) if w in _ORDINALS}
    return places.pop() if len(places) == 1 else None


_ALL_OF_THEM = re.compile(
    r"\W*(?:(?:ok|okay|yes|i'll|i want|i'd like|give me|get|add|take|order|have)\W+)*(?:the )?(?:(?P<two>(?:first|last) (?:two|2))|"
    r"(?P<both>both(?: of (?:them|these))?)|all(?: (?:three|3|of (?:them|these)|these))?|one of each|them all)\W*(?:please)?\W*"
)


def several_options(message: str, count: int) -> list[int]:
    """'second and third' -> [1, 2], 'the first two' -> [0, 1], 'both' of two -> [0, 1]. Empty for one, or when it says
    anything else."""
    text = message.lower()
    if everything := _ALL_OF_THEM.fullmatch(text):
        two = everything["two"]
        all_of_them = list(range(count))
        if two:
            return all_of_them[:2] if two.startswith("first") else all_of_them[-2:]
        return [] if everything["both"] and count != 2 else all_of_them
    words = re.findall(r"[a-z]+|\d+(?:st|nd|rd)?", text)
    places = sorted({_ORDINALS[w] % count for w in words if w in _ORDINALS})
    around = _AROUND_CHOICE | YES | AROUND_YES | FILLER | SMALL_TALK
    only_that = all(w in _ORDINALS or w in around for w in words) and "?" not in text
    return places if len(places) > 1 and only_that else []


def which_option(message: str) -> int | None:
    """'the second one, two plates' -> 1. None when it says more than which one and how many, or "the first two"."""
    if number := _BY_NUMBER.fullmatch(message.lower()):
        return int(number[1]) - 1
    words = re.findall(r"[a-z]+|\d+(?:st|nd|rd)?", message.lower())
    pick = ordinal(message)
    rest = [w for w in words if w not in _ORDINALS and w not in _AROUND_CHOICE and w not in NUMBER_WORDS]
    several = re.search(r"\b(?:first|last) (?:[2-9]|two|three)\b", message.lower())
    around = YES | AROUND_YES | FILLER | SMALL_TALK
    if several or not all(word.isdigit() or word in around for word in rest):
        return None
    return pick


# Where a second edit starts: "change it to 4 | add a medu vada".
_NEXT_EDIT = re.compile(
    r"\s*(?:,|\band\b|\baur\b|\bthen\b|\balso\b)+\s*"
    r"(?=(?:also |then )?(?:add|remove|delete|swap|replace|change|make|hata ?o|badlo)\b)"
)


def clauses(message: str) -> list[str]:
    return [part for part in _NEXT_EDIT.split(message.lower()) if part and part.strip()]


_ADDS = re.compile(  # and a dessert or a drink goes with a meal, unless it is "instead"
    r"\b(?:add|(?<!is )also|plus|bhi|along with|(?:goes )?with (?:it|this|that)|one more|as well|(?:on the|a) side|"
    r"to (?:that|it|my (?:cart|order)))\b|\btoo\W*(?:please\W*)?$|^(?:and|aur|with) (?!(?:s?he|they|it|i|we|my|is|are|does|how|what|when|no|not|for|under)\b)(?!.*\b(?:less|instead|cheaper|milder)\b)|"
    r"\b(?:desserts?|something sweet|meetha|drinks?|coffee|tea|chai|lassi|juice)\b(?!.*\binstead\b)"
)


def adds(message: str) -> bool:
    """ "Add a gulab jamun too": what is in the cart has to stay."""
    return bool(_ADDS.search(message.lower()))


_USUAL = re.compile(
    r"\b(?:my |the )?usual\b(?! (?:size|way|price|amount|portion|place|time))|\bwhat i (?:always|usually|normally) (?:have|get|order|eat|take)\b|\b(?:hamesha|roz) (?:wala|wali)\b"
)
_LAST_ORDER = re.compile(
    r"\bsame (?:as|like) (?:last time|before|yesterday)\b|\b(?:the )?same (?:order |thing )?again\b|"
    r"\b(?:my |the )?(?:last|previous) order\b|\b(?:like|had|got|ordered|from) last time\b|"
    r"\byesterday'?s (?:order|one|food|dinner|lunch|meal|thing)\b|\bwhat (?:i|we) (?:had|ordered|got|ate)\b(?: (?:yesterday|before|earlier|last \w+))?|"
    r"\b(?:repeat|re-?order)\b(?: (?:it|that|my|the)\b)?(?: last\b)?(?: order\b)?|\border (?:it|that|this|the last one) again\b|^\W*(?:please )?order again\W*$|"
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
    r"\b(?:non ?-?veg|eggs?|chicken|meat) (?:(?:is|are) )?(?:also )?(?:ok|okay|fine|alright|allowed|chalega)\b|\bforget (?:the )?(?:veg|diet|jain)\b"
)


def lifts_diet(message: str) -> bool:
    return bool(_NO_DIET.search(message.lower()))


_CUISINES = {
    "chinese": "Chinese", "north indian": "North Indian", "south indian": "South Indian",
    "seafood": "Seafood", "street food": "Street Food", "(?:desserts?|sweets)": "Desserts",
}  # fmt: skip
_NOT_WANTED = r"\b(?:no|not|nothing|don't|except|but|without|instead of|bored of|tired of|sick of|other than) (?:[a-z]+ ){0,2}"


def cuisine_named(message: str) -> str | None:
    """'chinese food, no peanuts' -> 'Chinese'. None for "anything but chinese", or when it names more than one."""
    text = message.lower().replace("’", "'")
    found = {cuisine: words for words, cuisine in _CUISINES.items() if re.search(rf"\b{words}\b", text)}
    if len(found) != 1 or re.search(_NOT_WANTED + "".join(found.values()), text):
        return None
    return next(iter(found))


def in_hinglish(message: str) -> bool:
    return len(HINGLISH_WORDS & set(re.findall(r"[a-z]+", message.lower()))) >= 1
