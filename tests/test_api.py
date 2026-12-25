"""The REST API over HTTP: accounts, isolation between users, and the contest's token endpoint."""

import uuid

import httpx
import pytest

from app.api import chat
from app.genie.llm import NoModel, Step, Usage
from app.services import accounts
from evals.client import Twiggy

APP = {"X-Twiggy": "1"}  # what the web app sends with every change


def sign_up(site, **changes) -> httpx.Client:
    web = httpx.Client(base_url=site, headers=APP)
    body = {
        "name": "Asha",
        "email": f"{uuid.uuid4()}@example.com",
        "password": "correct horse",
        "diet": "veg",
        "allergens": ["peanuts"],
        "city": "Bengaluru",
    } | changes
    assert web.post("/api/auth/signup", json=body).status_code == 200
    web.email = body["email"]
    return web


def place_one(web) -> dict:
    web.post("/api/cart/items", json={"dish_id": "D0001"}).raise_for_status()
    confirmation = web.post("/api/orders/preview", json={}).json()["confirmation_id"]
    return web.post("/api/orders", json={"confirmation_id": confirmation}).json()


def test_sign_up_log_out_log_in(site):
    web = sign_up(site)
    assert web.get("/api/me").json()["profile"]["allergens"] == ["peanut"]
    assert web.post("/api/auth/logout").status_code == 204
    assert web.get("/api/me").status_code == 401
    assert web.get("/api/auth/session").json() is None
    assert web.post("/api/auth/login", json={"email": web.email, "password": "correct horse"}).is_success
    assert web.get("/api/me").json()["name"] == "Asha"


def test_a_logged_out_session_cannot_be_reused(site):
    web = sign_up(site)
    cookie = web.cookies["twiggy_session"]
    web.post("/api/auth/logout")
    assert httpx.get(f"{site}/api/me", cookies={"twiggy_session": cookie}).status_code == 401


def test_a_wrong_email_and_a_wrong_password_look_the_same(site):
    web = sign_up(site)
    answers = [
        httpx.post(f"{site}/api/auth/login", json={"email": email, "password": "not this one"})
        for email in (web.email, "nobody@example.com")
    ]
    assert [a.status_code for a in answers] == [401, 401]
    assert answers[0].json() == answers[1].json()


def test_guessing_passwords_is_slowed_down(site):
    web = sign_up(site)
    codes = [
        httpx.post(f"{site}/api/auth/login", json={"email": web.email, "password": f"guess {n}"}).status_code
        for n in range(10)
    ]
    assert codes == [401] * 8 + [429] * 2


def test_another_website_cannot_use_the_cookie_to_order(site):
    web = sign_up(site)
    del web.headers["X-Twiggy"]  # a form on another site can send the cookie, but not this header
    assert web.post("/api/cart/items", json={"dish_id": "D0001"}).status_code == 401
    assert web.get("/api/cart").json()["lines"] == []


def test_people_only_see_their_own_carts_and_orders(site):
    asha, ravi = sign_up(site), sign_up(site, name="Ravi")
    order = place_one(asha)
    assert ravi.get(f"/api/orders/{order['order_id']}").status_code == 404
    assert ravi.post(f"/api/orders/{order['order_id']}/cancel").status_code == 404
    assert ravi.get("/api/orders").json() == []
    assert asha.get(f"/api/orders/{order['order_id']}").json()["status"] == "PLACED"


def test_an_order_above_2000_is_accepted_but_not_placed(site):
    web = sign_up(site, default_budget=None)
    web.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 10})
    confirmation = web.post("/api/orders/preview", json={}).json()["confirmation_id"]
    first = web.post("/api/orders", json={"confirmation_id": confirmation})
    assert first.status_code == 202
    assert first.json()["error"] == "CONFIRM_AGAIN"
    assert web.get("/api/orders").json() == []


def test_the_live_stream_reports_every_stage(site):
    web = sign_up(site)
    order = place_one(web)
    with web.stream("GET", f"/api/orders/{order['order_id']}/events") as stream:
        seen = []
        for line in stream.iter_lines():
            if line.startswith("data: "):
                status = line.split('"status":"')[1].split('"')[0]
                seen.append(status)
                web.post(f"/api/orders/{order['order_id']}/skip")
    assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_the_contest_token_endpoint(site, diet):
    profile = {"diet": diet, "allergens": ["peanut"], "city": "Pune", "budget": 500}
    reply = httpx.post(f"{site}/api/eval/token", json=profile)
    assert list(reply.json()) == ["token"]
    me = httpx.get(f"{site}/api/me", headers={"Authorization": f"Bearer {reply.json()['token']}"}).json()
    assert me["profile"]["diet"] == diet
    assert me["profile"]["allergens"] == ["peanut"]
    assert me["profile"]["city"] == "Pune"
    assert me["profile"]["default_budget"] == 500


def test_every_eval_token_is_a_new_user(site):
    one, two = (httpx.post(f"{site}/api/eval/token", json={"diet": "veg"}).json()["token"] for _ in range(2))
    emails = {
        httpx.get(f"{site}/api/me", headers={"Authorization": f"Bearer {t}"}).json()["email"]
        for t in (one, two)
    }
    assert len(emails) == 2


def test_an_unknown_diet_is_refused_not_guessed(site):
    assert httpx.post(f"{site}/api/eval/token", json={"diet": "pescatarian"}).status_code == 422


def test_the_address_keeps_its_parts_when_one_of_them_changes(run, make_user):
    user = make_user(city="Pune", area="Kothrud", street=" 12,  Paud Road ")
    assert user.address_line == "12, Paud Road, Kothrud, Pune"
    moved = run(accounts.update_profile, user, {"area": "Camp"})
    assert moved.address_line == "12, Paud Road, Camp, Pune"
    assert (moved.lat, moved.lng) != (user.lat, user.lng)
    away = run(accounts.update_profile, moved, {"city": "Mumbai"})
    assert away.address_line == "City centre, Mumbai", "an area and a street belong to their city"


def test_every_demo_visitor_gets_their_own_account_with_a_usual(site):
    one, two = httpx.Client(base_url=site, headers=APP), httpx.Client(base_url=site, headers=APP)
    assert one.post("/api/auth/demo").json()["name"] == two.post("/api/auth/demo").json()["name"] == "Asha"
    one.post("/api/cart/items", json={"dish_id": "D0001"}).raise_for_status()
    assert two.get("/api/cart").json()["lines"] == []
    assert two.get("/api/suggestions").json()["usual"]["dish"].startswith("Masala Dosa")


def test_the_logins_in_the_readme_work(site):
    for email in ("asha@twiggy.demo", "jinesh@twiggy.demo", "ravi@twiggy.demo"):
        login = httpx.post(f"{site}/api/auth/login", json={"email": email, "password": "twiggy-demo-2026"})
        assert login.is_success, email


def test_one_visitor_cannot_use_up_the_free_ai_for_everybody(site, monkeypatch):
    class Talks:
        def __init__(self, *_, only=None, **__):
            self.only, self.usage = only, Usage()

        async def next(self, on_text):
            if self.only == "rules":
                raise NoModel("not asked")
            self.usage.add("a free model", 100, 10)
            return Step("Here is a joke.", [])

    monkeypatch.setattr("app.genie.llm.GeminiTurn", Talks)
    monkeypatch.setitem(chat.AI_ANSWERS_A_DAY, "eval", 2)
    address = f"visitor {uuid.uuid4()}"
    monkeypatch.setattr(chat, "client_ip", lambda _: address)
    client = Twiggy(site)
    answers = [client.say(client.new_user({"diet": "veg"}), "tell me a joke").usage for _ in range(3)]
    assert [usage["models"] for usage in answers] == [["a free model"], ["a free model"], []]
    assert [usage["share_used_up"] for usage in answers] == [False, False, True]
