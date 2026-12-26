"""What Genie does with a message, before any model: one word per message, for each thing that can be on screen."""

import pytest

from app.genie import choices, edits
from app.genie.agent import decide
from app.genie.desk import Memory
from app.genie.faq import fixed_answers
from app.genie.questions import question
from app.genie.spelling import tidy
from app.genie.words import is_no
from app.services.memory import Past

DOSA = {"dish_id": "D1", "name": "Masala Dosa (Large)", "quantity": 1, "allergens": []}
CARDS = [
    {"name": "Medu Vada", "restaurant_name": "Sweet Corner 85", "rating": 4.9, "price": 341},
    {"name": "Pani Puri (Special)", "restaurant_name": "Urban Junction 109", "rating": 4.7, "price": 92},
    {"name": "Rasmalai (Large)", "restaurant_name": "Biryani Express 31", "rating": 4.8, "price": 124},
]
CARDS = [
    card
    | {"eta_minutes": 20 + n, "spice_level": n, "allergens": [], "veg_type": "veg", "jain_friendly": True}
    for n, card in enumerate(CARDS)
]

WITH_A_BILL = {
    # Only a plain yes orders
    "place": "yes | ok | yesss | haan bhej do | order kar do bhai | chalo thik hai | chalo yahi de do | go | thank you, order it | alright then | "
    "order | nice, do it | checkout | yesss plsss order | awesome | sold | sari | chalega | good to go | sure thing | haan ye theek hai | "
    "good, please order | ok give this | "
    "great, I'll take it | good choice, order it | bas, order karo",
    "drop": "ok skip it | ok leave it | my mom is cooking after all, cancel it | nah | no thanks | cancel this | leave it | wait | don't order it | cancel kar do | changed my mind | nahi chahiye",
    # Changes of an amount, done at once
    "amount": "2 | no, 2 | make that 3 | we are three now | 3 instead of 1 | add another for my sister | one for me and one for my wife | remove dosa | start over | "
    "make the dosa 2 | 2 masala dosas | ek aur | ek aur, bhai ke liye | take it out | too many, 5 | sounds nice, 1 pls | confirm 3 | nahi ek hi | ok get two | 3 is too much, 2 | skip the dosa | "
    "cancel the dosa | one for me one for mom | hmm that's a lot, one less | "
    "and 2 for my parents | remove everything except dosa | ok let's do one | double it | I want 3 | reduce it to 1 | go with 2 | "
    "cancel one | take one off | reset | new order | forget it, let's start fresh",
    # Questions that code can answer
    "the_bill": "how long will it take | when will it reach | how much is it | will it reach before that? | kab tak aayega? | how many rupees? | "
    "will that make it in time? | final bill? | how many minutes? | kitne ki hai?",
    "sooner": "is that the fastest you can do? | too slow | that's too long | anything quicker? | I can't wait that long | can it come sooner | FAST",
    "goes_with_it": "what goes well with this? | should I add something? | anything to go with it?",
    "contains": "isme nuts to nahi hai? | egg to nahi hai na? | is there any dairy in this? | are you sure it has no peanuts? | without egg right?",
    "how_far": "how far is the restaurant? | from which restaurant?",
    "whose": "what did you pick for the jain one? | which one is veg?",
    "per_head": "how much is that per person?",
    "who_is_open": "is anything open right now?",
    "nobody_labels_that": "is there garlic? | isme pyaaz hai kya",
    "has_meat": "is that chicken? | does it have mutton in it?",
    "hours": "is the restaurant open? | are they closed? | is it open till late?",
    "facts": "spicy level? | isme kya hai? | what's in it | is it jain? | sounds nice, but is it spicy? | that's still spicy? | how spicy | is the dosa spicy? | isme kitna spice hai | "
    "wait, before that, is it spicy? | kya hai yeh | that sounds good but is it spicy?",
    "not_in_it": "no bhel puri, everyone's sick of it | ok without coffee then | skip the naan | not biryani please",
    "the_cart": "show cart | what's in my cart? | what did you pick for me?",
    "change_the_order": "can i change it after ordering?",
    "why": "is it popular? | which one would you eat? | what do most people start with? | why this one | do you recommend it | whats the rating of this place | why is it the best | is that the one you'd recommend?",
    "my_profile": "where will you deliver",
    "something_else": "hmm not feeling it | nahi yeh nahi | i don't want dosa | not dosa, something else | any other options? | what else do they have",
    "elsewhere": "other restaurants? | not this restaurant | same thing from another restaurant",
    # The bill stays, with a fixed answer above it
    "again": "I'll have it | fine, I'll take the dosa | does it come with chutney? | can i pay later | hold on | i'll think about it | not yet | thanks | how many calories? | make it crispy please | can i pay cash | fine whatever | "
    "ok whatever, fine | how big is it? | is this enough for two people? | is it freshly made? | can i get my money back? | who is delivering it? | what's in the combo? | is it filling?",
    # Somebody has to choose, or to understand more
    "work": "forget the dosa, get me noodles | idli would be better | with a side of vada | too expensive | still too much | nope, too spicy | "
    "my wife wants something else | yes but no onion | i guess so | "
    "too much, under 150 each | egg one? | veg then | mehngi hai, kuch aur | is there anything with potato? | get it out | do i get it | get it right | i'm all good | also get it | make it large | one more thing | no changes | order both | make me 2 idlis | not fried though | and she's vegan | not that one, another dosa",
}
WITH_CARDS = {
    "accept 1": "cute. two of those | make it two then | the vada | 2 vadas | first | yes | you decide | ok go with your pick | doesn't matter | any one | ok whatever | hmm ok give me the first | the one from sweet corner | the one with highest rating",
    "has_meat": "is that chicken? | are these fish?",
    "accept 2": "pani puri x 3 | number 2 | middle one | add the second to my cart | the cheapest | sabse sasta wala | i'll take the pani puri | can i get two of the second one",
    "accept 3": "ok rasmalai | rasmalai sounds good | option 3 | teesra wala do plate",
    "which_is_best": "which one is best? | which one do you recommend? | which would you pick? | which one would you eat?",
    "drop": "ok leave it | never mind | no thanks",
    "something_else": "none of these | not these | neither | next | i've had that | I had that last week | show me more | others? | nah something else | i don't like any of them",
    "about_the_cards": "does the vada have nuts? | is the second one spicy? | and the third? | does the last one contain gluten? | is it really jain | are these spicy? | how much is the second one?",
    "several_cards": "the first two | all three | second and third | all of them please",
    "work": "whats rasmalai | is the first one from a good place? | vada and rasmalai | these are too expensive | "
    "leave the vada | forget the first one | the sweet one | something under 100 | tell me about the first one | not hungry for vada | "
    "which biryani has the best rating? | why not",
}
WITH_NOTHING = {
    "drop": "never mind | no thanks",
    "clarify": "nah | hi | hey genie | something nice | make it two | what's popular here",
    "work": "studying late and starving, what's under 150? | i skipped breakfast, get me something heavy | "
    "my flight got delayed, what can i eat? | any good biryani under 250? | surprise me | your best dish | late for work, need breakfast asap | something light | dinner for 4 | i just worked out, need something filling | who delivers fastest? | "
    "chicken biryani, but last time it was too oily | order masala dosa. actually make it crispy | "
    "something for a late dinner | cheapest thing on the menu | lunch for 5 colleagues, keep it under 1500 total",
    "nothing_there": "empty the cart | what's in my cart? | total?",
    "who_is_open": "anything open late night? | how many restaurants are there?",
    "what_kitchens": "what cuisines do you have? | what kind of food can I order?",
    "change_the_order": "I placed an order 10 min ago, can I add something?",
    "track": "where is my order? | how many minutes now? | it's late | kitni der lagegi?",
}


def _each(table):
    return [(message.strip(), node) for node, messages in table.items() for message in messages.split("|")]


def _what_happens(message: str, memory: Memory, lines: list) -> str:
    message = fixed_answers(tidy(message))[1]
    if lines and message and not is_no(message) and edits.amounts(message, lines) is not None:
        return "amount"
    node = decide(message, memory, lines, Past(None, []))
    if node == "accept":
        return f"accept {(choices.choice(message, memory.offered) or 0) % len(memory.offered) + 1}"
    if node == "tell":
        return question(message, lines, memory.on_screen)[0].__name__
    return node


@pytest.mark.parametrize(("message", "node"), _each(WITH_A_BILL))
def test_with_a_bill_on_screen(message, node):
    assert _what_happens(message, Memory(waiting_for="yes", confirmation_id="cnf_1"), [DOSA]) == node


@pytest.mark.parametrize(("message", "node"), _each(WITH_CARDS))
def test_with_dishes_to_choose_from(message, node):
    assert _what_happens(message, Memory(waiting_for="choice", offered=CARDS), []) == node


@pytest.mark.parametrize(("message", "node"), _each(WITH_NOTHING))
def test_with_nothing_on_screen(message, node):
    assert _what_happens(message, Memory(), []) == node
