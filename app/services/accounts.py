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

TOKEN_LIFE = {"web": timedelta(days=14), "mcp": timedelta(days=90), "eval": timedelta(days=7)}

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
    address_line: str
    lat: float
    lng: float
    extra_avoid: tuple[str, ...] = field(default=())


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def limit(conn: Connection, bucket: str, times: int, minutes: int) -> None:
    """Refuse when `bucket` was used more than `times` in the last `minutes`."""
    used = conn.execute(
        "select count(*) as n from attempts where bucket = %s and at > now() - make_interval(mins => %s)",
        (bucket, minutes),
    ).fetchone()["n"]
    if used >= times:
        raise Refused("TOO_MANY_TRIES", "Too many tries. Wait a few minutes and try again.")


def note_attempt(conn: Connection, bucket: str) -> None:
    conn.execute("insert into attempts (bucket) values (%s)", (bucket,))


def issue_token(conn: Connection, user_id: str, kind: str) -> str:
    """A random 256-bit token. It is shown once; only its hash is stored."""
    token = f"twg_{kind}_{secrets.token_urlsafe(32)}"
    conn.execute(
        "insert into access_tokens (token_hash, user_id, kind, expires_at) values (%s, %s, %s, now() + %s)",
        (_hash_token(token), user_id, kind, TOKEN_LIFE[kind]),
    )
    return token


def revoke_token(conn: Connection, token: str) -> None:
    conn.execute("update access_tokens set revoked_at = now() where token_hash = %s", (_hash_token(token),))


_USER_COLUMNS = """u.id::text, u.name, u.email, p.diet, p.allergens, p.default_budget,
                   p.city, p.address_line, p.lat, p.lng"""


def user_for_token(conn: Connection, token: str) -> User | None:
    row = conn.execute(
        f"""select {_USER_COLUMNS}
            from access_tokens t join users u on u.id = t.user_id join profiles p on p.user_id = u.id
            where t.token_hash = %s and t.revoked_at is null and t.expires_at > now()""",
        (_hash_token(token),),
    ).fetchone()
    return _to_user(row)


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
    address_line: str | None = None,
    is_eval: bool = False,
) -> str:
    lat, lng = locate(city, area) if city in CITY_CENTRES else (0.0, 0.0)
    try:
        user_id = conn.execute(
            "insert into users (email, password_hash, name, is_eval) values (%s, %s, %s, %s) returning id::text",
            (email.strip().lower(), _hasher.hash(password) if password else None, name.strip(), is_eval),
        ).fetchone()["id"]
    except UniqueViolation:
        raise Refused("EMAIL_TAKEN", "An account with this email already exists. Log in instead.") from None
    conn.execute(
        """insert into profiles (user_id, diet, allergens, default_budget, city, address_line, lat, lng)
           values (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            user_id,
            diet,
            read_allergens(allergens),
            default_budget,
            city,
            address_line or f"{area or 'City centre'}, {city}",
            lat,
            lng,
        ),
    )
    conn.execute("insert into carts (user_id) values (%s)", (user_id,))
    return user_id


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
    if "city" in changes or "area" in changes:
        city, area = changes.get("city", user.city), changes.pop("area", None)
        changes["lat"], changes["lng"] = locate(city, area)
        changes["city"] = city
        changes.setdefault("address_line", f"{area or 'City centre'}, {city}")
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
