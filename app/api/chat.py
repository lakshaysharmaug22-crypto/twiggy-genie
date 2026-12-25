"""Chat with Genie over server-sent events.

conversation  its id, sent first
heard         limits and safety rules Genie picked up from the message
step          one tool call: running, then done or refused, with a readable label
token         a piece of the reply as the model writes it
replace       the reply so far should be replaced by this text
options | cart | preview | order   data for the cards on screen
done          the final reply and what the turn cost
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import asdict
from functools import partial

import anyio
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import db
from app.api.deps import Conn, SignedIn, client_ip, session_token
from app.services import accounts, chats, memory, suggestions
from app.services.accounts import User

router = APIRouter(prefix="/api", tags=["genie"])
log = logging.getLogger(__name__)

# The free models give about 1,000 answers a day for everybody. One visitor gets this many of them, and then the rules
# answer. Without it, one person with a loop could leave nothing for the next. Eval runs need more.
AI_ANSWERS_A_DAY = {"visitor": 150, "eval": 400}
A_DAY = 24 * 60


class ChatMessage(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    conversation_id: str | None = None
    pick: str | None = Field(default=None, description="Id of a dish card the user tapped")
    model: str | None = Field(
        default=None,
        description="For evals. Use only this one of the server's models, 'rules' for none, or 'relay' to let them take turns",
    )


@router.get("/chat")
def last_chat(user: SignedIn, conn: Conn) -> dict | None:
    return chats.latest(conn, user)


@router.post("/chat")
async def chat(body: ChatMessage, request: Request, user: SignedIn) -> StreamingResponse:
    token = session_token(request)
    kind = "eval" if token.startswith("twg_eval_") else "visitor"
    share = f"ai:{kind}:{client_ip(request)}"

    def prepare() -> dict:
        with db.tx() as conn:
            bucket = f"chat:{user.id}"
            accounts.limit(conn, bucket, times=60, minutes=10)
            accounts.note_attempt(conn, bucket)
            conversation = chats.open_chat(conn, user, body.conversation_id)
            return conversation | {
                "history": chats.history(conn, conversation["id"]),
                "share_used_up": accounts.used(conn, share, A_DAY) >= AI_ANSWERS_A_DAY[kind],
            }

    conversation = await anyio.to_thread.run_sync(prepare)
    stream = _reply(user, token, conversation, body, share)
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _reply(
    user: User, token: str, conversation: dict, body: ChatMessage, share: str
) -> AsyncIterator[str]:
    # Imported here so that /mcp and the REST API start fast: LangGraph and Gemini load on the first chat.
    from app.genie.agent import answer
    from app.genie.desk import Desk, Memory
    from app.genie.llm import GeminiTurn
    from app.genie.tools import Hands

    message, no_ai_left = body.message.strip(), conversation["share_used_up"]
    events: asyncio.Queue[tuple[str, dict] | None] = asyncio.Queue()
    shown: dict = {"steps": {}}

    def emit(name: str, data: dict) -> None:
        if name == "step":
            shown["steps"][data["id"]] = data
        elif name in ("options", "preview", "order"):
            shown[name] = data
        events.put_nowait((name, data))

    async def turn() -> None:
        started = time.perf_counter()
        try:
            weather = await suggestions.weather_in(user.city)
            past, ideas = await anyio.to_thread.run_sync(_background, user, weather)
            async with Hands(token, emit) as hands:
                desk = Desk(
                    user=user,
                    memory=Memory.load(conversation["state"]),
                    history=[
                        (m["role"], m["extra"].get("said") or m["content"]) for m in conversation["history"]
                    ],
                    hands=hands,
                    emit=emit,
                    past=past,
                    moment=suggestions.moment().meal + (str(weather) if weather else ""),
                    ideas=ideas,
                    make_model=partial(GeminiTurn, only="rules" if no_ai_left else body.model),
                )
                reply = await answer(desk, message, body.pick)
            usage = asdict(desk.usage) | {
                "tool_calls": hands.calls,
                "ms": round((time.perf_counter() - started) * 1000),
                "waiting_for": desk.memory.waiting_for,
                "share_used_up": no_ai_left,
            }
            extra = shown | {"steps": list(shown["steps"].values()), "usage": usage, "said": desk.said}
            save = partial(_save, conversation["id"], message, reply, extra, asdict(desk.memory))
            await anyio.to_thread.run_sync(save, share, desk.usage.calls)
            events.put_nowait(("done", {"reply": reply, **usage}))
        except Exception:
            log.exception("A turn failed")
            events.put_nowait(
                (
                    "error",
                    {"message": "Something went wrong on my side. Nothing was ordered. Please try again."},
                )
            )
        finally:
            events.put_nowait(None)

    yield _event("conversation", {"conversation_id": conversation["id"]})
    task = asyncio.create_task(turn())
    try:
        while (item := await events.get()) is not None:
            yield _event(*item)
    finally:
        await task


def _background(user: User, weather: suggestions.Weather | None) -> tuple:
    with db.tx() as conn:
        return memory.past(conn, user), suggestions.ideas(conn, user, weather)


def _save(
    conversation_id: str, message: str, reply: str, extra: dict, state: dict, share: str, ai_answers: int
) -> None:
    with db.tx() as conn:
        chats.save_turn(conn, conversation_id, message, reply, extra, state)
        if ai_answers:
            accounts.note_attempt(conn, share, ai_answers)


def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


@router.get("/suggestions")
async def ideas_for_now(user: SignedIn) -> dict:
    """Dishes that suit the hour and the weather, already checked against this user's rules."""
    weather = await suggestions.weather_in(user.city)
    past, ideas = await anyio.to_thread.run_sync(_background, user, weather)
    return {
        "meal": suggestions.moment().meal,
        "weather": weather._asdict() if weather else None,
        "usual": past.usual._asdict() if past.usual else None,
        "ideas": [
            {"because": i.because, "dish": i.dish, "restaurant_name": i.restaurant_name} for i in ideas
        ],
    }
