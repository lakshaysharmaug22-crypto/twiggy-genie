"""Accounts for people who only want to look around: one-click demo users, and the logins listed in the README."""

from psycopg import Connection

from app.services import accounts, carts, orders

ASHA = {"name": "Asha", "diet": "veg", "allergens": ["peanut"], "default_budget": 500, "city": "Bengaluru"}
USUAL = "D2118"  # Masala Dosa from Sweet Corner 85, ordered twice before, so Genie knows a "usual"

TEST_PASSWORD = "twiggy-demo-2026"  # public on purpose: these accounts hold nothing private
TEST_LOGINS = {
    "asha@twiggy.demo": ASHA,
    "jinesh@twiggy.demo": {
        "name": "Jinesh",
        "diet": "jain",
        "allergens": [],
        "default_budget": 400,
        "city": "Mumbai",
    },
    "ravi@twiggy.demo": {
        "name": "Ravi",
        "diet": "nonveg",
        "allergens": ["shellfish"],
        "default_budget": 800,
        "city": "Chennai",
    },
}


def create_visitor(conn: Connection) -> str:
    """A new Asha for every visitor, so two people never share a cart. It has no password."""
    user_id = accounts.create_user(
        conn, email=accounts.throwaway_email("demo"), password=None, is_eval=True, area="Indiranagar", **ASHA
    )
    _order_usual(conn, user_id, days_ago=(9, 3))
    return user_id


def create_test_logins(conn: Connection) -> None:
    for email, profile in TEST_LOGINS.items():
        if conn.execute("select 1 from users where email = %s", (email,)).fetchone() is None:
            user_id = accounts.create_user(conn, email=email, password=TEST_PASSWORD, **profile)
            if profile is ASHA:
                _order_usual(conn, user_id, days_ago=(9, 3))


def _order_usual(conn: Connection, user_id: str, days_ago: tuple[int, ...]) -> None:
    """Real orders through the real services, then moved into the past."""
    user = accounts.user_by_id(conn, user_id)
    for days in days_ago:
        carts.add(conn, user, USUAL)
        order = orders.place(conn, user, orders.preview(conn, user).confirmation_id)
        conn.execute(
            "update orders set placed_at = now() - make_interval(days => %s) where id = %s",
            (days, order.order_id),
        )
