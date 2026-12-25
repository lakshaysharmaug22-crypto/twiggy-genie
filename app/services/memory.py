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


def usual(conn: Connection, user: User) -> Usual | None:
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
