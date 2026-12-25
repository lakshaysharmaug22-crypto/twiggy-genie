"""Tests run against a real Postgres, because row locks and constraints are part of what is being tested."""

import os
import socket
import threading
import time
import uuid

os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://postgres@localhost:5433/twiggy_test"
)
os.environ["GEMINI_API_KEY"] = ""
with (
    socket.socket() as free
):  # apps that log in are told this address, so it is needed before the site starts
    free.bind(("127.0.0.1", 0))
    PORT = free.getsockname()[1]
os.environ["PUBLIC_URL"] = f"http://127.0.0.1:{PORT}"

import pytest
import uvicorn

from app import db
from app.seed import seed
from app.services import accounts


@pytest.fixture(scope="session", autouse=True)
def database():
    seed()
    with db.tx() as connection:
        connection.execute("delete from attempts")  # rate limits from an earlier test run
    yield
    db.close_pool()


@pytest.fixture(scope="session")
def site(database) -> str:
    """The whole app on a real port, so these tests go through HTTP like any outside client."""
    server = uvicorn.Server(uvicorn.Config("app.main:app", port=PORT, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    yield os.environ["PUBLIC_URL"]
    server.should_exit = True
    thread.join(timeout=10)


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
