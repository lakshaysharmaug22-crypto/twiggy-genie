"""Which words of a message name food.

Only these are worth a search. "Are you ChatGPT?" once got the answer "Nothing in Bengaluru matches 'chatgpt'", because
every unknown word counted as a dish.
"""

import re
from collections.abc import Iterator

from app.genie.amounts import COUNT, NUMBER_WORDS, party, quantity, without_people
from app.genie.words import (
    ALLERGIC_TO,
    AVOIDS,
    FOOD_LIST,
    JOINED,
    SOMETHING_IN_IT,
    only_foods_to_avoid,
    without_rules,
)
from app.rules.food import ALLERGEN_WORDS, OTHER_FOODS
from app.services.catalog import CUISINE_WORDS, SIZES, closest_spelling, split_words

# Every word in a dish name on Twiggy's menus, and the cuisines. A test compares this with the dataset.
ON_MENUS = set(
    """
    aloo bhaji bhature bhel biryani bowl brownie butter chaat chettinad chicken chikki chilli chocolate chole coastal
    crab curry custard dabeli dal dosa dum egg fish fried fruit fry grilled gulab hakka hyderabadi idli jamun jeera josh
    kadai kathi khichdi kung lemon makhani manchurian masala medu millet mutton mysore noodle paneer pani pao paratha pav
    peanut prawn puri quinoa rasmalai rava rice rogan roll salad sambar schezwan sprout thali tikka upma vada
    chinese seafood
    """.split()
)
# What people ask for that no restaurant here has. Genie should say so by name.
NOT_HERE = set(
    split_words(
        """
        pizza burger sushi pasta spaghetti momo dumpling sandwich wrap shawarma falafel hummus kebab kabab taco burrito ramen
        soup steak bacon sausage fries chips omelette omelet pancake waffle toast bread cheese cake pastry cookie donut
        doughnut muffin kulfi jalebi ladoo laddu barfi burfi halwa kheer samosa kachori pakora poha maggi naan roti chapati
        kulcha rajma kadhi korma kurma tandoori haleem nihari keema lassi raita papad pickle coffee tea chai juice coke cola
        pepsi soda drink shake milkshake smoothie beer wine icecream popcorn oats dhokla misal modak appam uttapam pongal
        lamb beef pork turkey duck thai italian mexican japanese korean lebanese continental
        palak spinach gobi gobhi bhindi baingan mushroom corn methi mutter matar malai kofta lauki tofu chaap curd yogurt
        buttermilk chaas lemonade falooda faluda tikki cutlet pakoda bonda bajji puttu idiyappam parotta phulka bhakri
        water gujarati bengali rajasthani maharashtrian kashmiri goan
        sabudana thepla khandvi undhiyu litti pulao pulav lasagna lasagne risotto nachos quesadilla frankie spring plain tadka
        kfc domino mcdonald starbuck subway haldiram
        sev dahi papdi papri batata ghee tomato shahi saag sarson sabzi sabji bhurji lababdar jalfrezi kolhapuri vindaloo
        rasgulla rasgolla sandesh peda katli shrikhand basundi payasam phirni rabri rabdi malpua ghevar gujiya
        lollipop wings nuggets seekh galouti usal fafda khaman handvo pesarattu podi rasam kothu kerala malabar
        sharbat thandai mojito mango lobster salmon tuna pomfret squid paan
        """
    )
)
DIET_WORDS = {"veg", "vegetarian", "jain"}
# Ordinary words that are one letter away from a menu word: "price" is not a typing mistake for "rice".
_NOT_A_TYPO = set(
    """
    better bhai bitter brown butler button buttons chat chick chill chilling coast cutter deal deals dial drum dumb dump friend
    friends fury grill hole holes mustard panic price prices thai troll
    """.split()
)
_PLACE = re.compile(  # "Dosa Junction 7", with or without its number, and cuisines of two words
    r"\b(?:north|south) indian\b|\bstreet food\b|\b(?:biryani|chaat|coastal|desi|dosa|dragon|green|grill|masala|royal|spice|sweet|tadka|tiffin|urban) "
    r"(?:cafe|co|corner|darbar|express|house|hub|junction|kitchen|point)\b(?: \d+)?"
)
_AND = re.compile(
    r"[.!?](?=\s)|,|\+|&|\band\b|\baur\b|\bwith\b|\bor\b|"
    r"\b(?:i|s?he)(?:'ll|'d)? (?:wants?|needs?|likes?|gets?|has|(?:will )?have)\b|\bfor (?:me|her|him)\b"  # "she wants noodles i want chicken"
)
_NEXT_ONE = re.compile(  # "2 dosas 1 filter coffee"
    rf"(?<=[a-z])\s+(?=(?:\d{{1,2}}|{'|'.join(NUMBER_WORDS)})\s+(?:plates? (?:of )?)?([a-z]+)(?: ([a-z]+))?)"
)
_AMOUNT_LAST = re.compile(r"[a-z] (?!65\b)(\d{1,2})\W*$")  # "gulab jamun 4", but "chicken 65" is a dish
_EACH = re.compile(rf"\b{COUNT} (?:plates? )?(?:of )?each\b")  # "gulab jamun and rasmalai, 2 each"


def is_a_place(text: str) -> bool:
    """'sweet corner 85' and 'dosa junction', and not 'masala dosa'."""
    return bool(_PLACE.fullmatch(text)) and not re.search(r"indian|street food", text)


def as_food(word: str) -> str | None:
    """The word as menus write it: 'dosas' -> 'dosa', 'biriyani' -> 'biryani'. None when it does not name food."""
    plain = (split_words(word) or [word])[0]  # "non-veg" is two words
    known = ON_MENUS | NOT_HERE | CUISINE_WORDS.keys()
    if plain in known or word in _NOT_A_TYPO:
        return plain if plain in known else None
    close = closest_spelling([plain], ON_MENUS)
    return " ".join(close) if set(close) <= ON_MENUS else None


# What somebody may be allergic to. On the menus are also dal, fruit and the like, which nobody labels.
_AVOIDED = {word for words in ALLERGEN_WORDS.values() for word in words} | set(OTHER_FOODS)
_AVOIDED_TOO = set("dal fruit chocolate lemon custard millet quinoa chilli masala sprout chole salad".split())
_ONE_PLEASE = re.compile(r"\b(?:please|pls|plz|chahiye|an?|one|two|ek|do|\d+)\b")
_RULE = re.compile(rf"(?P<no>{AVOIDS})\s+|(?:{ALLERGIC_TO.pattern})\s+")
_GAP = re.compile(r"\s*(?P<joiner>[,:;&]|\band\b|\baur\b)\s*|\s+")


def _names_a_dish(text: str, after_a_comma: bool = True) -> bool:
    """ "Egg biryani", "butter chicken", "idli" and "dal please" are dishes. "Egg", "dal" and "peanut butter" may be
    one more thing that somebody can't eat."""
    words = split_words(text)
    foods = {word for word in words if word in ON_MENUS}
    before = words[: next((n for n, word in enumerate(words) if word in foods), None)]
    if not foods or set(before) & {"no", "not", "without", "bina", "don", *(_AVOIDED - ON_MENUS)}:
        return False  # "garlic masala dosa"
    if foods - _AVOIDED - _AVOIDED_TOO or re.search(r"\bbutter (?:chicken|masala)\b", text):
        return True  # nobody is allergic to a "biryani"
    return after_a_comma and bool(foods - _AVOIDED) and (len(foods) > 1 or bool(_ONE_PLEASE.search(text)))


def end_the_rule(message: str) -> str:
    """ "No nuts, egg biryani please": the biryani is no part of what they avoid, so a full stop goes in between."""
    text = message.lower().replace("’", "'")
    for rule in _RULE.finditer(text):
        sentence = re.split(r"[.!?]", text[rule.end() :])[0]
        for gap in _GAP.finditer(sentence):
            avoided, (dish, *more) = sentence[: gap.start()], JOINED.split(sentence[gap.end() :])
            joined, known = gap["joiner"], re.fullmatch(FOOD_LIST, avoided)
            # "Allergic to kiwi, a dosa please" and "allergic to nuts a dosa please" are clear. "No egg biryani" is not
            if not ((joined and known) if rule["no"] else (joined or known)):
                continue
            goes_on = any(only_foods_to_avoid(item) and not _names_a_dish(item) for item in more)
            if _names_a_dish(dish, bool(joined)) and not goes_on:
                start = rule.end()
                return f"{message[: start + gap.start()]}. {message[start + gap.end() :]}"
    return message


def _one_by_one(text: str) -> Iterator[str]:
    """'wnt 1 dosa 2 idli' -> 'wnt', '1 dosa', '2 idli'. But 'dosa 2 plates' is one dish."""
    for part in _AND.split(text):
        start = 0
        for gap in _NEXT_ONE.finditer(part):
            if as_food(gap[1]) or (gap[2] and as_food(gap[2])):
                yield part[start : gap.start()]
                start = gap.start()
        yield part[start:]


_NOT_WANTED = re.compile(
    r"\b(?:not (?:in the mood|hungry|up) for|not (?:feeling|craving|into)|(?:anything|everything) (?:but|except)(?: not)?|"
    r"nothing(?! (?:but|except|like|else|more|too|better)\b)|other than|instead of|(?<!nothing )except|not (?:a )?(?:big )?fan of|hates?|dislikes?|can't stand|forget(?: about)?|skip|leave|(?:had|ate)(?=.*\b(?:different|else|new|other|yesterday|last night|already|earlier|this morning|(?:for|at) (?:lunch|dinner|breakfast))\b)|"
    r"(?:bored|tired|sick) of|(?:don't|do not) (?:want|like|need)|(?:nobody|no ?one)(?: here)? (?:wants?|likes?|eats?|needs?)|"
    r"(?:scrap|ditch|lose|cut)(?= the| that)|changed my mind (?:about|on)|no more|(?<!why )not|no|isn't|aren't|without)\s+"
    r"(?:(?:the|a|an|any|my|this|that|another|more|from|at|to eat|eating|having) )*(.+?)(?=\s*(?:[,.;!?]|$|\b(?:but|so|get|give|"
    r"show|find|make|i|something|anything|today|tonight|again|this time|please)\b))"
)


def not_wanted(message: str) -> str:
    """'something that isn't dosa or idli' -> 'dosa or idli'. Empty when nothing to eat is turned down."""
    for phrase in _NOT_WANTED.finditer(message.lower().replace("’", "'")):
        if as_food(phrase[1].split()[0]) or _PLACE.match(phrase[1]):
            return phrase[1]
    return ""


_NOT_THERE = re.compile(
    r"\b[a-z]+ (?:nahin?|nai) (?:hai|hain|milega|milti|milta|mila)\b"
)  # "roti nahi hai? toh rice"


_ONE_WITH = re.compile(  # "2 dosa, one with extra masala" are two
    rf"\b(?=(?:[2-9]|{'|'.join(word for word, many in NUMBER_WORDS.items() if many > 1)}) )({COUNT} [a-z ]+?),? (?:and )?(?:one|1) (?:with|without) "
    r"(?:extra|more|less|no|any) [^.,;]*"
)
_WITH_EXTRA = re.compile(  # "kathi roll with extra chicken" is one dish
    r"(?<=\w) with (?:some )?(?:extra|more|less|double|lots of|a lot of) [a-z]+(?: (?:and|&) [a-z]+)?\b"
)
_WITH_THAT = re.compile(  # "any biryani under 250 with chicken" is a chicken biryani
    r"\b(biryani|roll|rice|noodles?|curry|thali|salad)\b([^.!?,;]*?) with (?:some )?(chicken|mutton|paneer|egg|prawns?|fish)\b(?! (?:biryani|roll|curry|tikka|65))"
)
_FOR_SOME = re.compile(  # "butter chicken for 2 and one dal makhani" are two and one
    rf"\b([a-z]+(?: [a-z]+)?) for {COUNT}\b(?=\W*(?:and|aur|plus|&|,)\W+(?:{COUNT}|an?)\b)"
)


def dishes_named(message: str) -> list[tuple[str, int | None]]:
    """The dishes in a message, each with its own amount: 'two dosas and a brownie' -> dosa 2, brownie None."""
    message = _ONE_WITH.sub(r"\1", _FOR_SOME.sub(r"\2 \1", message.lower()))
    message = _WITH_THAT.sub(r"\3 \1\2", _WITH_EXTRA.sub("", message))
    text = re.sub(r"\bice[ -]cream\b", "icecream", without_rules(message))
    dish = SOMETHING_IN_IT.sub(" ", text)
    if dish != text and food_words(dish):  # "does dabeli have peanuts?" is about dabeli
        text = dish
    if unwanted := not_wanted(text):
        text = text.replace(unwanted, " ; ")
    text = _NOT_THERE.sub(" ; ", text)
    if not party(message):  # there it says who eats what, and here it is a wish
        text = re.sub(r"\b(?:non[ -]?veg|meat)\b", "chicken", text)
    text = re.sub(r"\b(the|these|those) (?:two|three|[23]) (?=[a-z])", r"\1 ", text)  # they are there already
    dishes = []
    for part in _one_by_one(text):
        places, words = _PLACE.findall(part), re.findall(r"[a-z0-9]+", _PLACE.sub(" ", part))
        foods = [food for word in words if (food := as_food(word))]
        foods += ["65"] if foods and "65" in words else []  # "chicken 65"
        if foods:
            # "veg biryani" is another dish than "biryani", and so is a large one. "Veg" alone is a diet
            foods = [word for word in words if word in DIET_WORDS | SIZES] + foods
        if foods or places:
            name = " ".join(dict.fromkeys([*foods, *places])).replace("icecream", "ice cream")
            last = _AMOUNT_LAST.search(_PLACE.sub(" ", part))
            # "For 3: two biryanis" is two biryanis
            alone = [quantity(piece) for piece in re.split(r"[;:]", without_people(part))]
            many = next(filter(None, alone), None) or quantity(part.strip())
            dishes.append((name, many or (int(last[1]) if last else None)))
    if each := _EACH.search(text):
        dishes = [(name, NUMBER_WORDS.get(each[1]) or int(each[1])) for name, _ in dishes]
    # "Grilled chicken, high protein" is one dish. "A dosa and a dessert" is two
    return [dish for dish in dishes if len(dishes) == 1 or dish[0] not in ("healthy", "light", "halka")]


def food_words(message: str) -> list[str]:
    return [food for food, _ in dishes_named(message)]
