"""Tests run against a real Postgres, because row locks and constraints are part of what is being tested."""

import os
import uuid

os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://postgres@localhost:5433/twiggy_test"
)
os.environ["GEMINI_API_KEY"] = ""

import pytest

from app import db
from app.seed import seed
from app.services import accounts


@pytest.fixture(scope="session", autouse=True)
def database():
    seed()
    yield
    db.close_pool()


@pytest.fixture
def conn():
    with db.tx() as connection:
        yield connection


@pytest.fixture
def make_user():
    """make_user(diet='jain', city='Pune') -> a fresh signed-up user."""

    def make(diet="nonveg", allergens=(), city="Bengaluru", budget=None, **extra) -> accounts.User:
        with db.tx() as connection:
            user_id = accounts.create_user(
                connection,
                name=extra.pop("name", "Test User"),
                email=f"{uuid.uuid4()}@example.com",
                password=extra.pop("password", None),
                diet=diet,
                allergens=list(allergens),
                default_budget=budget,
                city=city,
                **extra,
            )
            return accounts.user_by_id(connection, user_id)

    return make


@pytest.fixture
def run():
    """run(service, ...) -> call a service in its own transaction, like one request."""

    def call(service, *args, **kwargs):
        with db.tx() as connection:
            return service(connection, *args, **kwargs)

    return call
