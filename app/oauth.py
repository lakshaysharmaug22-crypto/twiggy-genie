"""Log in to Twiggy from Claude, ChatGPT or Cursor (OAuth 2.1), so that nobody has to copy a token.

    the app                                    Twiggy
    calls /mcp without a token         ─►      401, and where to log in
    registers itself at /register      ─►      a client id
    sends the user to /authorize       ─►      our page /allow/{id}: "Claude wants to order food for you"
                                               the user logs in and presses Allow
    gets a code in its own address     ◄─      a code that works once, for two minutes
    swaps it for tokens at /token      ─►      an access token for a day, a refresh token for 90

The MCP SDK checks the protocol: redirect addresses, PKCE, client secrets. This file keeps the state, and `allow` is the
only place that hands out a code. Tokens from /api/eval/token and the Connect panel work as before.
"""

import secrets
from datetime import timedelta
from urllib.parse import urlsplit

import anyio
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.routes import create_auth_routes, create_protected_resource_routes
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from psycopg import Connection
from pydantic import AnyHttpUrl, AnyUrl
from starlette.routing import Route

from app import db
from app.config import get_settings
from app.errors import Refused
from app.services import accounts
from app.services.accounts import User, hash_token

SCOPE = "order"  # there is one permission: order food for me
LOGIN_MINUTES, CODE_MINUTES = 15, 2
OWN_LINKS = {
    "cursor",
    "vscode",
    "vscode-insiders",
    "windsurf",
}  # programs that open with a link like cursor://


async def _in_db(work, *args):
    """The SDK is async and the database driver is not."""

    def run():
        with db.tx() as conn:
            return work(conn, *args)

    return await anyio.to_thread.run_sync(run)


# ------------------------------------------------------------ what the SDK asks for


class Logins(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return await _in_db(_client, client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        info = client_info.model_dump_json(exclude_none=True)
        if len(info) > 5_000 or not all(_can_go_back_to(url) for url in client_info.redirect_uris):
            raise RegistrationError(
                "invalid_redirect_uri", "Use https, or an address on the user's own computer."
            )

        def save(conn: Connection) -> None:
            accounts.limit(conn, "oauth:register", times=300, minutes=10)
            accounts.note_attempt(conn, "oauth:register")
            conn.execute(
                "insert into oauth_clients (id, info) values (%s, %s)", (client_info.client_id, info)
            )

        try:
            await _in_db(save)
        except Refused as no:
            raise RegistrationError("invalid_client_metadata", no.message) from None

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        """Where the browser goes next: our own page, which asks the user."""
        login = secrets.token_urlsafe(24)

        def save(conn: Connection) -> None:
            conn.execute(
                "insert into oauth_logins (id, client_id, params, expires_at) values (%s, %s, %s, now() + %s)",
                (login, client.client_id, params.model_dump_json(), timedelta(minutes=LOGIN_MINUTES)),
            )

        await _in_db(save)
        return f"{get_settings().address}/allow/{login}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        def find(conn: Connection) -> AuthorizationCode | None:
            row = conn.execute(
                """select params, user_id::text, extract(epoch from expires_at) as expires_at from oauth_logins
                   where code_hash = %s and client_id = %s and used_at is null""",
                (hash_token(authorization_code), client.client_id),
            ).fetchone()
            if row is None:
                return None
            params = AuthorizationParams(**row["params"])
            return AuthorizationCode(
                code=authorization_code,
                client_id=client.client_id,
                scopes=params.scopes or [SCOPE],
                expires_at=float(row["expires_at"]),
                code_challenge=params.code_challenge,
                redirect_uri=params.redirect_uri,
                redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
                resource=params.resource,
                subject=row["user_id"],
            )

        return await _in_db(find)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        def swap(conn: Connection) -> OAuthToken:
            # One statement marks the code as used, so two requests at once cannot both get tokens.
            used = conn.execute(
                "update oauth_logins set used_at = now() where code_hash = %s and used_at is null returning user_id::text",
                (hash_token(authorization_code.code),),
            ).fetchone()
            if used is None:
                raise TokenError("invalid_grant", "This code was already used.")
            return _tokens(conn, used["user_id"], client.client_id)

        return await _in_db(swap)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        user_id = await _in_db(accounts.refresh_token_owner, refresh_token, client.client_id)
        if user_id is None:
            return None
        return RefreshToken(token=refresh_token, client_id=client.client_id, scopes=[SCOPE], subject=user_id)

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        def renew(conn: Connection) -> OAuthToken:
            if not accounts.revoke_token(conn, refresh_token.token):  # each one works once
                raise TokenError("invalid_grant", "This refresh token was already used.")
            return _tokens(conn, refresh_token.subject, client.client_id)

        return await _in_db(renew)

    async def load_access_token(self, token: str) -> AccessToken | None:
        user = await _in_db(accounts.user_for_token, token, accounts.AT_MCP)
        return AccessToken(token=token, client_id=user.id, subject=user.id, scopes=[SCOPE]) if user else None

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        await _in_db(accounts.revoke_token, token.token)


def _on_this_computer(url: AnyUrl) -> bool:
    return url.scheme == "http" and url.host in ("localhost", "127.0.0.1", "[::1]")


def _can_go_back_to(url: AnyUrl) -> bool:
    """Our page sends the browser to this address, so a javascript: link here would run as Twiggy."""
    return url.scheme == "https" or _on_this_computer(url) or url.scheme in OWN_LINKS


class App(OAuthClientInformationFull):
    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        """A program on the user's computer may listen on another port each time (RFC 8252, section 7.3)."""
        if redirect_uri and _on_this_computer(redirect_uri):
            for known in self.redirect_uris:
                if (known.scheme, known.host, known.path) == ("http", redirect_uri.host, redirect_uri.path):
                    return redirect_uri
        return super().validate_redirect_uri(redirect_uri)


def _client(conn: Connection, client_id: str) -> App | None:
    row = conn.execute("select info from oauth_clients where id = %s", (client_id,)).fetchone()
    return App(**row["info"]) if row else None


def _tokens(conn: Connection, user_id: str, client_id: str) -> OAuthToken:
    return OAuthToken(
        access_token=accounts.issue_token(conn, user_id, "app", client_id),
        refresh_token=accounts.issue_token(conn, user_id, "refresh", client_id),
        expires_in=int(accounts.TOKEN_LIFE["app"].total_seconds()),
        scope=SCOPE,
    )


def routes() -> list[Route]:
    """/register, /authorize, /token, /revoke, and the two documents that tell an app where they are."""
    address = AnyHttpUrl(get_settings().address)
    return [
        *create_auth_routes(
            Logins(),
            issuer_url=address,
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]
            ),
            revocation_options=RevocationOptions(enabled=True),
        ),
        *create_protected_resource_routes(
            AnyHttpUrl(f"{get_settings().address}/mcp"), [address], [SCOPE], resource_name="Twiggy"
        ),
    ]


# ------------------------------------------------------------ our own page, /allow/{id}


def _open_login(conn: Connection, login: str) -> tuple[OAuthClientInformationFull, AuthorizationParams]:
    row = conn.execute(
        "select client_id, params from oauth_logins where id = %s and code_hash is null and expires_at > now()",
        (login,),
    ).fetchone()
    if row is None:
        raise Refused("LINK_CLOSED", "This login has expired. Go back to the app and connect again.")
    return _client(conn, row["client_id"]), AuthorizationParams(**row["params"])


def who_asks(conn: Connection, login: str) -> dict:
    """The app's own name, which anyone can make up, and the address it goes back to, which nobody can."""
    client, params = _open_login(conn, login)
    back = urlsplit(str(params.redirect_uri))
    return {
        "app": (client.client_name or "An app")[:60],
        "goes_to": back.hostname if back.scheme == "https" else "a program on this computer",
    }


def allow(conn: Connection, login: str, user: User) -> str:
    """The user pressed Allow. Returns the app's address with a code in it."""
    _, params = _open_login(conn, login)
    code = secrets.token_urlsafe(32)
    conn.execute(
        "update oauth_logins set user_id = %s, code_hash = %s, expires_at = now() + %s where id = %s",
        (user.id, hash_token(code), timedelta(minutes=CODE_MINUTES), login),
    )
    return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)


def deny(conn: Connection, login: str) -> str:
    _, params = _open_login(conn, login)
    conn.execute("delete from oauth_logins where id = %s", (login,))
    return construct_redirect_uri(str(params.redirect_uri), error="access_denied", state=params.state)


def connected_apps(conn: Connection, user: User) -> list[dict]:
    return conn.execute(
        """select c.info->>'client_name' as name, max(t.created_at) as since
           from access_tokens t join oauth_clients c on c.id = t.client_id
           where t.user_id = %s and t.kind = 'refresh' and t.revoked_at is null and t.expires_at > now()
           group by 1 order by 2 desc""",
        (user.id,),
    ).fetchall()


def disconnect(conn: Connection, user: User, name: str) -> None:
    conn.execute(
        """update access_tokens t set revoked_at = now() from oauth_clients c
           where c.id = t.client_id and t.user_id = %s and c.info->>'client_name' = %s and t.revoked_at is null""",
        (user.id, name),
    )
