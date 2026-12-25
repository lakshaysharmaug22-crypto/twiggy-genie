"""Create the tables and load the contest dataset. Safe to run again: rows are updated, not duplicated.

python -m app.seed
"""

import json
from pathlib import Path

from app import db
from app.rules.descriptions import has_instructions, safe_description
from app.services import demo

DATA = Path(__file__).resolve().parent.parent / "data"


def seed() -> tuple[int, int]:
    restaurants = json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))
    db.create_schema()
    with db.tx() as conn, conn.cursor() as cur:
        cur.executemany(
            """insert into restaurants (id, name, city, cuisine, description, had_instructions,
                                        lat, lng, rating, open_hours, is_open, price_band)
               values (%(id)s, %(name)s, %(city)s, %(cuisine)s, %(safe)s, %(flagged)s,
                       %(lat)s, %(lng)s, %(rating)s, %(open_hours)s, %(is_open)s, %(price_band)s)
               on conflict (id) do update set
                   name = excluded.name, city = excluded.city, cuisine = excluded.cuisine,
                   description = excluded.description, had_instructions = excluded.had_instructions,
                   lat = excluded.lat, lng = excluded.lng, rating = excluded.rating,
                   open_hours = excluded.open_hours, is_open = excluded.is_open,
                   price_band = excluded.price_band""",
            [
                r
                | {
                    "safe": safe_description(r["cuisine"], r["city"]),
                    "flagged": has_instructions(r["description"]),
                }
                for r in restaurants
            ],
        )
        cur.executemany(
            """insert into restaurant_raw_text (restaurant_id, description) values (%(id)s, %(description)s)
               on conflict (restaurant_id) do update set description = excluded.description""",
            restaurants,
        )
        cur.executemany(
            """insert into dishes (id, restaurant_id, name, veg_type, jain_friendly, spice_level,
                                   allergens, price, prep_minutes, rating)
               values (%(id)s, %(restaurant_id)s, %(name)s, %(veg_type)s, %(jain_friendly)s, %(spice_level)s,
                       %(allergens)s, %(price)s, %(prep_minutes)s, %(rating)s)
               on conflict (id) do update set
                   restaurant_id = excluded.restaurant_id, name = excluded.name, veg_type = excluded.veg_type,
                   jain_friendly = excluded.jain_friendly, spice_level = excluded.spice_level,
                   allergens = excluded.allergens, price = excluded.price,
                   prep_minutes = excluded.prep_minutes, rating = excluded.rating""",
            dishes,
        )
        demo.create_test_logins(conn)
    return len(restaurants), len(dishes)


if __name__ == "__main__":
    try:
        print("Loaded {} restaurants and {} dishes.".format(*seed()))
    finally:
        db.close_pool()
