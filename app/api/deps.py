"""What every REST route needs: a transaction and the signed-in user."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from psycopg import Connection

from app import db
from app.errors import Refused
from app.services import accounts
from app.services.accounts import User

COOKIE = "twiggy_session"


def _conn() -> Iterator[Connection]:
    with db.tx() as conn:
        yield conn


Conn = Annotated[Connection, Depends(_conn, scope="function")]


def session_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    token = request.cookies.get(COOKIE)
    # A browser attaches the cookie by itself, even to a request another site started. Such a request
    # cannot set a custom header, so changes made with the cookie must carry one.
    if token and request.method not in ("GET", "HEAD") and "x-twiggy" not in request.headers:
        raise Refused("NOT_SIGNED_IN", "This request is missing the X-Twiggy header.")
    return token


def _user(request: Request, conn: Conn) -> User:
    token = session_token(request)
    user = accounts.user_for_token(conn, token) if token else None
    if user is None:
        raise Refused("NOT_SIGNED_IN", "Sign in first.")
    return user


SignedIn = Annotated[User, Depends(_user)]


def client_ip(request: Request) -> str:
    return (
        request.headers.get("x-forwarded-for", request.client.host if request.client else "?")
        .split(",")[0]
        .strip()
    )
