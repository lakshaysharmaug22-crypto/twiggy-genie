"""A small client that uses Twiggy the way a judge would: get a test token, then chat with Genie."""

import json
from dataclasses import dataclass, field

import httpx


@dataclass
class Reply:
    """Everything Genie sent back for one message."""

    text: str = ""
    conversation_id: str | None = None
    steps: list[dict] = field(default_factory=list)  # finished tool calls, in order
    cart: dict | None = None
    preview: dict | None = None
    order: dict | None = None
    options: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    error: str | None = None


class Twiggy:
    def __init__(
        self,
        base_url: str = "",
        timeout: float = 90,
        http: httpx.Client | None = None,
        model: str | None = None,
    ):
        self.http = http or httpx.Client(base_url=base_url, timeout=timeout)
        self.model = model  # one of the site's models, "rules" for none, or None for the usual order

    def new_user(self, profile: dict) -> str:
        body = {k: profile[k] for k in ("diet", "allergens", "city", "budget") if k in profile}
        response = self.http.post("/api/eval/token", json=body)
        response.raise_for_status()
        return response.json()["token"]

    def get(self, path: str, token: str):
        response = self.http.get(path, headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        return response.json()

    def say(
        self, token: str, message: str, conversation_id: str | None = None, pick: str | None = None
    ) -> Reply:
        reply = Reply(conversation_id=conversation_id)
        with self.http.stream(
            "POST",
            "/api/chat",
            json={
                "message": message,
                "conversation_id": conversation_id,
                "pick": pick,
                "model": self.model,
            },
            headers={"Authorization": f"Bearer {token}"},
        ) as response:
            response.raise_for_status()
            event = ""
            for line in response.iter_lines():
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: "):
                    self._take(reply, event, json.loads(line[6:]))
        return reply

    @staticmethod
    def _take(reply: Reply, event: str, data: dict) -> None:
        match event:
            case "conversation":
                reply.conversation_id = data["conversation_id"]
            case "step" if data["status"] != "running":
                reply.steps.append(data)
            case "options":
                reply.options = data["dishes"]
            case "cart" | "preview" | "order":
                setattr(reply, event, data)
            case "done":
                reply.text = data["reply"]
                reply.usage = {k: v for k, v in data.items() if k != "reply"}
            case "error":
                reply.error = data["message"]
