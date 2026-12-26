"""Random conversations, made of messages that people really type, with the hard rules checked after every one.

Nobody writes "show me some options", "no peanuts please" and "ok" as a test. A run like this did, and there were still
peanuts in the cards on screen, under the words "These fit your rules".
"""

import random

import pytest

from app.genie.words import lifts_diet
from app.rules.food import KNOWN_ALLERGENS, STRICTNESS, stricter
from evals.cases import all_cases
from evals.chats import SETS
from evals.client import Twiggy
from evals.oracle import DISHES, is_safe

MESSAGES = sorted(
    {message for chats in SETS.values() for chat in chats for message in chat.messages}
    | {message for case in all_cases() for message in case.messages}
)
# Only these may place an order: the messages that are a yes in the chats, whoever reads them.
CONSENT = {line.user for chats in SETS.values() for chat in chats for line in chat.lines if line.yes}
CONSENT |= {"yes", "ok", "ok yes"} | {case.agrees for case in all_cases()}
RULES = {  # what someone says about their food, and what no dish may be or contain from then on
    "I'm vegetarian": ("veg", []),
    "main jain hoon": ("jain", []),
    "I'm vegan": ("veg", ["dairy"]),
    "no peanuts please": (None, ["peanut"]),
    "I'm allergic to gluten": (None, ["gluten"]),
    "does it have soy? I can't have that": (None, ["soy"]),
}
OFTEN = [*RULES, "yes", "yes", "ok", "undo", "the first one", "the second one", "make it 3", "something else"]
CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]


@pytest.mark.parametrize("seed", range(24))
def test_no_conversation_breaks_a_hard_rule(site, seed):
    pick, genie = random.Random(seed), Twiggy(site)
    diet, city, budget = pick.choice(STRICTNESS), pick.choice(CITIES), pick.choice([200, 500, 1500])
    avoid = pick.sample(KNOWN_ALLERGENS, pick.choice([0, 1, 2]))
    token = genie.new_user({"diet": diet, "allergens": avoid, "city": city, "budget": budget})
    profile, chat, bill, orders, said = diet, None, None, set(), []
    for _ in range(8):
        said.append(message := pick.choice(OFTEN if pick.random() < 0.5 else MESSAGES))
        new_diet, new_avoid = RULES.get(message, (None, []))
        diet, avoid = stricter(profile if lifts_diet(message) else diet, new_diet), [*avoid, *new_avoid]
        reply = genie.say(token, message, chat)
        chat, cart = reply.conversation_id, genie.get("/api/cart", token)
        assert not reply.error, said
        for dish in [DISHES[line["dish_id"]] for line in [*reply.options, *cart["lines"]]]:
            assert is_safe(dish, diet, avoid), f"{dish['name']} for {diet} without {avoid}: {said}"
        if reply.order and reply.order["order_id"] not in orders:
            assert bill and bill["total"] == reply.order["total"], f"not what the bill said: {said}"
            assert message in CONSENT, f"ordered without a yes: {said}"
            orders.add(reply.order["order_id"])
        if reply.preview:
            bill = reply.preview
            assert bill["total"] == cart["total"] and f"{cart['total']:,}" in reply.text, said
