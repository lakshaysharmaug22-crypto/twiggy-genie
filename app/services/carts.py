"""One open cart per user, from one restaurant. Every way of adding a dish goes through `add`."""

from collections.abc import Iterable
from typing import Literal

from psycopg import Connection

from app.errors import Refused
from app.rules import eta
from app.rules.food import problems, read_allergens
from app.rules.limits import MAX_DELIVERY_KM, MAX_QUANTITY
from app.schemas import Cart, CartLine
from app.services import catalog
from app.services.accounts import User

Mode = Literal["add", "set"]


def lock(conn: Connection, user: User) -> dict:
    """Hold the user's cart row until the transaction ends, so two requests cannot change it at once."""
    return conn.execute("select * from carts where user_id = %s for update", (user.id,)).fetchone()


def lines(conn: Connection, user: User) -> list[dict]:
    return conn.execute(
        """select i.quantity, i.added_by, d.id as dish_id, d.name, d.price, d.veg_type, d.jain_friendly,
                  d.spice_level, d.allergens, d.prep_minutes, r.id as restaurant_id, r.name as restaurant_name,
                  r.is_open, r.lat, r.lng
           from cart_items i join dishes d on d.id = i.dish_id join restaurants r on r.id = d.restaurant_id
           where i.user_id = %s order by i.added_at, d.id""",
        (user.id,),
    ).fetchall()


def refuse_unless_allowed(row: dict, user: User, avoid: Iterable[str]) -> None:
    """The gate for one dish: allergens, then diet, then whether the restaurant can take an order."""
    found = problems(row, user.diet, avoid)
    if found:
        raise Refused(
            found[0].code,
            " ".join(p.message for p in found) + " It cannot be added.",
            dish_id=row["dish_id"],
            dish=row["name"],
        )
    if not row["is_open"]:
        raise Refused(
            "CLOSED", f"{row['restaurant_name']} is closed and cannot take orders.", dish_id=row["dish_id"]
        )


def add(
    conn: Connection,
    user: User,
    dish_id: str,
    quantity: int = 1,
    *,
    mode: Mode = "add",
    replace_dish_id: str | None = None,
    start_new_cart: bool = False,
    avoid_allergens: Iterable[str] = (),
    added_by: str = "",
) -> Cart:
    """Add a dish, set its exact quantity (0 removes it), or swap it for another one.

    All checks run before the first write, so a refused request leaves the cart untouched.
    """
    cart = lock(conn, user)
    current = lines(conn, user)
    avoid = _all_avoided(user, cart, read_allergens(avoid_allergens))
    dish = catalog.fresh_dish(conn, dish_id)
    replaced = catalog.fresh_dish(conn, replace_dish_id)["dish_id"] if replace_dish_id else None
    had = sum(
        line["quantity"]
        for line in current
        if (line["dish_id"], line["added_by"]) == (dish["dish_id"], added_by)
    )
    want = quantity if mode == "set" else had + quantity

    if quantity < 0 or (mode == "add" and quantity == 0):
        raise Refused(
            "BAD_QUANTITY", "Quantity must be 1 or more. To remove a dish, use mode 'set' with quantity 0."
        )
    if want > MAX_QUANTITY:
        raise Refused("BAD_QUANTITY", f"At most {MAX_QUANTITY} of one dish fit in an order.")
    if replaced and not any(line["dish_id"] == replaced for line in current):
        raise Refused("NOT_FOUND", f"{replace_dish_id} is not in the cart, so it cannot be swapped.")
    if want > 0:
        refuse_unless_allowed(dish, user, avoid)
        staying = [line for line in current if line["dish_id"] != replaced]
        if staying and staying[0]["restaurant_id"] != dish["restaurant_id"] and not start_new_cart:
            raise Refused(
                "OTHER_RESTAURANT",
                f"The cart has dishes from {staying[0]['restaurant_name']}, and one order comes from one restaurant. "
                "Pick a dish from there, or call again with start_new_cart true to empty the cart first.",
                cart_restaurant_id=staying[0]["restaurant_id"],
            )
        if staying and staying[0]["restaurant_id"] != dish["restaurant_id"]:
            conn.execute("delete from cart_items where user_id = %s", (user.id,))

    if replaced:
        conn.execute("delete from cart_items where user_id = %s and dish_id = %s", (user.id, replaced))
    if want == 0:
        conn.execute(
            "delete from cart_items where user_id = %s and dish_id = %s and added_by = %s",
            (user.id, dish["dish_id"], added_by),
        )
    else:
        conn.execute(
            """insert into cart_items (user_id, dish_id, added_by, quantity) values (%s, %s, %s, %s)
               on conflict (user_id, dish_id, added_by) do update set quantity = excluded.quantity""",
            (user.id, dish["dish_id"], added_by, want),
        )
    left = lines(conn, user)
    conn.execute(
        """update carts set version = version + 1, updated_at = now(), restaurant_id = %s, avoid_allergens = %s
           where user_id = %s""",
        (
            left[0]["restaurant_id"] if left else None,
            avoid_for_this_order(user, avoid) if left else [],
            user.id,
        ),
    )
    return to_cart(user, left)


def clear(conn: Connection, user: User) -> Cart:
    lock(conn, user)
    conn.execute("delete from cart_items where user_id = %s", (user.id,))
    conn.execute(
        """update carts set version = version + 1, updated_at = now(), restaurant_id = null, avoid_allergens = '{}'
           where user_id = %s""",
        (user.id,),
    )
    return to_cart(user, [])


def view(conn: Connection, user: User) -> Cart:
    return to_cart(user, lines(conn, user))


def _all_avoided(user: User, cart: dict, extra: Iterable[str] = ()) -> list[str]:
    """Allergens from the profile plus any named for this order. The list can only grow."""
    return list(dict.fromkeys([*user.allergens, *user.extra_avoid, *cart["avoid_allergens"], *extra]))


def avoid_for_this_order(user: User, avoid: Iterable[str]) -> list[str]:
    return [a for a in avoid if a not in user.allergens]


def check_everything(user: User, cart: dict, rows: list[dict]) -> None:
    """Run every rule on every line again. Called at preview and once more when the order is placed,
    because a restaurant can close or a profile can change in between."""
    if not rows:
        raise Refused("EMPTY_CART", "The cart is empty. Add a dish first.")
    avoid = _all_avoided(user, cart)
    for row in rows:
        refuse_unless_allowed(row, user, avoid)
    if catalog.km_to(user, rows[0]) > MAX_DELIVERY_KM:
        raise Refused(
            "TOO_FAR", f"{rows[0]['restaurant_name']} is too far from {user.address_line} to deliver."
        )


def to_cart(user: User, rows: list[dict]) -> Cart:
    total = sum(r["price"] * r["quantity"] for r in rows)
    over = user.default_budget is not None and total > user.default_budget
    if not rows:
        message = "The cart is empty."
    elif over:
        message = f"Rs {total} is Rs {total - user.default_budget} above the user's Rs {user.default_budget} budget. Tell them."
    else:
        message = f"Rs {total} from {rows[0]['restaurant_name']}."
    return Cart(
        restaurant_id=rows[0]["restaurant_id"] if rows else None,
        restaurant_name=rows[0]["restaurant_name"] if rows else None,
        lines=[
            CartLine(
                dish_id=r["dish_id"],
                name=r["name"],
                quantity=r["quantity"],
                unit_price=r["price"],
                line_total=r["price"] * r["quantity"],
                veg_type=r["veg_type"],
                jain_friendly=r["jain_friendly"],
                spice_level=r["spice_level"],
                allergens=r["allergens"],
                added_by=r["added_by"],
            )
            for r in rows
        ],
        total=total,
        eta_minutes=eta.eta_minutes([r["prep_minutes"] for r in rows], catalog.km_to(user, rows[0]))
        if rows
        else None,
        default_budget=user.default_budget,
        over_budget=over,
        message=message,
    )
