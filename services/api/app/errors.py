"""Error handling shared by all routes.

Every error the API returns is JSON with a ``detail`` field, including unexpected
failures, and no response or log line includes database connection details.
"""

import logging

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import (
    DBAPIError,
    DisconnectionError,
    InterfaceError,
    OperationalError,
    SQLAlchemyError,
)
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

DATABASE_UNAVAILABLE_DETAIL = "Database is temporarily unavailable. Please try again."
INTERNAL_ERROR_DETAIL = "Internal server error."
PAYLOAD_TOO_LARGE_DETAIL = "Request body is too large."
DEFAULT_MAX_BODY_BYTES = 64 * 1024

_TRANSIENT_DB_ERRORS = (OperationalError, InterfaceError, DisconnectionError, PoolTimeoutError)


def is_transient_database_error(exc: BaseException) -> bool:
    """True for failures a retry may fix: lost connections, pool exhaustion, timeouts."""
    if isinstance(exc, _TRANSIENT_DB_ERRORS):
        return True
    return isinstance(exc, DBAPIError) and bool(exc.connection_invalidated)


async def database_error_handler(request: Request, exc: Exception) -> JSONResponse:
    transient = is_transient_database_error(exc)
    # Log only the exception type: driver messages can contain hostnames, SQL or data.
    logger.error(
        "Database error on %s %s: %s (transient=%s)",
        request.method,
        request.url.path,
        type(exc).__name__,
        transient,
    )
    if transient:
        return JSONResponse(status_code=503, content={"detail": DATABASE_UNAVAILABLE_DETAIL})
    return JSONResponse(status_code=500, content={"detail": INTERNAL_ERROR_DETAIL})


class UnhandledErrorMiddleware:
    """Return JSON 500s for unexpected exceptions.

    Installed inside CORSMiddleware so browsers can read the error body; Starlette's
    default handler sits outside CORS and answers with plain text.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:
            if isinstance(exc, SQLAlchemyError):
                logger.error(
                    "Unhandled database error on %s: %s", scope["path"], type(exc).__name__
                )
            else:
                logger.exception("Unhandled error on %s", scope["path"])
            if response_started:
                raise
            response = JSONResponse(status_code=500, content={"detail": INTERNAL_ERROR_DETAIL})
            await response(scope, receive, send)


class _BodyTooLarge(Exception):
    pass


class MaxBodySizeMiddleware:
    """Reject request bodies above ``max_bytes`` with 413 before they are parsed.

    Checks ``Content-Length`` up front and also counts streamed (chunked) bodies.
    """

    def __init__(self, app: ASGIApp, max_bytes: int = DEFAULT_MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                too_large = int(declared) > self.max_bytes
            except ValueError:
                too_large = False
            if too_large:
                await self._reject(scope, receive, send)
                return

        received = 0
        exceeded = False

        async def counting_receive() -> Message:
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    exceeded = True
                    # FastAPI turns errors raised while reading the body into a 400.
                    # The flag makes us discard that response and send 413 instead.
                    raise _BodyTooLarge
            return message

        async def guarded_send(message: Message) -> None:
            if not exceeded:
                await send(message)

        try:
            await self.app(scope, counting_receive, guarded_send)
        except _BodyTooLarge:
            pass
        if exceeded:
            await self._reject(scope, receive, send)

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send) -> None:
        response = JSONResponse(status_code=413, content={"detail": PAYLOAD_TOO_LARGE_DETAIL})
        await response(scope, receive, send)
