"""Saved conversations: the messages, and Genie's memory between them."""

from psycopg import Connection
from psycopg.types.json import Jsonb

from app.errors import Refused
from app.services.accounts import User

HISTORY = 10  # messages the model gets to see


def open_chat(conn: Connection, user: User, conversation_id: str | None) -> dict:
    """An existing conversation of this user, or a new one.

    Reading a conversation also uses up the question it was waiting on. The caller gets the old state and
    saves a new one at the end of the turn. If the turn crashes halfway, nothing is left waiting, so a later
    "yes" can never confirm a preview the user had already moved on from.
    """
    if conversation_id is None:
        return conn.execute(
            "insert into conversations (user_id) values (%s) returning id::text, state", (user.id,)
        ).fetchone()
    row = conn.execute(
        "select id::text, state from conversations where id::text = %s and user_id = %s for update",
        (conversation_id, user.id),
    ).fetchone()
    if row is None:
        raise Refused("NOT_FOUND", "There is no such conversation on this account.")
    conn.execute(
        "update conversations set state = state || %s where id = %s",
        (Jsonb({"waiting_for": "nothing", "confirmation_id": None}), row["id"]),
    )
    return row


def history(conn: Connection, conversation_id: str, limit: int = HISTORY) -> list[dict]:
    rows = conn.execute(
        "select role, content, extra from messages where conversation_id = %s order by id desc limit %s",
        (conversation_id, limit),
    ).fetchall()
    return rows[::-1]


def latest(conn: Connection, user: User) -> dict | None:
    row = conn.execute(
        "select id::text from conversations where user_id = %s order by updated_at desc limit 1", (user.id,)
    ).fetchone()
    return {"conversation_id": row["id"], "messages": history(conn, row["id"], 50)} if row else None


def save_turn(
    conn: Connection, conversation_id: str, message: str, reply: str, extra: dict, state: dict
) -> None:
    conn.execute(
        """insert into messages (conversation_id, role, content, extra)
           values (%s, 'user', %s, '{}'), (%s, 'genie', %s, %s)""",
        (conversation_id, message, conversation_id, reply, Jsonb(extra)),
    )
    conn.execute(
        "update conversations set state = %s, updated_at = now() where id = %s",
        (Jsonb(state), conversation_id),
    )
