"""Brings a message into the form that the patterns read: Latin letters, no pictures, no typing mistakes that matter.

Hindi typed in Devanagari becomes Hinglish, for the words that matter in an order: yes and no, limits, food rules, and
what is on the menus. A word that is not listed stays as it was typed, and the model can still read it.
"""

import difflib
import re
import unicodedata

from app.genie.foods import end_the_rule
from app.services.catalog import as_on_menus

_PICTURES = {
    "🍕": "pizza", "🍔": "burger", "🍜": "noodles", "🍝": "pasta", "🍚": "rice", "🥗": "salad", "🍗": "chicken", "🍤": "prawns",
    "🦐": "prawns", "🐟": "fish", "🦀": "crab", "🍰": "dessert", "🍨": "dessert", "🍮": "dessert", "🌶": "spicy", "☕": "coffee",
    "👍": "yes", "✅": "yes", "👌": "yes", "👎": "no", "❌": "no",
}  # fmt: skip

_PAIRS = """
    हां haan  जी ji  ठीक theek  नहीं nahi  नही nahi  मत mat  रद्द cancel  कैंसल cancel  कैंसिल cancel
    के ke  का ka  की ki  को ko  में mein  से se  अंदर andar  अन्दर andar  नीचे neeche  तक tak  कम kam  ज्यादा zyada
    रुपये rupaye  रुपए rupaye  रूपये rupaye  मिनट minute  घंटे ghante  आधे aadhe
    एक ek  दो do  तीन teen  चार char  पांच paanch  प्लेट plate
    मैं main  हूं hoon  है hai  मुझे mujhe  मुझको mujhko  चाहिए chahiye  चाहिये chahiye  कुछ kuch  और aur  भी bhi  भाई bhai
    खाना khana  भूख bhook  लगी lagi  भेजो bhejo  भेज bhej  मंगवाओ mangwao  मंगाओ mangao  कर kar  करो karo  दीजिए dedo
    ऑर्डर order  आर्डर order  कहां kahan  हटा hata  हटाओ hatao  बदल badal  वाला wala  वाली wali  कल kal  वही wahi  अभी abhi

    शाकाहारी vegetarian  वेज veg  जैन jain  वीगन vegan  एलर्जी allergy  बिना bina
    मूंगफली peanut  दूध milk  दही curd  मक्खन butter  घी ghee  अंडा egg  अंडे egg  काजू cashew  बादाम almond  मेवे nuts
    झींगा prawn  केकड़ा crab  सोया soya  गेहूं wheat  मैदा maida  ग्लूटेन gluten  प्याज onion  लहसुन garlic  सरसों mustard
    तीखा teekha  मसालेदार spicy  मिर्च mirch  मीठा meetha  हल्का light

    डोसा dosa  मसाला masala  इडली idli  सांभर sambar  वडा vada  बिरयानी biryani  पनीर paneer  दाल dal  मखनी makhani
    पाव pav  भाजी bhaji  पानी pani  पूरी puri  छोले chole  भटूरे bhature  पराठा paratha  आलू aloo  चावल rice
    गुलाब gulab  जामुन jamun  थाली thali  नूडल्स noodles  चाट chaat  रोल roll  टिक्का tikka  बटर butter  करी curry
    खिचडी khichdi  उपमा upma  चिकन chicken  मटन mutton  मछली fish  मंचूरियन manchurian  फ्राइड fried  राइस rice
""".split()

# A typing mistake in one of these changes what happens: "no penuts", "chnge it".
_IMPORTANT = """
    make change remove cancel order something without under allergic allergy vegetarian spicy peanut peanuts gluten dairy
    cashew double swap instead actually
""".split()


_NUMBERS = {
    "a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "panch": 5,
}  # fmt: skip
_TENS = {"ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60}


def _hundreds(said: re.Match) -> str:
    number = _NUMBERS.get(said[1].lower()) or int(said[1])
    return str(number * 100 + (50 if said[2] else 0))


_SAME_AS = (
    (  # "under three hundred", "do sau pachas"
        re.compile(rf"\b({'|'.join(_NUMBERS)}|\d) (?:hundred|sau)\b(?:(?: and)? (fifty|pachaa?s)\b)?", re.I),
        _hundreds,
    ),
    (re.compile(r"\b(\d{1,2}(?:\.\d)?)k\b", re.I), lambda said: str(int(float(said[1]) * 1000))),  # "1.5k"
    (re.compile(rf"\b({'|'.join(_TENS)})(?= min)", re.I), lambda said: str(_TENS[said[1].lower()])),
    (  # "make one of them mysore"
        re.compile(
            r"\bmake (one|two|\d) of (?:them|those|these) (?:an? )?(?=[a-z])(?!(?:veg|vegetarian|jain|vegan|large|regular|combo|special)\b)",
            re.I,
        ),
        r"swap \1 of them for ",
    ),
    # "5 pieces, not 5 plates": nobody says how many pieces are on a plate
    (re.compile(r"\b\d+ (?:pcs|pieces?)\b.*?\bnot \d* ?plates?\b", re.I), "make it 1 plate"),
    (re.compile(r"\bx ?(\d{1,2})\b|\b(\d{1,2}) ?(?:x|pcs|pieces?|nos)\b", re.I), r"\1\2 plates"),
    (
        re.compile(rf"\b({'|'.join(w for w in _NUMBERS if len(w) > 1)}) (?:pcs|pieces?|nos)\b", re.I),
        r"\1 plates",
    ),
    (re.compile(r"\bqty\b", re.I), "quantity"),
    (
        re.compile(rf"\b(the [a-z]+) one (?=(?:\d|{'|'.join(w for w in _NUMBERS if len(w) > 2)})\b)", re.I),
        r"\1 ",
    ),
    (re.compile(r"\b(?:i'll|i will) have (?=(?:it|this|that)\W*$)", re.I), "I'll take "),
    (re.compile(r"\b(theek|thik|sahi|acch?a) h\b", re.I), r"\1 hai"),
    (re.compile(r"\bmake (it|that) (?:a )?single\b", re.I), r"make \1 one"),
    (re.compile(rf"^(?:how|what) about (?=(?:\d|{'|'.join(_NUMBERS)}) (?:of|plates?)\b)", re.I), "make it "),
    (re.compile(r"\bred meat\b", re.I), "mutton"),
    (re.compile(r"\bill (?=(?:take|have|go|get|try|eat|order|be|just|pay)\b)", re.I), "I'll "),
    (
        re.compile(r"^\W*(?:no|nahi)[, ]+(?=i (?:said|meant?|asked)\b)", re.I),
        "",
    ),  # "no I said paneer, not pani puri"
    (
        re.compile(
            r"\bspic[ey]\w*(?: (?:food|stuff|things|dishes))? (?:doesn't|does not|don't|do not|isn't|is not) (?:really )?"
            r"(?:suit|agree|sit|work|for|good for|my thing)\b[^.,!?]*",
            re.I,
        ),
        "not spicy",
    ),
    # "no chicken?", after "nothing matches 'chicken 65'", is a question and no rule
    (
        re.compile(
            r"^\W*(?:(?:so|oh|ok|okay|really|what|wait)\W+)*no (chicken|mutton|fish|paneer|rice)\?", re.I
        ),
        r"do you have \1?",
    ),
    (re.compile(r"\bbowl(s?) of\b", re.I), r"plate\1 of"),
    (re.compile(r"<=? ?(?=(?:₹|rs\.? ?)?\d)", re.I), "under "),
    (
        re.compile(r"\beta (?:under|below|within|less than|max) (\d{1,3})\b(?! ?min)", re.I),
        r"within \1 minutes",
    ),
    # "3 things: idli, vada"
    (re.compile(r"\b(?:\d|two|three|four) (?:things|items|dishes)\b(?=\W*[:,-])", re.I), ""),
    (
        re.compile(
            r"\binstead of (?:the |my )?([a-z ]+?),? (?:get|give|add|send|i want)(?: me)? (?!\d)", re.I
        ),
        r"swap \1 for ",
    ),
    (re.compile(r"\b([a-z]+(?: [a-z]+)?) ki jagah\b", re.I), r"swap \1 for"),
    (re.compile(r"\bmake the ([a-z]+(?: [a-z]+)?) an? (?=[a-z])", re.I), r"swap the \1 for "),
    (re.compile(r"\bdo (log|bande|jan[ae]|dost)\b", re.I), r"2 \1"),
    (re.compile(r"\b(\w+) (banda|bande|log|dost) aur\b", re.I), r"\1 more \2"),  # "ek banda aur aa raha hai"
    (re.compile(r"\bplain (food|stuff|things|meals?)\b", re.I), r"mild \1"),
    (  # "something for my wife who's veg"
        re.compile(
            r"\b(something|anything|one|dish) for (my \w+),? who(?:'?s| is) (?:a |an )?(veg|vegetarian|vegan|jain)\b",
            re.I,
        ),
        r"\1 \3 for \2",
    ),
    (re.compile(r"\bpyaa?z\b", re.I), "onion"),
    (re.compile(r"\bpotato(?:es)?\b", re.I), "aloo"),
    (re.compile(r"\blentils?\b", re.I), "dal"),
    (re.compile(r"\bchick ?peas?\b", re.I), "chole"),
    (re.compile(r"\bl[ea]h?sun\b", re.I), "garlic"),
    (
        re.compile(
            r"\b(?:from (?:the )?south|south (?:style|food)|(?:udupi|andhra|kerala|tamil) (?:food|style|dish\w*))\b",
            re.I,
        ),
        "south indian",
    ),
    (re.compile(r"\b(?:punjabi|mughlai)\b", re.I), "north indian"),
    (  # the only other kitchen here
        re.compile(
            r"\b(?:(?:not|n't|no) (?:really )?(?:in the mood for|feeling(?: like)?|up for|want)|not|no|non|nothing|but|than|except|"
            r"tired of|bored (?:of|with)|sick of|enough of)[- ](?:any |more )?indian\b(?: (?:food|khana|dish(?:es)?|stuff))?|"
            r"\bindian (?:food |khana )?(?:nahi|nahin|mat)\b|\b(?:asian|oriental|international|foreign)\b",
            re.I,
        ),
        "chinese",
    ),
    (re.compile(r"\b(?:fast|junk) food\b", re.I), "street food"),
    (re.compile(r"\bcheesy\b", re.I), "cheese"),
    (re.compile(r"\b(?:something |anything )?from the (?:sea|ocean)\b", re.I), "seafood"),
    (re.compile(r"\bsweeter\b", re.I), "sweet"),
    (re.compile(r"\btea[ -]?time\b", re.I), "evening"),
    (re.compile(r"\b[ae]l+[aei]r[gj]i(?:c|k|ck)\b", re.I), "allergic"),  # "alergik", "allergick"
    (re.compile(r"\b[ae]l+[aei]r[gj](?:i|ee?)\b", re.I), "allergy"),
    (re.compile(r"\bintol\w*nt\b", re.I), "intolerant"),
    (
        re.compile(
            r"^\W*(no|nah|nahi) (fish|chicken|mutton|paneer|prawns?|egg|veg) only(?=\W*(?:please|pls)?\W*$)",
            re.I,
        ),
        r"\1, \2 only",
    ),
    (re.compile(r"\b(idl[iy]) ([vw]ada)\b", re.I), r"\1 and \2"),  # two dishes that are named in one breath
    (re.compile(r"\b(daa?l|chole) (rice|chawal)\b", re.I), r"\1 and rice"),
    (re.compile(r"\b(?:not|nothing)(?: (?:too|so|very|that))? heavy\b|\bhalka[- ]phulka\b", re.I), "light"),
)


_SHORT = {
    "prize": "price", "prise": "price", "u": "you", "ur": "your", "r": "are", "n": "and", "wat": "what", "wht": "what", "hav": "have", "hv": "have", "gud": "good",
    "dont": "don't", "doesnt": "doesn't", "didnt": "didn't", "cant": "can't", "wont": "won't", "isnt": "isn't", "arent": "aren't",
    "im": "I'm", "ive": "I've", "lets": "let's", "thats": "that's", "whats": "what's", "shes": "she's", "hes": "he's", "theres": "there's",
    "sth": "something", "smth": "something", "smthing": "something", "abt": "about", "bcz": "because", "wid": "with",
}  # fmt: skip


def _said_long(word: re.Match) -> str:
    return word[1] if word[1][-1].lower() == word[2].lower() else word[0]


def tidy(message: str) -> str:
    """'🌶️ dosa, no penuts' -> 'spicy dosa, no peanuts', 'wat do u hav' -> 'what do you have'"""
    text = _typed_right(in_latin(_without_pictures(message)))
    text = re.sub(r"\b[A-Za-z']+\b", lambda word: _SHORT.get(word[0].lower(), word[0]), text)
    text = re.sub(r"([A-Za-z])\1{2,}", r"\1", text)  # "yesss plsss"
    text = re.sub(r"\b(okay|yes|sure|pls|yep|no|haan)([a-z])\b", _said_long, text, flags=re.I)  # "okayy"
    for said, meant in _SAME_AS:
        text = said.sub(meant, text)
    return end_the_rule(_each_by_its_name(as_on_menus(text)))


_KIND = r"(veg|non ?-?veg|chicken|mutton|egg|paneer|prawn|fish|large|small)"
_NOUN = r"(biryani|dosa|roll|thali|fried rice|curry|noodles|pizza|burger)s?"
_MANY = r"((?:an?|one|two|three|four|five|six|ek|do|\d{1,2}) )"
_BOTH_KINDS = re.compile(
    rf"\b{_MANY}{_KIND},?(?: and| &| aur| plus)? {_MANY}{_KIND} {_NOUN}\b", re.IGNORECASE
)
_KINDS_AFTER = re.compile(
    rf"\b(?:[a-z0-9]+ )?{_NOUN}(?: for [a-z0-9]+(?: people| of us)?)?\W+{_MANY}{_KIND},?(?: and| &| aur)? {_MANY}{_KIND}\b",
    re.IGNORECASE,
)


def _each_by_its_name(text: str) -> str:
    """'one veg and one chicken biryani' -> 'one veg biryani and one chicken biryani'. It once brought the chicken only."""
    text = _KINDS_AFTER.sub(r"\2\3 \1 and \4\5 \1", text)
    while (
        named := _BOTH_KINDS.sub(r"\1\2 \5 and \3\4 \5", text)
    ) != text:  # "one egg, one veg and one chicken biryani"
        text = named
    return text


def _without_pictures(message: str) -> str:
    message = re.sub(r"(?m)^\s*(?:[-•*–]|\d[.)])\s+(?=\w)", "", message)  # a list, line by line
    message = re.sub(r"(?<=\w)\s*\n\s*", ". ", message.strip())
    message = re.sub(r"(?<=[^\W\d]) +[-–—]+ +(?=\d)", " ", message)  # "idli - 2"
    message = re.sub(r"(?<=\w) +[-–—]+ +(?=[^\W\d])", ", ", message)  # "no nuts - egg biryani"
    for picture, word in _PICTURES.items():
        message = message.replace(picture, f" {word} ")
    return " ".join(re.sub(r"[\ufe0f\u200d\U0001f3fb-\U0001f3ff()\[\]\"“”*]", " ", message).split())


# The same word is typed in several ways: हाँ and हां, प्याज़ and प्याज. All of them are looked up in one form.
_ONE_FORM = str.maketrans({"ँ": "ं", "़": None, "।": ".", **{chr(0x966 + n): str(n) for n in range(10)}})


def _one_form(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(_ONE_FORM)


_LATIN = {_one_form(hindi): latin for hindi, latin in zip(_PAIRS[::2], _PAIRS[1::2], strict=True)}
_DEVANAGARI = re.compile(r"[\u0900-\u0963\u0970-\u097f]+")


def in_latin(message: str) -> str:
    """'मुझे ३०० के अंदर कुछ तीखा चाहिए' -> 'mujhe 300 ke andar kuch teekha chahiye'"""
    if not _DEVANAGARI.search(message):
        return message
    return _DEVANAGARI.sub(lambda word: _LATIN.get(word[0], word[0]), _one_form(message))


def _typed_right(message: str) -> str:
    """'mke it 2, no penuts' -> 'make it 2, no peanuts'. Never for "makes" or "changed", which are other words."""

    def fix(word: re.Match) -> str:
        typed = "dairy" if word[0].lower() == "diary" else word[0].lower()
        same_start = [w for w in _IMPORTANT if w[0] == typed[0]]
        close = difflib.get_close_matches(typed, same_start, n=1, cutoff=0.84)
        return close[0] if close and (typed == close[0] or not typed.startswith(close[0][:-1])) else word[0]

    return re.sub(r"[A-Za-z]{3,}", fix, message)
