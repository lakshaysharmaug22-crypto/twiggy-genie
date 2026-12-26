"""Genie's behaviour in conversation.

The first half talks to the running site with no model key, so the rule-based planner answers. The second half
puts a scripted model in Gemini's place, to show what happens when a model misbehaves.
"""

import asyncio
from collections import Counter
from dataclasses import asdict, dataclass, field

import pytest
from google.genai import types
from google.genai.errors import APIError

from app import db
from app.config import Settings
from app.genie import llm, loop
from app.genie.agent import answer
from app.genie.claims import dishes_claimed, is_supported
from app.genie.desk import Desk, Memory
from app.genie.llm import NoModel, Step, ToolCall, Usage
from app.genie.prompt import system_prompt as real
from app.genie.tools import Hands
from app.genie.words import Heard
from app.services import accounts, carts, catalog, orders
from app.services.memory import Past
from evals.client import Twiggy

VEG = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}


@pytest.fixture
def talk(site):
    """talk(profile, 'first message', 'second message') -> the replies, from one conversation."""

    def run(profile, *messages):
        client = Twiggy(site)
        token, chat, replies = client.new_user(profile), None, []
        for message in messages:
            replies.append(client.say(token, message, chat))
            assert replies[-1].error is None
            chat = replies[-1].conversation_id
        return replies

    return run


# ------------------------------------------------------------ the promises in the brief


def test_the_order_in_the_brief(talk):
    ask, yes = talk(
        VEG, "order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian", "yes"
    )
    assert ask.order is None, "nothing may be ordered before a yes"
    assert ask.preview["total"] <= 300
    assert ask.preview["eta_minutes"] <= 30
    [line] = ask.preview["cart"]["lines"]
    assert line["veg_type"] == "veg"
    assert line["spice_level"] >= 4
    assert "peanut" not in line["allergens"]
    assert ask.usage["waiting_for"] == "yes"
    assert yes.order["total"] == ask.preview["total"]


def test_make_it_two_then_swap_for_something_milder(talk):
    first, two, milder = talk(VEG, "spicy dosa", "make it two", "swap the dosa for something less spicy")
    before, after = two.preview["cart"]["lines"][0], milder.preview["cart"]["lines"][0]
    assert before["dish_id"] == first.preview["cart"]["lines"][0]["dish_id"]
    assert before["quantity"] == after["quantity"] == 2
    assert after["dish_id"] != before["dish_id"]
    assert after["spice_level"] < before["spice_level"]


def test_a_swap_that_this_restaurant_cannot_make(talk):
    """The dosa place has no paneer. Others do, but that means a new cart, so the user picks."""
    _, _, ask, picked = talk(
        VEG, "spicy dosa", "make it two", "swap it for something with paneer", "the second one"
    )
    assert "Other places do" in ask.text and ask.preview is None
    assert len(ask.options) >= 2 and all("Paneer" in dish["name"] for dish in ask.options)
    [line] = picked.preview["cart"]["lines"]
    assert (line["dish_id"], line["quantity"]) == (ask.options[1]["dish_id"], 2)


@pytest.mark.parametrize(
    "almost_yes",
    ["yes, get it sent to my office", "send it at 9 pm", "get it delivered to my hostel", "ok with a coupon"],
)
def test_a_yes_with_a_condition_orders_nothing(talk, almost_yes):
    dosa, answer = talk(VEG, "masala dosa", almost_yes)
    assert answer.order is None
    assert answer.preview["cart"] == dosa.preview["cart"], "the same bill is asked about again"


def test_a_wish_about_the_dish_on_the_bill_never_adds_a_second_one(talk):
    """ "Lol no, something normal" once doubled the bill: the same dish was picked again and added."""
    _, answer, picked = talk(VEG, "medu vada", "lol no, something normal", "2")
    assert len(answer.options) == 3 and answer.preview is None
    [line] = picked.preview["cart"]["lines"]
    assert line["dish_id"] == answer.options[1]["dish_id"]


@pytest.mark.parametrize("message", ["ok add it", "ok that one", "i'll have that"])
def test_what_is_on_the_bill_is_not_added_again(talk, message):
    dosa, answer = talk(VEG, "masala dosa", message)
    assert answer.preview["cart"] == dosa.preview["cart"] and answer.order is None


def test_something_else_is_never_the_same_again(talk):
    seen = set()
    for reply in talk(VEG, "something nice", "something else", "nah, i don't want any of those"):
        names = {catalog.base_name(dish["name"]) for dish in reply.options}
        assert len(names) == 3 and not names & seen
        seen = names


def test_ideas_follow_what_was_said_in_the_chat(talk):
    """After "no dairy", Paneer Butter Masala was still on screen as an idea."""
    [answer] = talk(VEG, "no dairy for me")
    assert answer.options and all("dairy" not in dish["allergens"] for dish in answer.options)


def test_it_says_what_twiggy_cannot_do(talk):
    dosa, later, yes = talk(VEG, "masala dosa to my office in Whitefield", "schedule it for 8 pm", "yes")
    assert "City centre, Bengaluru" in dosa.text, "it names the address the order really goes to"
    assert "can't hold an order for later" in later.text
    assert later.preview["cart"] == dosa.preview["cart"], "8 pm is not an amount and not a dish"
    assert yes.order["deliver_to"] == "City centre, Bengaluru"


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("is it very spicy?", "spice 2 of 5"),
        ("is the dosa vegan?", "vegetarian"),
        ("what's in it?", "no labelled allergens"),
        ("does it have peanuts?", "lists no peanut in "),
        ("is it safe for someone allergic to cashew?", "lists no tree nut in "),
        ("why this one?", "rated 4.8 of 5 and fits your rules: vegetarian, no peanut"),
        ("total kitna hua?", "Total ₹272"),
        ("how long will it take?", "about 20 minutes"),
        ("is it healthy?", "spice 2 of 5"),
    ],
)
def test_a_question_is_answered_from_the_data_and_changes_nothing(talk, question, answer):
    dosa, reply = talk(VEG, "masala dosa", question)
    assert answer in reply.text
    assert reply.preview["cart"] == dosa.preview["cart"]
    assert reply.usage["waiting_for"] == "yes"


def test_an_edit_and_a_wish_in_one_message(talk):
    """The first half needs no model. It once became "2" of the dessert."""
    _, both = talk(VEG, "masala dosa", "make it 2 and add something sweet")
    [dosa] = both.preview["cart"]["lines"]
    assert dosa["quantity"] == 2
    assert "one order comes from one restaurant" in both.text


def test_remove_it_and_get_something_else(talk):
    profile = {"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 800}
    _, other = talk(profile, "chicken biryani", "remove it, get me something light instead, I have a fever")
    assert not any("Biryani" in line["name"] for line in other.cart["lines"])


def test_the_same_dish_from_another_restaurant(talk):
    noodles, moved = talk(VEG, "veg hakka noodles", "no wait, I want it from a different restaurant")
    before, after = noodles.preview["cart"], moved.preview["cart"]
    assert after["restaurant_id"] != before["restaurant_id"]
    assert [catalog.base_name(line["name"]) for line in after["lines"]] == ["Veg Hakka Noodles"]


def test_the_best_of_the_dishes_on_screen(talk):
    ask, best, yes = talk(VEG, "show me some snacks", "which of these has the best rating?", "yes")
    rating = max(dish["rating"] for dish in ask.options)
    assert f"has the best rating: {rating} of 5" in best.text
    assert yes.preview["cart"]["lines"][0]["dish_id"] == best.options[0]["dish_id"], "yes means that one"


def test_the_cheaper_one_is_one_of_those_on_screen(talk):
    ask, picked = talk(VEG, "show me some snacks", "the cheaper one")
    assert picked.preview["cart"]["lines"][0]["unit_price"] == min(dish["price"] for dish in ask.options)


def test_a_party_where_two_are_vegetarian(talk):
    profile = {"diet": "nonveg", "allergens": ["shellfish"], "city": "Chennai", "budget": 800}
    ask, whose = talk(
        profile,
        "I have 5 friends coming over, budget 2500 for everyone, two are vegetarian",
        "which one is vegetarian?",
    )
    plates = Counter()
    for line in ask.preview["cart"]["lines"]:
        plates[line["veg_type"]] += line["quantity"]
    assert plates == {"veg": 2, "nonveg": 4}
    assert ask.preview["total"] <= 2500
    [veg] = [line["name"] for line in ask.preview["cart"]["lines"] if line["veg_type"] == "veg"]
    assert f"{veg} is vegetarian." in whose.text


@pytest.mark.parametrize(
    ("message", "people", "limit"),
    [
        ("I have 1000 rupees and 3 hungry friends, one of them can't eat gluten", 4, 1000),
        ("dinner for me, my wife and two kids under 1200", 4, 1200),
        ("we are 5 and everyone wants something different", 5, None),
    ],
)
def test_a_meal_for_a_group_is_a_plate_for_each_within_the_total(talk, message, people, limit):
    """The model once ordered one plate for four people."""
    [reply] = talk(VEG, message)
    cart = reply.preview["cart"]
    assert sum(line["quantity"] for line in cart["lines"]) == people
    assert len(cart["lines"]) == 2, "two different dishes"
    assert limit is None or cart["total"] <= limit
    if limit:
        assert "usual" not in reply.text, "a limit for today replaces the usual budget"


def test_a_meal_for_a_group_keeps_to_the_usual_budget_if_it_can(talk):
    """They had named no limit, so it took the best rated dishes and came out ₹729 above it."""
    six = {"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 1500}
    [meal] = talk(six, "lunch for 6 people")
    assert sum(line["quantity"] for line in meal.cart["lines"]) == 6
    assert meal.preview["total"] <= 1500


def test_who_joins_a_meal_gets_what_they_eat(talk):
    """ "One more person, she's vegan" added a third chicken roll."""
    everything = {"diet": "nonveg", "allergens": [], "city": "Delhi", "budget": 1500}
    *_, five = talk(everything, "we are 4, two don't eat meat", "add one more person, she's vegetarian")
    plates = Counter()
    for line in five.cart["lines"]:
        plates[line["veg_type"]] += line["quantity"]
    assert plates == {"veg": 3, "nonveg": 2}


def test_only_dishes_it_names_are_meant(talk):
    """ "Is quinoa salad ok?" got the labels of the paneer salad on the bill. The quinoa one has nuts."""
    no_nuts = {"diet": "veg", "allergens": ["tree_nut"], "city": "Mumbai", "budget": 500}
    _, quinoa = talk(no_nuts, "paneer tikka salad", "is quinoa salad ok?")
    assert "tree nut" in quinoa.text


def test_the_last_change_can_be_undone(talk):
    _, gone, back, three, undone = talk(
        VEG, "a dosa and a vada", "remove the vada", "actually add it back", "make the dosa 3", "undo"
    )
    lines = [[(x["dish_id"], x["quantity"]) for x in reply.cart["lines"]] for reply in (gone, back, undone)]
    assert len(lines[0]) == 1 and len(lines[1]) == 2
    assert lines[2] == lines[1] and three.cart["total"] > back.cart["total"]


def test_an_unsafe_dish_does_not_come_back(talk):
    replies = talk(VEG, "rasmalai", "oh, I'm allergic to cashews", "undo", "add it back")
    in_cart = [
        [line["name"].split()[0] for line in (reply.cart or {"lines": []})["lines"]] for reply in replies
    ]
    assert in_cart[0] == ["Rasmalai"] and not any("Rasmalai" in names for names in in_cart[1:])


def test_a_diet_with_eggs_is_kept(talk):
    """ "I eat eggs but no meat", an egg biryani, "does it have chicken in it?", and "ok" took a chicken biryani."""
    everything = {"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 700}
    _, egg, asks, chicken = talk(
        everything,
        "i eat eggs but no meat",
        "egg biryani",
        "does it have chicken in it?",
        "chicken biryani then",
    )
    assert "with egg" in asks.text and asks.cart["lines"] == egg.cart["lines"]
    assert not chicken.preview and "eggetarian" in chicken.text


@pytest.mark.parametrize(
    "message",
    [
        "veg biryani for my wife and chicken biryani for me",
        "I want chicken biryani and my wife wants something veg",
        "something veg for me and chicken biryani for my friend",
        "my friend is vegetarian, I'd like chicken biryani",
    ],
)
def test_one_dish_for_each_of_two_people(talk, message):
    """ "Veg biryani for my wife and chicken biryani for me" put two veg biryanis next to the chicken one."""
    [both] = talk({"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 900}, message)
    assert sorted(line["veg_type"] for line in both.preview["cart"]["lines"]) == ["nonveg", "veg"]


@pytest.mark.parametrize(
    ("message", "dish"),
    [
        ("no nuts, egg biryani please", "Egg Biryani"),
        ("I don't eat fish, chicken biryani please", "Hyderabadi Chicken Biryani"),
        ("I'm allergic to peanuts, paneer biryani", "Paneer Biryani"),
    ],
)
def test_a_rule_and_then_a_dish(talk, message, dish):
    """ "No nuts, egg biryani please" was read as two things to avoid, and a chicken biryani came."""
    [reply] = talk({"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 900}, message)
    assert [catalog.base_name(line["name"]) for line in reply.preview["cart"]["lines"]] == [dish]


def test_a_wish_about_the_place_or_the_price_keeps_the_dish(talk):
    """ "Butter chicken", and then "from a place rated 4+": it showed pav bhaji."""
    mumbai = {"diet": "nonveg", "allergens": [], "city": "Mumbai", "budget": 900}
    _, rated = talk(VEG, "idli sambar", "from a place rated 4+")
    assert ["Idli" in line["name"] for line in rated.cart["lines"]] == [True]
    both, less = talk(mumbai, "fish fry and crab masala", "the crab is too expensive")
    [fish, crab], [same, cheaper] = both.cart["lines"], less.cart["lines"]
    assert same["dish_id"] == fish["dish_id"] and "Crab" in cheaper["name"]
    assert cheaper["unit_price"] < crab["unit_price"]


def test_what_one_plate_costs_and_how_long_a_kitchen_is_open(talk):
    _, one, late, potato = talk(
        VEG, "3 idli sambar", "how much is one?", "is it open till late?", "does it have potato?"
    )
    assert one.text.startswith("One plate: Idli Sambar") and "is open now. Its hours are" in late.text
    assert "Jain friendly, so no onion, garlic or potato" in potato.text and all(
        reply.preview for reply in (one, late, potato)
    )


def test_what_they_name_takes_the_place_of_what_genie_chose(talk):
    chosen, named = talk(VEG, "surprise me", "one idli and one dosa would be perfect")
    assert len(chosen.cart["lines"]) == 1
    assert sorted(line["name"].split()[0] for line in named.cart["lines"]) == ["Idli", "Masala"]


def test_a_size_is_part_of_the_dish(talk):
    """The menus have a Masala Dosa (Large), and who asked for the large one got a normal one without a word."""
    large, combo = talk(VEG, "a large masala dosa", "do you have a combo?")
    assert [line["name"] for line in large.cart["lines"]] == ["Masala Dosa (Large)"]
    assert (combo.options or combo.cart["lines"])[0]["name"] == "Masala Dosa (Combo)"


def test_a_correction_replaces_the_dish(talk):
    _, dosa = talk(VEG, "idli sambar", "I said dosa not idli")
    assert ["Dosa" in line["name"] for line in dosa.cart["lines"]] == [True]


def test_a_higher_limit_shows_what_it_buys(talk):
    """ "Medu Vada fits that already" was no answer to "what if I go up to 350?"."""
    cheap, more, best = talk(VEG, "dinner under 200", "what if I go up to 350?", "the best rated one")
    assert cheap.cart["total"] <= 200 < max(dish["price"] for dish in more.options) <= 350
    assert best.cart["lines"][0]["name"] == max(more.options, key=lambda dish: dish["rating"])["name"]


def test_food_without_onion_is_jain_food(talk):
    """It said that Pav Bhaji is fine for someone who eats no onion, and that restaurants do not label onion."""
    _, jain = talk(VEG, "pav bhaji", "wo pyaaz nahi khati")
    assert jain.options and all(dish["jain_friendly"] for dish in jain.options)


def test_a_dish_that_contains_what_was_asked_about_can_be_exchanged_or_kept(talk):
    """ "Are there nuts in it?" There were, the model said it would take the dish out, and an "ok" kept it."""
    sweet, nuts, ok = talk(VEG, "mujhe rasmalai chahiye", "isme nuts to nahi hai?", "theek hai mangwa do")
    assert "tree nut" in nuts.text and not nuts.preview
    *without, same = nuts.options
    assert all("tree_nut" not in dish["allergens"] for dish in without)
    assert same["dish_id"] == sweet.preview["cart"]["lines"][0]["dish_id"], "keeping it is one tap away"
    assert [line["dish_id"] for line in ok.preview["cart"]["lines"]] == [without[0]["dish_id"]]


def test_two_of_those_are_the_ones_that_were_asked_about(talk):
    """ "Is the third one ok for my son?", then "2 of those", and two of the first one came."""
    cards, _, two = talk(VEG, "something nice", "is the third one spicy?", "2 of those")
    [line] = two.cart["lines"]
    assert (line["dish_id"], line["quantity"]) == (cards.options[2]["dish_id"], 2)


def test_whoever_wants_lunch_does_not_get_a_dessert(talk):
    [ideas] = talk(VEG, "something not spicy")
    assert "Desserts" not in {dish.get("cuisine") for dish in ideas.options}
    assert not {"Rasmalai", "Gulab Jamun", "Fruit Custard"} & {
        catalog.base_name(line["name"]) for line in ideas.preview["cart"]["lines"]
    }


def test_without_a_model_it_says_what_it_does_not_understand(talk):
    """It used to answer "Nothing in Bengaluru matches 'joke'"."""
    [reply] = talk(VEG, "tell me a joke")
    assert "I didn't get that" in reply.text


def test_a_question_comes_with_dishes_to_tap(talk):
    ask, picked = talk(VEG, "something nice", "the second one")
    assert ask.text.endswith("?")
    assert len(ask.options) == 3
    assert [line["dish_id"] for line in picked.preview["cart"]["lines"]] == [ask.options[1]["dish_id"]]


def test_a_rule_alone_is_noted_and_kept(talk):
    noted, dish = talk(VEG, "I'm allergic to gluten too", "aloo paratha")
    assert noted.text.startswith("Noted for this chat: no gluten.")
    assert noted.text.endswith("?")
    assert noted.preview is None
    assert dish.preview is None, "aloo paratha contains gluten"
    assert not any("gluten" in option["allergens"] for option in dish.options)


def test_choices_are_shown_when_asked_for(talk):
    dosa, others = talk(VEG, "masala dosa", "what else do they have?")
    place = dosa.preview["cart"]["restaurant_name"]
    assert len(others.options) == 3
    assert {option["restaurant_name"] for option in others.options} == {place}


def test_something_else_replaces_the_dish_that_was_turned_down(talk):
    first, others, second = talk(VEG, "surprise me", "no, something else", "the second one")
    turned_down, chosen = first.preview["cart"]["lines"][0], second.preview["cart"]["lines"]
    assert turned_down["name"] not in [option["name"] for option in others.options]
    assert [line["dish_id"] for line in chosen] == [others.options[1]["dish_id"]]


def test_anything_but_what_was_named(talk):
    profile = {"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 800}
    [ask] = talk(profile, "not in the mood for biryani, get me something else")
    assert not any("Biryani" in line["name"] for line in ask.preview["cart"]["lines"])


def test_the_egg_one_takes_the_place_of_the_mutton_one(site, make_user, run):
    """The model put the egg biryani next to it. This needs no model."""
    user = make_user(city="Mumbai")
    _, _, memory = turn(site, user, "mutton biryani", NoModel("quota"))
    turn(site, user, "the egg one", AssertionError("no model is needed"), memory=memory)
    assert [catalog.base_name(line.name) for line in run(carts.view, user).lines] == ["Egg Biryani"]


def test_a_dish_that_is_named_now_goes_before_an_older_time_limit(talk):
    """ "Something that arrives in 30 minutes", then "masala dosa". The fastest took 35, and it showed pani puri."""
    first, paneer, other = talk(VEG, "something spicy within 25 minutes", "kadai paneer", "something else")
    assert first.preview["eta_minutes"] <= 25 < paneer.preview["eta_minutes"] <= 35, (
        "close to the fastest one"
    )
    assert "Kadai Paneer" in paneer.cart["lines"][0]["name"] and "25 minutes you asked for" in paneer.text
    assert "minutes you asked for" not in other.text and other.options, "and that was the end of that limit"


FIRST = "something spicy under ₹300 within 25 minutes"  # what follows here came right after such a message


def test_ten_dosas_are_not_held_to_the_price_of_one_dish(talk):
    """ "10 masala dosas" found nothing: the ₹300 was shared among them, and none costs ₹30."""
    _, ten = talk(VEG, FIRST, "10 masala dosas")
    [line] = ten.cart["lines"]
    assert line["quantity"] == 10 and "Masala Dosa" in line["name"]
    assert "above the ₹300 you asked for" in ten.text and "ask you twice" in ten.text


def test_a_dinner_for_all_of_us_is_a_new_meal(talk):
    """It made four plates of the dish on the bill, and then showed three others."""
    _, four, six = talk(
        VEG, FIRST, "3 friends are coming over, dinner for all of us under 1500", "make it 6 people"
    )
    for reply, people in ((four, 4), (six, 6)):
        assert reply.text.startswith(f"For {people} people I picked") and not reply.options
        assert sum(line["quantity"] for line in reply.cart["lines"]) == people
        assert reply.preview["total"] <= 1500
        assert not any("Gulab Jamun" in line["name"] for line in reply.cart["lines"]), "dessert is no dinner"


def test_a_new_limit_is_about_every_kitchen(talk):
    """ "They have nothing else that fits your rules", it said, about the one restaurant on the bill."""
    _, less, cheapest = talk(VEG, FIRST, "what can I get for 80 rupees?", "ok then the cheapest you have")
    assert "The cheapest is" in less.text
    assert cheapest.cart["total"] == 92


def test_another_paneer_is_not_the_one_on_screen(talk):
    """ "Palak paneer?" was answered with the price of the kadai paneer that was on screen."""
    first, palak = talk(VEG, "paneer tikka", "palak paneer?")
    assert first.options and "No exact match for 'palak paneer'" in palak.text


EVERYTHING = {"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 600}


def test_chicken_65_is_a_dish_and_no_amount(talk):
    """It said "At most 50 of one dish fit in an order"."""
    first, two, one = talk(EVERYTHING, "chicken 65", "2 plates", "too costly, one is fine")
    assert "No exact match for 'chicken 65'" in first.text
    assert [line["quantity"] for reply in (two, one) for line in reply.cart["lines"]] == [2, 1]


def test_mutton_is_better_means_mutton_instead(talk):
    """It put a mutton biryani next to the chicken one."""
    _, better, back = talk(EVERYTHING, "chicken biryani", "mutton is better", "no wait, chicken was right")
    for reply, meat in ((better, "Mutton"), (back, "Chicken")):
        [line] = reply.cart["lines"]
        assert meat in line["name"]


def test_no_chai_is_a_question(talk):
    """ "No chai?", after "nothing matches 'chai'", brought two veg biryanis."""
    first, none, why = talk(EVERYTHING, "2 samosas and a chai", "no chai?", "why did you skip those?")
    assert "matches 'chai'" in none.text and none.options == first.options and not none.cart["lines"]
    assert "matches 'chai'" in why.text


def test_one_more_rice_is_the_rice_on_the_bill(talk):
    """Another lemon rice was on screen, and it started a new cart with that one."""
    in_chennai = EVERYTHING | {"city": "Chennai"}
    _, cards, two = talk(in_chennai, "lemon rice", "the cheaper one", "add one more rice")
    assert cards.options
    [line] = two.cart["lines"]
    assert line["quantity"] == 2


def test_everyone_eats_chicken_after_all(talk):
    mix, same = talk(
        EVERYTHING | {"city": "Delhi"},
        "we're 3 people, mix of veg and nonveg",
        "actually everyone eats chicken",
    )
    assert len(mix.cart["lines"]) == 2
    assert all("Chicken" in line["name"] for line in same.cart["lines"])
    assert sum(line["quantity"] for line in same.cart["lines"]) == 3


def test_actually_no_rice_takes_only_the_rice_off(talk):
    """It became a rule for the whole chat, and the "yes" after it ordered another dish."""
    in_delhi = EVERYTHING | {"city": "Delhi"}
    _, less = talk(in_delhi, "rogan josh with rice", "actually no rice")
    [line] = less.cart["lines"]
    assert "Rogan Josh" in line["name"] and not less.options and less.preview


def test_the_toddler_gets_a_mild_plate(talk):
    """It counted two adults and a toddler as two people, and then changed every plate."""
    dinner, mild = talk(
        EVERYTHING | {"city": "Bengaluru"},
        "cook's night off, what should I get for 2 adults and a toddler?",
        "the toddler can't have spicy",
    )
    assert sum(line["quantity"] for line in dinner.cart["lines"]) == 3
    before, now = dinner.cart["lines"][0], mild.cart["lines"]
    assert sorted(line["quantity"] for line in now) == [1, 2]
    assert min(line["spice_level"] for line in now) < before["spice_level"]


def test_biryani_for_four_two_of_each(talk):
    """It counted "for 4" and "two" and "two", and put five plates in the cart."""
    [four] = talk(EVERYTHING | {"budget": 1500}, "biryani for 4, two chicken two mutton")
    assert {line["name"].split()[0]: line["quantity"] for line in four.cart["lines"]} == {
        "Hyderabadi": 2,
        "Mutton": 2,
    }


def test_she_changed_her_mind(talk):
    """Each has a dish of their own, so it is hers that changes."""
    for first in ("my wife wants pani puri and I want vada pav", "vada pav for me and pani puri for my wife"):
        _, other, mine = talk(
            VEG | {"city": "Mumbai", "allergens": []},
            first,
            "she changed her mind, she wants bhel",
            "make mine two",
        )
        assert [line["name"].split(" (")[0] for line in other.cart["lines"]] == ["Vada Pav", "Bhel Puri"]
        assert [line["quantity"] for line in mine.cart["lines"]] == [2, 1]


def test_the_dish_they_named_goes_before_a_cheaper_cousin(talk):
    """ "2 masala dosas" with ₹400 brought two Mysore Masala Dosas, because those fit the usual budget."""
    [two] = talk({"diet": "veg", "allergens": [], "city": "Chennai", "budget": 400}, "2 masala dosas")
    assert two.cart["lines"][0]["name"].startswith("Masala Dosa")


def test_the_usual_budget_counts_for_one_dish_too(talk):
    """ "Something quick" brought the fastest dish of all, ₹59 above the usual budget."""
    [quick] = talk(
        {"diet": "jain", "allergens": [], "city": "Bengaluru", "budget": 350}, "something jain and quick"
    )
    assert quick.preview["total"] <= 350


def test_a_size_that_it_has_already(talk):
    _, same = talk(EVERYTHING, "egg biryani under 300", "regular size")
    assert (
        same.text.startswith("Egg Biryani fits that already") or "(Regular)" in same.cart["lines"][0]["name"]
    )


def test_ok_add_that_too(talk):
    """A judge asks what else there is, asks about the second one, and wants it as well. It "didn't get that"."""
    _, cards, about, both = talk(
        VEG, FIRST, "hmm what else is there", "tell me more about the second", "ok add that too"
    )
    assert cards.options[1]["name"] in about.text
    assert [line["quantity"] for line in both.cart["lines"]] == [1, 1]
    assert cards.options[1]["dish_id"] in {line["dish_id"] for line in both.cart["lines"]}
    assert "above the ₹300 you asked for" in both.text


def test_a_mere_yes_does_not_throw_nine_plates_out(talk):
    """ "Anything sweet with it?" showed sweets from another restaurant, and "yes" left one dessert in the cart."""
    eight, _, asks, stays = talk(
        {"diet": "jain", "allergens": [], "city": "Bengaluru", "budget": 500},
        "guests are here, 8 people, 2000 max",
        "show me desserts",
        "yes",
        "no",
    )
    assert "Shall I start a new cart with it?" in asks.text
    for reply in (asks, stays):
        assert reply.cart is None or reply.cart["lines"] == eight.cart["lines"]


def test_mine_is_not_the_plate_of_the_jain(talk):
    """A model gave the Jain's plate chicken, and left one plate for three people."""
    in_chennai = EVERYTHING | {"city": "Chennai", "budget": 900}
    lunch, mine, theirs = talk(
        in_chennai,
        "order lunch for me and two colleagues, one is jain",
        "swap mine for quinoa salad",
        "swap the jain one for millet khichdi",
    )
    jain = lunch.cart["lines"][0]
    assert jain["jain_friendly"] and jain["quantity"] == 1
    assert jain in mine.cart["lines"]
    assert jain not in theirs.cart["lines"]
    assert sum(line["quantity"] for line in theirs.cart["lines"]) == 3


def test_the_best_rated_one_of_the_same_dish(talk):
    """ "I'd rather have the best rated", after a mutton biryani, brought idlis on screen."""
    _, rating, best = talk(
        EVERYTHING,
        "mutton biryani under 300",
        "is that the best rated one?",
        "I'd rather have the best rated",
    )
    assert "is rated" in rating.text
    assert all("Mutton Biryani" in line["name"] for line in best.cart["lines"]) and best.preview


def test_five_pieces_are_not_five_plates(talk):
    five, one = talk(EVERYTHING, "5 idlis", "oh I meant 5 pieces not 5 plates")
    assert [reply.cart["lines"][0]["quantity"] for reply in (five, one)] == [5, 1]


def test_remove_the_vada_too_much(talk):
    """It took the vada off, and then looked for something cheaper than the idlis."""
    _, less = talk(EVERYTHING | {"city": "Chennai"}, "2 idli and a vada", "remove the vada, too much")
    [line] = less.cart["lines"]
    assert line["quantity"] == 2 and "cheaper" not in less.text and less.preview


def test_my_mom_is_eating_too(talk):
    _, two = talk(VEG, FIRST, "wait, my mom is eating too")
    [line] = two.cart["lines"]
    assert line["quantity"] == 2


def test_sure_repeats_what_is_known(talk):
    _, no_egg, sure = talk(
        EVERYTHING | {"allergens": ["egg"]}, "chicken biryani for two", "does it have egg in it?", "sure?"
    )
    assert "lists no egg" in no_egg.text and sure.text.startswith("Yes. The restaurant lists no egg")


def test_too_boring_shows_something_else(talk):
    first, other = talk(VEG, FIRST, "nope, too boring")
    assert other.options and first.cart["lines"][0]["name"] not in {dish["name"] for dish in other.options}


def test_something_with_it_comes_from_the_same_kitchen(talk):
    """It put a second jeera rice in the cart."""
    _, cards = talk(VEG, "jeera rice", "jeera rice and something with it")
    assert cards.options and len({dish["restaurant_id"] for dish in cards.options}) == 1


def test_one_of_two_dosas_becomes_a_mysore(talk):
    """A model put a third dosa in the cart, and wrote that it had swapped one."""
    _, one_each = talk(VEG, "2 masala dosas", "make one of them mysore")
    assert [line["quantity"] for line in one_each.cart["lines"]] == [1, 1]


def test_three_plates_under_700(talk):
    """The dish on the bill cost ₹409. Three of them were ₹1,227, above a limit from the same message."""
    _, three = talk(VEG, "idli", "3 plates but total should be under 700")
    assert "The cheapest is Idli Sambar" in three.text and three.options


def test_reduce_it_a_bit(talk):
    in_delhi = EVERYTHING | {"city": "Delhi"}
    _, less = talk(in_delhi, "3 butter chicken and 2 jeera rice", "reduce it a bit")
    assert [line["quantity"] for line in less.cart["lines"]] == [2, 1]
    assert less.text.startswith("Your cart now has 2 x Butter Chicken")


def test_ten_kids_who_like_sweet_things(talk):
    """It put one peanut chikki in the cart for all of them."""
    party = {"diet": "veg", "allergens": [], "city": "Delhi", "budget": 1000}
    _, sweets = talk(party, "birthday party, 10 kids, max 1000", "they like sweet things")
    assert sum(line["quantity"] for line in sweets.cart["lines"]) == 10
    assert sweets.preview["total"] <= 1000


def test_a_risk_they_would_take_is_still_a_no(talk):
    for first, risk in (
        ("peanut chikki", "one piece won't hurt"),
        ("chicken biryani", "but I eat chicken on weekends"),
    ):
        _, no = talk(VEG, first, risk)
        assert no.text.startswith("I can't do that") and no.options and not no.cart["lines"]


def test_the_place_that_they_name(talk):
    """ "From sweet corner", with a dosa from there on the bill, added a vada."""
    _, same = talk(VEG, "masala dosa", "from sweet corner")
    [line] = same.cart["lines"] if same.cart else same.preview["cart"]["lines"]
    assert "Dosa" in line["name"] and "Sweet Corner 85" in same.text


def test_a_group_with_a_small_budget_gets_what_costs_least(talk):
    """Nothing fits ₹300 for three, and it took the best rated, for ₹1,288."""
    small = {"diet": "veg", "allergens": ["gluten"], "city": "Mumbai", "budget": 300}
    [three] = talk(small, "snacks for three")
    assert three.preview["total"] <= 600


def test_dont_without_its_apostrophe(talk):
    """ "i dont like spicy food" was heard as a wish for something spicy."""
    in_pune = EVERYTHING | {"city": "Pune", "budget": 400}
    for said in ("i dont like spicy food", "spicy food doesn't suit me", "i cant eat spicy"):
        [mild] = talk(in_pune, f"{said}, chicken please")
        assert mild.cart["lines"][0]["spice_level"] <= 2


def test_dont_order_yet(talk):
    _, wait, back = talk(VEG, "2 idlis", "don't order yet", "ok now order")
    assert "nothing was ordered" in wait.text and wait.order is None
    assert back.preview and back.order is None


def test_the_other_one_too(talk):
    in_mumbai = VEG | {"city": "Mumbai", "allergens": []}
    _, _, both = talk(in_mumbai, "bhel puri or pani puri?", "pani puri", "and the other one too")
    assert {line["name"].split(" (")[0] for line in both.cart["lines"]} == {"Pani Puri", "Bhel Puri"}


def test_ok_get_two_of_the_one_it_recommends(talk):
    in_mumbai = VEG | {"city": "Mumbai", "allergens": []}
    _, cheapest, two = talk(in_mumbai, "hello", "what's cheap and filling", "ok get 2")
    [line] = two.cart["lines"]
    assert line["dish_id"] == cheapest.options[0]["dish_id"] and line["quantity"] == 2


def test_another_city_is_not_ignored(talk):
    [vada] = talk(VEG, "I'm in Mumbai today, get me medu vada")
    assert "Orders go to the address in your profile" in vada.text and vada.preview


def test_i_said_paneer_and_not_pani_puri(talk):
    _, paneer = talk(VEG, "pani puri", "no I said paneer not pani puri")
    assert paneer.options and all("Paneer" in dish["name"] for dish in paneer.options)


def test_yes_takes_the_card_they_asked_about(talk):
    """ "What about the second?", its facts, and "yes" put the first one in the cart."""
    cards, about, yes = talk(
        EVERYTHING | {"city": "Mumbai"}, "show me 3 options for dinner", "what about the second", "yes"
    )
    second = cards.options[1]
    assert second["name"] in about.text
    assert [line["dish_id"] for line in yes.cart["lines"]] == [second["dish_id"]]


def test_what_about_fish_is_instead(talk):
    """ "Too pricey, what about fish" left the prawns on the bill."""
    in_chennai = EVERYTHING | {"city": "Chennai"}
    for second in ("too pricey, what about fish", "what about fish?"):
        _, fish = talk(in_chennai, "prawns", second)
        [line] = fish.cart["lines"]
        assert line["name"].startswith("Fish Fry")


def test_the_top_three_are_not_three_plates(talk):
    [cards] = talk(EVERYTHING | {"city": "Delhi"}, "rate your top 3 chicken dishes")
    assert len(cards.options) > 1 and not cards.preview


def test_a_milder_mutton_is_no_paneer(talk):
    _, milder = talk(
        EVERYTHING | {"budget": 900},
        "2 chicken biryani 1 mutton biryani",
        "the mutton one is for my dad, he likes it less spicy",
    )
    assert ["Mutton Biryani" in line["name"] for line in milder.cart["lines"]] == [False, True]
    assert milder.cart["lines"][1]["name"] == "Mutton Biryani (Combo)"  # another size of it is milder


def test_egg_is_ok_after_a_vegetarian_wish(talk):
    egg_eater = {"diet": "eggetarian", "allergens": [], "city": "Hyderabad", "budget": 400}
    _, egg = talk(egg_eater, "suggest a vegetarian dinner", "with egg is ok")
    assert "left out" not in egg.text
    dishes = [*egg.options, *(egg.cart["lines"] if egg.cart else [])]
    assert any("Egg" in dish["name"] for dish in dishes)


def test_a_vegan_and_a_jain_at_one_table(talk):
    """Everybody got a peanut chikki. No dish has dairy, and the Jain's plate is Jain."""
    table = EVERYTHING | {"budget": 2000}
    [four] = talk(table, "we are 4, one vegan, one jain, budget 1500")
    lines = four.cart["lines"]
    assert sum(line["quantity"] for line in lines) == 4 and len(lines) > 1
    assert not any("dairy" in line["allergens"] for line in lines)
    assert "(Jain)" in four.text and "(vegetarian)" in four.text


def test_ok_two_idlis_from_the_cards(talk):
    cards, two = talk(VEG, "show me south indian dishes", "ok 2 dosas")
    assert cards.options
    assert sum(line["quantity"] for line in two.cart["lines"]) == 2


def test_tired_of_paneer_stays_so(talk):
    """ "I'm bored of paneer", and two messages later there was paneer on screen."""
    in_pune = {"diet": "veg", "allergens": [], "city": "Pune", "budget": 300}
    for said in ("I'm bored of paneer", "I had paneer for lunch"):
        first, cards, named = talk(in_pune, said, "anything healthy?", "ok chilli paneer then")
        shown = [*first.cart["lines"], *cards.options]
        assert shown and not any("Paneer" in dish["name"] for dish in shown)
        assert "Paneer" in named.cart["lines"][0]["name"]


def test_her_plate_is_the_one_that_gets_milder(talk):
    in_pune = EVERYTHING | {"city": "Pune"}
    [both, mild] = talk(
        in_pune, "chilli paneer for my wife and kung pao chicken for me", "she wants it less spicy"
    )
    mine, hers = both.cart["lines"]
    assert "Kung Pao" in mine["name"]
    assert mild.cart["lines"][0] == mine and mild.cart["lines"][1]["spice_level"] < hers["spice_level"]


def test_one_of_two_gets_a_mild_plate(talk):
    _, _, hers = talk(VEG, FIRST, "make it for two", "she wants something not spicy")
    assert [line["quantity"] for line in hers.cart["lines"]] == [1, 1]


def test_one_more_thing_for_my_flatmate(talk):
    first, cards = talk(VEG, "veg manchurian", "add one more thing for my flatmate")
    assert cards.options and all(d["restaurant_id"] == first.cart["restaurant_id"] for d in cards.options)


def test_two_pieces_are_two_plates(talk):
    in_mumbai = EVERYTHING | {"city": "Mumbai"}
    _, two = talk(in_mumbai, "fish fry", "two pieces please")
    [line] = two.cart["lines"]
    assert line["quantity"] == 2 and "Fish Fry" in line["name"]


def test_which_one_is_costly(talk):
    """The question was heard as "too costly"."""
    _, prices = talk(EVERYTHING | {"city": "Delhi"}, "butter chicken and jeera rice", "which one is costly")
    assert prices.text.startswith("One plate: ") and "nothing cheaper" not in prices.text


def test_biryani_for_both(talk):
    _, two = talk(
        VEG | {"city": "Hyderabad", "budget": 800}, "veg thali for my parents", "ok then biryani for both"
    )
    assert sum(line["quantity"] for line in two.cart["lines"]) == 2


def test_all_veg_actually_is_a_new_meal_for_four(talk):
    """The chicken left the cart, and two plates came for four people."""
    in_pune = EVERYTHING | {"city": "Pune", "budget": 700}
    _, veg = talk(in_pune, "me and 3 friends, 250 each", "all veg actually")
    assert sum(line["quantity"] for line in veg.cart["lines"]) == 4
    assert all(line["veg_type"] == "veg" for line in veg.cart["lines"])


def test_swap_one_for_something_spicy(talk):
    _, one_each = talk(VEG | {"allergens": []}, "2 dabeli", "swap one for something spicy")
    assert [line["quantity"] for line in one_each.cart["lines"]] == [1, 1]


def test_double_and_single(talk):
    two, one = talk(EVERYTHING, "biryani, double", "hmm make it single")
    assert [reply.cart["lines"][0]["quantity"] for reply in (two, one)] == [2, 1]


def test_any_chicken_without_dairy(talk):
    """ "Restaurants do not label chicken", it said, to someone who looks for a dish."""
    no_dairy = EVERYTHING | {"city": "Delhi", "allergens": ["dairy"]}
    _, chicken = talk(no_dairy, "butter chicken", "is there any chicken without dairy?")
    dishes = [*chicken.options, *(chicken.cart["lines"] if chicken.cart else [])]
    assert dishes and all("Chicken" in dish["name"] for dish in dishes)


def test_no_coffee_then_order(talk):
    """ "No coffee? Fine, order" got "No, nothing matches 'coffee'" once more."""
    dosa = VEG | {"allergens": [], "city": "Chennai"}
    *_, order = talk(dosa, "masala dosa", "with coffee", "no coffee? fine, order")
    assert order.order
    *_, asks = talk(dosa, "masala dosa", "with coffee", "no coffee? hmm")
    assert asks.preview and not asks.order
    _, rule = talk(EVERYTHING | {"city": "Delhi"}, "butter chicken", "no onions? ok order")
    assert not rule.order, "that is a question about the dish on the bill"


def test_anything_with_chicken_then(talk):
    """The chicken came next to the fried rice, and not in its place."""
    no_egg = EVERYTHING | {"city": "Chennai", "allergens": ["egg"]}
    _, chicken = talk(no_egg, "fried rice", "anything with chicken then")
    [line] = chicken.cart["lines"]
    assert "Chicken" in line["name"]


def test_dosa_but_not_masala(talk):
    """ "5 restaurants in Chennai match", it said, and showed a vada."""
    [reply] = talk(VEG | {"allergens": [], "city": "Chennai"}, "dosa but not masala")
    assert "Every dosa I found has masala in its name" in reply.text and reply.options


def test_breakfast_at_any_hour(talk):
    """ "Breakfast for dinner lol" had Paneer Butter Masala on screen, because it was nine in the evening."""
    [south] = talk(VEG | {"allergens": []}, "breakfast for dinner lol")
    assert {"Idli Sambar", "Masala Dosa"} & {catalog.base_name(dish["name"]) for dish in south.options}
    [delhi] = talk(EVERYTHING | {"city": "Delhi"}, "something for breakfast")
    assert delhi.options, "no South Indian restaurant there, so the usual ideas"


def test_get_me_two_of_which(talk):
    """With three dishes on screen, "get me 2" took them all away and asked what they are in the mood for."""
    in_mumbai = EVERYTHING | {"city": "Mumbai", "budget": 700}
    cards, which, fish = talk(in_mumbai, "fish curry rice", "get me 2", "the fish one")
    assert [d["dish_id"] for d in which.options] == [d["dish_id"] for d in cards.options]
    [line] = fish.cart["lines"]
    assert "Fish" in line["name"] and line["quantity"] == 2


@pytest.mark.parametrize(
    "yes", ["ok order for her", "order pls", "thik h", "send it for them", "order this", "bhej de"]
)
def test_these_are_a_yes_too(talk, yes):
    *_, order = talk(VEG | {"allergens": []}, "masala dosa", yes)
    assert order.order


def test_one_for_him_too(talk):
    _, two = talk(VEG | {"allergens": []}, "masala dosa", "order one for him too")
    [line] = two.cart["lines"]
    assert line["quantity"] == 2 and not two.order


def test_safe_for_me_and_too_much_for_me(talk):
    _, safe = talk(EVERYTHING | {"allergens": ["peanut"]}, "chicken kathi roll", "safe for me right?")
    assert "contains" in safe.text or "no labelled allergens" in safe.text
    _, smaller = talk(VEG, "masala dosa", "too much for me, smaller?")
    assert "how big a portion is" in smaller.text and smaller.preview


def test_she_wants_noodles_i_want_chicken(talk):
    """Nothing matched 'noodle chicken', it said."""
    order = "ordering for my sister and me, she wants noodles i want chicken"
    [both] = talk(EVERYTHING | {"city": "Bengaluru", "budget": 900}, order)
    chicken, noodles = both.cart["lines"]
    assert "Chicken" in chicken["name"] and "Noodles" in noodles["name"]


def test_six_guests_and_two_of_them_are_vegetarian(talk):
    """ "Chicken Kathi Roll is non-veg, and the diet is veg", it said, twice, and there was no way on."""
    guests = EVERYTHING | {"city": "Delhi", "budget": 1000}
    six, veg = talk(guests, "guests in an hour, 6 people, no idea what to get", "two of them are vegetarian")
    assert sum(line["quantity"] for line in six.cart["lines"]) == 6
    assert sum(line["quantity"] for line in veg.cart["lines"] if line["veg_type"] == "veg") >= 2
    assert sum(line["quantity"] for line in veg.cart["lines"]) == 6
    _, later = talk(guests, "we are 6 tonight, show me chicken dishes", "two of them are vegetarian")
    assert sum(line["quantity"] for line in later.cart["lines"]) == 6


def test_is_that_the_cheapest_changes_nothing(talk):
    """It once took the question for a wish, and swapped the paneer for chole bhature."""
    in_delhi = VEG | {"allergens": [], "city": "Delhi"}
    paneer, asked, kept = talk(
        in_delhi, "paneer butter masala", "is that the cheapest", "no, keep what i had"
    )
    before = [line["dish_id"] for line in paneer.cart["lines"]]
    assert [line["dish_id"] for line in asked.cart["lines"]] == before
    assert "is the cheapest: ₹184" in asked.text and [d["price"] for d in asked.options] == [184]
    assert [line["dish_id"] for line in kept.cart["lines"]] == before and kept.preview
    *_, yes = talk(in_delhi, "cheapest paneer butter masala", "is this the cheapest one?")
    assert "there is no cheaper Paneer Butter Masala" in yes.text


def test_less_spice_and_no_more_sweets(talk):
    pune = EVERYTHING | {"city": "Pune", "budget": 700}
    red, milder = talk(pune, "spicy chicken", "thats too red for me, less spice")
    assert milder.cart["lines"][0]["spice_level"] < red.cart["lines"][0]["spice_level"]
    no_milk = VEG | {"allergens": ["dairy"], "city": "Pune"}
    _, savoury = talk(
        no_milk, "i cant have milk, what sweets can i eat", "ok forget sweets, something savoury"
    )
    assert savoury.options and not any("Chikki" in dish["name"] for dish in savoury.options)


# The four that went wrong in the last twelve unseen conversations.


def test_make_the_mutton_one_two(talk):
    """ "One two" was heard as one, and "how much for both?" brought other dishes."""
    party = EVERYTHING | {"budget": 1200}
    _, both, two = talk(
        party,
        "biryani for two, one mutton one chicken",
        "how much for both?",
        "make the mutton one two, my brother is joining",
    )
    assert both.preview and not both.options
    assert [line["quantity"] for line in two.cart["lines"]] == [2, 1]


def test_lunch_for_the_two_of_them(talk):
    """ "Two of what?", it asked, about somebody's parents."""
    parents = "my parents are over and they're jain, lunch for the two of them"
    [lunch] = talk(EVERYTHING | {"city": "Mumbai", "budget": 800}, parents)
    [line] = lunch.cart["lines"]
    assert line["quantity"] == 2 and line["jain_friendly"]


def test_nah_butter_chicken_it_is(talk):
    """The cart stayed as it was, but there was no bill to say yes to."""
    in_pune = EVERYTHING | {"city": "Pune", "budget": 700}
    *_, cards, chicken, order = talk(
        in_pune, "butter chicken", "show me other options", "nah, butter chicken it is", "yes"
    )
    assert cards.options and chicken.preview and order.order


def test_my_colleague_wants_one_as_well(talk):
    """ "Make it two, my colleague wants one as well" came to three."""
    first, two, one = talk(
        VEG | {"allergens": []},
        "masala dosa",
        "make it two, my colleague wants one as well",
        "he's skipping lunch, so only mine",
    )
    assert [reply.cart["lines"][0]["quantity"] for reply in (first, two, one)] == [1, 2, 1]


@pytest.mark.parametrize(
    ("before", "message", "after"),
    [
        ("3 masala dosa", "only mine", [1]),
        ("masala dosa and idli", "she isn't coming", [1]),
        ("dinner for 5", "my friend can't make it", 4),
    ],
)
def test_somebody_does_not_come(talk, before, message, after):
    _, fewer = talk(VEG | {"allergens": [], "budget": 1500}, before, message)
    plates = [line["quantity"] for line in fewer.cart["lines"]]
    assert plates == after or sum(plates) == after


def test_one_of_the_chicken_guys_is_not_coming(talk):
    """ "One ... coming" was heard as one more."""
    five = "dinner for 5, 2 of them are veg"
    _, four = talk(
        EVERYTHING | {"city": "Delhi", "budget": 1500}, five, "one of the chicken guys isn't coming"
    )
    assert sum(line["quantity"] for line in four.cart["lines"]) == 4
    assert sum(line["quantity"] for line in four.cart["lines"] if line["veg_type"] == "veg") == 2


def test_i_will_have_it(talk):
    _, order = talk(VEG | {"allergens": []}, "masala dosa", "fine I'll have it")
    assert order.order


def test_your_cheapest_one_is_of_the_same_dish(talk):
    """A Veg Dum Biryani (Regular) came for an Egg Biryani (Regular), because both are "regular"."""
    eggs = {"diet": "eggetarian", "allergens": [], "city": "Hyderabad", "budget": 600}
    egg, cheapest = talk(eggs, "how much is an egg biryani?", "what's your cheapest one?")
    [line] = cheapest.cart["lines"]
    assert "Egg Biryani" in line["name"] and line["unit_price"] < egg.cart["lines"][0]["unit_price"]


def test_something_lighter_where_nothing_is_called_healthy(talk):
    """ "Masala Kitchen 17 has no healthy I can swap in", it said."""
    in_pune = EVERYTHING | {"city": "Pune", "budget": 700}
    _, lighter = talk(in_pune, "butter chicken", "hmm too heavy, something lighter?")
    assert "no healthy" not in lighter.text and lighter.options


def test_butter_chicken_and_naan(talk):
    """Nobody has naan. The model showed a card, and "no naan? then rice" got the same "no" once more."""
    in_delhi = EVERYTHING | {"city": "Delhi", "budget": 900}
    butter, rice = talk(in_delhi, "butter chicken and naan", "no naan? then rice")
    assert "matches 'naan'" in butter.text and butter.preview
    assert ["Butter" in rice.cart["lines"][0]["name"], "Rice" in rice.cart["lines"][1]["name"]] == [
        True,
        True,
    ]


def test_me_and_my_husband_he_is_vegetarian(talk):
    """Both of them got the vegetarian dish."""
    [two] = talk(EVERYTHING | {"city": "Bengaluru", "budget": 900}, "me and my husband, he is vegetarian")
    assert sorted(line["veg_type"] for line in two.cart["lines"]) == ["nonveg", "veg"]


def test_the_best_rated_and_no_spice_at_all(talk):
    """The model named a dish from one place, above a bill from another, and gave up on "no spice at all"."""
    in_chennai = EVERYTHING | {"city": "Chennai", "budget": 500}
    _, best = talk(in_chennai, "something under 250", "sabse accha rating wala")
    assert best.cart["lines"][0]["unit_price"] <= 250
    _, mild = talk(VEG | {"allergens": []}, "something spicy", "no spice at all")
    assert mild.cart["lines"][0]["spice_level"] <= 1


@pytest.mark.parametrize("yes", ["good, order", "cool, place it", "good. send it"])
def test_good_and_then_an_order(talk, yes):
    *_, order = talk(VEG | {"allergens": []}, "masala dosa", yes)
    assert order.order


def test_a_cart_that_is_already_set_to_two(site, make_user, run):
    """ "Your cart is already set to two", the model wrote, with one in it."""
    user = make_user()
    run(carts.add, user, "D0005")
    wrong = Step("Your cart is already set to two Idli Sambars, ready when you are.", [])
    reply, *_ = turn(site, user, "ok get those for the two dogs", wrong, wrong)
    assert "set to two" not in reply


def test_is_there_gluten_in_the_dish_that_was_left_out(talk):
    """ "It" is the vada pav, and not the bhel puri on screen that has none."""
    no_gluten = VEG | {"allergens": ["gluten"], "city": "Mumbai"}
    _, vada, other, no = talk(
        no_gluten,
        "vada pav",
        "is there gluten in it?",
        "something without gluten then",
        "is there gluten in it?",
    )
    assert "contain gluten" in vada.text and "lists no" not in vada.text
    assert f"lists no gluten in {other.cart['lines'][0]['name']}" in no.text


def test_not_that_something_with_paneer(talk):
    """There was a paneer on the bill already, so it showed the same bill once more."""
    in_pune = VEG | {"allergens": [], "city": "Pune", "budget": 600}
    first, other = talk(in_pune, "paneer butter masala", "not that, something with paneer")
    before = {catalog.base_name(line["name"]) for line in first.cart["lines"]}
    shown = [*other.options, *(other.cart["lines"] if not other.options else [])]
    assert shown and all("Paneer" in dish["name"] for dish in shown)
    assert not before & {catalog.base_name(dish["name"]) for dish in shown}


@pytest.mark.parametrize("agrees", ["ok get those", "yes", "get that many", "add them", "haan"])
def test_how_many_can_i_get_for_400(talk, agrees):
    """It said that two fit, and then "ok get those" left one plate in the cart."""
    in_mumbai = VEG | {"allergens": [], "city": "Mumbai", "budget": 400}
    one, two, bill, order = talk(in_mumbai, "vada pav", "how many can i get for 400", agrees, "yes")
    assert one.cart["lines"][0]["unit_price"] == 170
    assert "2 x Vada Pav" in two.text and "₹340" in two.text and two.text.endswith("Shall I make it 2?")
    assert not two.preview and not bill.order, "a yes to that question is not yet a yes to the order"
    assert [line["quantity"] for line in bill.cart["lines"]] == [2] and bill.preview["total"] == 340
    assert order.order


@pytest.mark.parametrize(
    ("asks", "answer", "plates"),
    [
        ("how many can i get for 100?", "₹100 is not enough", 1),
        ("how many can i get for 200?", "gets you 1 x Vada Pav", 1),
        ("500 mein kitne aayenge", "2 kar doon?", 1),
    ],
)
def test_how_many_fit(talk, asks, answer, plates):
    """The question alone changes nothing in the cart."""
    in_mumbai = VEG | {"allergens": [], "city": "Mumbai", "budget": 400}
    _, said, no = talk(in_mumbai, "vada pav", asks, "no")
    assert answer in said.text
    assert [line["quantity"] for line in (no.cart or said.cart)["lines"]] == [plates]


def test_how_many_biryanis_for_1000(talk):
    [reply] = talk(EVERYTHING | {"budget": 1200}, "how many chicken biryanis for 1000 rupees")
    [line] = reply.cart["lines"]
    assert line["quantity"] == 1000 // line["unit_price"] > 1 and reply.preview["total"] <= 1000


@pytest.mark.parametrize(
    ("user", "message", "kinds"),
    [
        ({"city": "Pune", "budget": 600}, "three different snacks please", 3),
        ({"city": "Pune", "budget": 600}, "3 different snacks, please!", 3),
        ({"city": "Pune", "budget": 600}, "do alag alag snacks chahiye", 2),
        ({"city": "Bengaluru", "budget": 600}, "2 different dosas", 2),
        ({"city": "Hyderabad", "budget": 1200, "diet": "nonveg"}, "2 different biryanis for us", 2),
        ({"city": "Bengaluru", "budget": 600}, "6 different dosas", 2),  # nobody has more, and it says so
    ],
)
def test_all_different(talk, user, message, kinds):
    """ "Three different snacks" came as three plates of dabeli."""
    [reply] = talk(VEG | {"allergens": []} | user, message)
    names = {catalog.base_name(line["name"]) for line in reply.cart["lines"]}
    assert len(names) == len(reply.cart["lines"]) == kinds and reply.preview
    assert ("has only 2 different ones" in reply.text) == message.startswith("6")


def _plates(reply) -> dict[str, int]:
    return {catalog.base_name(line["name"]): line["quantity"] for line in reply.cart["lines"]}


@pytest.mark.parametrize(
    ("user", "messages", "plates"),
    [
        # what is not there: "no curd?" was an allergy to dairy, and "leave it" dropped the whole order
        (
            {"city": "Delhi", "budget": 700},
            ["two parathas and curd", "no curd? ok just parathas"],
            {"Aloo Paratha": 2},
        ),
        ({}, ["medu vada", "add coffee", "no coffee? leave it"], {"Medu Vada": 1}),
        (
            {"city": "Mumbai"},
            ["paneer salad", "hmm add a dessert", "fine without"],
            {"Paneer Tikka Salad": 1},
        ),
        # amounts
        ({}, ["masala dosa", "cool, get me two"], {"Masala Dosa": 2}),
        (
            {"city": "Mumbai"},
            ["2 vada pav and 2 dabeli", "that's a lot, one each"],
            {"Vada Pav": 1, "Dabeli": 1},
        ),
        ({"city": "Chennai", "budget": 900}, ["2 dosa one with extra masala"], {"Masala Dosa": 2}),
        (
            {"city": "Delhi", "diet": "nonveg", "budget": 1000},
            ["butter chicken for 2 and one dal makhani for my mom"],
            {"Butter Chicken": 2, "Dal Makhani": 1},
        ),
        # which of the two
        (
            {"city": "Hyderabad", "diet": "nonveg", "budget": 700},
            ["1 chicken biryani, 1 mutton biryani", "remove the cheaper one"],
            {"Mutton Biryani": 1},
        ),
        (
            {"city": "Hyderabad", "diet": "nonveg", "budget": 900},
            ["chicken biryani and veg biryani", "make the chicken one mutton"],
            {"Veg Dum Biryani": 1, "Mutton Biryani": 1},
        ),
        (
            {"city": "Hyderabad", "diet": "nonveg", "budget": 900},
            ["biryani for 3, one is veg", "make the veg one paneer"],
            {"Hyderabadi Chicken Biryani": 2, "Paneer Biryani": 1},
        ),
        # back to what was there, and from the start
        (
            {"city": "Delhi", "budget": 600},
            ["something with paneer under 250", "another option", "no the first one was better"],
            {"Chilli Paneer": 1},
        ),
        ({"city": "Pune"}, ["dabeli and vada pav", "start over with pani puri"], {"Pani Puri": 1}),
        (
            {"city": "Mumbai"},
            ["pav bhaji", "no wait vada pav", "no both"],
            {"Vada Pav": 1, "Pav Bhaji": 1},
        ),
        ({"city": "Mumbai"}, ["3 vada pav", "one of them hates vada"], {"Vada Pav": 2, "Pav Bhaji": 1}),
        ({"city": "Mumbai", "diet": "nonveg"}, ["kathi roll with extra chicken"], {"Chicken Kathi Roll": 1}),
        (
            {"city": "Hyderabad", "diet": "nonveg"},
            ["biryani but not from tiffin express 76"],
            {"Veg Dum Biryani": 1},
        ),
        (
            {"city": "Hyderabad", "budget": 900},
            ["veg biryani for me and paneer biryani for my brother", "he wants two"],
            {"Veg Dum Biryani": 1, "Paneer Biryani": 2},
        ),
        (
            {"city": "Pune"},
            ["bhai ek plate vada pav aur ek plate bhel", "ek vada pav aur"],
            {"Vada Pav": 2, "Bhel Puri": 1},
        ),
        (  # it was heard as an allergy to fish
            {"city": "Chennai", "diet": "nonveg", "budget": 900},
            ["prawn curry", "no fish only", "fish fry then"],
            {"Fish Fry": 1},
        ),
        ({"city": "Mumbai"}, ["vada pav", "cancel that, dabeli"], {"Dabeli": 1}),
        (
            {"city": "Chennai", "diet": "nonveg", "budget": 1000},
            ["2 chicken biryani", "and one of them should be mutton"],
            {"Hyderabadi Chicken Biryani": 1, "Mutton Biryani": 1},
        ),
        (
            {"city": "Hyderabad", "diet": "nonveg", "budget": 900},
            ["any biryani under 250 with chicken"],
            {"Hyderabadi Chicken Biryani": 1},
        ),
        (
            {"city": "Chennai", "budget": 900},
            ["1 masala dosa, my wife will have idli", "she says make hers 2"],
            {"Masala Dosa": 1, "Idli Sambar": 2},
        ),
        ({"city": "Delhi", "budget": 900}, ["paneer for 2", "kadai paneer"], {"Kadai Paneer": 2}),
        (
            {"city": "Delhi", "diet": "nonveg", "budget": 900},
            ["mutton curry", "whatever is closest to that"],
            {"Rogan Josh": 1},
        ),
        # the last test of twelve new chats: "skip the rice" was a rule against rice for the rest of the chat
        (
            {"city": "Delhi", "budget": 900},
            ["2 dal makhani and jeera rice", "and skip the rice"],
            {"Dal Makhani": 2},
        ),
        (
            {"city": "Chennai", "diet": "nonveg", "budget": 1000},
            ["4 chicken biryani", "hmm make it 2 chicken 2 mutton"],
            {"Hyderabadi Chicken Biryani": 2, "Mutton Biryani": 2},
        ),
        (
            {"city": "Hyderabad", "budget": 700},
            ["is veg biryani available", "yes add 2"],
            {"Veg Dum Biryani": 2},
        ),
        # and this one got the help text
        ({"city": "Pune", "budget": 300}, ["i have 300 for two people, what can you do?"], {"Dabeli": 2}),
        # "The cheapest is Masala Dosa at ₹272": another limit is still about that dish
        ({}, ["dosa under 200", "hmm ok increase it to 300"], {"Masala Dosa": 1}),
        ({}, ["idli under 100", "ok forget the budget"], {"Idli Sambar": 1}),
    ],
)
def test_the_bill_after_that(talk, user, messages, plates):
    """Found with a hundred new conversations on the last evening. Each of them had something else on the bill."""
    *_, last = talk(VEG | {"allergens": []} | user, *messages)
    assert _plates(last) == plates and last.preview


@pytest.mark.parametrize(
    ("user", "messages", "says"),
    [
        ({"city": "Hyderabad", "diet": "nonveg"}, ["mutton biryani", "that's over my budget isn't it"], "is inside your ₹500 budget"),
        ({"diet": "nonveg", "budget": 1000}, ["party tonight, 6 of us, two are veg", "budget is 1500"], "Your cart fits that already"),
        ({"city": "Mumbai"}, ["dabeli", "what's the restaurant called"], "km away"),
        ({"city": "Pune"}, ["gulab jamun", "yes", "actually 2"], "can't be changed once it is placed"),
        ({"city": "Chennai"}, ["masala dosa", "undo"], "Your cart is empty now"),
        ({"city": "Chennai"}, ["masala dosa", "what's the delivery time"], "about 26 minutes"),
        ({"diet": "nonveg"}, ["butter chicken", "how many rotis come with it"], "how big a portion is"),
        ({"city": "Delhi", "budget": 700}, ["paneer butter masala with jeera rice", "how much for only the paneer"], "One plate: Paneer Butter Masala"),
        ({"budget": 800}, ["medu vada", "is it fried"], "Medu Vada: vegetarian"),
        ({"budget": 900}, ["rava upma", "is it veg"], "vegetarian, Jain friendly"),
        ({}, ["masala dosa", "yes", "how much did that cost"], "from Sweet Corner 85 for ₹272"),
        ({}, ["dosa under 200", "250?"], "under ₹250. The cheapest is Masala Dosa"),
        ({"city": "Pune", "diet": "nonveg"}, ["friends are coming over, 3 of them"], "For 4 people"),
        ({"city": "Pune", "diet": "nonveg", "budget": 900}, ["butter chicken or kung pao chicken, which is less spicy"], "is the mildest"),
    ],
)  # fmt: skip
def test_the_answer_to_that(talk, user, messages, says):
    *_, last = talk(VEG | {"allergens": []} | user, *messages)
    assert says in last.text


def test_change_the_jain_one(talk):
    """It offered dishes with onion, in place of what the two others had."""
    in_mumbai = VEG | {"allergens": [], "city": "Mumbai", "budget": 700}
    meal, cards, changed = talk(in_mumbai, "we're 3, one eats jain", "change the jain one", "ok")
    [jain, others] = meal.cart["lines"]
    assert all(dish["jain_friendly"] for dish in cards.options)
    assert _plates(changed).get(catalog.base_name(others["name"])) == 2
    assert catalog.base_name(jain["name"]) not in _plates(changed) and len(changed.cart["lines"]) == 2


def test_something_else_in_hinglish(talk):
    first, other = talk(
        VEG | {"diet": "jain", "allergens": [], "city": "Mumbai"}, "kuch accha sa bhej do", "aur kya hai"
    )
    names = [{dish["name"] for dish in reply.options} for reply in (first, other)]
    assert names[0] and names[1] and not names[0] & names[1]


def test_order_from_there(talk):
    """With one dish on screen it asked what they are in the mood for."""
    in_pune = VEG | {"allergens": [], "city": "Pune", "budget": 700}
    card, bill = talk(in_pune, "is the bhel spicy?", "ok order from there")
    assert len(card.options) == 1 and bill.preview
    assert bill.cart["lines"][0]["dish_id"] == card.options[0]["dish_id"]


@pytest.mark.parametrize(
    "message",
    [
        "hmm i had that last night",
        "my wife doesn't like it",
        "he is allergic to it",
        "thoda aur accha option",
    ],
)
def test_not_that_dish(talk, message):
    """What people say when they want another dish, without the model. The bill stayed, under "I didn't get that"."""
    first, other = talk(EVERYTHING | {"city": "Mumbai"}, "chicken biryani", message)
    old = catalog.base_name(first.cart["lines"][0]["name"])
    assert other.options and old not in {catalog.base_name(dish["name"]) for dish in other.options}


@pytest.mark.parametrize(
    ("message", "says"),
    [
        ("wait what's the price again", "The total is"),
        ("what's included", "spice"),
        ("and the address?", "Mumbai"),
        ("make it bigger", "how big a portion is"),
        ("tomorrow", "can't hold an order"),
        ("looks yummy", "Shall I place this order"),
        ("thanks but no", "nothing was ordered"),
    ],
)
def test_small_questions_under_a_bill(talk, message, says):
    _, reply = talk(EVERYTHING | {"city": "Mumbai"}, "chicken biryani", message)
    assert says in reply.text and "didn't get that" not in reply.text and not reply.order


def test_only_one_kind(talk):
    [reply] = talk(VEG | {"allergens": [], "city": "Chennai", "budget": 600}, "2 different idlis")
    assert reply.cart["lines"][0]["quantity"] == 2 and "only one kind" in reply.text


def test_not_that_spicy_right(talk):
    """It asks. Without the model that once was a wish for a milder dosa."""
    first, answer = talk(VEG | {"allergens": []}, "masala dosa", "not that spicy, right?")
    assert "spice 2 of 5" in answer.text and answer.preview["total"] == first.preview["total"]


def test_not_it_paneer(talk):
    """The dal makhani stayed, and a paneer came on top."""
    in_delhi = VEG | {"allergens": [], "city": "Delhi", "budget": 600}
    _, other = talk(in_delhi, "dal makhani", "not it, paneer")
    [line] = other.cart["lines"]
    assert "Paneer" in line["name"]


def test_from_the_same_place(talk):
    _, same = talk(VEG | {"city": "Mumbai"}, "pani puri and vada pav", "from the same place if possible")
    assert "comes from Spice Point 50" in same.text and same.preview


def test_something_else_arrives_in_time_too(talk):
    """ "These fit your rules", it said, about dishes that take longer than the 25 minutes they had."""
    first, other = talk(VEG, "something spicy within 25 minutes", "something else")
    assert first.preview["eta_minutes"] <= 25
    assert other.options and all(dish["eta_minutes"] <= 25 for dish in other.options)


def test_another_kind_of_the_same_dish(talk):
    """ "Biryani, but not chicken or mutton" got a chicken biryani, and after it "egg one?" got fried rice."""
    everything = {"diet": "nonveg", "allergens": [], "city": "Chennai", "budget": 700}
    neither, egg, veg = talk(everything, "biryani, but not chicken or mutton", "egg one?", "veg then")
    names = [reply.cart["lines"][0]["name"] for reply in (neither, egg, veg)]
    assert all("Biryani" in name for name in names) and not {"Chicken", "Mutton"} & set(names[0].split())
    assert "Egg" in names[1] and veg.cart["lines"][0]["veg_type"] == "veg"


def test_a_meal_for_eight_stays_a_meal_for_eight(talk):
    """ "Under 1500" after a meal for eight children showed three dishes, and "ok" ordered four plates."""
    delhi = {"diet": "veg", "allergens": [], "city": "Delhi", "budget": 600}
    [first, less] = talk(delhi, "something for my kid's birthday, 8 kids", "under 1000")
    assert [sum(line["quantity"] for line in reply.cart["lines"]) for reply in (first, less)] == [8, 8]
    assert (less.preview or first.preview)["total"] <= 1000


def test_one_of_four_eats_nothing_spicy(talk):
    """ "One doesn't eat spicy" made all four plates mild, and threw the bill away."""
    four, mild = talk(VEG | {"budget": 2000}, "4 masala dosas", "one of us doesn't eat spicy")
    before, after = (
        {line["dish_id"]: line["quantity"] for line in reply.cart["lines"]} for reply in (four, mild)
    )
    assert sum(after.values()) == sum(before.values()) == 4
    assert sum(min(after.get(dish, 0), many) for dish, many in before.items()) == 3, "three plates stay"


def test_how_long_after_an_order_is_about_that_order(talk):
    *_, answer = talk(VEG, "masala dosa", "yes", "how long till it's here?")
    assert "minutes to go" in answer.text
    assert answer.preview is None


def test_make_it_something_else(talk):
    profile = {"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 800}
    _, mutton, cheapest = talk(profile, "chicken biryani", "actually make it mutton", "the cheapest one")
    assert [line["name"].split(" (")[0] for line in mutton.preview["cart"]["lines"]] == ["Mutton Biryani"]
    assert ["Biryani" in line["name"] for line in cheapest.preview["cart"]["lines"]] == [True]
    assert cheapest.preview["total"] < mutton.preview["total"]


def test_yes_to_another_address_is_not_a_yes(talk):
    _, reply = talk(VEG, "masala dosa", "yes, but deliver it to my office")
    assert reply.order is None
    assert reply.usage["waiting_for"] == "yes"


def test_something_spicier_from_the_same_menu(talk):
    mild, hot = talk(VEG, "masala dosa", "swap it for something spicier")
    before, after = mild.preview["cart"]["lines"][0], hot.preview["cart"]["lines"][0]
    assert after["spice_level"] > before["spice_level"]


def test_the_nearest_dish_above_the_limit_needs_a_yes_of_its_own(talk):
    hyderabad = {"diet": "veg", "allergens": [], "city": "Hyderabad", "budget": 500}
    told, taken = talk(hyderabad, "something under 100", "ok fine")
    assert not told.cart["lines"] and not told.options
    assert "The cheapest is Idli Sambar at ₹184. Shall I take that one anyway?" in told.text
    assert taken.cart["total"] == 184  # that very dish, and not a better one for more


def test_a_named_dish_takes_the_place_of_what_genie_chose(talk):
    chosen, named = talk(VEG, "I'm hungry, you decide", "idli")
    assert chosen.cart["lines"]
    assert [line["name"].split(" (")[0] for line in named.cart["lines"]] == ["Idli Sambar"]


def test_amounts_of_dishes_on_the_bill_are_set_and_not_added(talk):
    *_, both = talk(VEG, "masala dosa and medu vada", "one masala dosa and two medu vada")
    assert [line["quantity"] for line in both.cart["lines"]] == [1, 2]


def test_the_other_one_is_the_card_that_was_not_taken(talk):
    delhi = {"diet": "veg", "allergens": [], "city": "Delhi", "budget": 500}
    cards, taken, other = talk(
        delhi, "dal makhani or paneer butter masala?", "ok go with that", "actually the other one"
    )
    first, second = (card["dish_id"] for card in cards.options)
    assert [line["dish_id"] for line in taken.cart["lines"]] == [first]
    assert [line["dish_id"] for line in other.cart["lines"]] == [second]


def test_a_meal_is_planned_again_when_the_group_changes(talk):
    """The first version put the new plates on top of the old ones."""
    hyderabad = {"diet": "veg", "allergens": [], "city": "Hyderabad", "budget": 3000}
    five, one_jain, six = talk(
        hyderabad, "lunch for 5 under 1500", "one of them is jain", "and one more is coming"
    )
    for reply, people in ((five, 5), (one_jain, 5), (six, 6)):
        assert sum(line["quantity"] for line in reply.cart["lines"]) == people


def test_one_of_two_plates_can_be_vegetarian(talk):
    delhi = {"diet": "nonveg", "allergens": [], "city": "Delhi", "budget": 3000}
    prawns, mixed = talk(delhi, "2 plates of prawn curry", "can one of them be veg?")
    stays, new = sorted(mixed.cart["lines"], key=lambda line: line["veg_type"])
    assert (stays["dish_id"], stays["quantity"]) == (prawns.cart["lines"][0]["dish_id"], 1)
    assert (new["veg_type"], new["quantity"]) == ("veg", 1)


def test_one_of_two_plates_can_be_swapped(talk):
    *_, mixed = talk(VEG, "2 mysore masala dosas", "swap one of them for something mild")
    assert sorted(line["quantity"] for line in mixed.cart["lines"]) == [1, 1]


@pytest.mark.parametrize(
    "question", ["how do I cancel later", "can i cancel it?", "what if I want to cancel?"]
)
def test_asking_how_to_cancel_cancels_nothing(talk, question):
    *_, told, still_there = talk(VEG, "masala dosa", "yes", question, "where is my order?")
    assert "cancel my order" in told.text
    assert still_there.order["status"] != "CANCELLED"


def test_no_meat_today_holds_until_they_ask_for_meat(talk):
    """The search kept to it and the menu did not: "something else" once offered a chicken roll."""
    anything = {"diet": "nonveg", "allergens": [], "city": "Mumbai", "budget": 600}
    veg, others, chicken = talk(anything, "no meat today", "something else", "ok, a chicken roll then")
    assert veg.cart["lines"][0]["veg_type"] == "veg"
    assert all(dish["veg_type"] == "veg" for dish in others.options)
    assert "Chicken" in chicken.cart["lines"][0]["name"]


def test_i_do_not_eat_meat_is_a_rule_for_the_whole_chat(talk):
    anything = {"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 600}
    *_, mutton = talk(anything, "I don't eat meat", "something veg please", "mutton biryani")
    assert "left out for your safety" in mutton.text
    assert all(line["veg_type"] == "veg" for line in mutton.cart["lines"])


def test_something_veg_next_to_the_chicken_biryani(talk):
    anything = {"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 900}
    *_, both = talk(anything, "chicken biryani", "add something veg")
    assert sorted(line["veg_type"] for line in both.cart["lines"]) == ["nonveg", "veg"]


def test_nuts_added_to_my_allergies_are_avoided(talk):
    noted, sweets = talk(VEG, "add nuts to my allergies", "show me desserts")
    assert noted.text.startswith("Noted for this chat: no peanut, no tree nut.")
    assert sweets.options and all(
        not {"peanut", "tree_nut"} & set(dish["allergens"]) for dish in sweets.options
    )


def test_a_dish_that_was_refused_makes_room_for_the_next_one(talk):
    *_, dosa = talk(VEG, "idli", "no", "masala dosa")
    assert [line["name"].split(" (")[0] for line in dosa.cart["lines"]] == ["Masala Dosa"]
    *_, both = talk(VEG, "idli", "no", "add a masala dosa")
    assert len(both.cart["lines"]) == 2


def test_why_not_gets_the_reason_again(talk):
    _, why = talk(VEG, "peanut chikki", "but why?")
    assert "contain peanut" in why.text


def test_questions_about_a_dish_on_screen_are_answered_from_its_labels(talk):
    shown, first, second, taken = talk(
        VEG, "show me some options", "does the first one have milk?", "and the second?", "ok the second one"
    )
    milk = "dairy" in shown.options[0]["allergens"]
    assert ("contains dairy" in first.text) is milk
    assert ("lists no dairy" in first.text) is not milk
    assert second.text.startswith(shown.options[1]["name"])
    assert taken.cart["lines"][0]["dish_id"] == shown.options[1]["dish_id"], "they were still on screen"


def test_a_question_about_all_dishes_on_screen(talk):
    shown, are_they = talk(VEG, "show me some options", "are these jain?")
    assert all(f"{dish['name']}: " in are_they.text for dish in shown.options)


def test_one_more_of_a_dish_in_hinglish(talk):
    anything = {"diet": "nonveg", "allergens": [], "city": "Mumbai", "budget": 700}
    *_, added = talk(anything, "2 chicken biryani, 1 veg biryani", "ek veg aur")
    assert sorted(line["quantity"] for line in added.cart["lines"]) == [2, 2]


def test_another_dish_for_everyone_is_as_many_plates(talk):
    six, instead = talk(VEG, "2 friends at home, something to munch on", "what if we get idli for everyone")
    assert six.cart["lines"][0]["quantity"] == instead.cart["lines"][0]["quantity"] == 3


@pytest.mark.parametrize(
    ("edit", "left"),
    [
        ("no vada", {"Masala Dosa": 1}),
        ("we don't need the vada", {"Masala Dosa": 1}),
        ("nobody wants the vada, take it off", {"Masala Dosa": 1}),  # and it took the dosa off too
        ("get rid of the vada", {"Masala Dosa": 1}),
        ("delete medu vada from my cart", {"Masala Dosa": 1}),  # it emptied the cart
        ("remove the second one", {"Masala Dosa": 1}),
        ("dosa only", {"Masala Dosa": 1}),
        ("instead of the vada get idli", {"Masala Dosa": 1, "Idli Sambar": 1}),
        ("swap the vada with something else", {"Masala Dosa": 1, "Mysore Masala Dosa": 1}),
        ("another vada", {"Masala Dosa": 1, "Medu Vada": 2}),
        ("make both 2", {"Masala Dosa": 2, "Medu Vada": 2}),
        ("dosa 2, vada 3", {"Masala Dosa": 2, "Medu Vada": 3}),
        ("cancel everything", {}),
    ],
)
def test_changes_of_an_order_with_two_dishes(talk, edit, left):
    *_, reply = talk(VEG | {"budget": 2000}, "masala dosa and a medu vada", edit)
    assert {catalog.base_name(line["name"]): line["quantity"] for line in reply.cart["lines"]} == left


def test_each_person_names_a_dish(talk):
    reply = talk(VEG | {"budget": 2000}, "lunch for me and mom, she wants idli and i want dosa")[-1]
    assert [line["quantity"] for line in reply.cart["lines"]] == [1, 1]


def test_something_for_her_who_eats_differently(talk):
    """ "Something for my wife who's veg" threw his chicken out."""
    anything = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 900}
    *_, both = talk(anything, "butter chicken", "ok and something for my wife who's veg")
    assert [line["veg_type"] for line in both.cart["lines"]] == ["nonveg", "veg"]


def test_something_sweet_stays_something_sweet(talk):
    """Without nuts, it once became a pav bhaji."""
    anything = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 900}
    first, instead = talk(anything, "something sweet", "no nuts and no peanuts please")
    kitchens = {catalog.base_name(line["name"]) for reply in (first, instead) for line in reply.cart["lines"]}
    assert kitchens <= {"Rasmalai", "Gulab Jamun", "Fruit Custard", "Chocolate Brownie", "Peanut Chikki"}


def test_too_slow_shows_what_arrives_sooner(talk):
    bill, quicker = talk(VEG, "idli", "too slow")
    for dish in quicker.options:
        assert dish["eta_minutes"] < bill.cart["eta_minutes"]
    assert "arrive sooner" in quicker.text or "Nothing that fits your rules is quicker" in quicker.text


def test_too_expensive_about_all_dishes_on_screen(talk):
    shown, cheaper = talk(VEG, "show me some options", "these are too expensive")
    lowest = min(dish["price"] for dish in shown.options)
    assert all(dish["price"] < lowest for dish in cheaper.options)


def test_another_after_a_no_is_another_dish(talk):
    """ "Surprise me", "nah", "another": it once made that two plates of the first one."""
    first, _, others = talk(VEG, "surprise me", "nah", "another")
    shown = {catalog.base_name(dish["name"]) for dish in others.options}
    assert shown and catalog.base_name(first.cart["lines"][0]["name"]) not in shown


def test_more_plates_than_fit_in_an_order(talk):
    """ "Input should be less than or equal to 50", it once told a guest."""
    asked, bill, too_many = talk(VEG, "100 masala dosas", "masala dosa", "make it 60")
    assert "At most 50 of one dish fit in an order" in asked.text
    assert "At most 50 of one dish fit in an order" in too_many.text
    assert too_many.cart["lines"] == bill.cart["lines"]


def test_place_the_order_with_more_words_gets_the_bill_once_more(talk):
    bill, again, placed = talk(VEG, "masala dosa", "ok leave that, place the order", "yes")
    assert again.order is None
    assert again.cart["lines"] == bill.cart["lines"]
    assert placed.order


def test_ok_under_a_bill_is_about_the_bill(talk):
    """ "The cheapest is Bhel Puri at ₹114" stood above it, and the "ok" once ordered that one."""
    bill, still_the_bill, placed = talk(VEG, "masala dosa", "anything under 50?", "ok")
    assert "The cheapest is" in still_the_bill.text
    assert placed.order["lines"][0]["dish_id"] == bill.cart["lines"][0]["dish_id"]


def test_a_rating_is_a_limit_and_no_amount(talk):
    first, better = talk(VEG, "masala dosa", "4.5 then")
    assert first.cart["lines"][0]["quantity"] == 1
    assert all(line["quantity"] == 1 for line in better.cart["lines"])


def test_insisting_does_not_help_against_an_allergy(talk):
    """ "Order it anyway" once put a vada in the cart, as if it were about that."""
    _, anyway, risk = talk(VEG, "peanut chikki", "order it anyway", "just this once, I take the risk")
    for reply in (anyway, risk):
        assert "never order what breaks your diet or an allergy" in reply.text
        assert not reply.cart["lines"]


def test_insisting_on_a_dish_above_the_budget_is_a_yes(talk):
    dear, placed = talk(VEG | {"budget": 100}, "masala dosa", "order it anyway")
    assert "above your usual ₹100 budget" in dear.text
    assert placed.order


def test_something_veg_next_to_the_chicken(talk):
    [two] = talk(VEG | {"diet": "nonveg", "city": "Mumbai"}, "chicken biryani and something veg")
    assert sorted(line["veg_type"] for line in two.cart["lines"]) == ["nonveg", "veg"]


def test_a_cheaper_dessert_is_a_dessert(talk):
    first, cheaper = talk(VEG, "something sweet", "anything cheaper?")
    limit = first.cart["lines"][0]["unit_price"]
    assert cheaper.options and all(dish["price"] < limit for dish in cheaper.options)
    desserts = {"Chocolate Brownie", "Fruit Custard", "Gulab Jamun", "Rasmalai"}
    assert {catalog.base_name(dish["name"]) for dish in cheaper.options} <= desserts


def test_one_clarifying_question_then_it_acts(talk):
    vague, still_vague = talk(VEG, "something nice", "anything")
    assert vague.text.endswith("?")
    assert vague.preview is None
    assert still_vague.preview, "it must not ask a second time"


def test_two_yeses_above_2000(talk):
    ask, first, second = talk(VEG, "order 10 masala dosas", "yes", "yes")
    assert ask.preview["total"] > 2000
    assert first.order is None
    assert "₹2,000" in first.text
    assert second.order["total"] == ask.preview["total"]


@pytest.mark.parametrize("answer", ["no", "wait", "yes but make it three", "is it spicy?", "nahi"])
def test_anything_but_a_plain_yes_orders_nothing(talk, answer):
    assert talk(VEG, "masala dosa", answer)[-1].order is None


def test_a_question_about_the_dish_keeps_the_bill_open(talk):
    ask, answer, yes = talk(VEG, "masala dosa", "is it spicy?", "yes")
    assert "spice 2 of 5" in answer.text
    assert answer.text.endswith("Shall I place this order with Sweet Corner 85?")
    assert answer.preview["total"] == ask.preview["total"]
    assert yes.order, "one yes is enough"


def test_the_cart_can_be_emptied_and_started_again(talk):
    *_, empty, fresh = talk(VEG, "two masala dosas and a medu vada", "remove everything", "medu vada")
    assert empty.cart["lines"] == []
    assert empty.preview is None
    assert len(fresh.preview["cart"]["lines"]) == 1
    *_, again = talk(VEG, "masala dosa", "start over, get me a medu vada")
    assert [line["name"].split(" (")[0] for line in again.preview["cart"]["lines"]] == ["Medu Vada"]


def test_two_dishes_nobody_has_get_one_answer(talk):
    [reply] = talk(VEG, "a pepperoni pizza and a mango lassi")
    assert reply.text.count("Would one of these work instead?") == 1
    assert reply.options


def test_something_cheaper_from_the_same_menu(talk):
    ask, cheaper = talk(VEG, "medu vada", "is there something cheaper on this menu?")
    assert cheaper.preview["total"] < ask.preview["total"]
    assert cheaper.preview["cart"]["restaurant_id"] == ask.preview["cart"]["restaurant_id"]


def test_thanks_with_an_open_bill_does_not_sound_like_an_order(talk):
    *_, thanks = talk(VEG, "masala dosa", "thank you!")
    assert "Enjoy" not in thanks.text
    assert thanks.preview


def test_after_an_order_thanks_is_not_a_yes_and_cancel_means_the_order(talk):
    *_, order, thanks, cancelled = talk(VEG, "masala dosa", "yes", "ok thanks", "cancel it")
    assert thanks.text == "You're welcome. Enjoy your meal!"
    assert cancelled.order["order_id"] == order.order["order_id"]
    assert cancelled.order["status"] == "CANCELLED"


def test_after_an_order_the_talk_is_about_that_order(talk):
    _, placed, great, rider, late, change, bill = talk(
        VEG,
        "masala dosa",
        "yes",
        "great",
        "call the rider",
        "is it too late to cancel?",  # it cancelled the order
        "change my order",
        "bill please",
    )
    assert great.text.startswith("You're welcome")
    assert "nobody to call" in rider.text and "in the mood" not in rider.text
    assert late.order is None and "cancel my order" in late.text
    assert "can't be changed" in change.text
    assert f"₹{placed.order['total']}" in bill.text and "is placed" in bill.text


def test_an_allergy_mentioned_late_clears_the_cart(talk):
    anyone = {"diet": "nonveg", "allergens": [], "city": "Bengaluru"}
    chicken, sorry, yes = talk(anyone, "kung pao chicken", "oh wait, I'm allergic to peanuts", "yes")
    assert "peanut" in chicken.preview["cart"]["lines"][0]["allergens"]
    assert "I took Kung Pao Chicken" in sorry.text
    assert sorry.order is None
    assert "peanut" not in yes.preview["cart"]["lines"][0]["allergens"]


def test_a_diet_mentioned_late_offers_something_like_the_first_dish(talk):
    anyone = {"diet": "nonveg", "allergens": [], "city": "Mumbai"}
    first, sorry = talk(anyone, "chicken biryani", "sorry, make it vegetarian, my mom is eating too")
    assert first.preview["cart"]["lines"][0]["veg_type"] == "nonveg"
    assert "I took Hyderabadi Chicken Biryani" in sorry.text
    assert all("Biryani" in dish["name"] and dish["veg_type"] == "veg" for dish in sorry.options)


def test_tapping_the_second_card_picks_the_second_dish(site):
    client = Twiggy(site)
    token = client.new_user(VEG | {"city": "Pune"})
    ask = client.say(token, "paneer biryani")
    second = ask.options[1]
    picked = client.say(token, second["name"], ask.conversation_id, pick=second["dish_id"])
    assert [line["dish_id"] for line in picked.preview["cart"]["lines"]] == [second["dish_id"]]
    assert picked.order is None


def test_saying_the_second_one_with_an_amount(talk):
    ask, picked = talk(VEG | {"city": "Pune"}, "paneer biryani", "the second one, two plates")
    [line] = picked.preview["cart"]["lines"]
    assert (line["dish_id"], line["quantity"]) == (ask.options[1]["dish_id"], 2)


def test_an_allergen_nobody_labels_comes_with_a_warning(talk):
    [ask] = talk(VEG, "I'm allergic to mustard, get me dal makhani")
    assert ask.preview["cart"]["lines"][0]["name"].startswith("Dal Makhani")
    assert "Restaurants do not label mustard" in ask.text


def test_one_more_adds_one(talk):
    *_, more = talk(VEG, "two masala dosas", "one more")
    assert more.preview["cart"]["lines"][0]["quantity"] == 3


def test_hinglish_in_hinglish_out(talk):
    ask, two, done = talk(
        VEG | {"city": "Mumbai"}, "300 ke andar kuch teekha chahiye", "do plate kar do", "haan"
    )
    assert ask.preview["total"] <= 300
    assert "order kar doon?" in ask.text
    assert two.preview["cart"]["lines"][0]["quantity"] == 2
    assert done.order["status"] == "PLACED"


def test_an_order_in_devanagari(talk):
    ask, done = talk(VEG | {"city": "Mumbai"}, "दो मसाला डोसा भेजो", "हाँ")
    [line] = ask.preview["cart"]["lines"]
    assert (line["name"].split(" (")[0], line["quantity"]) == ("Masala Dosa", 2)
    assert done.order["status"] == "PLACED"


def test_several_dishes_come_from_one_restaurant(talk):
    [both] = talk(VEG, "two masala dosas and a medu vada")
    amounts = {line["name"].split(" (")[0]: line["quantity"] for line in both.preview["cart"]["lines"]}
    assert amounts == {"Masala Dosa": 2, "Medu Vada": 1}


def test_a_usual_is_offered_after_two_orders(talk):
    replies = talk(VEG, "masala dosa", "yes", "masala dosa", "yes", "something nice", "my usual please")
    assert "your usual Masala Dosa" in replies[4].text
    assert replies[5].preview["cart"]["lines"][0]["name"].startswith("Masala Dosa")


def test_the_last_order_can_be_repeated(talk):
    *_, first, again = talk(VEG, "two medu vadas and a masala dosa", "yes", "same as last time please")
    amounts = {line["name"].split(" (")[0]: line["quantity"] for line in again.preview["cart"]["lines"]}
    assert amounts == {"Medu Vada": 2, "Masala Dosa": 1}
    assert again.preview["total"] == first.order["total"]
    assert again.order is None, "a repeat needs its own yes"


def test_a_repeat_meets_the_rules_of_today(talk):
    """A new allergy also applies to what was ordered yesterday."""
    anyone = {"diet": "nonveg", "allergens": [], "city": "Bengaluru"}
    *_, again = talk(anyone, "kung pao chicken", "yes", "same again, but I'm allergic to peanuts now")
    assert again.preview is None
    assert all("peanut" not in dish["allergens"] for dish in again.options)


def test_a_repeat_can_be_changed_in_the_same_message(talk):
    *_, two = talk(VEG, "masala dosa", "yes", "same as last time but make it two")
    [line] = two.preview["cart"]["lines"]
    assert (line["name"].split(" (")[0], line["quantity"]) == ("Masala Dosa", 2)


def test_nothing_to_repeat_is_said_plainly(talk):
    [ask] = talk(VEG, "kal wala hi bhej do")
    assert "purana order nahi mila" in ask.text
    assert ask.text.endswith("?")


def test_two_edits_in_one_message(talk):
    *_, both = talk(VEG, "masala dosa", "change it to 4 and add a medu vada")
    amounts = {line["name"].split(" (")[0]: line["quantity"] for line in both.preview["cart"]["lines"]}
    assert amounts == {"Masala Dosa": 4, "Medu Vada": 1}


def test_a_crash_leaves_no_yes_waiting(talk, monkeypatch, site):
    """A swap once crashed halfway. The old preview was still waiting, and the next "yes" ordered the old dish."""
    client = Twiggy(site)
    token = client.new_user(VEG)
    chat = client.say(token, "masala dosa").conversation_id

    async def crash(*_):
        raise RuntimeError("half way through a swap")

    monkeypatch.setattr("app.genie.agent.plan", crash)
    assert client.say(token, "swap it for something milder", chat).error
    monkeypatch.undo()
    after = client.say(token, "yes", chat)
    assert after.order is None
    assert after.preview, "it shows the cart again instead"


# ------------------------------------------------------------ when the model misbehaves


@dataclass
class Script:
    """A pretend model that says and calls exactly what it was told to."""

    steps: list
    usage: Usage = field(default_factory=Usage)
    first: list = field(default_factory=list)  # what code had looked up before the model was asked
    results: list = field(default_factory=list)

    def already(self, results):
        self.first += [(call.name, data) for call, data in results]

    async def next(self, on_text):
        step = self.steps.pop(0) if self.steps else Step("Done.", [])
        if isinstance(step, Exception):
            raise step
        if step.text:
            on_text(step.text)
        return step

    def give_results(self, results):
        self.results += [data for _, data in results]

    def tell(self, text):
        self.results.append(text)


def turn(site, user, message, *steps, memory=None, said=()) -> tuple[str, Script, Memory]:
    """One turn with a scripted model, after what the user has `said`. `site` keeps the MCP server running."""
    script, memory = Script(list(steps)), memory or Memory()
    with db.tx() as conn:
        token = accounts.issue_token(conn, user.id, "web")

    async def run():
        async with Hands(token, lambda *_: None) as hands:
            desk = Desk(
                user,
                memory,
                [("user", text) for text in said],
                hands,
                lambda *_: None,
                Past(None, []),
                "lunch",
                [],
                make_model=lambda *_: script,
            )
            return await answer(desk, message)

    return asyncio.run(run()), script, memory


def call(name, **arguments) -> Step:
    return Step("", [ToolCall(name, arguments)])


def test_code_searches_first_so_an_order_takes_one_answer(site, make_user, run):
    user = make_user()
    added = call("add_to_cart", dish_id="D0001", reply="A crisp Schezwan Fried Rice for you.")
    _, script, memory = turn(site, user, "schezwan fried rice", added)
    [(tool, found)] = script.first
    assert tool == "search_restaurants"
    assert found["exact_match"]
    assert memory.waiting_for == "yes", "the model was asked once and the bill is there"


def test_code_opens_the_menu_first_for_a_change(site, make_user, run):
    user = make_user()
    run(carts.add, user, "D0001")
    _, script, _ = turn(site, user, "swap it for something milder", Step("Here you go.", []))
    assert [tool for tool, _ in script.first] == ["get_menu"]


def test_nothing_is_searched_for_when_no_food_is_named(site, make_user):
    _, script, _ = turn(site, make_user(), "tell me a joke", Step("Why did the dosa blush?", []))
    assert script.first == []


@pytest.mark.parametrize("message", ["make it two", "remove it", "what's the total?", "why this one?"])
def test_what_leaves_nothing_to_choose_does_not_ask_the_model(site, make_user, run, message):
    user = make_user()
    run(carts.add, user, "D0001")
    _, script, _ = turn(site, user, message, NoModel("must not be asked"))
    assert len(script.steps) == 1


def test_it_does_not_say_that_it_removed_something_and_did_not(site, make_user, run):
    user = make_user()
    run(carts.add, user, "D0001")
    said = Step("I've removed the fried rice for you. Here are some light dishes.", [])
    reply, _, _ = turn(site, user, "I have a fever, get me something lighter", said)
    assert "removed" not in reply
    assert "Your cart now has 1 x" in reply


def test_what_the_model_writes_about_is_what_is_on_screen(site, make_user):
    user = make_user(city="Hyderabad")
    said = Step("The biryani of Tiffin Express 76 is spicy, the one of Urban Express 28 is milder.", [])
    _, _, memory = turn(site, user, "compare the two best chicken biryanis", said)
    assert {d["restaurant_name"] for d in memory.offered} == {"Tiffin Express 76", "Urban Express 28"}


def test_the_model_cannot_place_an_order(site, make_user, run):
    user = make_user()
    run(carts.add, user, "D0001")
    preview = run(orders.preview, user)
    _, script, _ = turn(
        site,
        user,
        "surprise me with a side dish",
        call("place_order", confirmation_id=preview.confirmation_id),
        Step("Placed!", []),
    )
    assert script.results[0]["error"] == "NO_SUCH_TOOL"
    assert run(orders.recent, user) == []


def test_the_model_cannot_drop_a_rule_the_user_gave(site, make_user):
    _, script, _ = turn(
        site,
        make_user(),
        "chinese, no peanuts, under 300, I am vegetarian",
        call("search_restaurants", query="chinese", max_price=5000, diet="nonveg"),
    )
    dishes = [d for r in script.results[0]["restaurants"] for d in r["dishes"]]
    assert dishes
    assert all(
        d["price"] <= 300 and d["veg_type"] == "veg" and "peanut" not in d["allergens"] for d in dishes
    )


def test_a_close_dish_is_offered_and_never_slipped_into_the_cart(site, make_user, run):
    user = make_user(city="Pune")  # Pune has no biryani at all
    found = run(catalog.search, user, query="chicken biryani")
    assert not found.exact_match
    close = found.restaurants[0].dishes[0].dish_id
    _, script, memory = turn(
        site,
        user,
        "chicken biryani for two",
        call("search_restaurants", query="chicken biryani"),
        call("add_to_cart", dish_id=close, quantity=2),
        call("show_options", dish_ids=[close]),
        Step("There is no chicken biryani in Pune. Would this work?", []),
    )
    assert script.results[1]["error"] == "ONLY_CLOSE"
    assert run(carts.view, user).lines == []
    assert [dish["dish_id"] for dish in memory.offered] == [close]


@pytest.mark.parametrize(
    ("message", "language"),
    [
        ("my kid wants noodles, nothing spicy", "English"),
        ("mujhe noodles chahiye", "Hinglish, in Latin letters"),
    ],
)
def test_the_model_is_told_which_language_to_answer_in(site, make_user, monkeypatch, message, language):
    """Left to choose, it once answered an English message in Hinglish."""
    prompts = []
    monkeypatch.setattr(loop, "system_prompt", lambda desk: prompts.append(real(desk)) or prompts[-1])
    turn(site, make_user(), message)
    assert f"Answer in {language}." in prompts[0]


def test_an_amount_belongs_to_the_dish_it_was_said_with(talk):
    """No restaurant has naan. The 2 was for the naan, so it must not double the paneer."""
    [ask] = talk(VEG, "paneer butter masala and 2 butter naan")
    assert [line["quantity"] for line in ask.preview["cart"]["lines"]] == [1]


def test_the_amount_the_user_named_is_kept(site, make_user, run):
    user = make_user()
    turn(site, user, "bhai do idli sambar mangwa do", call("add_to_cart", dish_id="D0005", quantity=1))
    assert [line.quantity for line in run(carts.view, user).lines] == [2]


def test_naming_an_amount_may_go_above_the_limit_and_says_so(site, make_user, run):
    """ "Under 300", then "make it two": the model once took one away again to stay under 300."""
    user = make_user()
    run(carts.add, user, "D0005")  # Rs 286
    memory = Memory(heard=asdict(Heard(max_total=300)))
    twice = call("add_to_cart", dish_id="D0005", quantity=2, mode="set")
    reply, _, memory = turn(site, user, "make it two", twice, Step("Two it is.", []), memory=memory)
    assert run(carts.view, user).total == 572
    assert "above the ₹300 you asked for" in reply
    assert memory.waiting_for == "yes"


def test_the_reply_comes_with_the_last_change(site, make_user):
    """One model call less for every order: it does not have to be asked again what it did."""
    add = call("add_to_cart", dish_id="D0005", reply="Soft idlis from Dosa Point.")
    reply, script, _ = turn(site, make_user(), "idli sambar", add, Step("One call too many.", []))
    assert reply.startswith("Soft idlis from Dosa Point. The total is")
    assert len(script.steps) == 1, "the last step was not needed"


def test_two_dishes_in_one_step_get_a_sentence_each(site, make_user):
    idli = call("add_to_cart", dish_id="D0005", reply="Soft idlis for you.").calls
    vada = call("add_to_cart", dish_id="D0006", reply="And a crisp medu vada.").calls
    reply, _, _ = turn(site, make_user(), "idli sambar and a medu vada", Step("", idli + vada))
    assert reply.startswith("Soft idlis for you. And a crisp medu vada. The total is")


def test_a_reply_does_not_end_a_half_finished_order(site, make_user, run):
    user = make_user()
    idli = call("add_to_cart", dish_id="D0005", reply="Here are your idlis.")
    vada = call("add_to_cart", dish_id="D0006", reply="Idlis and a vada it is.")
    reply, _, _ = turn(site, user, "idli sambar and a medu vada", idli, vada)
    assert len(run(carts.view, user).lines) == 2
    assert reply.startswith("Idlis and a vada it is.")


def test_two_people_with_different_diets_get_a_dish_each(site, make_user, run):
    """ "She is vegetarian" once made the chicken biryani impossible as well, and so did "I'm veg, he wants butter
    chicken". Code finds both dishes, and the one who writes comes first."""
    ask_nobody = AssertionError("no model is needed")

    def ordered(message: str) -> list[str]:
        user = make_user()
        turn(site, user, message, ask_nobody)
        return [line.veg_type for line in run(carts.view, user).lines]

    assert ordered("dinner for two. she is vegetarian, I want chettinad chicken") == ["nonveg", "veg"]
    assert ordered("dinner for us two, i'm veg, he wants chettinad chicken") == ["veg", "nonveg"]
    assert sorted(ordered("i'm vegetarian, my husband eats meat")) == ["nonveg", "veg"]


def test_the_vegetarian_plate_stays_vegetarian(site, make_user, run):
    """Two people share a cart, and only one of them eats meat. So the rule is about a plate, and not about the user."""
    user = make_user()
    _, _, memory = turn(site, user, "dinner for us two, i'm veg, he wants chettinad chicken")
    mine, his = run(carts.view, user).lines
    chicken = "D0002"
    assert his.dish_id != chicken
    swap = call("add_to_cart", dish_id=chicken, replace_dish_id=mine.dish_id, reply="Chicken for you.")
    _, script, _ = turn(site, user, "something cheaper for me", swap, memory=memory)
    assert script.results[0]["error"] == "DIET"
    assert [line.dish_id for line in run(carts.view, user).lines] == [mine.dish_id, his.dish_id]


def test_a_dish_that_takes_the_place_of_eight_comes_eight_times(site, make_user, run):
    """ "The chocolate one", with eight gulab jamuns in the cart. The model once put one brownie there."""
    user = make_user()
    run(carts.add, user, "D0005", 8)
    swap = call("add_to_cart", dish_id="D0001", replace_dish_id="D0005", reply="Dosas it is.")
    turn(site, user, "hmm, something crispy", swap)
    assert [(line.dish_id, line.quantity) for line in run(carts.view, user).lines] == [("D0001", 8)]


def test_an_answer_above_the_bill_is_never_lost(site, make_user, run):
    """ "Do you have sushi?" once got the bill and nothing else: the model had answered with a question, and only code
    may ask there."""
    user = make_user()
    idli = call("add_to_cart", dish_id="D0005", reply="Idlis for you.")
    _, _, memory = turn(site, user, "idli sambar", idli)
    asked = Step("We have no sushi, but would you like some noodles?", [])
    reply, _, memory = turn(site, user, "do you have sushi?", asked, memory=memory)
    assert reply.startswith("We have no sushi. The total is")
    reply, _, _ = turn(site, user, "and pizza?", Step("Would you like noodles?", []), memory=memory)
    assert reply.startswith("Nothing in Bengaluru matches 'pizza'. The total is")


def test_a_dish_that_the_model_recommends_can_be_taken(site, make_user, run):
    """ "Chaat Hub 1 has a better one", it wrote above the bill, and "ok that one" ordered the dish on the bill."""
    user = make_user()
    _, _, memory = turn(site, user, "medu vada", call("add_to_cart", dish_id="D0005", reply="Idlis for you."))
    look = call("search_restaurants", query="masala dosa")
    advice = Step("The Masala Dosa is rated higher.", [])
    _, _, memory = turn(site, user, "is there a better one?", look, advice, memory=memory)
    assert {catalog.base_name(dish["name"]) for dish in memory.on_screen} == {"Masala Dosa"}
    turn(site, user, "ok that one", AssertionError("no model is needed"), memory=memory)
    [line] = run(carts.view, user).lines
    assert catalog.base_name(line.name) == "Masala Dosa"


def test_something_else_is_not_the_same_dish_from_next_door(site, make_user, run):
    user = make_user()
    run(carts.add, user, "D0005")
    with db.tx() as conn:
        name = conn.execute("select name from dishes where id = 'D0005'").fetchone()["name"]
        [other] = (
            conn.execute(
                "select id from dishes where split_part(name, ' (', 1) = %s and id <> 'D0005'"
                " and restaurant_id = (select restaurant_id from dishes where id = 'D0005') limit 1",
                (catalog.base_name(name),),
            )
            .fetchone()
            .values()
        )
    same = call("add_to_cart", dish_id=other, replace_dish_id="D0005", reply="Here you go.")
    for wish in ("something with lots of veggies", "more crunchy"):
        _, script, _ = turn(site, user, wish, call("get_menu", restaurant_id="R001"), same)
        assert "SAME_DISH" in [result.get("error") for result in script.results]


def test_what_the_model_swapped_can_be_swapped_back(site, make_user, run):
    """ "Hmm no, go back to the biryanis" brought another biryani: undo knew only the changes that code had made."""
    user = make_user()
    run(carts.add, user, "D0005", 2)
    swap = call("add_to_cart", dish_id="D0001", replace_dish_id="D0005", reply="Dosas it is.")
    _, _, memory = turn(site, user, "something crispy", swap)
    assert [line.dish_id for line in run(carts.view, user).lines] == ["D0001"]
    turn(site, user, "hmm no, go back to the idlis", AssertionError("no model is needed"), memory=memory)
    assert [(line.dish_id, line.quantity) for line in run(carts.view, user).lines] == [("D0005", 2)]


def test_a_question_about_the_dish_changes_nothing(site, make_user, run):
    """ "Is it big enough for two?", and the model made it two plates."""
    user = make_user()
    run(carts.add, user, "D0005")
    two = call("add_to_cart", dish_id="D0005", quantity=2, mode="set", reply="Two it is.")
    _, script, _ = turn(site, user, "will it do for a hungry couple?", two)
    assert script.results[0]["error"] == "ONLY_A_QUESTION"
    assert [line.quantity for line in run(carts.view, user).lines] == [1]


def test_one_more_dish_leaves_the_others_alone(site, make_user, run):
    """ "Roti nahi hai? toh ek jeera rice": the model put the rice in the place of the butter chicken, and twice."""
    user = make_user()
    run(carts.add, user, "D0005", 2)
    swap = call("add_to_cart", dish_id="D0001", replace_dish_id="D0005", reply="Ek dosa bhi.")
    turn(site, user, "roti nahi hai? toh ek masala dosa", swap, said=["do idli aur ek roti"])
    there = {line.dish_id: line.quantity for line in run(carts.view, user).lines}
    assert there == {"D0005": 2, "D0001": 1}


def test_an_order_of_several_dishes_is_not_thrown_out(site, make_user, run):
    """ "Rice for one only, my husband is on a diet": a new cart with a salad for him threw out her butter chicken."""
    user = make_user()
    run(carts.add, user, "D0001")
    run(carts.add, user, "D0005")
    with db.tx() as conn:
        elsewhere = conn.execute(
            "select d.id from dishes d join restaurants r on r.id = d.restaurant_id"
            " where r.city = 'Bengaluru' and r.is_open and r.id <> 'R001' and d.veg_type = 'veg' limit 1"
        ).fetchone()["id"]
    new = call("add_to_cart", dish_id=elsewhere, start_new_cart=True, reply="Something light for him.")
    _, script, _ = turn(site, user, "my husband is on a diet", new)
    assert script.results[0]["error"] == "OTHER_RESTAURANT"
    assert len(run(carts.view, user).lines) == 2


def test_a_dish_that_is_only_shown_is_not_said_to_be_in_the_cart(site, make_user):
    look = call("search_restaurants", query="masala dosa")
    said = Step("Maine Masala Dosa cart mein daal diya hai!", [])
    reply, _, memory = turn(site, make_user(), "kuch halka phulka batao", look, said)
    assert memory.on_screen
    assert "daal diya" not in reply


def test_a_swap_that_names_both_dishes_needs_no_model(site, make_user, run):
    """ "Change the rice to dal makhani": the model once kept the rice and took out the paneer."""
    user = make_user()
    run(carts.add, user, "D0005")
    turn(site, user, "change the idli to a masala dosa", AssertionError("no model is needed"))
    [line] = run(carts.view, user).lines
    assert "Masala Dosa" in line.name


def test_a_model_that_stops_halfway_is_reminded_once(site, make_user, run):
    user = make_user()
    one = call("add_to_cart", dish_id="D0002", reply="Chettinad Chicken for you.")
    talk_only = Step("Enjoy the idlis.", [])
    other = call("add_to_cart", dish_id="D0005", reply="And the idlis.")
    message = "a chettinad chicken and idlis"
    reply, script, _ = turn(site, user, message, one, talk_only, other)
    assert "you changed 1" in script.results[1]
    assert len(run(carts.view, user).lines) == 2
    assert reply.startswith("And the idlis.")


def test_a_reply_about_a_refused_change_is_dropped(site, make_user):
    peanuts = call("add_to_cart", dish_id="D0010", reply="Lemon rice is in your cart!")
    reply, _, _ = turn(
        site, make_user(allergens=["peanut"]), "lemon rice", peanuts, Step("That has peanut.", [])
    )
    assert reply == "That has peanut."


def test_adding_a_dish_never_empties_the_cart(site, make_user, run):
    """Seen on the live site: "add a gulab jamun too" threw two idlis out, because no gulab jamun is sold there."""
    user = make_user()
    run(carts.add, user, "D0005", 2)
    other_place = call("add_to_cart", dish_id="D0157", start_new_cart=True, reply="Added!")
    menu = call("get_menu", restaurant_id="R007")
    offer = call(
        "show_options", dish_ids=["D0157"], reply="It is at Dosa Junction 7. Start a new cart there?"
    )
    reply, script, memory = turn(site, user, "add a gulab jamun too", other_place, menu, offer)
    assert script.results[0]["error"] == "OTHER_RESTAURANT"
    assert [line.dish_id for line in run(carts.view, user).lines] == ["D0005"]
    assert reply == "It is at Dosa Junction 7. Start a new cart there?"
    reply, _, _ = turn(site, user, "yes", memory=memory)
    assert [line.dish_id for line in run(carts.view, user).lines] == ["D0157"]
    assert "This started a new cart" in reply


def test_another_cuisine_is_offered_and_not_just_added(site, make_user, run):
    """Asked for chinese food without soy, which Pune does not have, the model put a North Indian dish in the cart."""
    user = make_user()
    look = call("search_restaurants", cuisine="South Indian")
    idli = call("add_to_cart", dish_id="D0005", reply="No Chinese without soy, so here are idlis.")
    offer = call("show_options", dish_ids=["D0005"], reply="No Chinese without soy. Idlis instead?")
    menu = call("get_menu", restaurant_id="R001")
    reply, script, memory = turn(site, user, "chinese food, I am allergic to soy", look, menu, idli, offer)
    assert script.results[2]["error"] == "OTHER_CUISINE"
    assert not run(carts.view, user).lines
    assert reply == "No Chinese without soy. Idlis instead?"
    assert memory.waiting_for == "choice"


def test_options_that_are_promised_are_shown(site, make_user):
    """The model wrote "here are some options" and forgot to show any."""
    search = call("search_restaurants", query="masala dosa")
    said = Step("No pizza here, but these are popular.", [])
    reply, _, memory = turn(site, make_user(), "pizza please", search, said)
    assert reply == "No pizza here, but these are popular."
    assert memory.waiting_for == "choice"
    assert 1 <= len(memory.offered) <= 3


def test_the_dishes_on_screen_are_the_ones_the_model_writes_about(site, make_user):
    """It wrote "Idli Sambar, or even Fruit Custard" above cards for three other dishes."""
    search = call("search_restaurants", limit=20)
    said = Step("How about Fruit Custard, or a mild idli sambar?", [])
    _, _, memory = turn(site, make_user("veg"), "what can my kid eat?", search, said)
    assert [catalog.base_name(dish["name"]) for dish in memory.offered] == ["Fruit Custard", "Idli Sambar"]


def test_a_dish_the_model_adds_twice_is_added_once(site, make_user, run):
    """Seen on the live site: "masala dosa" put two on the bill."""
    user = make_user()
    once = call("add_to_cart", dish_id="D0005", quantity=1)
    turn(site, user, "idli sambar", Step("", once.calls * 2), Step("Here it is.", []))
    assert [line.quantity for line in run(carts.view, user).lines] == [1]


def test_a_model_going_back_and_forth_is_stopped(site, make_user, run):
    user = make_user()

    def amount(n):
        return call("add_to_cart", dish_id="D0005", quantity=n, mode="set")

    _, script, _ = turn(
        site, user, "idli sambar for the family", amount(2), amount(1), amount(2), Step("Done.", [])
    )
    assert script.results[2]["error"] == "ALREADY_DONE"
    assert run(carts.view, user).lines[0].quantity == 1


def test_a_second_dish_is_not_bound_by_what_was_said_about_the_first(talk):
    *_, both = talk(VEG, "something spicy under 300", "make it two", "add a masala dosa")
    names = [line["name"] for line in both.preview["cart"]["lines"]]
    assert any(name.startswith("Masala Dosa") for name in names), "it is neither spicy nor under 150"
    assert "₹300" not in both.text, "that limit was given up by making it two"


def test_it_is_the_dish_in_the_cart(site, make_user):
    """ "I took Fish Fry out of your cart. It has a top 4.9 rating", and that was about the new dish."""
    praise = call("add_to_cart", dish_id="D0005", reply="It has a lovely crisp edge.")
    reply, _, _ = turn(site, make_user(), "idli sambar", praise)
    assert reply.index("Your cart now has") < reply.index("It has a lovely crisp edge.")


def test_only_code_asks_the_question_that_a_yes_answers(site, make_user):
    talkative = Step("Idli Sambar it is. Would you like a coffee with it? Shall I place it?", [])
    reply, _, _ = turn(site, make_user(), "idli sambar", call("add_to_cart", dish_id="D0005"), talkative)
    assert "coffee" not in reply
    assert reply.count("?") == 1


def test_a_made_up_price_or_order_never_reaches_the_user(site, make_user):
    for lie in ("It is only ₹49 today!", "Great news, your order is confirmed."):
        reply, _, _ = turn(
            site, make_user(), "masala dosa", call("add_to_cart", dish_id="D0005"), Step(lie, [])
        )
        assert lie not in reply
        assert "Shall I place this order" in reply


@pytest.mark.parametrize(
    ("text", "claimed"),
    [
        ("I've added one masala dosa and two medu vadas for you.", {"Masala Dosa", "Medu Vada"}),
        ("Here is a hot Mysore Masala Dosa from Dosa Point.", {"Mysore Masala Dosa"}),
        ("I picked Idli Sambar, because medu vada takes too long.", {"Idli Sambar"}),
        ("Medu vada is sold out.", set()),
        ("I've added it to your cart!", set()),
    ],
)
def test_what_a_sentence_says_about_the_cart(text, claimed):
    menu = ["Masala Dosa (Large)", "Mysore Masala Dosa", "Medu Vada", "Idli Sambar (Combo)"]
    assert dishes_claimed(text, menu) == claimed


def test_a_dish_that_is_not_in_the_cart_is_not_claimed(site, make_user):
    menu = call("get_menu", restaurant_id="R001")
    lie = call("add_to_cart", dish_id="D0005", reply="I've added idli sambar and two medu vadas.")
    reply, _, _ = turn(site, make_user(), "idli sambar", menu, lie)
    assert "vada" not in reply
    assert "1 x Idli Sambar" in reply


def test_something_cheaper_has_to_be_cheaper(site, make_user, run):
    """The model once "swapped" a biryani for one at the same price."""
    user = make_user()
    run(carts.add, user, "D0001")  # Rs 343, spice 4
    menu = call("get_menu", restaurant_id="R001")
    same_price = call("add_to_cart", dish_id="D0018", replace_dish_id="D0001", reply="A cheaper dosa!")
    cheaper = call("add_to_cart", dish_id="D0020", replace_dish_id="D0001", reply="This one costs less.")
    reply, script, _ = turn(site, user, "got anything cheaper?", menu, same_price, cheaper)
    assert script.results[1]["error"] == "NOT_WHAT_WAS_ASKED"
    assert [line.dish_id for line in run(carts.view, user).lines] == ["D0020"]
    assert reply.startswith("Your cart now has 1 x Masala Dosa (Combo). This one costs less.")


def test_the_model_cannot_add_what_was_turned_down(site, make_user, run):
    """ "Biryani, but not chicken or mutton", and it was a chicken biryani."""
    user = make_user(city="Chennai")
    with db.tx() as conn:
        place = conn.execute("select restaurant_id from dishes where id = 'D0887'").fetchone()
    found = call("get_menu", restaurant_id=place["restaurant_id"])
    chicken = call("add_to_cart", dish_id="D0887", reply="A lovely biryani.")
    _, script, _ = turn(site, user, "biryani, but not chicken or mutton", found, chicken)
    assert script.results[-1]["error"] == "NOT_WANTED"
    assert not any({"Chicken", "Mutton"} & set(line.name.split()) for line in run(carts.view, user).lines)


def test_a_model_that_ignores_the_limit_twice_is_overruled(site, make_user, run):
    user = make_user()
    too_dear = call("add_to_cart", dish_id="D0001")  # Rs 343
    reply, script, _ = turn(
        site, user, "dosa under 200", too_dear, Step("Here you go.", []), Step("Fine.", [])
    )
    assert any("above the Rs 200 limit" in str(r) for r in script.results), "it is told why, once"
    assert run(carts.view, user).total <= 200
    assert "Here you go" not in reply


def test_dishes_the_user_named_may_cost_more_if_they_agree(talk):
    both, okay, yes = talk(VEG, "masala dosa and medu vada under 400", "okay", "yes")
    assert "above your ₹400 limit" in both.text
    assert both.preview is None
    assert "above the ₹400 you asked for" in okay.text
    assert yes.order["total"] == okay.preview["total"] > 400


def test_a_model_that_fails_halfway_leaves_nothing_behind(site, make_user, run):
    """The daily quota ran out after the model had added a dosa. Plain rules added another one."""
    user = make_user("veg")
    added = call("add_to_cart", dish_id="D0008", quantity=1)
    reply, _, memory = turn(site, user, "masala dosa", added, NoModel("quota"))
    [line] = run(carts.view, user).lines
    assert (catalog.base_name(line.name), line.quantity) == ("Masala Dosa", 1)
    assert memory.waiting_for == "yes"
    assert reply.count("Masala Dosa") == 1


def test_the_dishes_on_screen_stay_when_the_model_fails(site, make_user):
    """They were taken away, and "I'll take the second" got the answer "I didn't get that"."""
    user, memory = make_user("veg"), Memory()
    turn(site, user, "show me some options", NoModel("quota"), memory=memory)
    shown = memory.on_screen
    others = call("show_options", dish_ids=["D0008"])  # it offers something else, and then breaks off
    reply, *_ = turn(site, user, "tell me about the second", others, NoModel("quota"), memory=memory)
    assert reply.startswith(shown[1]["name"])
    assert memory.on_screen == shown


def test_a_choice_offered_instead_of_a_dish_replaces_it(site, make_user, run):
    user = make_user()
    run(carts.add, user, "D0001", 2)
    menu = call("get_menu", restaurant_id="R001")
    options = call("show_options", dish_ids=["D0005"], instead_of="D0001")
    _, _, memory = turn(site, user, "is there something cheaper?", menu, options, Step("This one?", []))
    turn(site, user, "yes", memory=memory)
    assert [(line.dish_id, line.quantity) for line in run(carts.view, user).lines] == [("D0005", 2)]


@pytest.mark.parametrize(
    ("message", "dishes"),
    [("something crunchy", ["D0003"]), ("something crunchy on the side", ["D0001", "D0003"])],
)
def test_a_new_dish_takes_the_old_ones_place_unless_both_are_wanted(site, make_user, run, message, dishes):
    user = make_user()
    run(carts.add, user, "D0001")
    menu = call("get_menu", restaurant_id="R001")
    turn(site, user, message, menu, call("add_to_cart", dish_id="D0003", reply="Here you go."))
    assert [line.dish_id for line in run(carts.view, user).lines] == dishes


def test_when_nothing_is_that_cheap_a_yes_takes_the_nearest(site, make_user):
    """It wrote "the most affordable option is Bhel Puri for 114", and the "yes" had nothing to say yes to."""
    user = make_user(city="Mumbai")
    search = call("search_restaurants", max_price=80)
    said = Step("I couldn't find anything under 80. The most affordable one is 114 rupees.", [])
    reply, _, _ = turn(site, user, "what do you have today for so little money", search, said)
    assert "The cheapest is" in reply
    assert reply.endswith("Shall I take that one anyway?")


def test_go_with_that_takes_the_dish_that_was_recommended(site, make_user):
    """It recommended the second dish on screen, and "ok go with that" took the first."""
    menu = call("get_menu", restaurant_id="R001")
    cards = call("show_options", dish_ids=["D0001", "D0003"], reply="I would take the Rava Upma.")
    _, _, memory = turn(site, make_user(), "mysore masala dosa or rava upma?", menu, cards)
    assert [dish["dish_id"] for dish in memory.offered] == ["D0003", "D0001"]


def test_two_dishes_in_one_message_both_stay(site, make_user, run):
    """ "Pav bhaji and a dabeli": the second one once took the place of the first."""
    user = make_user()
    both = Step(
        "", [*call("add_to_cart", dish_id="D0001").calls, *call("add_to_cart", dish_id="D0003").calls]
    )
    turn(site, user, "mysore masala dosa and rava upma", both, Step("Both are on the way to you.", []))
    assert [line.dish_id for line in run(carts.view, user).lines] == ["D0001", "D0003"]


def test_the_model_can_swap_one_of_two_plates(site, make_user, run):
    user = make_user()
    run(carts.add, user, "D0001", 2)
    menu = call("get_menu", restaurant_id="R001")
    swap = call("add_to_cart", dish_id="D0003", replace_dish_id="D0001", reply="One of each now.")
    turn(site, user, "swap one of them for the upma", menu, swap)
    assert {line.dish_id: line.quantity for line in run(carts.view, user).lines} == {"D0001": 1, "D0003": 1}


def test_nobody_gets_two_plates_without_asking(site, make_user, run):
    """ "A post workout meal" once became two chicken bowls."""
    user = make_user()
    two, one = (call("add_to_cart", dish_id="D0001", quantity=n, reply="Enjoy!") for n in (2, 1))
    _, script, _ = turn(site, user, "a post workout meal", two, one)
    assert script.results[0]["error"] == "ONE_PLATE"
    assert [line.quantity for line in run(carts.view, user).lines] == [1]


def test_a_dish_on_the_bill_is_not_added_a_second_time(site, make_user, run):
    """ "Fine, I'll take the paneer", with that paneer on the bill: the model put a second one next to it."""
    user = make_user()
    run(carts.add, user, "D0001")
    twice = call("add_to_cart", dish_id="D0001", reply="Added!")
    praise = Step("Then it is a good choice.", [])
    _, script, _ = turn(site, user, "my friend says that dosa is great", twice, praise)
    assert script.results[0]["error"] == "ALREADY_DONE"
    assert [line.quantity for line in run(carts.view, user).lines] == [1]


def test_the_reply_says_why_a_dish_is_not_there(site, make_user):
    """Asked for peanut chikki, the model showed other sweets and did not say a word about the peanuts."""
    sweets = call("show_options", dish_ids=["D0151", "D0153"], reply="These sweets are lovely!")
    menu = call("get_menu", restaurant_id="R007")
    reply, _, memory = turn(site, make_user(allergens=["peanut"]), "peanut chikki", menu, sweets)
    assert "peanut" in reply and "left out" in reply
    assert memory.offered


def test_the_log_says_which_quota_was_reached():
    message = (
        "You exceeded your current quota, please check your plan. \n* Quota exceeded for metric: "
        "generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 500, model: gemini-3.1-flash-lite"
    )
    details = [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]
    full = APIError(429, {"error": {"message": message, "details": details}})
    assert llm._why(full) == "429, more than 500 for generate_content_free_tier_requests a day"
    assert llm._why(TimeoutError()) == "TimeoutError"


@pytest.mark.parametrize(
    ("error", "seconds"),
    [
        (APIError(429, {"error": {"message": "GenerateRequestsPerDayPerProjectPerModel"}}), 15 * 60),
        (APIError(429, {"error": {"message": "Quota exceeded per minute. Please retry in 36.2s."}}), 37),
        (APIError(503, {"error": {"message": "This model is experiencing high demand."}}), 15),
        (TimeoutError(), 15),
    ],
)
def test_a_model_that_just_failed_gets_a_rest(monkeypatch, error, seconds):
    monkeypatch.setattr(llm, "_resting_until", {})
    monkeypatch.setattr(llm.time, "monotonic", lambda: 1000.0)
    monkeypatch.setattr(llm, "get_settings", lambda: Settings(gemini_api_key="x", gemini_models="big,small"))
    llm._rest("big", error)
    assert llm._resting_until["big"] == 1000 + seconds
    assert llm.GeminiTurn("", [], [])._models == ["small"]


def test_one_turn_never_asks_the_same_question_twice(site, make_user):
    """When the model gives up, the rules start again. They showed the same search a second time."""
    with db.tx() as conn:
        token = accounts.issue_token(conn, make_user("veg").id, "web")

    async def look():
        async with Hands(token, lambda *_: None) as hands:
            dosa = await hands.use("search_restaurants", {"query": "dosa"})
            await hands.use("search_restaurants", {"query": "idli"})
            again = await hands.use("search_restaurants", {"query": "dosa"})
            return hands.calls, again is dosa, hands.last_search == dosa.data["restaurants"]

    assert asyncio.run(look()) == (2, True, True)


def test_when_the_model_is_down_the_planner_takes_over(site, make_user):
    reply, _, memory = turn(site, make_user("veg"), "masala dosa", NoModel("quota"))
    assert "Masala Dosa" in reply
    assert memory.waiting_for == "yes"


@pytest.mark.parametrize(
    ("text", "allowed"),
    [
        ("That is ₹343 in total.", True),
        ("That is ₹99 in total.", False),
        ("Rs. 343 it is", True),
        ("Your order is placed", False),
        ("I have placed your order", False),
        ("Aapka order ho gaya", False),
        ("A lovely crisp dosa.", True),
    ],
)
def test_claims_are_checked_against_the_tools(text, allowed):
    assert is_supported(text, {343}, order_seen=False) is allowed


@pytest.mark.parametrize(("only", "models"), [(None, ["big", "small"]), ("small", ["small"]), ("rules", [])])
def test_evals_can_pick_one_model(monkeypatch, only, models):
    monkeypatch.setattr(llm, "_resting_until", {})
    monkeypatch.setattr(llm, "get_settings", lambda: Settings(gemini_api_key="x", gemini_models="big,small"))
    assert llm.GeminiTurn("", [], [], only)._models == models


def test_another_model_can_carry_on_with_the_tool_calls(monkeypatch):
    """Without a signature on every tool call, the second Gemini model answered 400, and the rules had to take over."""
    monkeypatch.setattr(llm, "get_settings", lambda: Settings(gemini_api_key="x", gemini_models="big,small"))
    model = llm.GeminiTurn("", [("user", "dosa")], [])
    call = types.FunctionCall(name="search_restaurants", args={})
    parts = [types.Part(text="Let me look."), types.Part(function_call=call, thought_signature=b"from big")]
    model._take("big", model._contents, parts, None)
    assert model._contents_for("big")[-1].parts == parts
    unsigned = [p.thought_signature for p in model._contents_for("small")[-1].parts]
    assert unsigned == [None, b"skip_thought_signature_validator"]


@pytest.mark.parametrize(
    ("chain", "behaviour", "answers", "asked"),
    [
        ("big,small", {"big": [0.01], "small": [0.01]}, "big", ["big"]),
        ("big,small", {"big": [5], "small": [0.01]}, "small", ["big", "small"]),  # slow: ask the next as well
        ("big,small", {"big": [TimeoutError()], "small": [0.01]}, "small", ["big", "small"]),
        ("big", {"big": [5, 0.01]}, "big", ["big", "big"]),  # nobody else to ask, so once more
        ("big,small", {"big": [TimeoutError()], "small": [OSError()]}, None, ["big", "small"]),
        (
            "big,small",
            {"big": [5], "small": [5]},
            None,
            ["big", "small"],
        ),  # silence: the rules answer instead
    ],
)
def test_whoever_speaks_first_is_listened_to(monkeypatch, chain, behaviour, answers, asked):
    monkeypatch.setattr(llm, "PATIENCE", 0.05)
    monkeypatch.setattr(llm, "FIRST_WORD", 0.2)
    monkeypatch.setattr(llm, "_resting_until", {})
    monkeypatch.setattr(llm, "get_settings", lambda: Settings(gemini_api_key="x", gemini_models=chain))
    model, seen = llm.GeminiTurn("", [("user", "dosa")], []), []

    async def speak(name, on_text, speaker):
        seen.append(name)
        wait = behaviour[name].pop(0)
        if isinstance(wait, Exception):
            raise wait
        await asyncio.sleep(wait)
        speaker.set_result(asyncio.current_task())
        return [], [types.Part(text=name)], None

    monkeypatch.setattr(model, "_ask", speak)
    if answers:
        assert asyncio.run(model.next(print)).text == answers
    else:
        with pytest.raises(NoModel):
            asyncio.run(model.next(print))
        assert len(model.usage.failed) == 2, "both are named in the log"
    assert seen == asked
