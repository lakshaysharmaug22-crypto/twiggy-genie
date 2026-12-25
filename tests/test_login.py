"""Logging in from Claude, ChatGPT or Cursor: the whole way with the official client, then each step done wrong."""

import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app import oauth
from evals.login import HEADERS, Visitor, connect_and_order

BACK = "https://claude.ai/api/mcp/auth_callback"


class App:
    """An assistant that wants to log in, one step at a time."""

    def __init__(self, site: str, **changes):
        self.site = site
        about = {
            "client_name": "Claude",
            "redirect_uris": [BACK],
            "token_endpoint_auth_method": "none",
        } | changes
        self.registered = httpx.post(f"{site}/register", json=about)
        self.id = self.registered.json().get("client_id")
        self.verifier = secrets.token_urlsafe(48)

    def login(self) -> str:
        """Send the user to Twiggy. Returns the id of the page that asks."""
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        )
        ask = {
            "client_id": self.id,
            "redirect_uri": BACK,
            "response_type": "code",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "from-claude",
        }
        page = httpx.get(f"{self.site}/authorize", params=ask).headers["Location"]
        assert page.startswith(f"{self.site}/allow/")
        return page.rsplit("/", 1)[1]

    def tokens(self, **with_) -> httpx.Response:
        return httpx.post(f"{self.site}/token", data={"client_id": self.id} | with_)

    def swap(self, code: str, **changes) -> httpx.Response:
        grant = {"grant_type": "authorization_code", "redirect_uri": BACK, "code_verifier": self.verifier}
        return self.tokens(code=code, **grant | changes)


@pytest.fixture
def allowed(run, make_user):
    """allowed(app) -> what the app gets after the user pressed Allow."""

    def press(app: App) -> str:
        went_to = run(oauth.allow, app.login(), make_user())
        back = parse_qs(urlsplit(went_to).query)
        assert went_to.startswith(BACK) and back["state"] == ["from-claude"]
        return back["code"][0]

    return press


def tools(site: str, token: str) -> httpx.Response:
    ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    return httpx.post(f"{site}/mcp", json=ask, headers={"Authorization": f"Bearer {token}"})


async def test_the_address_is_all_an_assistant_needs(site):
    done = await connect_and_order(site, say=lambda _: None)
    assert done["asked_by"] == {"app": "A test app", "goes_to": "a program on this computer"}
    assert len(done["tools"]) == 8
    assert done["order"]["status"] == "CANCELLED"


def test_a_code_works_once(site, allowed):
    app = App(site)
    code = allowed(app)
    assert app.swap(code).status_code == 200
    assert app.swap(code).json()["error"] == "invalid_grant"


def test_a_stolen_code_is_worth_nothing(site, allowed):
    app, thief = App(site), App(site)
    code = allowed(app)
    assert app.swap(code, code_verifier=secrets.token_urlsafe(48)).json()["error"] == "invalid_grant"
    assert thief.swap(code, code_verifier=app.verifier).json()["error"] == "invalid_grant"


def test_an_app_gets_the_tools_and_nothing_else_of_the_account(site, allowed):
    app = App(site)
    got = app.swap(allowed(app)).json()
    assert tools(site, got["access_token"]).status_code == 200
    assert tools(site, got["refresh_token"]).status_code == 401
    for token in (got["access_token"], got["refresh_token"]):
        header = {"Authorization": f"Bearer {token}"}
        assert httpx.get(f"{site}/api/me", headers=header).status_code == 401
        assert (
            httpx.patch(f"{site}/api/me/profile", json={"diet": "nonveg"}, headers=header).status_code == 401
        )


def test_a_refresh_token_works_once(site, allowed):
    app = App(site)
    old = app.swap(allowed(app)).json()["refresh_token"]
    new = app.tokens(grant_type="refresh_token", refresh_token=old).json()
    assert tools(site, new["access_token"]).status_code == 200
    assert app.tokens(grant_type="refresh_token", refresh_token=old).json()["error"] == "invalid_grant"
    assert (
        App(site).tokens(grant_type="refresh_token", refresh_token=new["refresh_token"]).json()["error"]
        == "invalid_grant"
    )


def test_disconnecting_an_app_ends_its_tokens(site, run, make_user):
    app, user = App(site), make_user()
    code = parse_qs(urlsplit(run(oauth.allow, app.login(), user)).query)["code"][0]
    got = app.swap(code).json()
    assert [a["name"] for a in run(oauth.connected_apps, user)] == ["Claude"]
    run(oauth.disconnect, user, "Claude")
    assert run(oauth.connected_apps, user) == []
    assert tools(site, got["access_token"]).status_code == 401
    assert app.tokens(grant_type="refresh_token", refresh_token=got["refresh_token"]).status_code == 400


def test_no_means_no(site):
    app = App(site)
    login = app.login()
    went_to = httpx.post(f"{site}/api/oauth/logins/{login}/deny", headers=HEADERS).json()["go_to"]
    assert "error=access_denied" in went_to and "code=" not in went_to
    assert httpx.get(f"{site}/api/oauth/logins/{login}").status_code == 410


def test_nobody_can_allow_for_someone_else(site):
    """Another site cannot press the button: the cookie alone is not enough."""
    login = App(site).login()
    with httpx.Client(base_url=site) as browser:
        assert browser.post(f"/api/oauth/logins/{login}/allow", headers=HEADERS).status_code == 401
        browser.post("/api/auth/demo", headers=HEADERS)
        assert browser.post(f"/api/oauth/logins/{login}/allow").status_code == 401
        assert browser.post(f"/api/oauth/logins/{login}/allow", headers=HEADERS).status_code == 200
        assert browser.post(f"/api/oauth/logins/{login}/allow", headers=HEADERS).status_code == 410


def test_an_old_login_is_over(site, conn, run):
    login = App(site).login()
    conn.execute("update oauth_logins set expires_at = now() where id = %s", (login,))
    conn.commit()
    assert httpx.get(f"{site}/api/oauth/logins/{login}").status_code == 410


@pytest.mark.parametrize(
    "back",
    [
        "javascript:alert(document.cookie)",
        "javascript://claude.ai/%0aalert(1)",
        "data:text/html,<script>alert(1)</script>",
        "http://claude.ai/callback",
        "http://localhost.evil.example/callback",
    ],
)
def test_our_page_never_sends_the_browser_somewhere_unsafe(site, back):
    assert App(site, redirect_uris=[back]).registered.status_code == 400


@pytest.mark.parametrize(
    "back",
    [
        BACK,
        "http://localhost:8123/callback",
        "http://127.0.0.1:6274/oauth/callback",
        "cursor://anysphere.cursor-mcp/x",
    ],
)
def test_real_assistants_can_register(site, back):
    assert App(site, redirect_uris=[back]).registered.status_code == 201


def test_a_program_on_this_computer_may_use_another_port(site):
    app = App(site, redirect_uris=["http://localhost:3118/callback"])

    def goes_to(back: str) -> httpx.Response:
        ask = {"client_id": app.id, "redirect_uri": back, "response_type": "code"}
        return httpx.get(
            f"{site}/authorize", params=ask | {"code_challenge": "x" * 43, "code_challenge_method": "S256"}
        )

    assert goes_to("http://localhost:52814/callback").status_code == 302
    for other in (
        "http://localhost:52814/elsewhere",
        "http://127.0.0.1:3118/callback",
        "https://localhost/callback",
    ):
        assert goes_to(other).status_code == 400


def test_the_page_names_the_real_host(site, run):
    """https://claude.ai@evil.example goes to evil.example, whatever it looks like."""
    fake = "https://claude.ai@evil.example/callback"
    app = App(site, redirect_uris=[BACK, fake])
    with_fake = httpx.get(
        f"{site}/authorize",
        params={
            "client_id": app.id,
            "redirect_uri": fake,
            "response_type": "code",
            "code_challenge": "x" * 43,
            "code_challenge_method": "S256",
        },
    )
    assert run(oauth.who_asks, with_fake.headers["Location"].rsplit("/", 1)[1])["goes_to"] == "evil.example"


async def test_a_visitor_can_say_no_in_the_real_client(site):
    from mcp.client.oauth import BrowserAuth, OAuthError

    visitor = Visitor(site, answer="deny")
    with pytest.raises(OAuthError):
        async with visitor.http:
            await BrowserAuth("A test app", open_url=visitor.open).for_server(f"{site}/mcp").authorize()
