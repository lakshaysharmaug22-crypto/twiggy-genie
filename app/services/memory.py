"""What someone usually orders, worked out from their own past orders. Nothing extra is stored."""

from typing import NamedTuple

from psycopg import Connection

from app.rules.limits import MAX_DELIVERY_KM
from app.services import catalog
from app.services.accounts import User


class Usual(NamedTuple):
    dish_id: str
    dish: str
    restaurant: str
    times: int
    available: bool


class PastDish(NamedTuple):
    dish_id: str
    name: str
    quantity: int


class Past(NamedTuple):
    usual: Usual | None
    last_order: list[PastDish]

    def dishes(self, asked_for: str) -> list[PastDish]:
        """What "my usual" or "same as last time" stands for."""
        if asked_for == "usual" and self.usual:
            return [PastDish(self.usual.dish_id, self.usual.dish, 1)]
        return self.last_order


def past(conn: Connection, user: User) -> Past:
    return Past(_usual(conn, user), _last_order(conn, user))


def _usual(conn: Connection, user: User) -> Usual | None:
    """The dish ordered most often, at least twice, most recent first on a tie.

    It is only `available` if it still passes today's rules: a dish can stop being safe when the
    profile changes, and habit is no reason to skip the check.
    """
    row = conn.execute(
        """select i.dish_id, count(*) as times
           from orders o join order_items i on i.order_id = o.id
           where o.user_id = %s and o.cancelled_at is null and i.added_by = ''
           group by i.dish_id having count(*) >= 2
           order by times desc, max(o.placed_at) desc limit 1""",
        (user.id,),
    ).fetchone()
    if row is None:
        return None
    dish = catalog.fresh_dish(conn, row["dish_id"])
    available = catalog.to_dish(dish, user, user.diet, [*user.allergens, *user.extra_avoid]).can_order
    in_range = catalog.km_to(user, dish) <= MAX_DELIVERY_KM
    return Usual(row["dish_id"], dish["name"], dish["restaurant_name"], row["times"], available and in_range)


def _last_order(conn: Connection, user: User) -> list[PastDish]:
    """The user's own dishes from their latest order, also from one they cancelled because of a wrong address.
    Dishes friends added are not theirs to repeat."""
    rows = conn.execute(
        """select i.dish_id, i.name, i.quantity from order_items i
           where i.added_by = '' and i.order_id = (
               select id from orders where user_id = %s order by placed_at desc limit 1)
           order by i.name""",
        (user.id,),
    ).fetchall()
    return [PastDish(**row) for row in rows]
