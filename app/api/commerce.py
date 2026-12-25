"""The Twiggy Commerce API: the same services as the MCP tools, over plain REST."""

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Annotated

import anyio
from fastapi import APIRouter, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import db
from app.api.deps import Conn, SignedIn
from app.rules.food import Diet
from app.schemas import Cart, Menu, Order, Preview, SearchResult
from app.services import carts, catalog, orders
from app.services.accounts import User
from app.services.orders import AskAgain

router = APIRouter(prefix="/api", tags=["commerce"])


class SearchFilters(BaseModel):
    query: str | None = None
    cuisine: str | None = None
    veg_only: bool = False
    diet: Diet | None = None
    avoid_allergens: list[str] = []
    max_price: int | None = Field(default=None, ge=1)
    min_rating: float | None = Field(default=None, ge=0, le=5)
    max_eta_minutes: int | None = Field(default=None, ge=1)
    min_spice: int | None = Field(default=None, ge=0, le=5)
    max_spice: int | None = Field(default=None, ge=0, le=5)
    include_closed: bool = False
    sort_by: catalog.SortBy = "best"
    limit: int = Field(default=10, ge=1, le=20)


class CartChange(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=0, le=50)
    mode: carts.Mode = "add"
    replace_dish_id: str | None = None
    start_new_cart: bool = False
    added_by: str = Field(default="", max_length=30)


class PreviewRequest(BaseModel):
    max_total: int | None = Field(default=None, ge=1)


class PlaceRequest(BaseModel):
    confirmation_id: str
    accept_over_budget: bool = False
    confirmed_again: bool = False


class AskedAgain(BaseModel):
    """Nothing was placed: the order is above the limit and needs a second yes."""

    error: str = "CONFIRM_AGAIN"
    message: str
    confirmation_id: str
    total: int


@router.get("/restaurants")
def search_restaurants(
    filters: Annotated[SearchFilters, Query()], user: SignedIn, conn: Conn
) -> SearchResult:
    wanted = filters.model_dump()
    if wanted.pop("veg_only") and wanted["diet"] != "jain":
        wanted["diet"] = "veg"
    return catalog.search(conn, user, **wanted)


@router.get("/restaurants/{restaurant_id}/menu")
def get_menu(restaurant_id: str, user: SignedIn, conn: Conn) -> Menu:
    return catalog.menu(conn, user, restaurant_id)


@router.get("/cart")
def view_cart(user: SignedIn, conn: Conn) -> Cart:
    return carts.view(conn, user)


@router.post("/cart/items")
def change_cart(body: CartChange, user: SignedIn, conn: Conn) -> Cart:
    return carts.add(conn, user, **body.model_dump())


@router.delete("/cart")
def clear_cart(user: SignedIn, conn: Conn) -> Cart:
    return carts.clear(conn, user)


@router.post("/orders/preview")
def preview_order(body: PreviewRequest, user: SignedIn, conn: Conn) -> Preview:
    return orders.preview(conn, user, body.max_total)


@router.post("/orders", responses={202: {"model": AskedAgain}})
def place_order(body: PlaceRequest, response: Response, user: SignedIn, conn: Conn) -> Order | AskedAgain:
    result = orders.place(conn, user, **body.model_dump())
    if isinstance(result, AskAgain):
        response.status_code = 202
        return AskedAgain(message=result.message, confirmation_id=result.confirmation_id, total=result.total)
    return result


@router.get("/orders")
def my_orders(user: SignedIn, conn: Conn) -> list[Order]:
    return orders.recent(conn, user)


@router.get("/orders/{order_id}")
def track_order(order_id: str, user: SignedIn, conn: Conn) -> Order:
    return orders.track(conn, user, order_id)


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, user: SignedIn, conn: Conn) -> Order:
    return orders.cancel(conn, user, order_id)


@router.post("/orders/{order_id}/skip")
def skip_ahead(order_id: str, user: SignedIn, conn: Conn) -> Order:
    """Simulator control: jump to the next stage."""
    return orders.skip_ahead(conn, user, order_id)


STREAM_SECONDS = 270  # below the host's 300-second limit; the browser reconnects by itself


@router.get("/orders/{order_id}/events")
async def order_events(order_id: str, user: SignedIn) -> StreamingResponse:
    """Pushes the order every time its status changes (server-sent events)."""
    first = await _track(user, order_id)  # a wrong id fails here, before the stream starts
    return StreamingResponse(
        _follow(user, first),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _track(user: User, order_id: str) -> Order:
    def read() -> Order:
        with db.tx() as conn:
            return orders.track(conn, user, order_id)

    return await anyio.to_thread.run_sync(read)


async def _follow(user: User, order: Order) -> AsyncIterator[str]:
    """The simulator knows when the next stage starts, but a skip or a cancel can come sooner, so check often."""
    started, sent = time.monotonic(), None
    while time.monotonic() - started < STREAM_SECONDS:
        if order.status != sent:
            sent = order.status
            yield f"event: order\ndata: {order.model_dump_json()}\n\n"
        else:
            yield ": still here\n\n"
        if order.status in ("DELIVERED", "CANCELLED"):
            return
        await asyncio.sleep(2)
        order = await _track(user, order.order_id)
