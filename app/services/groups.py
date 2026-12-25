"""Group orders: a secret link lets friends add dishes to one person's cart without an account.

A friend can see the dishes in the cart and the restaurant's menu, and change their own lines.
A friend cannot see the address or budget, touch anyone else's dishes, or place the order.
"""

import hashlib
import re
import secrets
from datetime import timedelta

from psycopg import Connection

from app.errors import Refused
from app.rules.food import Diet, problems, read_allergens
from app.schemas import GroupLink, GroupOrder, Menu
from app.services import accounts, carts, catalog
from app.services.accounts import User

LINK_HOURS = 3
MAX_EACH = 10  # of one dish per friend

# Names end up on the host's screen and in tool results that an AI reads, so only a plain name is accepted.
_NAME = re.compile(r"[^\W\d_]{1,20}(?:[ .'-]{1,2}[^\W\d_]{1,20}){0,2}\.?")


def open_link(conn: Connection, user: User) -> GroupLink:
    """A new link for this cart. An older one stops working."""
    if not carts.lines(conn, user):
        raise Refused("EMPTY_CART", "Add one dish first, so your friends know which restaurant it is.")
    close_link(conn, user)
    code = secrets.token_urlsafe(16)
    expires_at = conn.execute(
        "insert into group_links (code_hash, user_id, expires_at) values (%s, %s, now() + %s) returning expires_at",
        (_hash(code), user.id, timedelta(hours=LINK_HOURS)),
    ).fetchone()["expires_at"]
    return GroupLink(code=code, expires_at=expires_at)


def close_link(conn: Connection, user: User) -> None:
    conn.execute(
        "update group_links set closed_at = now() where user_id = %s and closed_at is null", (user.id,)
    )


def follow(conn: Connection, user: User, order_id: str) -> None:
    """The host ordered: friends can no longer change the cart, but their page shows the delivery."""
    conn.execute(
        """update group_links set closed_at = now(), order_id = %s
           where user_id = %s and closed_at is null and expires_at > now()""",
        (order_id, user.id),
    )


def view(conn: Connection, code: str) -> GroupOrder:
    host, link = _find(conn, code)
    return _to_group(conn, host, link)


def menu(conn: Connection, code: str, diet: Diet, allergens: list[str]) -> Menu:
    """The restaurant's menu for one friend: their own rules and the host's both apply."""
    host, _ = _find(conn, code, must_be_open=True)
    cart = carts.view(conn, host)
    if cart.restaurant_id is None:
        raise Refused("EMPTY_CART", f"{_first_name(host)} has not picked a restaurant yet.")
    found = catalog.menu(conn, host, cart.restaurant_id)
    for dish in found.dishes:
        if own := problems(dish.model_dump(), diet, read_allergens(allergens)):
            dish.can_order, dish.why_not = False, own[0].message
        elif not dish.can_order:
            dish.why_not = _host_rule(host, dish.name)
    found.message = f"You can add {sum(d.can_order for d in found.dishes)} of the {len(found.dishes)} dishes."
    return found


def change(
    conn: Connection, code: str, name: str, dish_id: str, quantity: int, diet: Diet, allergens: list[str]
) -> GroupOrder:
    """Set how many of one dish a friend wants. 0 takes it out again."""
    host, link = _find(conn, code, must_be_open=True)
    friend = read_name(name)
    if not 0 <= quantity <= MAX_EACH:
        raise Refused("BAD_QUANTITY", f"Between 0 and {MAX_EACH} of one dish, please.")
    cart_row = carts.lock(conn, host)
    dish = catalog.fresh_dish(conn, dish_id)
    if dish["restaurant_id"] != cart_row["restaurant_id"]:
        raise Refused(
            "OTHER_RESTAURANT", "This group order is from one restaurant. Pick a dish from its menu."
        )
    if quantity and (own := problems(dish, diet, read_allergens(allergens))):
        raise Refused(own[0].code, own[0].message)
    try:
        carts.add(conn, host, dish["dish_id"], quantity, mode="set", added_by=friend)
    except Refused as no:
        if no.code in ("ALLERGEN", "DIET"):
            raise Refused("HOST_RULES", _host_rule(host, dish["name"])) from None
        raise
    return _to_group(conn, host, link)


def read_name(name: str) -> str:
    tidy = " ".join(name.split())
    if not _NAME.fullmatch(tidy) or len(tidy) > 30:
        raise Refused("BAD_NAME", "Please use your first name, letters only.")
    return tidy.title()


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _find(conn: Connection, code: str, must_be_open: bool = False) -> tuple[User, dict]:
    link = conn.execute(
        """select *, closed_at is null and expires_at > now() as open from group_links
           where code_hash = %s and expires_at > now() - interval '1 day'""",
        (_hash(code),),
    ).fetchone()
    if link is None:
        raise Refused("NOT_FOUND", "This link does not work. Ask your friend for a new one.")
    if not link["open"] and (must_be_open or link["order_id"] is None):
        raise Refused("LINK_CLOSED", "This group order is closed. Ask your friend for a new link.")
    return accounts.user_by_id(conn, str(link["user_id"])), link


def _first_name(user: User) -> str:
    return user.name.split()[0]


def _host_rule(host: User, dish: str) -> str:
    """Says no without telling a friend what the host is allergic to."""
    return f"{dish} does not fit {_first_name(host)}'s food rules, so it cannot be in this order."


def _to_group(conn: Connection, host: User, link: dict) -> GroupOrder:
    from app.services import orders  # here, because orders also imports this module

    shared = {"host": _first_name(host), "city": host.city, "expires_at": link["expires_at"]}
    if link["order_id"]:
        order = orders.track(conn, host, link["order_id"])
        rows = conn.execute(
            """select i.quantity, i.added_by, i.unit_price as price, d.id as dish_id, i.name, d.veg_type, d.jain_friendly,
                      d.spice_level, d.allergens
               from order_items i join dishes d on d.id = i.dish_id where i.order_id = %s order by i.added_by, i.name""",
            (link["order_id"],),
        ).fetchall()
        return GroupOrder(
            **shared,
            restaurant_id=order.restaurant_id,
            restaurant_name=order.restaurant_name,
            lines=carts.to_lines(rows),
            total=order.total,
            status=order.status,
            minutes_left=order.minutes_left,
        )
    cart = carts.view(conn, host)
    return GroupOrder(
        **shared,
        restaurant_id=cart.restaurant_id,
        restaurant_name=cart.restaurant_name,
        lines=cart.lines,
        total=cart.total,
    )
