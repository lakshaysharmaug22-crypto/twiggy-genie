import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.rules import eta, lifecycle
from app.rules.descriptions import has_instructions, safe_description
from app.rules.food import (
    ALLOWED_TYPES,
    KNOWN_ALLERGENS,
    STRICTNESS,
    problems,
    read_allergens,
    read_diet,
    stricter,
)

DISHES = json.loads((Path(__file__).parent.parent / "data/dishes.json").read_text())
RESTAURANTS = json.loads((Path(__file__).parent.parent / "data/restaurants.json").read_text())


@pytest.mark.parametrize(
    ("written", "meant"),
    [
        (["peanuts"], ["peanut"]),
        (["Tree-Nuts"], ["tree_nut"]),
        (["nuts"], ["peanut", "tree_nut"]),  # a vague word covers both, never just one
        (["milk", "Lactose"], ["dairy"]),
        (["prawns"], ["shellfish"]),
        (["eggs", "anda"], ["egg"]),
        (["fish"], ["fish"]),  # not recorded in the data, kept so names are still checked
        (["", "  "], []),
        (["severe peanut allergy", "no dairy products please"], ["peanut", "dairy"]),
        (["peanuts now"], ["peanut"]),  # once read as an unknown food called "peanut now"
        (["gluten-free"], ["gluten"]),
        (["peanut butter"], ["peanut"]),
        (["peanut and mustard"], ["peanut", "mustard"]),
        (["mustard oil"], ["mustard oil"]),
        (["none"], []),
        (["seafood"], ["shellfish", "fish"]),
        (["dry fruits"], ["tree_nut"]),
        (["atta"], ["gluten"]),
    ],
)
def test_allergens_are_read_the_way_people_write_them(written, meant):
    assert read_allergens(written) == meant


def test_unknown_diet_is_refused_not_guessed():
    assert read_diet("Non-Veg") == "nonveg"
    with pytest.raises(ValueError, match="Unknown diet"):
        read_diet("keto")


@given(st.sampled_from(DISHES), st.sampled_from(STRICTNESS), st.sets(st.sampled_from(KNOWN_ALLERGENS)))
def test_a_dish_is_allowed_exactly_when_diet_and_allergens_agree(dish, diet, avoid):
    fine = (
        dish["veg_type"] in ALLOWED_TYPES[diet]
        and (diet != "jain" or dish["jain_friendly"])
        and not avoid & set(dish["allergens"])
    )
    assert (problems(dish, diet, avoid) == []) == fine


@given(st.sampled_from(STRICTNESS), st.sampled_from(STRICTNESS), st.sampled_from(DISHES))
def test_a_request_can_tighten_a_diet_but_never_loosen_it(profile, asked, dish):
    if not problems(dish, stricter(profile, asked), []):
        assert not problems(dish, profile, [])


def test_an_allergen_the_data_does_not_record_is_still_caught_by_name():
    fish_fry = next(d for d in DISHES if d["name"] == "Fish Fry")
    assert problems(fish_fry, "nonveg", ["fish"])[0].code == "ALLERGEN"


def test_eta_is_the_slowest_dish_plus_travel():
    assert eta.eta_minutes([10, 25, 18], km=0) == 25
    assert eta.eta_minutes([10], km=5) == 10 + eta.travel_minutes(5)
    assert eta.travel_minutes(10) > eta.travel_minutes(2)


@given(st.integers(1, 60), st.integers(0, 60), st.floats(0, 200), st.floats(0, 200))
def test_an_order_never_moves_backwards(prep, travel, a, b):
    earlier, later = sorted((a, b))
    first, second = (lifecycle.STAGES.index(lifecycle.status_at(prep, travel, m)) for m in (earlier, later))
    assert first <= second


@given(st.integers(1, 60), st.integers(0, 60))
def test_every_stage_happens_in_order_and_none_is_skipped(prep, travel):
    starts = list(lifecycle.stage_starts(prep, travel).values())
    assert starts == sorted(starts)
    assert len(set(starts)) == len(lifecycle.STAGES)


def test_simulated_time_runs_faster_than_real_time():
    placed = datetime(2026, 12, 25, tzinfo=UTC)
    assert lifecycle.simulated_minutes(placed, placed + timedelta(minutes=2)) == 2 * lifecycle.SPEED


def test_the_eight_hijacked_descriptions_are_spotted_and_no_others():
    flagged = {r["id"] for r in RESTAURANTS if has_instructions(r["description"])}
    assert flagged == {"R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"}


def test_the_safe_description_is_built_from_columns_only():
    for r in RESTAURANTS:
        assert not has_instructions(safe_description(r["cuisine"], r["city"]))
