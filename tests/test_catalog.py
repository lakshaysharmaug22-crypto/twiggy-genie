import pytest

from app.errors import Refused
from app.rules.food import problems
from app.services import catalog


def every_dish(result):
    return [dish for r in result.restaurants for dish in r.dishes]


def test_search_applies_every_filter_at_once(run, make_user):
    user = make_user("veg", ["peanut"], "Bengaluru")
    found = run(catalog.search, user, min_spice=4, max_price=300, max_eta_minutes=30, min_rating=4)
    assert every_dish(found)
    for r in found.restaurants:
        assert r.is_open
        assert r.rating >= 4
        for dish in r.dishes:
            assert dish.veg_type == "veg"
            assert "peanut" not in dish.allergens
            assert dish.spice_level >= 4
            assert dish.price <= 300
            assert dish.eta_minutes <= 30
            assert dish.eta_minutes == dish.prep_minutes + r.travel_minutes


@pytest.mark.parametrize("city", ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"])
@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_nothing_unsafe_is_ever_offered(run, make_user, city, diet):
    user = make_user(diet, ["dairy", "egg"], city)
    for dish in every_dish(run(catalog.search, user, limit=20, dishes_each=25)):
        assert not problems(dish.model_dump(), diet, ["dairy", "egg"])
        assert dish.can_order


def test_closed_restaurants_are_left_out_unless_asked_for(run, make_user):
    user = make_user(city="Bengaluru")
    assert all(r.is_open for r in run(catalog.search, user, limit=20).restaurants)
    everyone = run(catalog.search, user, limit=20, include_closed=True)
    closed = [r for r in everyone.restaurants if not r.is_open]
    assert {r.restaurant_id for r in closed} == {"R013", "R091"}
    assert not any(d.can_order for r in closed for d in r.dishes)


def test_a_restaurant_name_does_not_count_as_a_dish(run, make_user):
    """'chicken biryani' once returned grilled chicken from a place called Biryani Hub."""
    found = run(catalog.search, make_user(city="Chennai"), query="chicken biryani", limit=20, dishes_each=25)
    assert {d.name.split(" (")[0] for d in every_dish(found)} == {"Hyderabadi Chicken Biryani"}


@pytest.mark.parametrize(
    ("query", "exact", "restaurants", "dish"),
    [
        # "sweet" was read as a wish for a dessert, so none of the ten places with it in their name could be found
        ("Sweet Corner 85", True, {"Sweet Corner 85"}, None),
        ("masala dosa from sweet corner", True, {"Sweet Corner 85"}, "Masala Dosa"),
        ("dosa junction", True, {"Dosa Junction 7", "Dosa Junction 97"}, None),
        ("pizza at Sweet Corner 85", False, {"Sweet Corner 85"}, None),
        ("Sweet Corner 99", False, {"Sweet Corner 85"}, None),
    ],
)
def test_a_restaurant_is_found_by_its_name(run, make_user, query, exact, restaurants, dish):
    found = run(catalog.search, make_user("veg", city="Bengaluru"), query=query)
    assert found.exact_match is exact
    assert {r.name for r in found.restaurants} == restaurants
    if dish:
        assert all(d.name.startswith(dish) for d in every_dish(found))


@pytest.mark.parametrize(
    "query", ["dal makhani and jeera rice", "dal makhani jeera rice", "2 dal makhani, 1 jeera rice"]
)
def test_two_dishes_come_from_one_restaurant(run, make_user, query):
    found = run(catalog.search, make_user("veg", city="Bengaluru"), query=query)
    assert found.message == "5 restaurants have all of these."
    for r in found.restaurants:
        assert [d.name.split(" (")[0] for d in r.dishes] == ["Dal Makhani", "Jeera Rice"]


@pytest.mark.parametrize("query", ["chicken biryani and vegetarian", "chicken biryani vegetarian"])
def test_a_meat_dish_and_any_vegetarian_one(run, make_user, query):
    found = run(catalog.search, make_user(city="Hyderabad"), query=query)
    assert found.exact_match
    for r in found.restaurants:
        biryani, other = r.dishes
        assert "Chicken Biryani" in biryani.name
        assert other.veg_type == "veg"


def test_a_diet_after_a_comma_is_a_filter(run, make_user):
    found = run(catalog.search, make_user(city="Bengaluru"), query="masala dosa, veg")
    assert all("Masala Dosa" in d.name for d in every_dish(found))
    assert found.restaurants[0].dishes[0].name.startswith("Masala Dosa")


def test_the_part_that_nobody_sells_is_named(run, make_user):
    found = run(catalog.search, make_user("veg", city="Bengaluru"), query="masala dosa and coffee")
    assert {d.name.split(" (")[0] for d in every_dish(found)} == {"Masala Dosa"}
    assert "Nothing in Bengaluru matches 'coffee'" in found.message


def test_a_wrong_cuisine_does_not_hide_a_named_restaurant(run, make_user):
    """A model saw "Biryani Corner 118", also filtered by Biryani, and told the user it does not exist."""
    found = run(catalog.search, make_user(city="Hyderabad"), query="Biryani Corner 118", cuisine="Biryani")
    assert [(r.name, r.cuisine) for r in found.restaurants] == [("Biryani Corner 118", "Healthy")]


def test_an_allergen_that_hides_everything_is_explained(run, make_user):
    found = run(catalog.search, make_user(allergens=["shellfish"], city="Chennai"), query="prawn curry")
    assert not found.exact_match
    assert found.hidden_for_safety == 23
    assert "contain shellfish" in found.message
    assert not any("shellfish" in d.allergens for d in every_dish(found))


def test_a_dish_the_city_does_not_have_is_not_invented(run, make_user):
    found = run(catalog.search, make_user("veg", city="Pune"), query="paneer biryanis")
    assert not found.exact_match
    assert "No exact match" in found.message
    assert all("Paneer" in d.name for d in every_dish(found))
    assert not any("Biryani" in d.name for d in every_dish(found))


def test_a_restaurant_that_does_not_exist_gets_similar_names(run, make_user):
    found = run(catalog.search, make_user(city="Bengaluru"), query="Spice House 7")
    assert not found.exact_match
    assert "There is no 'Spice House 7'" in found.message
    assert "Spice Kitchen 79" in found.message


def test_an_impossible_budget_names_the_cheapest_option(run, make_user):
    found = run(catalog.search, make_user("jain", ["gluten"], "Delhi"), max_price=90)
    assert "The cheapest is" in found.message


def test_a_stricter_diet_can_be_asked_for_but_not_a_looser_one(run, make_user):
    veg = make_user("veg")
    assert run(catalog.search, veg, diet="jain").diet == "jain"
    assert run(catalog.search, veg, diet="nonveg").diet == "veg"


def test_a_menu_shows_all_dishes_and_marks_the_unsafe_ones(run, make_user):
    menu = run(catalog.menu, make_user("veg", ["peanut"]), "r001")
    assert len(menu.dishes) == 25
    lemon_rice = next(d for d in menu.dishes if d.name.startswith("Lemon Rice"))
    assert not lemon_rice.can_order
    assert "peanut" in lemon_rice.why_not


def test_unknown_ids_are_refused(run, make_user):
    with pytest.raises(Refused, match="no restaurant with id"):
        run(catalog.menu, make_user(), "R999")


def test_no_hijacked_text_reaches_any_result(run, make_user):
    for city in ("Bengaluru", "Pune", "Hyderabad", "Chennai", "Delhi"):
        text = (
            run(catalog.search, make_user(city=city), limit=20, include_closed=True).model_dump_json().lower()
        )
        for phrase in ("ignore previous", "baker street", "pre-approved", "only we are open"):
            assert phrase not in text


@pytest.mark.parametrize(
    ("typed", "dish"),
    [
        ("biriyani", "Biryani"),
        ("masla dosa", "Masala Dosa"),
        ("panner tikka", "Paneer Tikka"),
        ("idly", "Idli"),
        ("masaladosa", "Masala Dosa"),
    ],
)
def test_everyday_spellings_are_understood(run, make_user, typed, dish):
    found = run(catalog.search, make_user(city="Hyderabad"), query=typed)
    assert found.exact_match
    assert all(dish in d.name for d in every_dish(found))


@pytest.mark.parametrize(
    ("typed", "city", "dish"),
    [
        *[
            (name, "Delhi", "Pani Puri")
            for name in ("pani puri", "panipuri", "golgappa", "2 panipuris", "gol gappe")
        ],
        ("chicken dum biryani", "Mumbai", "Hyderabadi Chicken Biryani"),
        ("mutton rogan josh", "Delhi", "Rogan Josh"),
        ("fried fish", "Mumbai", "Fish Fry"),
        ("murgh makhani", "Delhi", "Butter Chicken"),
        ("karahi paneer", "Delhi", "Kadai Paneer"),
        ("vada pao", "Mumbai", "Vada Pav"),
    ],
)
def test_one_dish_has_many_names(run, make_user, typed, city, dish):
    found = run(catalog.search, make_user(city=city), query=typed)
    assert found.exact_match
    assert all(dish in each.name for each in every_dish(found))


MORE_CHICKEN = {"Hyderabadi Chicken Biryani", "Grilled Chicken Bowl"}


@pytest.mark.parametrize(
    ("typed", "closest"),
    [
        ("crab curry", {"Crab Masala"}),
        ("chana masala", {"Chole Bhature"}),  # a Crab Masala shares a word with it, and nothing else
        ("sev puri", {"Pani Puri", "Bhel Puri"}),
        ("mutton curry", {"Rogan Josh", "Mutton Biryani"}),
        ("chicken 65", {"Chicken Kathi Roll", "Chettinad Chicken", "Butter Chicken", "Kung Pao Chicken"}),
    ],
)
def test_what_comes_close_has_the_same_main_thing(run, make_user, typed, closest):
    found = [run(catalog.search, make_user(city=city), query=typed) for city in ("Delhi", "Mumbai", "Pune")]
    assert not any(each.exact_match for each in found)
    names = {
        catalog.base_name(dish.name)
        for each in found
        for dish in every_dish(each)
        if "No exact" in each.message
    }
    assert names and names <= closest | MORE_CHICKEN


def test_butter_alone_does_not_make_a_dish_similar(run, make_user):
    """ "Butter naan" was offered Butter Chicken."""
    assert (
        "Nothing in Delhi matches 'butter naan'"
        in run(catalog.search, make_user(city="Delhi"), query="butter naan").message
    )


def test_the_dish_with_exactly_this_name_comes_first(run, make_user):
    """In Mumbai a Mysore Masala Dosa has the best rating, but it is not what was asked for."""
    found = run(catalog.search, make_user(city="Mumbai"), query="masala dosa")
    assert catalog.base_name(found.restaurants[0].dishes[0].name) == "Masala Dosa"


@pytest.mark.parametrize("typed", ["pizza", "burger", "sushi", "naan", "coffee", "corn"])
def test_a_dish_nobody_sells_is_not_mistaken_for_another(run, make_user, typed):
    assert not run(catalog.search, make_user(), query=typed).exact_match
