"""What Genie works with: `Memory` lasts for the whole conversation, a `Desk` for one message."""

from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from typing import Literal

from app.genie.amounts import each_their_own
from app.genie.llm import GeminiTurn, Usage
from app.genie.spelling import tidy
from app.genie.tools import Emit, Hands
from app.genie.words import Heard, is_no
from app.rules.food import Problem, problems, stricter
from app.services.accounts import User
from app.services.catalog import base_name, split_words
from app.services.memory import Past
from app.services.suggestions import Idea


@dataclass
class Memory:
    """What Genie remembers between messages. Saved as JSON with the conversation."""

    heard: dict = field(default_factory=lambda: asdict(Heard()))
    waiting_for: Literal["nothing", "answer", "choice", "yes", "second_yes"] = "nothing"
    confirmation_id: str | None = None
    over_budget: bool = False
    offered: list[dict] = field(default_factory=list)  # dishes on screen as options
    instead_of: str | None = None  # the dish in the cart that a choice would replace
    others: list[dict] = field(default_factory=list)  # what was on screen beside the one that was chosen
    asked: bool = False  # the one clarifying question for this request has been used
    place: str | None = None  # the restaurant that was talked about last, for "what's good there?"
    refused: bool = False  # the last reply left out what they asked for, for safety: "order it anyway!"
    diet_for_now: bool = False  # the diet in `heard` was a wish ("something veg"), and naming meat ends it
    many: int | None = None
    tired_of: list[str] = field(
        default_factory=list
    )  # "I'm bored of paneer": not offered again, unless they name it
    table: dict | None = None  # the people of a group meal and their diets, for "one more is coming"
    before: list[dict] = field(default_factory=list)  # the cart before the last change, for "undo"
    hinglish: bool = False
    on_its_way: bool = False  # the last reply was about an order that is coming, so "great" asks for nothing

    @classmethod
    def load(cls, saved: dict) -> "Memory":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in saved.items() if k in known})

    @property
    def on_screen(self) -> list[dict]:
        """The dishes that the user can choose from right now."""
        return self.offered if self.waiting_for == "choice" else []

    def add(self, new: Heard) -> None:
        """Latest limit wins. Allergies only add up, and a diet only gets stricter."""
        old = Heard(**self.heard)
        limits = {k: v for k, v in asdict(new).items() if v is not None and k not in ("avoid", "diet")}
        diet = stricter(new.diet, old.diet) if new.diet else old.diet
        merged = asdict(old) | limits | {"diet": diet, "avoid": list(dict.fromkeys([*old.avoid, *new.avoid]))}
        if new.max_spice is not None or new.min_spice is not None:  # "medium spicy" has both
            merged |= {"min_spice": new.min_spice, "max_spice": new.max_spice}
        self.heard = merged

    def dish_is_found(self, over_limit: bool, late: bool, in_cart: set[str]) -> None:
        """A preview is on screen, so what was said about finding this dish does not bind the next one.

        "Something spicy", then "add a lemon rice": the rice need not be spicy. And whoever makes it two and is
        told that this is above their ₹300 has moved on from the ₹300. The same goes for the 30 minutes.
        """
        if self.offered:  # "actually the other one"
            self.others = [dish for dish in self.offered if dish["dish_id"] not in in_cart]
        self.offered, self.many = [], None
        self.heard["min_spice"] = None
        if over_limit:
            self.heard["max_total"] = None
        if late:
            self.heard["max_eta"] = None

    def request_is_done(self) -> None:
        """After an order: forget this request's limits, keep what is about the person."""
        self.heard = asdict(Heard(diet=self.heard["diet"], avoid=self.heard["avoid"]))
        self.waiting_for, self.confirmation_id, self.over_budget = "nothing", None, False
        self.offered, self.others, self.before = [], [], []
        self.asked, self.many, self.table = False, None, None


@dataclass
class Desk:
    """Everything one turn works with."""

    user: User
    memory: Memory
    history: list[tuple[str, str]]
    hands: Hands
    emit: Emit
    past: Past
    moment: str  # "breakfast, 24° and mild outside"
    ideas: list[Idea]
    make_model: Callable = GeminiTurn
    usage: Usage = field(default_factory=Usage)
    model: object | None = None
    bill_was_waiting: bool = False  # the last reply asked "shall I place this order?"
    bill_or_cards: bool = False  # or it showed dishes to choose from
    was_offered: tuple = ([], None)  # the cards before the model's turn, and what they would replace
    may_cost_more: bool = False  # this message named a higher limit than before
    takes_nearest: bool = False  # "ok fine", after "The cheapest is Idli Sambar at ₹184"
    changes: Counter = field(default_factory=Counter)  # how often the model tried to change each dish
    edits: int = 0  # how many of its changes worked
    searched: set[str] = field(default_factory=set)  # the searches it has tried this turn
    why_not: str = ""  # why the dish that the user named is not there, or not for them
    said: str = ""  # the reply without the parts that code writes, for the model to read next time

    @property
    def heard(self) -> Heard:
        return Heard(**self.memory.heard)

    def asked_for(self, dish: str) -> set[str]:
        """What the user said of this dish: 'paneer' of a Paneer Butter Masala. Nothing when Genie chose it, or when they
        have just said no to its bill. Then "idli!" takes its place."""
        messages = [text for who, text in self.history if who == "user"]
        if messages and is_no(messages[-1]) and len(self.hands.cart["lines"]) == 1:
            return set()
        said = {word for text in messages for word in split_words(tidy(text))}  # "पनीर" is paneer
        return said & set(split_words(base_name(dish)))

    def says_which(self, food: str) -> bool:
        """ "Paneer", a bill with Paneer Butter Masala, and then "kadai paneer": that one was meant."""
        lines = self.hands.cart["lines"]
        if len(lines) != 1 or self.on_bill(food):
            return False
        asked = self.asked_for(lines[0]["name"])
        return bool(asked) and asked < set(split_words(food))

    def each_has_their_own(self) -> bool:
        """ "Butter chicken for me and dal for my wife": then the first line is theirs who writes, and the second hers."""
        return any(who == "user" and each_their_own(said) for who, said in self.history)

    def on_bill(self, food: str) -> dict | None:
        """The line of the cart with this food in its name: 'mutton' -> 1 x Mutton Biryani."""
        words = set(split_words(food))
        lines = self.hands.cart["lines"] if words else []
        return next((line for line in lines if words <= set(split_words(line["name"]))), None)

    def line(self, dish_id: str | None) -> dict | None:
        """The line of the cart with this dish."""
        return next((line for line in self.hands.cart["lines"] if line["dish_id"] == dish_id), None)

    def problems_with(self, dish: dict) -> list[Problem]:
        """Why this user may not eat it: their profile, and what they said in this chat."""
        diet = stricter(self.user.diet, self.heard.diet)
        return problems(dish, diet, [*self.user.allergens, *self.heard.avoid])

    def is_tired_of(self, dish: str) -> bool:
        return bool(set(self.memory.tired_of) & set(split_words(dish)))

    def offer(self, dishes: list[dict], instead_of: str | None = None) -> None:
        """Put up to three dishes on screen to choose from. An empty list takes them off again.

        "No peanuts" is said about the cards that are there as well, so whatever comes back on screen is checked too.
        """
        dishes = [dish for dish in dishes if not self.problems_with(dish)]
        dishes = [dish for dish in dishes if not self.is_tired_of(dish["name"])] or dishes
        self.memory.offered, self.memory.instead_of = dishes, instead_of
        self.memory.waiting_for = "choice" if dishes else "nothing"
        self.emit("options", {"dishes": dishes})
