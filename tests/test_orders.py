from concurrent.futures import ThreadPoolExecutor

import pytest

from app import db
from app.errors import Refused
from app.schemas import Order
from app.services import accounts, carts, orders
from app.services.orders import AskAgain

DOSA = "D0001"  # Mysore Masala Dosa, R001, Rs 343, veg, no allergens


def refused(code, run, *args, **kwargs):
    with pytest.raises(Refused) as caught:
        run(*args, **kwargs)
    assert caught.value.code == code, caught.value.message
    return caught.value


# ------------------------------------------------------------ cart


@pytest.mark.parametrize(
    ("dish", "diet", "allergens", "code"),
    [
        ("D0010", "veg", ["peanut"], "ALLERGEN"),  # Lemon Rice has peanut
        ("D0002", "veg", [], "DIET"),  # Chettinad Chicken
        ("D0001", "jain", [], "DIET"),  # veg, but not Jain friendly
    ],
)
def test_unsafe_dishes_cannot_be_added(run, make_user, dish, diet, allergens, code):
    user = make_user(diet, allergens)
    refused(code, run, carts.add, user, dish)
    assert run(carts.view, user).lines == []


def test_a_closed_restaurant_cannot_be_added(run, make_user, conn):
    dish = conn.execute("select id from dishes where restaurant_id = 'R013' limit 1").fetchone()["id"]
    refused("CLOSED", run, carts.add, make_user(), dish)


def test_quantities_add_set_and_remove(run, make_user):
    user = make_user()
    run(carts.add, user, DOSA)
    assert run(carts.add, user, DOSA).lines[0].quantity == 2
    assert run(carts.add, user, DOSA, 5, mode="set").lines[0].quantity == 5
    assert run(carts.add, user, DOSA, 0, mode="set").lines == []
    refused("BAD_QUANTITY", run, carts.add, user, DOSA, 51)


def test_a_swap_is_all_or_nothing(run, make_user):
    user = make_user("veg", ["peanut"])
    run(carts.add, user, DOSA)
    refused("ALLERGEN", run, carts.add, user, "D0010", replace_dish_id=DOSA)
    assert [line.dish_id for line in run(carts.view, user).lines] == [DOSA]
    assert [line.dish_id for line in run(carts.add, user, "D0005", replace_dish_id=DOSA).lines] == ["D0005"]


def test_one_order_comes_from_one_restaurant(run, make_user, conn):
    other = conn.execute(
        """select d.id from dishes d join restaurants r on r.id = d.restaurant_id
           where r.city = 'Bengaluru' and r.is_open and r.id <> 'R001' and d.veg_type = 'veg' limit 1"""
    ).fetchone()["id"]
    user = make_user()
    run(carts.add, user, DOSA)
    refused("OTHER_RESTAURANT", run, carts.add, user, other)
    assert [line.dish_id for line in run(carts.add, user, other, start_new_cart=True).lines] == [other]


def test_an_allergen_named_once_protects_the_whole_order(run, make_user):
    user = make_user()
    run(carts.add, user, DOSA, avoid_allergens=["peanuts"])
    refused("ALLERGEN", run, carts.add, user, "D0010")


# ------------------------------------------------------------ confirmation


def test_nothing_is_ordered_without_a_real_confirmation_id(run, make_user):
    user = make_user()
    run(carts.add, user, DOSA)
    for made_up in ("", "yes", "cnf_123", "null", "D0001"):
        refused("BAD_CONFIRMATION", run, orders.place, user, made_up)
    assert run(orders.recent, user) == []


def test_a_confirmed_order_is_placed_once(run, make_user):
    user = make_user()
    run(carts.add, user, DOSA, 2)
    seen = run(orders.preview, user)
    order = run(orders.place, user, seen.confirmation_id)
    assert (order.status, order.total) == ("PLACED", 686)
    assert run(carts.view, user).lines == []
    refused("CONFIRMATION_USED", run, orders.place, user, seen.confirmation_id)


def test_an_expired_confirmation_is_refused(run, make_user, conn):
    user = make_user()
    run(carts.add, user, DOSA)
    seen = run(orders.preview, user)
    conn.execute(
        "update order_previews set expires_at = now() - interval '1 second' where confirmation_id = %s",
        (seen.confirmation_id,),
    )
    conn.commit()
    refused("CONFIRMATION_EXPIRED", run, orders.place, user, seen.confirmation_id)


def test_changing_the_cart_cancels_the_confirmation(run, make_user):
    user = make_user()
    run(carts.add, user, DOSA)
    seen = run(orders.preview, user)
    run(carts.add, user, DOSA)
    refused("CART_CHANGED", run, orders.place, user, seen.confirmation_id)


def test_another_users_confirmation_is_worthless(run, make_user):
    alice, bob = make_user(), make_user()
    run(carts.add, alice, DOSA)
    run(carts.add, bob, DOSA)
    seen = run(orders.preview, alice)
    refused("BAD_CONFIRMATION", run, orders.place, bob, seen.confirmation_id)


def test_twenty_simultaneous_clicks_make_one_order(run, make_user):
    user = make_user()
    run(carts.add, user, DOSA)
    seen = run(orders.preview, user)

    def click(_):
        try:
            with db.tx() as c:
                return orders.place(c, user, seen.confirmation_id)
        except Refused as e:
            return e.code

    with ThreadPoolExecutor(20) as threads:
        results = list(threads.map(click, range(20)))
    assert sum(isinstance(r, Order) for r in results) == 1
    assert results.count("CONFIRMATION_USED") == 19
    assert len(run(orders.recent, user)) == 1


def test_rules_are_checked_again_when_the_order_is_placed(run, make_user):
    user = make_user("nonveg")
    run(carts.add, user, "D0002")
    seen = run(orders.preview, user)
    user = run(accounts.update_profile, user, {"diet": "veg"})
    refused("DIET", run, orders.place, user, seen.confirmation_id)


def test_a_restaurant_that_closes_after_the_preview_gets_no_order(run, make_user, conn):
    user = make_user()
    run(carts.add, user, DOSA)
    seen = run(orders.preview, user)
    try:
        conn.execute("update restaurants set is_open = false where id = 'R001'")
        conn.commit()
        refused("CLOSED", run, orders.place, user, seen.confirmation_id)
    finally:
        conn.execute("update restaurants set is_open = true where id = 'R001'")
        conn.commit()


# ------------------------------------------------------------ money


def test_an_order_above_the_budget_needs_an_explicit_yes(run, make_user):
    user = make_user(budget=300)
    run(carts.add, user, DOSA)
    seen = run(orders.preview, user)
    assert seen.over_budget
    assert "above your Rs 300 budget" in seen.ask_user
    refused("OVER_BUDGET", run, orders.place, user, seen.confirmation_id)
    assert run(orders.place, user, seen.confirmation_id, accept_over_budget=True).status == "PLACED"


def test_a_stated_limit_stops_the_preview(run, make_user):
    user = make_user()
    run(carts.add, user, DOSA)
    refused("OVER_LIMIT", run, orders.preview, user, 342)
    assert run(orders.preview, user, 343).total == 343


def test_above_two_thousand_the_user_is_asked_twice_and_it_cannot_be_skipped(run, make_user):
    user = make_user()
    run(carts.add, user, DOSA, 6)
    seen = run(orders.preview, user)
    assert seen.total == 2058
    assert seen.needs_second_yes
    # A model claiming the second yes up front is still sent back.
    assert isinstance(run(orders.place, user, seen.confirmation_id, confirmed_again=True), AskAgain)
    assert run(orders.recent, user) == []
    assert run(orders.place, user, seen.confirmation_id, confirmed_again=True).status == "PLACED"


def test_exactly_two_thousand_is_not_above_two_thousand(run, make_user, conn):
    conn.execute("update dishes set price = 500 where id = 'D0005'")
    conn.commit()
    try:
        user = make_user()
        run(carts.add, user, "D0005", 4)
        assert not run(orders.preview, user).needs_second_yes
    finally:
        conn.execute("update dishes set price = 286 where id = 'D0005'")
        conn.commit()


# ------------------------------------------------------------ after placing


def place_one(run, user):
    run(carts.add, user, DOSA)
    return run(orders.place, user, run(orders.preview, user).confirmation_id)


def test_the_simulator_walks_through_every_stage(run, make_user):
    user = make_user()
    order = place_one(run, user)
    walked = [order.status] + [run(orders.skip_ahead, user, order.order_id).status for _ in range(5)]
    assert walked == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "DELIVERED"]


def test_cancelling_works_until_the_rider_has_the_food(run, make_user):
    user = make_user()
    first = place_one(run, user)
    assert run(orders.cancel, user, first.order_id).status == "CANCELLED"
    refused("ALREADY_CANCELLED", run, orders.cancel, user, first.order_id)
    second = place_one(run, user)
    for _ in range(3):
        run(orders.skip_ahead, user, second.order_id)
    refused("TOO_LATE", run, orders.cancel, user, second.order_id)


def test_orders_are_invisible_to_other_users(run, make_user):
    order = place_one(run, make_user())
    stranger = make_user()
    for action in (orders.track, orders.cancel, orders.skip_ahead):
        refused("NOT_FOUND", run, action, stranger, order.order_id)
