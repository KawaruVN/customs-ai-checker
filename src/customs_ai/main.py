from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import re

from fastapi import FastAPI
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.formparsers import MultiPartException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from urllib.parse import urlparse

from customs_ai.api import routes
from customs_ai.config import settings
from customs_ai.logger import logger
from customs_ai.repositories.database import init_db


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logger.info(
        "Starting %s in %s mode.",
        settings.app_name,
        settings.environment,
    )
    # Startup intentionally fails if SQLite cannot be initialized.
    init_db()
    yield
    logger.info("Shutting down %s.", settings.app_name)


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(routes.router)

# V1 is a loopback/local workspace, not an unauthenticated public service.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]", "testserver"])

_UPLOAD_PATH = re.compile(r"/(?:shipments/[^/]+/documents|quick-check)/?")
_UPLOAD_ENVELOPE_BYTES = 64 * 1024


async def _bounded_upload(request, call_next):
    limit = settings.max_upload_size_mb * 1024 * 1024 + _UPLOAD_ENVELOPE_BYTES

    def too_large():
        return JSONResponse({"detail": {"code": "FILE_TOO_LARGE",
            "message": "Upload request exceeds the configured file and envelope limit."}}, status_code=413)

    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError:
        declared = -1
    if declared < 0:
        return JSONResponse({"detail": "Invalid request length."}, status_code=400)
    if declared > limit:
        return too_large()

    original_receive = request.receive
    seen = 0
    exceeded = False

    async def receive():
        nonlocal seen, exceeded
        message = await original_receive()
        if message["type"] == "http.request":
            seen += len(message.get("body", b""))
            if seen > limit:
                exceeded = True
                # The multipart parser closes any file it was spooling on this exception.
                raise MultiPartException("Upload request exceeded the byte limit.")
        return message

    request._receive = receive
    response = await call_next(request)
    return too_large() if exceeded else response


@app.middleware("http")
async def local_write_boundary(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        if origin:
            try:
                parsed = urlparse(origin)
            except ValueError:
                return JSONResponse({"detail": "Invalid request origin."}, status_code=403)
            if parsed.scheme not in {"http", "https"} or parsed.netloc != request.headers.get("host"):
                return JSONResponse({"detail": "Cross-origin writes are refused."}, status_code=403)
        if request.url.path.startswith("/v1/"):
            try:
                length = int(request.headers.get("content-length", "0"))
            except ValueError:
                return JSONResponse({"detail": "Invalid request length."}, status_code=400)
            if length < 0:
                return JSONResponse({"detail": "Invalid request length."}, status_code=400)
            if length > 10_000_000:
                return JSONResponse({"detail": "Structured request exceeds 10 MB."}, status_code=413)
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > 10_000_000:
                    return JSONResponse({"detail": "Structured request exceeds 10 MB."}, status_code=413)
                body.extend(chunk)
            request._body = bytes(body)
        elif request.method == "POST" and _UPLOAD_PATH.fullmatch(request.url.path):
            return await _bounded_upload(request, call_next)
    return await call_next(request)
