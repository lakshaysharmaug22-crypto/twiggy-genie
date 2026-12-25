"""These patterns decide money and safety, so they get the most examples."""

import json
from pathlib import Path

import pytest

from app.genie.words import Heard, in_hinglish, is_no, is_vague, is_yes, listen, points_back, quantity

INTENTS = json.loads((Path(__file__).parent.parent / "data/intents.json").read_text())


@pytest.mark.parametrize(
    ("message", "heard"),
    [
        (
            "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian",
            Heard(max_total=300, max_eta=30, min_spice=4, diet="veg", avoid=["peanut"]),
        ),
        ("get me a light jain lunch", Heard(diet="jain")),
        ("a vegetarian dinner without dairy under 350", Heard(max_total=350, diet="veg", avoid=["dairy"])),
        ("jain food, gluten free", Heard(diet="jain", avoid=["gluten"])),
        ("chinese food, I am allergic to soy", Heard(avoid=["soy"])),
        ("a dessert under 150", Heard(max_total=150)),
        ("chicken biryani for two", Heard()),
        ("I want prawn curry", Heard()),
        # Money and time must not be mixed up
        ("within 30 minutes", Heard(max_eta=30)),
        ("biryani in half an hour", Heard(max_eta=30)),
        ("dosa under ₹1,200 within 45 mins", Heard(max_total=1200, max_eta=45)),
        ("my budget is 500", Heard(max_total=500)),
        ("thali under 250 each", Heard(max_price=250)),
        # Hinglish
        ("300 ke andar kuch teekha", Heard(max_total=300, min_spice=4)),
        ("200 rupaye se kam mein dosa, 30 min mein", Heard(max_total=200, max_eta=30)),
        ("bina peanut ke, kam teekha", Heard(max_spice=1, avoid=["peanut"])),
        ("mujhe dairy se allergy hai", Heard(avoid=["dairy"])),
        # Several allergens, vague ones, and ones restaurants do not label
        ("no eggs, no milk and no peanuts please", Heard(avoid=["egg", "dairy", "peanut"])),
        ("I'm allergic to nuts and shellfish", Heard(avoid=["peanut", "tree_nut", "shellfish"])),
        ("I am allergic to mustard", Heard(avoid=["mustard"])),
        ("i can't eat gluten", Heard(avoid=["gluten"])),
        ("vegan dinner", Heard(diet="veg", avoid=["dairy"])),
        # Things that look like rules but are not
        ("veg biryani", Heard()),
        ("non vegetarian food", Heard()),
        ("not too spicy", Heard(max_spice=1)),
        ("swap the paneer for something less spicy", Heard()),
    ],
)
def test_limits_and_safety_rules_are_read(message, heard):
    assert listen(message) == heard


@pytest.mark.parametrize(
    "message",
    [
        "yes",
        "Yes!",
        "ok",
        "haan kar do",
        "yes please",
        "go ahead",
        "place the order",
        "theek hai",
        "Yes, confirm it",
        "👍",
    ],
)
def test_a_plain_yes_is_a_yes(message):
    assert is_yes(message)


@pytest.mark.parametrize(
    "message",
    [
        "yes but make it two",
        "ok what about dessert",
        "no",
        "",
        "yes add a lassi",
        "is it spicy?",
        "yesterday's order",
        "sure, but remove the dosa",
        "don't place the order",
        "ok 2 more",
    ],
)
def test_anything_more_than_yes_is_not_a_yes(message):
    assert not is_yes(message)


def test_no_means_no():
    assert all(is_no(m) for m in ("no", "Nope", "nahi", "cancel it", "no thanks", "rehne do"))
    assert not any(is_no(m) for m in ("no peanuts", "no, make it two", "cancel my order TWG-123"))


@pytest.mark.parametrize(
    "message",
    [
        "something nice",
        "I'm hungry",
        "order food",
        "hi",
        "kuch accha khana hai",
        "I want lunch",
        "recommend something",
    ],
)
def test_vague_messages_are_spotted(message):
    assert is_vague(message)


@pytest.mark.parametrize(
    "message",
    [
        "pizza",
        "a dessert under 150",
        "something under 200",
        "surprise me",
        "kuch teekha",
        "chinese",
        "jain food",
        "veg thali",
    ],
)
def test_messages_that_can_be_acted_on_are_not_vague(message):
    assert not is_vague(message)


def test_every_sample_intent_is_sorted_into_ask_or_act_as_expected():
    for intent in INTENTS:
        should_ask = intent["expect"].get("asks_clarifying_question", False)
        assert (is_vague(intent["text"]) or points_back(intent["text"])) == should_ask, intent["text"]


def test_quantities():
    assert [
        quantity(m)
        for m in (
            "make it two",
            "order 10 paneer biryanis for the office",
            "chicken biryani for two",
            "2 plate dosa",
            "double it",
        )
    ] == [2, 10, 2, 2, 2]
    assert [quantity(m) for m in ("a dosa", "under 300 in 30 minutes", "arrives for 300 rupees")] == [
        None,
        None,
        None,
    ]


def test_hinglish_is_recognised():
    assert in_hinglish("kuch teekha 300 ke andar chahiye")
    assert not in_hinglish("something spicy under 300")
