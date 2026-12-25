"""Delivery time = cooking time + travel time, as the brief defines it."""

import math

ROAD_FACTOR = 1.3  # roads are longer than a straight line
CITY_SPEED_KMH = 25  # a scooter in city traffic


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Straight-line distance on a sphere (haversine)."""
    p = math.pi / 180
    a = (
        math.sin((lat2 - lat1) * p / 2) ** 2
        + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lng2 - lng1) * p / 2) ** 2
    )
    return 2 * 6371 * math.asin(math.sqrt(a))


def travel_minutes(km: float) -> int:
    return math.ceil(km * ROAD_FACTOR / CITY_SPEED_KMH * 60)


def eta_minutes(prep_minutes: list[int], km: float) -> int:
    """A kitchen cooks dishes at the same time, so an order waits for its slowest dish."""
    return max(prep_minutes) + travel_minutes(km)
