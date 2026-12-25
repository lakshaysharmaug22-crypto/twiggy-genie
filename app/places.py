"""The six cities Twiggy delivers in, with approximate coordinates for well-known areas.

A fixed list keeps addresses free of any geocoding service that could be down during a demo.
"""

from zoneinfo import ZoneInfo

INDIA = ZoneInfo("Asia/Kolkata")  # one time zone for all of them

CITY_CENTRES: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

AREAS: dict[str, dict[str, tuple[float, float]]] = {
    "Bengaluru": {
        "MG Road": (12.9756, 77.6068),
        "Koramangala": (12.9352, 77.6245),
        "Indiranagar": (12.9719, 77.6412),
        "Jayanagar": (12.9250, 77.5938),
        "Malleshwaram": (13.0031, 77.5643),
    },
    "Mumbai": {
        "Kurla": (19.0726, 72.8845),
        "Bandra West": (19.0596, 72.8295),
        "Andheri East": (19.1136, 72.8697),
        "Dadar": (19.0178, 72.8478),
        "Powai": (19.1176, 72.9060),
    },
    "Delhi": {
        "Connaught Place": (28.6315, 77.2167),
        "Karol Bagh": (28.6514, 77.1907),
        "Lajpat Nagar": (28.5677, 77.2433),
        "Hauz Khas": (28.5494, 77.2001),
        "Civil Lines": (28.6814, 77.2226),
    },
    "Hyderabad": {
        "Abids": (17.3930, 78.4730),
        "Banjara Hills": (17.4126, 78.4482),
        "Charminar": (17.3616, 78.4747),
        "Secunderabad": (17.4399, 78.4983),
        "Dilsukhnagar": (17.3688, 78.5247),
    },
    "Chennai": {
        "Egmore": (13.0732, 80.2609),
        "T. Nagar": (13.0418, 80.2341),
        "Nungambakkam": (13.0569, 80.2425),
        "Mylapore": (13.0339, 80.2619),
        "Perambur": (13.1210, 80.2330),
    },
    "Pune": {
        "Shivajinagar": (18.5308, 73.8475),
        "Koregaon Park": (18.5362, 73.8940),
        "Kothrud": (18.5074, 73.8077),
        "Camp": (18.5122, 73.8860),
        "Viman Nagar": (18.5679, 73.9143),
    },
}

_ALIASES = {
    "bangalore": "Bengaluru",
    "bombay": "Mumbai",
    "new delhi": "Delhi",
    "madras": "Chennai",
    "poona": "Pune",
}


def city_name(text: str | None) -> str | None:
    """'bangalore ' and 'Koramangala' -> 'Bengaluru'. None when Twiggy does not deliver there."""
    key = (text or "").strip().lower()
    if key in _ALIASES:
        return _ALIASES[key]
    return next((c for c, areas in AREAS.items() if key in (c.lower(), *map(str.lower, areas))), None)


def locate(city: str, area: str | None) -> tuple[float, float]:
    """Coordinates of an area, or the city centre when the area is not on the list."""
    return AREAS.get(city, {}).get(area or "", CITY_CENTRES[city])
