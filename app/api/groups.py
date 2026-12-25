"""Group orders. The host's routes need a session; a friend's routes only need the secret code in the link."""

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.api.auth import DietIn
from app.api.deps import Conn, SignedIn
from app.schemas import GroupLink, GroupOrder, Menu
from app.services import accounts, groups

router = APIRouter(prefix="/api/group", tags=["group orders"])


class FriendRules(BaseModel):
    diet: DietIn = "nonveg"
    allergens: list[str] = Field(default=[], max_length=20)


class FriendDish(FriendRules):
    name: str = Field(max_length=60)
    dish_id: str
    quantity: int = 1


@router.post("")
def open_group(user: SignedIn, conn: Conn) -> GroupLink:
    return groups.open_link(conn, user)


@router.delete("", status_code=204)
def close_group(user: SignedIn, conn: Conn) -> None:
    groups.close_link(conn, user)


@router.get("/{code}")
def see_group(code: str, conn: Conn) -> GroupOrder:
    return groups.view(conn, code)


@router.get("/{code}/menu")
def see_menu(code: str, rules: Annotated[FriendRules, Query()], conn: Conn) -> Menu:
    return groups.menu(conn, code, rules.diet, rules.allergens)


@router.post("/{code}/items")
def change_mine(code: str, body: FriendDish, conn: Conn) -> GroupOrder:
    accounts.limit(conn, f"group:{code}", times=200, minutes=10)
    accounts.note_attempt(conn, f"group:{code}")
    return groups.change(conn, code, body.name, body.dish_id, body.quantity, body.diet, body.allergens)
