"""Sign up, log in, tokens and profiles."""

import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from psycopg import Connection
from psycopg.errors import UniqueViolation

from app.errors import Refused
from app.places import CITY_CENTRES, locate
from app.rules.food import Diet, read_allergens, unrecorded
from app.schemas import Me, Profile

TOKEN_LIFE = {
    "web": timedelta(days=14),
    "mcp": timedelta(days=90),  # copied by hand from the Connect panel
    "eval": timedelta(days=7),
    "app": timedelta(days=1),  # Claude and others, after a login; see app/oauth.py
    "refresh": timedelta(days=90),  # gets such an app a new one, and is no good for anything else
}

_hasher = PasswordHasher()  # argon2id with the library's current recommended cost
_DUMMY_HASH = _hasher.hash("nobody has this password")


@dataclass(frozen=True)
class User:
    """The signed-in person. Every service takes one, and every query filters on its id."""

    id: str
    name: str
    email: str
    diet: Diet
    allergens: tuple[str, ...]
    default_budget: int | None
    city: str
    area: str | None
    street: str
    address_line: str
    lat: float
    lng: float
    extra_avoid: tuple[str, ...] = field(default=())


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def used(conn: Connection, bucket: str, minutes: int) -> int:
    """How often `bucket` was used in the last `minutes`."""
    return conn.execute(
        "select count(*) as n from attempts where bucket = %s and at > now() - make_interval(mins => %s)",
        (bucket, minutes),
    ).fetchone()["n"]


def limit(conn: Connection, bucket: str, times: int, minutes: int) -> None:
    if used(conn, bucket, minutes) >= times:
        raise Refused("TOO_MANY_TRIES", "Too many tries. Wait a few minutes and try again.")


def note_attempt(conn: Connection, bucket: str, times: int = 1) -> None:
    conn.execute("delete from attempts where bucket = %s and at < now() - interval '1 day'", (bucket,))
    conn.execute("insert into attempts (bucket) select %s::text from generate_series(1, %s)", (bucket, times))


def issue_token(conn: Connection, user_id: str, kind: str, client_id: str | None = None) -> str:
    """A random 256-bit token. It is shown once; only its hash is stored. `client_id` is the app it is for."""
    token = f"twg_{kind}_{secrets.token_urlsafe(32)}"
    conn.execute(
        """insert into access_tokens (token_hash, user_id, kind, client_id, expires_at)
           values (%s, %s, %s, %s, now() + %s)""",
        (hash_token(token), user_id, kind, client_id, TOKEN_LIFE[kind]),
    )
    return token


def revoke_token(conn: Connection, token: str) -> bool:
    """False if someone else was faster. In one statement, so a refresh token cannot be used twice at once."""
    done = conn.execute(
        "update access_tokens set revoked_at = now() where token_hash = %s and revoked_at is null",
        (hash_token(token),),
    )
    return done.rowcount == 1


_USER_COLUMNS = """u.id::text, u.name, u.email, p.diet, p.allergens, p.default_budget,
                   p.city, p.area, p.street, p.address_line, p.lat, p.lng"""


# Where a token works. An app that the user let in gets the eight tools, and nothing else of the account.
AT_THE_API = ["web", "mcp", "eval"]
AT_MCP = [*AT_THE_API, "app"]


def user_for_token(conn: Connection, token: str, kinds: list[str] = AT_THE_API) -> User | None:
    row = conn.execute(
        f"""select {_USER_COLUMNS}
            from access_tokens t join users u on u.id = t.user_id join profiles p on p.user_id = u.id
            where t.token_hash = %s and t.kind = any(%s) and t.revoked_at is null and t.expires_at > now()""",
        (hash_token(token), kinds),
    ).fetchone()
    return _to_user(row)


def refresh_token_owner(conn: Connection, token: str, client_id: str) -> str | None:
    """The user id, if this refresh token still works and belongs to this app."""
    row = conn.execute(
        """select user_id::text from access_tokens
           where token_hash = %s and kind = 'refresh' and client_id = %s and revoked_at is null and expires_at > now()""",
        (hash_token(token), client_id),
    ).fetchone()
    return row and row["user_id"]


def user_by_id(conn: Connection, user_id: str) -> User:
    return _to_user(
        conn.execute(
            f"select {_USER_COLUMNS} from users u join profiles p on p.user_id = u.id where u.id = %s",
            (user_id,),
        ).fetchone()
    )


def _to_user(row: dict | None) -> User | None:
    return User(**row | {"allergens": tuple(row["allergens"])}) if row else None


def create_user(
    conn: Connection,
    *,
    name: str,
    email: str,
    password: str | None,
    diet: Diet,
    allergens: list[str],
    default_budget: int | None,
    city: str,
    area: str | None = None,
    street: str = "",
    is_eval: bool = False,
) -> str:
    try:
        user_id = conn.execute(
            "insert into users (email, password_hash, name, is_eval) values (%s, %s, %s, %s) returning id::text",
            (email.strip().lower(), _hasher.hash(password) if password else None, name.strip(), is_eval),
        ).fetchone()["id"]
    except UniqueViolation:
        raise Refused("EMAIL_TAKEN", "An account with this email already exists. Log in instead.") from None
    conn.execute(
        """insert into profiles (user_id, diet, allergens, default_budget, city, area, street, address_line, lat, lng)
           values (%(id)s, %(diet)s, %(allergens)s, %(budget)s, %(city)s, %(area)s, %(street)s, %(address_line)s,
                   %(lat)s, %(lng)s)""",
        _address(city, area, street)
        | {"id": user_id, "diet": diet, "allergens": read_allergens(allergens), "budget": default_budget},
    )
    conn.execute("insert into carts (user_id) values (%s)", (user_id,))
    return user_id


def _address(city: str, area: str | None, street: str) -> dict:
    """The address as columns: its parts, the line that is shown, and the point that deliveries go to."""
    lat, lng = locate(city, area) if city in CITY_CENTRES else (0.0, 0.0)
    street = " ".join(street.split()).strip(" ,")
    line = ", ".join(part for part in (street, area or "City centre", city) if part)
    return {"city": city, "area": area, "street": street, "address_line": line, "lat": lat, "lng": lng}


def log_in(conn: Connection, email: str, password: str) -> str:
    """Return the user id. The same message and the same work for a wrong email and a wrong password."""
    row = conn.execute(
        "select id::text, password_hash from users where email = %s and not is_eval", (email.strip().lower(),)
    ).fetchone()
    try:
        _hasher.verify((row and row["password_hash"]) or _DUMMY_HASH, password)
    except (VerifyMismatchError, InvalidHashError):
        row = None
    if not row:
        raise Refused("WRONG_LOGIN", "Wrong email or password.")
    return row["id"]


def update_profile(conn: Connection, user: User, changes: dict) -> User:
    """Change only the given fields. A new city or area also moves the delivery point."""
    if "allergens" in changes:
        changes["allergens"] = read_allergens(changes["allergens"])
    if changes.keys() & {"city", "area", "street"}:
        city = changes.get("city") or user.city
        stays = city == user.city  # an area and a street belong to their city
        area = changes.get("area", user.area if stays else None)
        changes |= _address(city, area, changes.get("street", user.street if stays else "") or "")
    if changes:
        # Column names come from the request model, never from the user, so this string is safe.
        sets = ", ".join(f"{column} = %({column})s" for column in changes)
        conn.execute(
            f"update profiles set {sets}, updated_at = now() where user_id = %(id)s",
            changes | {"id": user.id},
        )
    return user_by_id(conn, user.id)


def profile_of(user: User) -> Profile:
    return Profile(
        diet=user.diet,
        allergens=list(user.allergens),
        unrecorded_allergens=unrecorded(user.allergens),
        default_budget=user.default_budget,
        city=user.city,
        area=user.area,
        street=user.street,
        address_line=user.address_line,
    )


def me(user: User) -> Me:
    return Me(name=user.name, email=user.email, profile=profile_of(user))


def throwaway_email(kind: str) -> str:
    return f"{kind}-{secrets.token_hex(8)}@twiggy.invalid"


def create_eval_user(
    conn: Connection, *, diet: Diet, allergens: list[str], city: str, budget: int | None
) -> str:
    """A throwaway user for one test run. It has no password, so only its token can use it."""
    return create_user(
        conn,
        name="Eval user",
        email=throwaway_email("eval"),
        password=None,
        diet=diet,
        allergens=allergens,
        default_budget=budget,
        city=city,
        is_eval=True,
    )
