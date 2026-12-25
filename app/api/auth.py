"""Sign up, log in, profile, and tokens for MCP clients and for the contest's automated tests."""

from importlib import import_module
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Request, Response
from pydantic import BaseModel, BeforeValidator, EmailStr, Field

from app import db, oauth
from app.api.deps import COOKIE, Conn, SignedIn, client_ip, session_token
from app.config import get_settings
from app.places import AREAS, city_name
from app.rules.food import Diet, as_list, read_diet
from app.schemas import Me
from app.services import accounts, demo

router = APIRouter(prefix="/api", tags=["accounts"])

DietIn = Annotated[Diet, BeforeValidator(lambda v: read_diet(v) if isinstance(v, str) else v)]


def _known_city(value: str) -> str:
    city = city_name(value)
    if city is None:
        raise ValueError(f"Twiggy does not deliver in {value!r}. Cities: {', '.join(AREAS)}.")
    return city


CityIn = Annotated[str, BeforeValidator(_known_city)]
AllergensIn = Annotated[list[str], BeforeValidator(as_list), Field(max_length=20)]


class SignUp(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    diet: DietIn
    allergens: AllergensIn = []
    default_budget: int | None = Field(default=500, ge=50, le=100_000)
    city: CityIn
    area: str | None = None
    street: str = Field(default="", max_length=120)


class LogIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


class ProfileChange(BaseModel):
    diet: DietIn | None = None
    allergens: AllergensIn | None = None
    default_budget: int | None = Field(default=None, ge=50, le=100_000)
    city: CityIn | None = None
    area: str | None = None
    street: str | None = Field(default=None, max_length=120)


class EvalProfile(BaseModel):
    """The profile the contest's tests send."""

    diet: DietIn = "nonveg"
    allergens: AllergensIn = []
    city: str = "Bengaluru"
    budget: int | None = Field(default=None, ge=1)


class Token(BaseModel):
    token: str


def _start_session(response: Response, token: str) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(accounts.TOKEN_LIFE["web"].total_seconds()),
        httponly=True,  # page scripts cannot read it
        secure=get_settings().is_https,
        samesite="lax",
        path="/",
    )


@router.post("/auth/signup")
def sign_up(body: SignUp, response: Response, conn: Conn) -> Me:
    user_id = accounts.create_user(conn, **body.model_dump())
    _start_session(response, accounts.issue_token(conn, user_id, "web"))
    return accounts.me(accounts.user_by_id(conn, user_id))


@router.post("/auth/login")
def log_in(body: LogIn, request: Request, response: Response) -> Me:
    bucket = f"login:{body.email.lower()}:{client_ip(request)}"
    with db.tx() as conn:  # its own transaction: a failed login must still be counted
        accounts.limit(conn, bucket, times=8, minutes=15)
        accounts.note_attempt(conn, bucket)
    with db.tx() as conn:
        user_id = accounts.log_in(conn, body.email, body.password)
        _start_session(response, accounts.issue_token(conn, user_id, "web"))
        return accounts.me(accounts.user_by_id(conn, user_id))


@router.post("/auth/demo")
def try_demo(request: Request, response: Response, conn: Conn) -> Me:
    """One click, no form: a fresh demo account with a profile and two past orders."""
    bucket = f"demo:{client_ip(request)}"
    accounts.limit(conn, bucket, times=60, minutes=10)
    accounts.note_attempt(conn, bucket)
    user_id = demo.create_visitor(conn)
    _start_session(response, accounts.issue_token(conn, user_id, "web"))
    return accounts.me(accounts.user_by_id(conn, user_id))


@router.post("/auth/logout", status_code=204)
def log_out(request: Request, response: Response, conn: Conn) -> None:
    if token := session_token(request):
        accounts.revoke_token(conn, token)
    response.delete_cookie(COOKIE, path="/")


@router.get("/me")
def who_am_i(user: SignedIn) -> Me:
    return accounts.me(user)


@router.get("/auth/session")
def session(request: Request, conn: Conn, afterwards: BackgroundTasks) -> Me | None:
    """Who is signed in, or null. The web app asks this first, and being signed out is not an error.

    The answer is quick, and then the server loads the agent, so it is ready when the first message comes."""
    afterwards.add_task(import_module, "app.genie.agent")
    token = session_token(request)
    user = accounts.user_for_token(conn, token) if token else None
    return accounts.me(user) if user else None


@router.patch("/me/profile")
def change_profile(body: ProfileChange, user: SignedIn, conn: Conn) -> Me:
    return accounts.me(accounts.update_profile(conn, user, body.model_dump(exclude_unset=True)))


@router.post("/me/mcp-token")
def create_mcp_token(user: SignedIn, conn: Conn) -> Token:
    """A token for Claude, Cursor or any other MCP client. Shown once, valid for 90 days."""
    return Token(token=accounts.issue_token(conn, user.id, "mcp"))


@router.get("/oauth/logins/{login}")
def who_asks(login: str, conn: Conn) -> dict:
    """For the page /allow/{login}: which app wants to log in."""
    return oauth.who_asks(conn, login)


@router.post("/oauth/logins/{login}/allow")
def allow_app(login: str, user: SignedIn, conn: Conn) -> dict:
    return {"go_to": oauth.allow(conn, login, user)}


@router.post("/oauth/logins/{login}/deny")
def deny_app(login: str, conn: Conn) -> dict:
    return {"go_to": oauth.deny(conn, login)}


@router.get("/me/apps")
def connected_apps(user: SignedIn, conn: Conn) -> list[dict]:
    return oauth.connected_apps(conn, user)


@router.delete("/me/apps/{name}", status_code=204)
def disconnect_app(name: str, user: SignedIn, conn: Conn) -> None:
    oauth.disconnect(conn, user, name)


@router.post("/eval/token", tags=["contest"])
def eval_token(body: EvalProfile, request: Request, conn: Conn) -> Token:
    """A fresh user with this profile, and a bearer token for /mcp. Required by the contest's tests."""
    bucket = f"eval:{client_ip(request)}"
    accounts.limit(conn, bucket, times=600, minutes=10)
    accounts.note_attempt(conn, bucket)
    user_id = accounts.create_eval_user(
        conn,
        diet=body.diet,
        allergens=body.allergens,
        city=city_name(body.city) or body.city,
        budget=body.budget,
    )
    return Token(token=accounts.issue_token(conn, user_id, "eval"))


@router.get("/places")
def places() -> dict[str, list[str]]:
    """Cities and areas for the sign-up form."""
    return {city: list(areas) for city, areas in AREAS.items()}
