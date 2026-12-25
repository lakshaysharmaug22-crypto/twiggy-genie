"""The one way Twiggy says no."""

from typing import ClassVar


class Refused(Exception):
    """A request the rules do not allow. Carries a code for programs and a message for people.

    REST turns it into a 4xx response and MCP into a tool result with is_error, with the same body.
    """

    HTTP_STATUS: ClassVar[dict[str, int]] = {
        "NOT_FOUND": 404,
        "LINK_CLOSED": 410,
        "NOT_SIGNED_IN": 401,
        "WRONG_LOGIN": 401,
        "TOO_MANY_TRIES": 429,
        "EMAIL_TAKEN": 409,
    }

    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    @property
    def status(self) -> int:
        return self.HTTP_STATUS.get(self.code, 422)

    def body(self) -> dict:
        return {"error": self.code, "message": self.message, **self.details}
