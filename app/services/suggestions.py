"""Ideas for right now: the time of day in India and the weather in the user's city."""

import logging
import time
from datetime import datetime
from typing import NamedTuple

import httpx
from psycopg import Connection

from app.places import CITY_CENTRES, INDIA
from app.schemas import Dish
from app.services import catalog
from app.services.accounts import User

WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_MINUTES = 30
_weather_cache: dict[str, tuple[float, "Weather | None"]] = {}


class Moment(NamedTuple):
    meal: str
    ideas: tuple[str, ...]  # search words, best first


class Weather(NamedTuple):
    kind: str  # rainy, hot, cold or mild
    degrees: int

    def __str__(self) -> str:
        return f", {self.degrees}° and {self.kind} outside"


def moment(now: datetime | None = None) -> Moment:
    hour = (now or datetime.now(INDIA)).hour
    if 5 <= hour < 11:
        return Moment("breakfast", ("idli sambar", "masala dosa", "aloo paratha"))
    if 11 <= hour < 16:
        return Moment("lunch", ("thali", "biryani", "dal makhani"))
    if 16 <= hour < 19:
        return Moment("an evening snack", ("pav bhaji", "sprouts chaat", "pani puri"))
    if 19 <= hour < 23:
        return Moment("dinner", ("biryani", "paneer butter masala", "noodles"))
    return Moment("a late-night bite", ("fried rice", "khichdi", "masala dosa"))


def by_weather(weather: Weather | None) -> tuple[str, ...]:
    """Search words that suit the weather. Mild weather says nothing about food."""
    return {
        "rainy": ("pav bhaji", "manchurian", "medu vada"),
        "hot": ("fruit custard", "salad", "bhel puri"),
        "cold": ("dal makhani", "gulab jamun", "khichdi"),
    }.get(weather.kind if weather else "", ())


class Idea(NamedTuple):
    because: str
    dish: Dish
    restaurant_id: str
    restaurant_name: str

    def as_option(self) -> dict:
        """The form in which Genie puts dishes on screen."""
        place = {"restaurant_id": self.restaurant_id, "restaurant_name": self.restaurant_name}
        return self.dish.model_dump(mode="json") | place


def ideas(
    conn: Connection, user: User, weather: Weather | None, now: datetime | None = None, count: int = 3
) -> list[Idea]:
    """Dishes for this moment that this user can really order: open, in their city, within their rules."""
    this_moment = moment(now)
    words = [(w, weather.kind) for w in by_weather(weather)[:2]] + [
        (w, this_moment.meal) for w in this_moment.ideas
    ]
    found: list[Idea] = []
    for word, because in words:
        result = catalog.search(conn, user, query=word, max_price=user.default_budget, limit=1, dishes_each=1)
        if result.exact_match and result.restaurants:
            match = result.restaurants[0]
            found.append(Idea(because, match.dishes[0], match.restaurant_id, match.name))
    if len(found) < count:  # the city lacks some of the usual choices: fill up with its best-rated dishes
        have = {catalog.base_name(i.dish.name) for i in found}
        result = catalog.search(conn, user, max_price=user.default_budget, limit=8, dishes_each=1)
        for match in result.restaurants:
            if (name := catalog.base_name(match.dishes[0].name)) not in have:
                have.add(name)
                found.append(Idea("top rated", match.dishes[0], match.restaurant_id, match.name))
    return found[:count]


async def weather_in(city: str) -> Weather | None:
    """Current weather from Open-Meteo, which needs no key. No answer in 2 seconds means no weather idea."""
    if city not in CITY_CENTRES:
        return None
    at, cached = _weather_cache.get(city, (0.0, None))
    if at and time.monotonic() - at < WEATHER_MINUTES * 60:
        return cached
    lat, lng = CITY_CENTRES[city]
    try:
        async with httpx.AsyncClient(timeout=2) as http:
            reply = await http.get(
                WEATHER_URL,
                params={"latitude": lat, "longitude": lng, "current": "temperature_2m,precipitation"},
            )
            reply.raise_for_status()
            current = reply.json()["current"]
        weather = read_weather(current["temperature_2m"], current["precipitation"])
    except (httpx.HTTPError, KeyError, ValueError) as error:
        logging.getLogger(__name__).info("No weather for %s: %s", city, error)
        weather = None
    _weather_cache[city] = (time.monotonic(), weather)
    return weather


def read_weather(degrees: float, rain_mm: float) -> Weather:
    kind = "rainy" if rain_mm > 0 else "hot" if degrees >= 32 else "cold" if degrees <= 18 else "mild"
    return Weather(kind, round(degrees))
