"""Talks to Gemini. One key, several models: each model has its own free daily quota, so when one is
used up, busy or slow the next one takes over in the middle of a turn. If none answers, the caller gets NoModel
and Genie carries on with the rule-based planner."""

import asyncio
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from google import genai
from google.genai import types
from google.genai.errors import APIError

from app.config import get_settings

log = logging.getLogger(__name__)
CALL_SECONDS = 10  # for a whole answer
PATIENCE = 2.5  # seconds until its first word; after that the next model is asked as well
BETTER_PATIENCE = 4  # the better models think before they speak
FIRST_WORD = 7  # seconds until anyone's first word; after that the rules answer, because nobody waits for ten
SIMPLE_FIRST_WORD = 4.5  # when the rules understand every word of the message, they need not wait that long

# Models that just failed, and until when they are skipped. Without this, every message would first wait for a
# model whose daily quota is used up. It is per server instance, which is good enough.
QUOTA_REST, SHORT_REST = 15 * 60, 15
_RETRY_IN = re.compile(r"retry in (\d+)")  # Gemini says so when the limit per minute is reached
_resting_until: dict[str, float] = {}


_QUOTA = re.compile(r"Quota exceeded for metric: [\w.-]+/(\w+), limit: (\d+)")


def _why(error: BaseException) -> str:
    """Google answers with a page of text. The part that matters is which quota it was."""
    text = str(error)
    if quota := _QUOTA.search(text):
        return f"429, more than {quota[2]} for {quota[1]}{' a day' if 'PerDay' in text else ''}"
    return text[:200] or type(error).__name__


def _rest(model: str, error: Exception) -> None:
    text, seconds = str(error), SHORT_REST
    if getattr(error, "code", None) == 429:
        asked = _RETRY_IN.search(text)
        seconds = QUOTA_REST if "PerDay" in text else min(int(asked[1]) + 1, 60) if asked else SHORT_REST
    _resting_until[model] = time.monotonic() + seconds


# Gemini 3 refuses a tool call without a signature of its own. This is the value that Google's documentation gives for
# calls that come from somewhere else: from another model, or from code.
NO_SIGNATURE = b"skip_thought_signature_validator"

# US dollars per million tokens (input, output) on the paid tier, December 2026. The free tier costs nothing;
# these prices show what the same traffic would cost.
PRICES = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.8-flash": (0.75, 3.75),
}


class NoModel(Exception):
    """No model could answer: no key, no quota left, or no connection."""


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    models: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)  # models that did not answer, and why

    def add(self, model: str, input_tokens: int, output_tokens: int) -> None:
        price_in, price_out = PRICES.get(model, (0.0, 0.0))
        self.calls += 1
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cost_usd += (input_tokens * price_in + output_tokens * price_out) / 1_000_000
        if model not in self.models:
            self.models.append(model)


@dataclass
class ToolCall:
    name: str
    arguments: dict
    id: str | None = None


@dataclass
class Step:
    """One answer from the model: some text, some tool calls, or both."""

    text: str
    calls: list[ToolCall]


class GeminiTurn:
    """The model's side of one user turn: ask, hand back tool results, ask again.

    `simple` is a message that the rules understand as well: it goes to the small models, and waits less long.
    `only` leaves out every other model, to compare them in evals. A name that is not in the chain leaves none, and
    "relay" lets the models take turns, to test that one can carry on with what another has begun.
    """

    def __init__(
        self,
        system: str,
        history: list[tuple[str, str]],
        tools: list[dict],
        simple: bool = False,
        only: str | None = None,
    ):
        settings = get_settings()
        if not settings.gemini_api_key:
            raise NoModel("no GEMINI_API_KEY")
        self._first_word = SIMPLE_FIRST_WORD if simple else FIRST_WORD
        self._better = set(settings.for_hard) - set(settings.for_simple)
        self._relay = only == "relay"
        self._signed_by: str | None = None  # whose signatures are in the conversation
        chain = settings.for_simple if simple and only in (None, "relay") else settings.for_hard
        chain = [m for m in chain if only in (None, "relay", m)]
        rest = {m: _resting_until.get(m, 0) - time.monotonic() for m in chain}
        # When all of them rest, one that was only busy gets another try. One without quota is no use.
        self._models = [m for m in chain if rest[m] <= 0] or [m for m in chain if rest[m] <= 60]
        self.usage = Usage(failed=[f"{m}: resting after a failure" for m in chain if m not in self._models])
        self._client = genai.Client(
            api_key=settings.gemini_api_key, http_options=types.HttpOptions(timeout=CALL_SECONDS * 1000)
        )
        self._contents = [
            types.Content(role="user" if who == "user" else "model", parts=[types.Part(text=text)])
            for who, text in history
        ]
        self._config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=t["name"],
                            description=t["description"],
                            parameters_json_schema=t["parameters"],
                        )
                        for t in tools
                    ]
                )
            ],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

    def _config_for(self, model: str) -> types.GenerateContentConfig:
        """The small Gemini models do not think before they answer. The others do, for longer than anyone waits."""
        if model.endswith("-lite"):
            return self._config
        level = "minimal" if model.startswith("gemma") else "low"
        return self._config.model_copy(update={"thinking_config": types.ThinkingConfig(thinking_level=level)})

    async def next(self, on_text: Callable[[str], None]) -> Step:
        """The next answer, from whichever model speaks first.

        A free model answers in about a second, or not for ten. So when it has said nothing for a few seconds, the next
        one is asked the same thing as well. With only one model left, that one is asked again: a second try often gets
        through.
        """
        asked: dict[asyncio.Task, str] = {}
        speaker: asyncio.Future[asyncio.Task] = asyncio.get_running_loop().create_future()
        give_up_at = time.monotonic() + self._first_word
        try:
            for model in self._models if len(self._models) > 1 else self._models * 2:
                left = give_up_at - time.monotonic()
                if speaker.done() or left <= 0:
                    break
                if model in self._models:  # not when it has just failed
                    asked[asyncio.create_task(self._ask(model, on_text, speaker))] = model
                    await self._listen(
                        asked, speaker, min(BETTER_PATIENCE if model in self._better else PATIENCE, left)
                    )
            while asked and not speaker.done() and (left := give_up_at - time.monotonic()) > 0:
                await self._listen(asked, speaker, left)
            if speaker.done():
                model = asked.pop(speaker.result())  # the others are cancelled below
                try:
                    return self._take(model, *await speaker.result())
                except Exception as error:  # it broke off in the middle
                    self._gave_up(model, error)
            for model in dict.fromkeys(asked.values()) if not speaker.done() else ():
                self._gave_up(model, TimeoutError(f"not a word in {self._first_word} seconds"))
        finally:
            for task in asked:
                task.cancel()
        if speaker.done() and self._models:
            return await self.next(on_text)
        raise NoModel("no model answered")

    async def _listen(self, asked: dict[asyncio.Task, str], speaker: asyncio.Future, seconds: float) -> None:
        """Until somebody speaks, somebody fails, or the time is up."""
        await asyncio.wait({*asked, speaker}, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
        for task in [task for task in asked if task.done() and not speaker.done()]:
            if error := task.exception():
                self._gave_up(asked.pop(task), error)
            else:  # an empty answer is an answer
                speaker.set_result(task)

    def _gave_up(self, model: str, error: BaseException) -> None:
        if not isinstance(error, (APIError, TimeoutError, OSError)):
            raise error
        why = f"{model}: {_why(error)}"
        log.warning("No answer, trying the next model. %s", why)
        self.usage.failed.append(why)
        _rest(model, error)
        self._models = [m for m in self._models if m != model]

    def give_results(self, results: list[tuple[ToolCall, dict]]) -> None:
        self._contents.append(
            types.Content(
                role="user",
                parts=[
                    types.Part(
                        function_response=types.FunctionResponse(id=call.id, name=call.name, response=data)
                    )
                    for call, data in results
                ],
            )
        )

    def already(self, results: list[tuple[ToolCall, dict]]) -> None:
        """Calls that code made before it asked the model, written down as if the model had made them."""
        calls = [types.FunctionCall(id=call.id, name=call.name, args=call.arguments) for call, _ in results]
        parts = [types.Part(function_call=call, thought_signature=NO_SIGNATURE) for call in calls]
        self._contents.append(types.Content(role="model", parts=parts))
        self.give_results(results)

    def tell(self, text: str) -> None:
        self._contents.append(types.Content(role="user", parts=[types.Part(text=text)]))

    def _contents_for(self, model: str) -> list[types.Content]:
        """The conversation as this model may read it: a signature only means something to the model that made it."""
        if self._signed_by in (None, model):
            return list(self._contents)

        def unsigned(part: types.Part) -> types.Part:
            return part.model_copy(update={"thought_signature": NO_SIGNATURE if part.function_call else None})

        return [
            types.Content(role=c.role, parts=[unsigned(p) for p in c.parts or []]) for c in self._contents
        ]

    async def _ask(
        self, model: str, on_text: Callable[[str], None], speaker: asyncio.Future
    ) -> tuple[list[types.Content], list[types.Part], object]:
        contents, parts, meta = self._contents_for(model), [], None
        async with asyncio.timeout(CALL_SECONDS):
            stream = await self._client.aio.models.generate_content_stream(
                model=model,
                contents=contents,
                config=self._config_for(model),
            )
            async for chunk in stream:
                if not speaker.done():
                    speaker.set_result(asyncio.current_task())
                if speaker.result() is not asyncio.current_task():
                    break
                meta = chunk.usage_metadata or meta
                content = chunk.candidates[0].content if chunk.candidates else None
                for part in (content.parts if content else None) or []:
                    parts.append(part)
                    if part.text and not part.thought:
                        on_text(part.text)
        return contents, parts, meta

    def _take(self, model: str, contents: list[types.Content], parts: list[types.Part], meta) -> Step:
        """This answer counts: add it to the conversation, and ask this model first from now on."""
        if meta:
            self.usage.add(
                model,
                meta.prompt_token_count or 0,
                (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0),
            )
        # Kept exactly as received: Gemini needs its own thought signatures back with the tool results.
        self._contents = [*contents, types.Content(role="model", parts=parts or [types.Part(text="")])]
        self._signed_by = model
        self._models.sort(key=lambda m: m != model)
        if self._relay:
            self._models.append(self._models.pop(0))
        return Step(
            text="".join(p.text for p in parts if p.text and not p.thought).strip(),
            calls=[
                ToolCall(p.function_call.name, dict(p.function_call.args or {}), p.function_call.id)
                for p in parts
                if p.function_call
            ],
        )
