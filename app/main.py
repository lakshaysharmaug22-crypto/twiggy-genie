"""One FastAPI app serves the REST API, the MCP server at /mcp and the built web app, all on one address."""

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.routing import Route

from app import db, mcp_server, oauth
from app.api import auth, chat, commerce, groups
from app.config import get_settings
from app.errors import Refused

# Genie talks to /mcp through an in-process client, which would log a line per tool call.
logging.getLogger("httpx2").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(_: FastAPI):
    async with mcp_server.mcp.session_manager.run():
        yield
    db.close_pool()


app = FastAPI(
    title="Twiggy Commerce API",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    redoc_url=None,
)
app.include_router(auth.router)
app.include_router(commerce.router)
app.include_router(chat.router)
app.include_router(groups.router)


@app.exception_handler(Refused)
def refuse(_: Request, no: Refused) -> JSONResponse:
    return JSONResponse(no.body(), status_code=no.status)


@app.exception_handler(RequestValidationError)
def refuse_bad_request(_: Request, error: RequestValidationError) -> JSONResponse:
    """The same shape as every other refusal, so the web app can always show `message`."""
    first = error.errors()[0]
    where = " ".join(str(part) for part in first["loc"][1:]).replace("_", " ")
    message = f"{where}: {first['msg'].removeprefix('Value error, ')}" if where else first["msg"]
    return JSONResponse({"error": "BAD_REQUEST", "message": message}, status_code=422)


@app.get("/api/health", tags=["service"])
def health() -> dict:
    with db.tx() as conn:
        counts = conn.execute(
            "select (select count(*) from restaurants) as restaurants, (select count(*) from dishes) as dishes"
        ).fetchone()
    settings = get_settings()
    return {
        "ok": True,
        **counts,
        "genie": settings.model_chain[0] if settings.gemini_api_key else "rules only",
    }


# Plain routes, not a mount: a mount would redirect /mcp to /mcp/, and MCP clients do not follow that well.
app.router.routes += [Route(path, endpoint=mcp_server.asgi_app) for path in ("/mcp", "/mcp/")]
app.router.routes += oauth.routes()

WEB = Path(__file__).resolve().parent.parent / "web" / "dist"
if WEB.is_dir():
    app.frontend("/", directory=str(WEB), fallback="index.html")
