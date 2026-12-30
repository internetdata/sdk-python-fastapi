"""Official FastAPI and Starlette middleware for the InternetData API.

Looks up the visitor behind each request and hangs the answer off
``request.state.internetdata``, where your endpoints can read it. Blocking is opt-in, for
every endpoint or, in FastAPI, for one with the :func:`block_if` dependency.

    from fastapi import FastAPI
    from internetdata_fastapi import InternetDataMiddleware

    app = FastAPI()
    app.add_middleware(InternetDataMiddleware, api_key=os.environ["INTERNETDATA_API_KEY"])

Pure ASGI, so this covers Starlette and Litestar too, not only FastAPI. A WebSocket
handshake is checked like any request, and a blocked one is refused before it is
accepted. The framework-agnostic half lives in ``internetdata.middleware``.
"""

from __future__ import annotations

import sys
from collections.abc import Awaitable, Callable
from ipaddress import IPv4Address, IPv6Address
from types import FrameType
from typing import Any, TypedDict, Unpack, cast

from internetdata import AsyncInternetData, InternetData
from internetdata.middleware import (
    AsyncCore,
    Conditions,
    Guard,
    IpSelector,
    Lookup,
    MissingFieldAction,
    Options,
    RequestView,
    Selectors,
    bind_selectors,
)
from starlette.exceptions import HTTPException, WebSocketException
from starlette.requests import HTTPConnection, Request
from starlette.responses import JSONResponse, Response
from starlette.status import WS_1008_POLICY_VIOLATION
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocket

__all__ = [
    "InternetDataMiddleware",
    "block_if",
    "default_ip_selector",
    "header_ip_selector",
    "lookup",
    "xff_ip_selector",
]

__version__ = "2.1.5"

# Set on a request ``skip`` claimed, so block_if can tell it from one the middleware
# never saw.
_SKIPPED = "_internetdata_skipped"


class _Handshake(WebSocket):
    """A WebSocket handshake as ``skip``, ``ip_selector`` and ``on_blocked`` see it. It is
    a GET, so one that reads ``request.method`` works on it too."""

    method = "GET"


def _built_on_the_first_call() -> bool:
    """Whether Starlette is building the middleware added to an app, which it does on the
    app's first ASGI call, the lifespan's. Anywhere else, a route's middleware included,
    a middleware is built as the app is imported."""
    frame: FrameType | None = sys._getframe()
    while frame is not None and frame.f_code.co_name != "build_middleware_stack":
        frame = frame.f_back
    return frame is not None


def _header(request: HTTPConnection, name: str) -> str | None:
    """Every line of a repeated header as one comma-separated list (RFC 9110 section 5.3):
    ``Headers.get`` reads the first line alone, which lets a visitor's own
    ``X-Forwarded-For`` line stand in front of the proxy's before a selector counts hops."""
    lines = request.headers.getlist(name)
    return ", ".join(lines) if lines else None


_SELECTORS: Selectors[HTTPConnection] = bind_selectors(
    lambda request: RequestView(
        header=lambda name: _header(request, name),
        framework_ip=lambda: request.client.host if request.client else None,
    )
)

#: ``request.client.host``. uvicorn reads proxy headers into it by default, but only
#: from a peer ``--forwarded-allow-ips`` trusts, which defaults to ``127.0.0.1,::1``.
#:
#: Behind a proxy anywhere else, every visitor looks like the proxy, usually a private
#: address that is answered locally, so nobody is flagged and the private-address
#: warning is the only sign. Pass ``--forwarded-allow-ips=<your proxy's address or
#: subnet>``, never ``*``, which takes the left-most ``X-Forwarded-For`` entry a visitor
#: can forge, or use :func:`header_ip_selector`.
default_ip_selector: IpSelector[HTTPConnection] = _SELECTORS.default

#: An address from ``X-Forwarded-For``.
#:
#: The LEFT-MOST entry (``depth`` 0) is whatever the caller sent, because proxies
#: append to this header. It is only trustworthy when an edge you control overwrites
#: it. When you know how many proxies sit in front, count from the right:
#: ``xff_ip_selector(1)`` is the address your nearest proxy saw.
xff_ip_selector = _SELECTORS.xff

#: An address from a single-value header your edge writes -
#: ``header_ip_selector("CF-Connecting-IP")`` behind Cloudflare. Falls back to
#: ``request.client.host`` when the header is absent.
header_ip_selector = _SELECTORS.header


def lookup(request: HTTPConnection) -> Lookup | None:
    """What the middleware found out about the visitor behind a ``Request`` or a ``WebSocket``.

    None when the middleware has not run for this route, or when ``skip`` claimed it.
    """
    return getattr(request.state, "internetdata", None)


def block_if(
    condition: Conditions,
    *,
    status_code: int = 403,
    detail: Any = "access denied",
    fail_closed: bool = False,
    on_missing_field: MissingFieldAction = "warn",
    on_warn: Callable[[str], None] | None = None,
) -> Callable[[HTTPConnection], Awaitable[Lookup | None]]:
    """A FastAPI dependency refusing one endpoint to a visitor matching ``condition``.

    The middleware's ``block_condition`` refuses on every endpoint; this refuses on the
    path operations, routers or apps that depend on it, with an ``HTTPException`` of
    ``status_code`` and ``detail``::

        embargoed = block_if({"location": {"country": ["CU", "IR", "KP"]}})

        @app.get("/checkout", dependencies=[Depends(embargoed)])
        async def checkout(): ...

    A WebSocket endpoint is refused before it is accepted, whatever ``status_code`` and
    ``detail`` say: the handshake is answered ``403``.

    As a parameter it hands the endpoint the answer, or None for a request ``skip``
    claimed. It judges the answer the middleware already attached, so the visitor is not
    looked up again, and a member your plan does not serve is reported once, as the
    middleware's own condition reports it. A condition that constrains nothing is
    refused when the dependency is built.

    A request ``skip`` claimed carries no answer and reaches the endpoint, and so does
    one whose lookup failed unless you set ``fail_closed``. A request the middleware
    never saw raises ``RuntimeError``: a check that silently never ran would be worse
    than none.
    """
    guard = Guard(
        condition,
        fail_closed=fail_closed,
        on_missing_field=on_missing_field,
        on_warn=on_warn,
        name="block_if",
    )

    async def dependency(request: HTTPConnection) -> Lookup | None:
        found = lookup(request)
        if found is None:
            if getattr(request.state, _SKIPPED, False):
                return None
            raise RuntimeError(
                "internetdata: block_if found no answer on this request; add "
                "InternetDataMiddleware to the app"
            )
        if guard.blocks(found):
            if request.scope["type"] == "websocket":
                raise WebSocketException(code=WS_1008_POLICY_VIOLATION)
            raise HTTPException(status_code=status_code, detail=detail)
        return found

    return dependency


class _Options(TypedDict, total=False):
    """What :class:`internetdata.middleware.Options` takes, for a type checker: with
    ``**options: Any``, mypy refused the class in ``add_middleware`` and ``Middleware``."""

    client: InternetData | AsyncInternetData | None
    api_key: str | None
    base_url: str | None
    timeout: float | None
    retries: float | None
    ip_selector: Callable[[Request], str | IPv4Address | IPv6Address | None] | None
    block_condition: Conditions | None
    fail_closed: bool
    on_missing_field: MissingFieldAction
    skip: Callable[[Request], bool] | None
    on_warn: Callable[[str], object] | None
    allow_bots: bool


class InternetDataMiddleware:
    """Look up the visitor, and optionally refuse the request or the WebSocket handshake.

    Takes everything :class:`internetdata.middleware.Options` does, plus ``on_blocked``.
    ``allow_bots=True`` sends the request's own ``User-Agent`` with its lookup and never
    refuses a crawler the answer verifies, here or in :func:`block_if`.

    A blocked WebSocket handshake is closed before it is accepted, which the client reads
    as a ``403``. ``on_blocked``'s response is sent instead where the server can answer a
    handshake with one (the ``websocket.http.response`` extension, which uvicorn has).

    An option that cannot work stops the app from starting: it raises where the class is
    built, and where Starlette builds it on the lifespan call, that startup is answered as
    failed. A server that runs no lifespan raises the error on every request instead.

    Written as raw ASGI rather than on ``BaseHTTPMiddleware``, which wraps the response
    in a streaming bridge that breaks background tasks and server-sent events - a cost
    no middleware that only reads the request should impose.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        on_blocked: Callable[[Request, Lookup], Response | Awaitable[Response]] | None = None,
        **options: Unpack[_Options],
    ) -> None:
        self.app = app
        self._on_blocked = on_blocked
        self._core: AsyncCore[HTTPConnection]
        self._refused: Exception | None = None
        try:
            _check_on_blocked(on_blocked)
            # Cast, since the hooks are typed on Request and the core on HTTPConnection.
            self._core = AsyncCore(
                Options(**cast("dict[str, Any]", options)), default_ip_selector, _user_agent
            )
        except Exception as error:
            # Raised on the lifespan call, uvicorn's default mode reads it as an app with no
            # lifespan, then serves a 500 to every request. So there it is kept, and
            # answered as a failed startup.
            if not _built_on_the_first_call():
                raise
            self._refused = error
            self._refused_at = error.__traceback__

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._refused is not None:
            if scope["type"] == "lifespan":
                await receive()
                await send(
                    {
                        "type": "lifespan.startup.failed",
                        "message": f"{type(self._refused).__name__}: {self._refused}",
                    }
                )
            # The same traceback each time, or every request would grow it.
            raise self._refused.with_traceback(self._refused_at)
        if scope["type"] == "http":
            request: HTTPConnection = Request(scope, receive=receive)
        elif scope["type"] == "websocket":
            request = _Handshake(scope, receive, send)
        else:
            await self.app(scope, receive, send)
            return
        found = await self._core.evaluate(request)
        if found is None:
            setattr(request.state, _SKIPPED, True)
            await self.app(scope, receive, send)
            return
        # request.state is backed by scope["state"], so this reaches the Request or the
        # WebSocket the endpoint builds later over the same scope even though it is a
        # different object.
        request.state.internetdata = found
        if not found.blocked:
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await self._refuse_handshake(request, found, receive, send)
        else:
            await self._answer(request, found, scope, receive, send)

    async def _answer(
        self,
        request: HTTPConnection,
        found: Lookup,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        refuse = self._on_blocked or _refuse
        response = refuse(cast(Request, request), found)
        if response is not None and not isinstance(response, Response):
            response = await response
        if response is None:
            # One that only logs, or forgets its return: the request stays refused.
            response = _refuse(cast(Request, request), found)
        await response(scope, receive, send)

    async def _refuse_handshake(
        self, request: HTTPConnection, found: Lookup, receive: Receive, send: Send
    ) -> None:
        if (await receive())["type"] != "websocket.connect":
            return
        extensions = request.scope.get("extensions") or {}
        if self._on_blocked is None or "websocket.http.response" not in extensions:
            await send({"type": "websocket.close", "code": WS_1008_POLICY_VIOLATION})
            return

        # A response class of an older Starlette knows HTTP alone: it sends the HTTP
        # message types, reads the scope's method, and a streamed one waits for HTTP's
        # disconnect, spinning for good on a WebSocket's.
        async def as_http() -> Message:
            message = await receive()
            if message["type"] == "websocket.disconnect":
                return {"type": "http.disconnect"}
            return message

        async def as_denial(message: Message) -> None:
            if message["type"].startswith("http.response."):
                message = {**message, "type": f"websocket.{message['type']}"}
            await send(message)

        await self._answer(
            request, found, {**request.scope, "method": "GET"}, as_http, as_denial
        )


def _check_on_blocked(on_blocked: object) -> None:
    """Refuse an ``on_blocked`` that cannot be called where it is set: left in place, it
    raised out of every request it should have refused. A response can be called, as an
    ASGI app, but not with a request and its answer."""
    if on_blocked and (not callable(on_blocked) or isinstance(on_blocked, Response)):
        raise TypeError(
            "internetdata: on_blocked must be callable, or None to leave it unset, "
            f"not {type(on_blocked).__name__}"
        )


def _user_agent(request: HTTPConnection) -> str | None:
    return request.headers.get("User-Agent")


def _refuse(_request: Request, _lookup: Lookup) -> Response:
    return JSONResponse({"error": "access denied"}, status_code=403)
