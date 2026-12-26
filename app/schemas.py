"""Typed shapes returned by both the REST API and the MCP tools."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.rules.food import Diet
from app.rules.lifecycle import SPEED

Stage = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]


class Dish(BaseModel):
    dish_id: str
    name: str
    price: int = Field(description="Rupees")
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(description="0 (not spicy) to 5 (very spicy)")
    allergens: list[str]
    rating: float
    prep_minutes: int
    eta_minutes: int = Field(description="Cooking time plus travel time to this user's address")
    can_order: bool = Field(
        description="False if it breaks this user's diet or allergies, or the restaurant is closed"
    )
    why_not: str | None = Field(default=None, description="Reason when can_order is false")


class Restaurant(BaseModel):
    restaurant_id: str
    name: str
    city: str
    cuisine: str
    description: str
    rating: float
    price_band: int
    open_hours: str
    is_open: bool = Field(description="Closed restaurants cannot take orders")
    distance_km: float
    travel_minutes: int


class RestaurantMatch(Restaurant):
    matching_dishes: int = Field(description="How many of its dishes fit the search")
    dishes: list[Dish] = Field(description="Its best matching dishes")


class SearchResult(BaseModel):
    city: str
    diet: Diet = Field(description="Diet rule applied to every result")
    avoid_allergens: list[str] = Field(description="Allergens kept out of every result")
    exact_match: bool = Field(
        description="False when these are only the closest dishes, not what was asked for"
    )
    total_restaurants: int
    restaurants: list[RestaurantMatch]
    hidden_for_safety: int = Field(
        description="Dishes that matched the words but break the diet or allergy rules"
    )
    message: str = Field(description="What was found, or why nothing was and what comes closest")


class Menu(BaseModel):
    restaurant: Restaurant
    dishes: list[Dish]
    message: str


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    added_by: str = Field(
        default="", description="A friend's name in a group order, empty for the account owner"
    )


class Cart(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    lines: list[CartLine]
    total: int = Field(description="Rupees. Sum of price x quantity; Twiggy adds no hidden fees")
    eta_minutes: int | None
    default_budget: int | None
    over_budget: bool
    message: str


class Preview(BaseModel):
    confirmation_id: str = Field(description="Pass this to place_order, only after the user says yes")
    expires_at: datetime
    cart: Cart
    total: int
    eta_minutes: int
    deliver_to: str
    over_budget: bool
    needs_second_yes: bool = Field(description="True above Rs 2,000: the user must be asked twice")
    ask_user: str = Field(description="Show the cart and ask the user this")


class StageTime(BaseModel):
    stage: Stage
    at: datetime
    reached: bool


class OrderLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    added_by: str = ""


class Order(BaseModel):
    order_id: str
    status: Stage
    restaurant_id: str
    restaurant_name: str
    lines: list[OrderLine]
    total: int
    deliver_to: str
    placed_at: datetime
    minutes_left: int = Field(description="Minutes until delivery, 0 once delivered or cancelled")
    can_cancel: bool
    stages: list[StageTime]
    next_change_in_seconds: int | None = None
    message: str
    about_the_time: str = Field(
        default=f"This is a demo, where time runs {SPEED} times faster: `minutes_left` are demo minutes, and the "
        "times in `stages` are real ones.",
        description="Tell the user, if they ask when it arrives",
    )


class GroupLink(BaseModel):
    code: str = Field(description="Shown once. Friends open /g/<code>")
    expires_at: datetime


class GroupOrder(BaseModel):
    """What a friend sees. No address, no budget and no account details of the host."""

    host: str = Field(description="First name of the person ordering")
    city: str
    restaurant_id: str | None
    restaurant_name: str | None
    lines: list[CartLine]
    total: int
    status: Stage | None = Field(default=None, description="Set once the host has placed the order")
    minutes_left: int | None = None
    expires_at: datetime


class Profile(BaseModel):
    diet: Diet
    allergens: list[str]
    unrecorded_allergens: list[str] = Field(
        description="Allergens restaurants do not label, so check with them"
    )
    default_budget: int | None
    city: str
    area: str | None
    street: str
    address_line: str


class Me(BaseModel):
    name: str
    email: str
    profile: Profile
