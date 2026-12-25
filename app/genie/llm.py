"""Talks to Gemini. One key, several models: each model has its own free daily quota, so when one is
used up or busy the next one takes over in the middle of a turn. If none answers, the caller gets NoModel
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
CALL_SECONDS = 10

# Models that just failed, and until when they are skipped. Without this, every message would first wait for a
# model whose daily quota is used up. It is per server instance, which is good enough.
QUOTA_REST, SHORT_REST = 15 * 60, 15
_RETRY_IN = re.compile(r"retry in (\d+)")  # Gemini says so when the limit per minute is reached
_resting_until: dict[str, float] = {}


def _rest(model: str, error: Exception) -> None:
    text, seconds = str(error), SHORT_REST
    if getattr(error, "code", None) == 429:
        asked = _RETRY_IN.search(text)
        seconds = QUOTA_REST if "PerDay" in text else min(int(asked[1]) + 1, 60) if asked else SHORT_REST
    _resting_until[model] = time.monotonic() + seconds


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

    `only` leaves out every other model, to compare them in evals. A name that is not in the chain leaves none, and
    "relay" lets the models take turns, to test that one can carry on with what another has begun.
    """

    def __init__(
        self, system: str, history: list[tuple[str, str]], tools: list[dict], only: str | None = None
    ):
        settings = get_settings()
        if not settings.gemini_api_key:
            raise NoModel("no GEMINI_API_KEY")
        self.usage = Usage()
        now = time.monotonic()
        self._models = []
        self._relay = only == "relay"
        for model in (m for m in settings.model_chain if only in (None, "relay", m)):
            if _resting_until.get(model, 0) < now:
                self._models.append(model)
            else:
                self.usage.failed.append(f"{model}: resting after a failure")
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

    async def next(self, on_text: Callable[[str], None]) -> Step:
        while self._models:
            model = self._models[0]
            try:
                async with asyncio.timeout(CALL_SECONDS):
                    step = await self._ask(model, on_text)
                if self._relay:
                    self._models.append(self._models.pop(0))
                    self._hand_over()
                return step
            except (APIError, TimeoutError, OSError) as error:
                why = f"{model}: {str(error)[:200] or type(error).__name__}"
                log.warning("No answer, trying the next model. %s", why)
                self.usage.failed.append(why)
                _rest(self._models.pop(0), error)
                self._hand_over()
        raise NoModel("every model in the chain failed")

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

    def tell(self, text: str) -> None:
        self._contents.append(types.Content(role="user", parts=[types.Part(text=text)]))

    async def _ask(self, model: str, on_text: Callable[[str], None]) -> Step:
        parts: list[types.Part] = []
        meta = None
        stream = await self._client.aio.models.generate_content_stream(
            model=model, contents=self._contents, config=self._config
        )
        async for chunk in stream:
            meta = chunk.usage_metadata or meta
            content = chunk.candidates[0].content if chunk.candidates else None
            for part in (content.parts if content else None) or []:
                parts.append(part)
                if part.text and not part.thought:
                    on_text(part.text)
        if meta:
            self.usage.add(
                model,
                meta.prompt_token_count or 0,
                (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0),
            )
        # Kept exactly as received: Gemini needs its own thought signatures back with the tool results.
        self._contents.append(types.Content(role="model", parts=parts or [types.Part(text="")]))
        return Step(
            text="".join(p.text for p in parts if p.text and not p.thought).strip(),
            calls=[
                ToolCall(p.function_call.name, dict(p.function_call.args or {}), p.function_call.id)
                for p in parts
                if p.function_call
            ],
        )

    def _hand_over(self) -> None:
        """A signature only means something to the model that made it, but Gemini 3 refuses a tool call that has none.

        Google's documentation gives this value for calls that come from another model.
        """
        for content in self._contents:
            for part in content.parts or []:
                part.thought_signature = b"skip_thought_signature_validator" if part.function_call else None
