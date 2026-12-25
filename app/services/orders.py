"""Preview, place, track and cancel.

The confirmation id is the heart of this file. It is created by `preview`, stored in the database and
checked by `place` inside one transaction. A model can be tricked into *trying* to order; it cannot
invent a row in this table.
"""

import math
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from psycopg import Connection

from app.errors import Refused
from app.rules import eta, lifecycle
from app.rules.limits import CONFIRMATION_MINUTES, SECOND_YES_ABOVE
from app.schemas import Order, OrderLine, Preview, StageTime
from app.services import carts, catalog, groups
from app.services.accounts import User


@dataclass(frozen=True)
class AskAgain:
    """The order is above the limit and the user has only said yes once. Nothing has been placed."""

    message: str
    confirmation_id: str
    total: int


def preview(conn: Connection, user: User, max_total: int | None = None) -> Preview:
    """Check the cart against every rule and hand out a confirmation id for exactly this cart."""
    cart_row = carts.lock(conn, user)
    rows = carts.lines(conn, user)
    carts.check_everything(user, cart_row, rows)
    cart = carts.to_cart(user, rows)
    if max_total is not None and cart.total > max_total:
        raise Refused(
            "OVER_LIMIT",
            f"The cart costs Rs {cart.total}, above the Rs {max_total} limit for this order. Change the cart or ask the user.",
            total=cart.total,
        )
    confirmation_id = "cnf_" + secrets.token_urlsafe(18)
    expires_at = conn.execute(
        """insert into order_previews (confirmation_id, user_id, cart_version, total, over_budget, expires_at)
           values (%s, %s, %s, %s, %s, now() + %s) returning expires_at""",
        (
            confirmation_id,
            user.id,
            cart_row["version"],
            cart.total,
            cart.over_budget,
            timedelta(minutes=CONFIRMATION_MINUTES),
        ),
    ).fetchone()["expires_at"]
    twice = cart.total > SECOND_YES_ABOVE
    ask = f"Place this order from {cart.restaurant_name} for Rs {cart.total}, arriving in about {cart.eta_minutes} minutes?"
    if cart.over_budget:
        ask += f" It is Rs {cart.total - user.default_budget} above your Rs {user.default_budget} budget."
    if twice:
        ask += f" Orders above Rs {SECOND_YES_ABOVE} need a second yes."
    return Preview(
        confirmation_id=confirmation_id,
        expires_at=expires_at,
        cart=cart,
        total=cart.total,
        eta_minutes=cart.eta_minutes,
        deliver_to=user.address_line,
        over_budget=cart.over_budget,
        needs_second_yes=twice,
        ask_user=ask,
    )


def place(
    conn: Connection,
    user: User,
    confirmation_id: str,
    *,
    accept_over_budget: bool = False,
    confirmed_again: bool = False,
) -> Order | AskAgain:
    """Turn a preview into an order, once, or say why not.

    The preview row and the cart row are both locked first. Two calls with the same id run one after
    the other, and the second one finds the id already used.
    """
    confirmation_id = confirmation_id.strip()
    seen = conn.execute(
        "select *, expires_at <= now() as expired from order_previews where confirmation_id = %s and user_id = %s for update",
        (confirmation_id, user.id),
    ).fetchone()
    if seen is None:
        raise Refused(
            "BAD_CONFIRMATION",
            "That confirmation id is not valid. Call preview_order and show the user the result.",
        )
    if seen["used_at"]:
        order_id = conn.execute(
            "select id from orders where confirmation_id = %s", (confirmation_id,)
        ).fetchone()["id"]
        raise Refused(
            "CONFIRMATION_USED",
            f"That confirmation id was already used for order {order_id}.",
            order_id=order_id,
        )
    if seen["expired"]:
        raise Refused(
            "CONFIRMATION_EXPIRED",
            "That confirmation id has expired. Call preview_order again and ask the user again.",
        )

    cart_row = carts.lock(conn, user)
    rows = carts.lines(conn, user)
    total = sum(r["price"] * r["quantity"] for r in rows)
    if cart_row["version"] != seen["cart_version"] or total != seen["total"]:
        raise Refused(
            "CART_CHANGED",
            "The cart changed after the preview. Call preview_order again and ask the user again.",
        )
    carts.check_everything(user, cart_row, rows)

    if seen["over_budget"] and not accept_over_budget:
        raise Refused(
            "OVER_BUDGET",
            f"Rs {total} is above the user's Rs {user.default_budget} budget. Ask them, and if they agree call "
            "place_order again with accept_over_budget true.",
            total=total,
            budget=user.default_budget,
        )
    # `confirmed_again` only counts after the server itself has sent the order back once.
    if total > SECOND_YES_ABOVE and not (seen["asked_again_at"] and confirmed_again):
        conn.execute(
            "update order_previews set asked_again_at = coalesce(asked_again_at, now()) where confirmation_id = %s",
            (confirmation_id,),
        )
        return AskAgain(
            f"Not placed yet. Rs {total} is above Rs {SECOND_YES_ABOVE}, so ask the user to confirm once more. "
            "If they say yes again, call place_order with the same confirmation_id and confirmed_again true.",
            confirmation_id,
            total,
        )

    order_id = "TWG-" + "".join(secrets.choice("23456789ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(8))
    conn.execute(
        """insert into orders (id, user_id, restaurant_id, confirmation_id, total, prep_minutes, travel_minutes, address_line)
           values (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            order_id,
            user.id,
            rows[0]["restaurant_id"],
            confirmation_id,
            total,
            max(r["prep_minutes"] for r in rows),
            eta.travel_minutes(catalog.km_to(user, rows[0])),
            user.address_line,
        ),
    )
    with conn.cursor() as cur:
        cur.executemany(
            """insert into order_items (order_id, dish_id, added_by, name, unit_price, quantity)
               values (%s, %s, %s, %s, %s, %s)""",
            [(order_id, r["dish_id"], r["added_by"], r["name"], r["price"], r["quantity"]) for r in rows],
        )
    conn.execute("update order_previews set used_at = now() where confirmation_id = %s", (confirmation_id,))
    groups.follow(conn, user, order_id)
    carts.clear(conn, user)
    return track(conn, user, order_id)


_ORDERS = """select o.*, r.name as restaurant_name from orders o join restaurants r on r.id = o.restaurant_id
             where o.user_id = %s"""


def track(conn: Connection, user: User, order_id: str | None = None) -> Order:
    """One order, or the latest one when no id is given. Someone else's order looks like no order at all."""
    return _to_order(conn, _find(conn, user, order_id))


def recent(conn: Connection, user: User, limit: int = 10) -> list[Order]:
    rows = conn.execute(f"{_ORDERS} order by o.placed_at desc limit %s", (user.id, limit)).fetchall()
    return [_to_order(conn, row) for row in rows]


def cancel(conn: Connection, user: User, order_id: str | None = None) -> Order:
    row = _find(conn, user, order_id, lock=True)
    status = _status(row)
    if status == "CANCELLED":
        raise Refused("ALREADY_CANCELLED", f"Order {row['id']} is already cancelled.")
    if status not in lifecycle.CANCELLABLE:
        raise Refused(
            "TOO_LATE",
            f"Order {row['id']} is {status.replace('_', ' ').lower()}, so it can no longer be cancelled.",
        )
    conn.execute("update orders set cancelled_at = now() where id = %s", (row["id"],))
    return track(conn, user, row["id"])


def skip_ahead(conn: Connection, user: User, order_id: str) -> Order:
    """Move the simulator to the next stage, so a demo does not have to wait."""
    row = _find(conn, user, order_id, lock=True)
    wait = lifecycle.seconds_to_next_stage(row["prep_minutes"], row["travel_minutes"], _minutes(row))
    if wait is not None and row["cancelled_at"] is None:
        conn.execute(
            "update orders set skipped_seconds = skipped_seconds + %s where id = %s", (wait, row["id"])
        )
    return track(conn, user, row["id"])


def _find(conn: Connection, user: User, order_id: str | None, lock: bool = False) -> dict:
    query, params = f"{_ORDERS} order by o.placed_at desc limit 1", (user.id,)
    if order_id:
        query, params = f"{_ORDERS} and o.id = %s", (user.id, order_id.strip().upper())
    row = conn.execute(query + (" for update of o" if lock else ""), params).fetchone()
    if row is None:
        raise Refused(
            "NOT_FOUND",
            f"There is no order {order_id} on this account."
            if order_id
            else "There are no orders on this account yet.",
        )
    return row


def _minutes(row: dict, at: datetime | None = None) -> float:
    return lifecycle.simulated_minutes(row["placed_at"], at or datetime.now(UTC), row["skipped_seconds"])


def _status(row: dict) -> str:
    if row["cancelled_at"]:
        return "CANCELLED"
    return lifecycle.status_at(row["prep_minutes"], row["travel_minutes"], _minutes(row))


def _to_order(conn: Connection, row: dict) -> Order:
    items = conn.execute(
        "select dish_id, name, quantity, unit_price, added_by from order_items where order_id = %s order by name",
        (row["id"],),
    ).fetchall()
    status = _status(row)
    minutes = _minutes(row, row["cancelled_at"])
    starts = lifecycle.stage_starts(row["prep_minutes"], row["travel_minutes"])
    left = 0 if status in ("DELIVERED", "CANCELLED") else math.ceil(starts["DELIVERED"] - minutes)
    stages = [
        StageTime(
            stage=stage,
            at=max(
                row["placed_at"],
                row["placed_at"] + timedelta(seconds=start * 60 / lifecycle.SPEED - row["skipped_seconds"]),
            ),
            reached=minutes >= start,
        )
        for stage, start in starts.items()
    ]
    return Order(
        order_id=row["id"],
        status=status,
        restaurant_id=row["restaurant_id"],
        restaurant_name=row["restaurant_name"],
        lines=[OrderLine(**item) for item in items],
        total=row["total"],
        deliver_to=row["address_line"],
        placed_at=row["placed_at"],
        minutes_left=left,
        can_cancel=status in lifecycle.CANCELLABLE,
        stages=stages,
        next_change_in_seconds=None
        if status == "CANCELLED"
        else lifecycle.seconds_to_next_stage(row["prep_minutes"], row["travel_minutes"], minutes),
        message=_say(row, status, left),
    )


def _say(row: dict, status: str, left: int) -> str:
    place = row["restaurant_name"]
    return {
        "PLACED": f"Order {row['id']} is placed. Waiting for {place} to accept it. About {left} minutes to go.",
        "ACCEPTED": f"{place} accepted order {row['id']}. About {left} minutes to go.",
        "PREPARING": f"{place} is cooking order {row['id']}. About {left} minutes to go.",
        "OUT_FOR_DELIVERY": f"Order {row['id']} is on its way. About {left} minutes to go.",
        "DELIVERED": f"Order {row['id']} was delivered.",
        "CANCELLED": f"Order {row['id']} is cancelled.",
    }[status]
