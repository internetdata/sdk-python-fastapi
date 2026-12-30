"""The adapter, through a real ASGI app, plus the shared corpus.

A test client connects from ``testclient``/``127.0.0.1``, which is a bogon and is
answered locally without a request. Anything that needs a served answer therefore has
to arrive wearing a public address, through a selector.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import pathlib
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import mypy.api
import pytest
import uvicorn
from fastapi import APIRouter, Depends, FastAPI
from internetdata import AsyncInternetData
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.testclient import TestClient, WebSocketDenialResponse
from starlette.websockets import WebSocket, WebSocketDisconnect
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect as dial

from internetdata_fastapi import (
    InternetDataMiddleware,
    block_if,
    header_ip_selector,
    lookup,
    xff_ip_selector,
)

CORPUS = json.loads(
    (pathlib.Path(__file__).parent.parent / "testdata/testdata.json").read_text()
)
MIDDLEWARE = CORPUS["middleware"]
# Served answers from the lookup corpus: the free plan's, and a paid plan's.
ANSWERS: dict[str, dict[str, Any]] = {case["name"]: case["body"] for case in CORPUS["lookup"]}
FREE = ANSWERS["free-answer"]
PAID = ANSWERS["paid-full-shape"]
ELSEWHERE = {**FREE, "location": {**FREE["location"], "country": "FR"}}
PUBLIC_IP = PAID["ip"]
EMBARGO = {"location": {"country": ["DE", "AT"]}}


def serving(
    body: dict[str, Any], *, status: int = 200, headers: dict[str, str] | None = None
) -> AsyncInternetData:
    """A client whose every answer is ``body`` for the address asked about, recording
    those addresses."""

    async def handle(request: httpx.Request) -> httpx.Response:
        ip = request.url.path.lstrip("/")
        asked.append(ip)
        return httpx.Response(status, json={**body, "ip": ip}, headers=headers)

    asked: list[str] = []
    client = AsyncInternetData(cache=False, retries=0, transport=httpx.MockTransport(handle))
    client.asked = asked  # type: ignore[attr-defined]
    return client


async def index(request: Request) -> JSONResponse:
    found = lookup(request)
    result = found.result if found else None
    return JSONResponse(
        {
            "ip": found.ip if found else None,
            "country": result.location.country if result else None,
            "is_vpn": result.is_vpn if result else None,
            "is_bogon": result.is_bogon if result else None,
            "error": type(found.error).__name__ if found and found.error else None,
            "attached": found is not None,
        }
    )


def app_with(**options: Any) -> Starlette:
    app = Starlette(routes=[Route("/", index)])
    app.add_middleware(InternetDataMiddleware, **options)
    return app


def get(app: Starlette, headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    # A real peer address, because TestClient's default is the literal string
    # "testclient" - which is not an address at all, so it is not a bogon and would be
    # sent to the API as if it were one.
    with TestClient(app, client=("127.0.0.1", 12345)) as client:
        response = client.get("/", headers=headers or {})
    return response.status_code, response.json()


def fixed_ip(_request: Any) -> str:
    return PUBLIC_IP


def test_enriches_the_request_and_leaves_the_decision_to_the_app() -> None:
    client = serving(FREE)
    status, body = get(app_with(client=client, ip_selector=fixed_ip))
    assert status == 200
    assert body["attached"] is True and body["country"] == "AT" and body["ip"] == PUBLIC_IP
    assert body["is_vpn"] is None, "The free plan leaves is_vpn out, and absent is not false"
    assert client.asked == [PUBLIC_IP]


def test_blocks_on_a_country_and_the_endpoint_never_runs() -> None:
    status, body = get(
        app_with(client=serving(FREE), ip_selector=fixed_ip, block_condition=EMBARGO)
    )
    assert status == 403
    assert body == {"error": "access denied"}

    status, _ = get(
        app_with(client=serving(ELSEWHERE), ip_selector=fixed_ip, block_condition=EMBARGO)
    )
    assert status == 200


def test_blocks_on_a_network_type_and_on_anonymity() -> None:
    status, _ = get(
        app_with(
            client=serving(PAID),
            ip_selector=fixed_ip,
            block_condition={"asn": {"type": "hosting"}},
        )
    )
    assert status == 403, "the network's type is a paid answer's"

    warnings: list[str] = []
    status, _ = get(
        app_with(
            client=serving(FREE),
            ip_selector=fixed_ip,
            block_condition={"asn": {"type": "hosting"}},
            on_warn=warnings.append,
        )
    )
    assert status == 200, "a free answer carries no type, so the term never matches"
    assert len(warnings) == 1 and warnings[0].startswith("block_condition names asn.type,")

    status, _ = get(
        app_with(
            client=serving(PAID),
            ip_selector=fixed_ip,
            block_condition=[{"is_tor": True}, {"is_vpn": True}],
        )
    )
    assert status == 403


@pytest.mark.parametrize(
    ("name", "condition"),
    [
        ("company", {"company": {"type": "hosting"}}),
        ("abuse", {"abuse": {"email": "abuse@m247.ro"}}),
    ],
)
def test_a_condition_inside_company_or_abuse_reads_what_the_answer_carried(
    name: str, condition: dict[str, Any]
) -> None:
    assert name not in FREE, "a free answer carries neither"
    warnings: list[str] = []
    status, _ = get(
        app_with(
            client=serving(FREE),
            ip_selector=fixed_ip,
            block_condition=condition,
            on_warn=warnings.append,
        )
    )
    assert status == 200, "the free answer reads empty, so the term never matches"
    assert len(warnings) == 1 and warnings[0].startswith(f"block_condition names {name},")

    status, _ = get(
        app_with(client=serving(PAID), ip_selector=fixed_ip, block_condition=condition)
    )
    assert status == 403, "a paid answer carries the object, so the term matches it"


def test_a_condition_reaches_the_evidence_fields() -> None:
    status, _ = get(
        app_with(
            client=serving(PAID),
            ip_selector=fixed_ip,
            block_condition={"vpn": {"provider": "nordvpn"}},
        )
    )
    assert status == 200, "a different provider must not match"

    status, _ = get(
        app_with(
            client=serving(PAID),
            ip_selector=fixed_ip,
            block_condition={"vpn": {"provider": "MULLVAD"}},
        )
    )
    assert status == 403, "a provider must compare without case"


def test_on_blocked_replaces_the_refusal() -> None:
    status, body = get(
        app_with(
            client=serving(FREE),
            ip_selector=fixed_ip,
            block_condition=EMBARGO,
            on_blocked=lambda request, found: JSONResponse(
                {"why": found.result.location.country}, status_code=451
            ),
        )
    )
    assert status == 451
    assert body == {"why": "AT"}


def test_skip_leaves_the_request_untouched() -> None:
    client = serving(FREE)
    put_to_skip: list[str] = []

    def skip(request: Any) -> bool:
        put_to_skip.append(request.url.path)
        return bool(request.url.path == "/")

    status, body = get(
        app_with(client=client, ip_selector=fixed_ip, block_condition=EMBARGO, skip=skip)
    )
    assert status == 200 and body["attached"] is False
    assert client.asked == []
    assert put_to_skip == ["/"]


def test_a_failing_lookup_lets_the_visitor_through() -> None:
    failing = serving({"error": "boom"}, status=500)
    status, body = get(app_with(client=failing, ip_selector=fixed_ip, block_condition=EMBARGO))
    assert status == 200
    assert body["error"] == "InternetDataError"


# The test that matters. Every other assertion here would pass whether or not the
# selector is right, because a direct connection has nothing to confuse.
def test_a_forged_x_forwarded_for_is_ignored_by_default() -> None:
    client = serving(FREE)
    _, body = get(app_with(client=client), {"X-Forwarded-For": PUBLIC_IP})
    assert body["ip"] == "127.0.0.1", "client.host is the peer; the header is a forgery"
    assert client.asked == [], "and a bogon is answered locally, so nothing was asked"

    explicit = serving(FREE)
    _, body = get(
        app_with(client=explicit, ip_selector=xff_ip_selector()), {"X-Forwarded-For": PUBLIC_IP}
    )
    assert body["ip"] == PUBLIC_IP
    assert explicit.asked == [PUBLIC_IP]


# RFC 9110 section 5.3: two `X-Forwarded-For` lines are one list, so a visitor's own first line
# does not stand in front of the proxy's. The address is PUBLIC, since a bogon is answered
# locally and the lookup would never reach the stub; the bare app proves the request carries
# two header lines, which a client that joined them itself would turn into one.
def test_a_repeated_x_forwarded_for_is_one_list_counted_from_the_right() -> None:
    async def lines(request: Request) -> JSONResponse:
        return JSONResponse(request.headers.getlist("x-forwarded-for"))

    sent = httpx.Headers([("X-Forwarded-For", "6.6.6.6"), ("X-Forwarded-For", "8.8.4.4")])
    with TestClient(Starlette(routes=[Route("/", lines)]), client=("127.0.0.1", 12345)) as bare:
        assert bare.get("/", headers=sent).json() == ["6.6.6.6", "8.8.4.4"]

    client = serving(FREE)
    app = app_with(client=client, ip_selector=xff_ip_selector(1))
    with TestClient(app, client=("127.0.0.1", 12345)) as visitor:
        assert visitor.get("/", headers=sent).status_code == 200
    assert client.asked == ["8.8.4.4"], "the rightmost hop is the second line's"


def test_a_header_selector_reads_the_edge_that_writes_it() -> None:
    client = serving(FREE)
    _, body = get(
        app_with(client=client, ip_selector=header_ip_selector("CF-Connecting-IP")),
        {"CF-Connecting-IP": "45.83.91.9"},
    )
    assert body["ip"] == "45.83.91.9"
    assert client.asked == ["45.83.91.9"]


def test_depth_counts_trusted_hops_from_the_right() -> None:
    client = serving(FREE)
    get(
        app_with(client=client, ip_selector=xff_ip_selector(1)),
        {"X-Forwarded-For": f"{PUBLIC_IP}, 70.41.3.18, 150.172.238.178"},
    )
    assert client.asked == ["150.172.238.178"]


def test_a_private_client_address_is_answered_locally_and_never_blocks() -> None:
    client = serving(FREE)
    status, body = get(
        app_with(
            client=client,
            block_condition={"asn": {"type": "hosting"}},
            ip_selector=lambda request: "10.0.0.7",
        )
    )
    assert status == 200, "local development must not lock you out of your own app"
    assert body["is_bogon"] is True
    assert client.asked == []


# The corpus's `bogonWarning`, through a request cycle with a header selector: a visitor can
# write that header, so the warning is said once whatever the address, and names it without its
# zone, which is any text at all.
def test_a_non_public_client_address_is_warned_of_once_and_without_its_zone(
    caplog: pytest.LogCaptureFixture,
) -> None:
    case = MIDDLEWARE["bogonWarning"]
    selector = header_ip_selector("X-Client-IP")
    stub = serving(FREE)
    warnings: list[str] = []
    app = app_with(
        client=stub,
        ip_selector=selector,
        block_condition={"is_hosting": True},
        on_warn=warnings.append,
    )

    with TestClient(app, client=("127.0.0.1", 12345)) as client:
        for ip in case["ips"]:
            body = client.get("/", headers={"X-Client-IP": ip}).json()
            assert body["is_bogon"] is True, ip
        assert len(warnings) == case["warnings"], warnings
        assert stub.asked == []

        client.get("/", headers={"X-Client-IP": PUBLIC_IP})
        assert len(warnings) == case["warnings"] + 1 and "is_hosting" in warnings[-1], warnings

    zoned = app_with(client=serving(FREE), ip_selector=selector)
    with caplog.at_level(logging.WARNING, logger="internetdata"):
        get(zoned, {"X-Client-IP": case["zoned"]["ip"]})
    [line] = [r.getMessage() for r in caplog.records if r.name == "internetdata"]
    assert f"as {case['zoned']['names']}, which is not a public address" in line
    assert "forged" not in line and "\x1b" not in line


def start(**options: Any) -> None:
    """Run the app's lifespan, which is where an option that cannot work stops it."""
    with TestClient(app_with(**options)):
        pass


def test_an_async_on_warn_is_awaited_before_the_endpoint_runs() -> None:
    order: list[str] = []

    async def sink(message: str) -> None:
        await asyncio.sleep(0)
        order.append(message)

    async def endpoint(_request: Request) -> JSONResponse:
        order.append("served")
        return JSONResponse({})

    app = Starlette(routes=[Route("/", endpoint)])
    app.add_middleware(InternetDataMiddleware, client=serving(FREE), on_warn=sink)
    with TestClient(app, client=("127.0.0.1", 12345)) as client:
        assert client.get("/").status_code == 200

    [warning, served] = order
    assert "not a public address" in warning and served == "served"


def test_a_condition_that_constrains_nothing_is_refused_at_startup() -> None:
    with pytest.raises(ValueError, match="constrains nothing"):
        start(block_condition={"is_vpn": False})


@pytest.mark.parametrize(
    ("options", "error", "match"),
    [
        ({"retries": -1}, ValueError, "retries"),
        ({"retries": float("nan")}, ValueError, "retries"),
        ({"retries": "2"}, ValueError, "retries"),
        ({"block_condition": []}, ValueError, "blocks nothing"),
        ({"block_condition": "is_vpn"}, TypeError, "mapping of members"),
        ({"block_conditon": {"is_vpn": True}}, TypeError, "block_conditon"),
    ],
)
def test_a_retry_count_or_condition_that_blocks_nothing_is_refused_at_startup(
    options: dict[str, Any], error: type[Exception], match: str
) -> None:
    """Each built, and then failed open on every request or never blocked anyone."""
    with pytest.raises(error, match=match):
        start(**options)


async def never_awaited(_request: Any) -> None:
    return None


# Neither is awaited: an async ``skip`` answered a coroutine, which is true, so every request
# was skipped, and an async selector resolved no address. Both let a visitor the condition
# names in.
@pytest.mark.parametrize("option", ["skip", "ip_selector"])
def test_an_async_skip_or_selector_is_refused_at_startup(option: str) -> None:
    with pytest.raises(TypeError, match=f"{option} must not be async"):
        start(client=serving(FREE), **{option: never_awaited})


def test_a_skip_that_answers_a_coroutine_skips_nobody() -> None:
    async def check(_request: Any) -> bool:
        return False

    app = app_with(
        client=serving(FREE),
        ip_selector=fixed_ip,
        block_condition=EMBARGO,
        skip=lambda request: check(request),
    )
    assert get(app) == (403, {"error": "access denied"})


@contextmanager
def under_uvicorn(app: Any) -> Iterator[tuple[uvicorn.Server, threading.Thread]]:
    """The app on a free port under uvicorn, in its default lifespan mode."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    try:
        yield server, thread
    finally:
        server.should_exit = True
        thread.join(10)


@pytest.mark.parametrize(
    "options",
    [
        {"block_condition": {"is_vpn": False}},
        {"block_conditon": {"is_vpn": True}},
        {"on_blocked": "refuse"},
        {"skip": never_awaited},
    ],
)
def test_an_option_that_cannot_work_stops_uvicorn_from_starting(
    options: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    with under_uvicorn(app_with(**options)) as (server, thread):
        thread.join(10)
        assert not server.started and not thread.is_alive()
    logged = [record.getMessage() for record in caplog.records]
    assert any(m.startswith(("ValueError: ", "TypeError: ")) for m in logged), logged


# Neither is built on a lifespan call, and a route's middleware never sees one, so keeping the
# error would start a server that answers 500.
def test_a_refused_option_raises_where_a_wrapper_or_a_route_is_built() -> None:
    refused = {"block_condition": {"is_vpn": False}}
    with pytest.raises(ValueError, match="constrains nothing"):
        InternetDataMiddleware(Starlette(), **refused)
    with pytest.raises(ValueError, match="constrains nothing"):
        Route("/", index, middleware=[Middleware(InternetDataMiddleware, **refused)])


def test_a_server_with_no_lifespan_gets_the_refused_option_on_every_request() -> None:
    client = TestClient(app_with(block_condition={"is_vpn": False}))
    for _ in range(2):
        with pytest.raises(ValueError, match="constrains nothing"):
            client.get("/")


def test_a_sync_client_is_refused_by_the_async_middleware() -> None:
    from internetdata import InternetData as SyncClient

    with pytest.raises(TypeError, match="use Core"):
        start(client=SyncClient())


@pytest.mark.parametrize("case", MIDDLEWARE["conditions"], ids=lambda c: c["name"])
def test_corpus_conditions(case: dict[str, Any]) -> None:
    ip = case.get("bogon") or case["body"]["ip"]
    client = serving(case.get("body") or {})
    warnings: list[str] = []
    status, body = get(
        app_with(
            client=client,
            ip_selector=lambda _request, ip=ip: ip,
            block_condition=case["condition"],
            on_warn=warnings.append,
        )
    )
    assert status == (403 if case["expect"]["blocked"] else 200), case["why"]
    if not case["expect"]["blocked"]:
        # A request the middleware never saw is a 200 with no warning too, so a case that
        # expects neither would pass with the middleware removed: assert what it attached.
        assert body["attached"] is True and body["ip"] == ip, case["why"]
        assert client.asked == ([] if case.get("bogon") else [ip]), case["why"]
    reported = [w for w in warnings if "does not include" in w]
    assert len(reported) == (1 if case["expect"]["missing"] else 0), case["why"]
    for member in case["expect"]["missing"]:
        assert member in reported[0], case["why"]


def fastapi_with(guard: dict[str, Any] | None = None, **options: Any) -> FastAPI:
    """A FastAPI app with the middleware, whose ``/guarded`` depends on
    ``block_if(**guard)`` and ``/`` on nothing."""
    app = FastAPI()
    # A default rather than Annotated: under postponed annotations FastAPI resolves an
    # annotation in module globals, where this per-app dependency does not live.
    check = block_if(**(guard or {"condition": EMBARGO}))
    app.add_api_route("/", index)

    @app.get("/guarded")
    async def guarded(found: Any = Depends(check)) -> dict[str, Any]:  # noqa: B008
        return {"attached": found is not None, "ip": found.ip if found else None}

    app.add_middleware(InternetDataMiddleware, **options)
    return app


def fetch(app: Any, url: str) -> tuple[int, dict[str, Any]]:
    with TestClient(app, client=("127.0.0.1", 12345)) as client:
        response = client.get(url)
    return response.status_code, response.json()


def test_block_if_refuses_only_the_endpoint_that_depends_on_it() -> None:
    client = serving(FREE)
    app = fastapi_with(client=client, ip_selector=fixed_ip)
    status, body = fetch(app, "/guarded")
    assert status == 403
    assert body == {"detail": "access denied"}
    status, body = fetch(app, "/")
    assert status == 200, "the middleware itself has no condition, so other endpoints are open"
    assert body["country"] == "AT"
    assert client.asked == [PUBLIC_IP, PUBLIC_IP], (
        "one lookup per request, none by the dependency"
    )

    status, body = fetch(
        fastapi_with(client=serving(ELSEWHERE), ip_selector=fixed_ip), "/guarded"
    )
    assert status == 200
    assert body == {"attached": True, "ip": PUBLIC_IP}, "the dependency hands over the answer"


def test_block_if_takes_its_status_and_detail() -> None:
    guard = {"condition": EMBARGO, "status_code": 451, "detail": "not in your country"}
    status, body = fetch(
        fastapi_with(guard, client=serving(FREE), ip_selector=fixed_ip), "/guarded"
    )
    assert status == 451
    assert body == {"detail": "not in your country"}


def test_block_if_lets_a_skipped_request_through() -> None:
    client = serving(FREE)
    put_to_skip: list[str] = []

    def skip(request: Any) -> bool:
        put_to_skip.append(request.url.path)
        return True

    app = fastapi_with(client=client, ip_selector=fixed_ip, skip=skip)
    status, body = fetch(app, "/guarded")
    assert status == 200
    assert body == {"attached": False, "ip": None}
    assert client.asked == []
    assert put_to_skip == ["/guarded"]


def test_block_if_fails_open_unless_told_to_fail_closed() -> None:
    failing = serving({"error": "boom"}, status=500)
    status, _ = fetch(fastapi_with(client=failing, ip_selector=fixed_ip), "/guarded")
    assert status == 200

    guard = {"condition": EMBARGO, "fail_closed": True}
    status, body = fetch(fastapi_with(guard, client=failing, ip_selector=fixed_ip), "/guarded")
    assert status == 403
    assert body == {"detail": "access denied"}


def test_block_if_without_the_middleware_is_an_error() -> None:
    app = FastAPI()
    check = block_if(EMBARGO)

    @app.get("/guarded")
    async def guarded(found: Any = Depends(check)) -> None:  # noqa: B008
        return None

    with pytest.raises(RuntimeError, match="add InternetDataMiddleware"):
        fetch(app, "/guarded")


def test_block_if_refuses_a_condition_that_constrains_nothing() -> None:
    with pytest.raises(ValueError, match="constrains nothing"):
        block_if({"is_vpn": False})


def test_block_if_warns_once() -> None:
    warnings: list[str] = []
    guard = {"condition": {"location": {"city": "Vienna"}}, "on_warn": warnings.append}
    app = fastapi_with(guard, client=serving(FREE), ip_selector=fixed_ip)
    fetch(app, "/guarded")
    fetch(app, "/guarded")
    assert len(warnings) == 1
    assert warnings[0].startswith("block_if names location.city")


@pytest.mark.parametrize("case", MIDDLEWARE["conditions"], ids=lambda c: c["name"])
def test_corpus_conditions_through_block_if(case: dict[str, Any]) -> None:
    ip = case.get("bogon") or case["body"]["ip"]
    client = serving(case.get("body") or {})
    warnings: list[str] = []
    app = fastapi_with(
        {"condition": case["condition"], "on_warn": warnings.append},
        client=client,
        ip_selector=lambda _request, ip=ip: ip,
    )
    status, body = fetch(app, "/guarded")
    assert status == (403 if case["expect"]["blocked"] else 200), case["why"]
    if not case["expect"]["blocked"]:
        assert body == {"attached": True, "ip": ip}, case["why"]
    reported = [w for w in warnings if "does not include" in w]
    assert len(reported) == (1 if case["expect"]["missing"] else 0), case["why"]
    for member in case["expect"]["missing"]:
        assert member in reported[0], case["why"]


# Built exactly as the README builds it: the key from the environment and nothing else.
# Every other test hands the middleware a client, so none of them could see a core that
# cannot start from a key alone. The test client's loopback peer is a bogon, answered
# with no request.
@pytest.mark.parametrize("key", ["a-key", None])
def test_the_middleware_starts_the_way_the_readme_builds_it(
    monkeypatch: pytest.MonkeyPatch, key: str | None
) -> None:
    if key is None:
        monkeypatch.delenv("INTERNETDATA_API_KEY", raising=False)
    else:
        monkeypatch.setenv("INTERNETDATA_API_KEY", key)
    status, body = get(app_with(api_key=os.environ.get("INTERNETDATA_API_KEY")))

    assert status == 200
    assert body["attached"] is True
    assert body["is_bogon"] is True
    assert body["error"] is None


# The README's own first block, run as written and served a PUBLIC peer with a forged
# X-Forwarded-For: the key must reach the API when it is set and no Authorization go out when it is not, and
# the socket address must be the one looked up. The test above is answered with no
# request, so it passed with the key dropped. httpx's own transport answers for the API's
# host alone, so nothing leaves the machine.
@pytest.mark.parametrize("key", ["a-key", None])
def test_the_readme_middleware_sends_its_key_for_a_public_peer(
    monkeypatch: pytest.MonkeyPatch, key: str | None
) -> None:
    sent: list[tuple[str, str | None]] = []

    async def handle(
        _transport: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        if request.url.host != "api.internetdata.io":
            raise httpx.ConnectError("only the API's host answers here", request=request)
        sent.append((request.url.path, request.headers.get("Authorization")))
        return httpx.Response(200, json={**FREE, "ip": PUBLIC_IP})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    if key is None:
        monkeypatch.delenv("INTERNETDATA_API_KEY", raising=False)
    else:
        monkeypatch.setenv("INTERNETDATA_API_KEY", key)
    [quickstart, *_] = re.findall(r"```python\n(.*?)```", README, re.DOTALL)
    names: dict[str, Any] = {}
    exec(quickstart, names)  # noqa: S102 - our own README
    app = names["app"]
    app.add_api_route("/", index)
    with TestClient(app, client=(PUBLIC_IP, 12345)) as client:
        response = client.get("/", headers={"X-Forwarded-For": "1.1.1.1"})
    status, body = response.status_code, response.json()

    assert status == 200
    assert body["ip"] == PUBLIC_IP, "the socket peer is looked up; the header is a forgery"
    assert body["error"] is None and body["country"] == "AT"
    assert len(sent) == 1 and sent[0][0].endswith(PUBLIC_IP)
    assert sent[0][1] == (f"Bearer {key}" if key else None)


# The bot flag is a paid answer's: the README's middleware with a condition on it, served a PUBLIC
# peer, refuses a crawler's address and lets a person's through with no warning, and warns once
# that a free answer, which lacks the flag, can never match.
@pytest.mark.parametrize("paid", [True, False], ids=["a paid answer", "a free answer"])
def test_a_condition_on_the_bot_flag_refuses_a_bot_from_a_public_peer(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, paid: bool
) -> None:
    bot = ANSWERS["paid-bot"]
    served = (
        {bot["ip"]: bot, PUBLIC_IP: PAID}
        if paid
        else {ip: {**FREE, "ip": ip} for ip in (bot["ip"], PUBLIC_IP)}
    )
    sent: list[str] = []

    async def handle(
        _transport: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        if request.url.host != "api.internetdata.io":
            raise httpx.ConnectError("only the API's host answers here", request=request)
        ip = request.url.path.lstrip("/")
        sent.append(ip)
        return httpx.Response(200, json=served[ip])

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    monkeypatch.setenv("INTERNETDATA_API_KEY", "a-key")
    statuses = []
    for peer in (bot["ip"], PUBLIC_IP):
        app = app_with(
            api_key=os.environ.get("INTERNETDATA_API_KEY"), block_condition={"is_bot": True}
        )
        with TestClient(app, client=(peer, 12345)) as client:
            statuses.append(client.get("/").status_code)

    assert statuses == ([403, 200] if paid else [200, 200])
    assert sent == [bot["ip"], PUBLIC_IP]
    warned = [r for r in caplog.records if "names is_bot" in r.getMessage()]
    assert bool(warned) is not paid, "only an answer without the flag is a plan gap"


GOOGLEBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"


def api_answering(
    monkeypatch: pytest.MonkeyPatch,
    verdicts: dict[str, str] | None,
    *,
    verdict: str = "not_bot",
    vouched: bool = True,
) -> list[str | None]:
    """The API's host, answering every lookup as a match for ``{"is_hosting": True}``, with
    the address's operator ``vouched`` for or not, and, for a sent agent, with the verdict
    ``verdicts`` holds for it, ``verdict`` for any other (None: no verdict, as a free
    answer has). Returns the ``user_agent`` each lookup sent."""
    sent: list[str | None] = []

    async def handle(
        _transport: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        if request.url.host != "api.internetdata.io":
            raise httpx.ConnectError("only the API's host answers here", request=request)
        agent = request.url.params.get("user_agent")
        sent.append(agent)
        body: dict[str, Any] = {**PAID, "ip": request.url.path.lstrip("/"), "is_hosting": True}
        body["bot"] = {**PAID["bot"], "verified": vouched}
        if agent and verdicts is not None:
            served = verdicts.get(agent, verdict)
            body["user_agent"] = {"agent": "Googlebot", "kind": "bot", "verdict": served}
        return httpx.Response(200, json=body)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    monkeypatch.setenv("INTERNETDATA_API_KEY", "a-key")
    return sent


def visit(app: Any, *requests: tuple[str | None, str, str]) -> list[int]:
    """Each (User-Agent, path, peer) through one app, answering each status."""
    statuses: list[int] = []
    for user_agent, url, peer in requests:
        with TestClient(app, client=(peer, 12345)) as client:
            # The test client sends a User-Agent of its own unless told otherwise.
            client.headers.pop("User-Agent", None)
            headers = {} if user_agent is None else {"User-Agent": user_agent}
            statuses.append(client.get(url, headers=headers).status_code)
    return statuses


def readme_app(**options: Any) -> FastAPI:
    """The README's build, plus ``options``, with ``/guarded`` depending on
    ``block_if({"is_hosting": True})``."""
    return fastapi_with(
        {"condition": {"is_hosting": True}},
        api_key=os.environ["INTERNETDATA_API_KEY"],
        **options,
    )


def test_allow_bots_sends_the_requests_own_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = api_answering(monkeypatch, {GOOGLEBOT: "verified"})

    visit(
        readme_app(allow_bots=True),
        (GOOGLEBOT, "/", PUBLIC_IP),
        ("", "/", "45.83.91.2"),
        (None, "/", "45.83.91.3"),
    )

    assert sent == [GOOGLEBOT, None, None], "an empty or absent header sent an agent"


def test_without_allow_bots_no_user_agent_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = api_answering(monkeypatch, {GOOGLEBOT: "verified"})

    statuses = visit(
        readme_app(block_condition={"is_hosting": True}), (GOOGLEBOT, "/", PUBLIC_IP)
    )

    assert sent == [None]
    assert statuses == [403]


@pytest.mark.parametrize(
    ("verdict", "status"), [("verified", 200), ("spoofed", 403), ("not_bot", 403)]
)
@pytest.mark.parametrize("url", ["/", "/guarded"])
def test_a_verified_crawler_passes_a_condition_it_meets_and_no_other_does(
    monkeypatch: pytest.MonkeyPatch, url: str, verdict: str, status: int
) -> None:
    sent = api_answering(monkeypatch, {GOOGLEBOT: verdict})
    options: dict[str, Any] = {"allow_bots": True}
    if url == "/":
        options["block_condition"] = {"is_hosting": True}

    assert visit(readme_app(**options), (GOOGLEBOT, url, PUBLIC_IP)) == [status]
    assert sent == [GOOGLEBOT]


def test_a_condition_naming_the_verdict_refuses_a_forged_crawler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_answering(monkeypatch, {GOOGLEBOT: "spoofed"})
    app = readme_app(allow_bots=True, block_condition={"user_agent": {"verdict": "spoofed"}})

    assert visit(app, (GOOGLEBOT, "/", PUBLIC_IP)) == [403]


def crawler(n: int) -> str:
    return f"Mozilla/5.0 (compatible; Examplebot/{n}.0)"


@pytest.mark.parametrize(("vouched", "fifth"), [(False, 403), (True, 200)])
def test_one_address_is_looked_up_with_at_most_four_crawler_agents(
    monkeypatch: pytest.MonkeyPatch, vouched: bool, fifth: int
) -> None:
    sent = api_answering(monkeypatch, {}, verdict="verified", vouched=vouched)
    app = readme_app(
        client=AsyncInternetData(api_key="a-key", cache=False, retries=0),
        allow_bots=True,
        block_condition={"is_hosting": True},
    )

    statuses = visit(
        app,
        *[(crawler(n), "/", PUBLIC_IP) for n in range(1, 6)],
        (crawler(1), "/", PUBLIC_IP),
        (crawler(5), "/", "45.83.91.2"),
    )

    assert statuses == [200, 200, 200, 200, fifth, 200, 200]
    assert sent == [
        crawler(1),
        crawler(2),
        crawler(3),
        crawler(4),
        None,
        crawler(1),
        crawler(5),
    ]


def test_a_browsers_user_agent_is_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = api_answering(monkeypatch, {}, verdict="verified")
    browser = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/151.0.0.0"

    statuses = visit(
        readme_app(allow_bots=True, block_condition={"is_hosting": True}),
        (browser, "/", PUBLIC_IP),
    )

    assert sent == [None]
    assert statuses == [403]


def test_an_answer_without_a_verdict_warns_once(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = api_answering(monkeypatch, None)
    warnings: list[str] = []
    app = readme_app(allow_bots=True, on_warn=warnings.append)

    visit(app, (GOOGLEBOT, "/", PUBLIC_IP), (GOOGLEBOT, "/", "45.83.91.2"))

    assert sent == [GOOGLEBOT, GOOGLEBOT]
    assert len([w for w in warnings if "user_agent verdict" in w]) == 1, warnings


# A capped answer is a failed lookup to the middleware: the request goes on with nothing
# attached unless it fails closed, and one error naming quota_exceeded is logged.
CAPPED = MIDDLEWARE["capped"]


def test_a_capped_lookup_lets_the_request_through_with_nothing_attached() -> None:
    assert CAPPED["expect"]["attached"] is False and CAPPED["expect"]["failOpen"] == "next"
    client = serving(CAPPED["body"])

    status, body = get(
        app_with(client=client, ip_selector=fixed_ip, block_condition={"is_vpn": True})
    )

    assert status == 200
    assert body["error"] == "CappedAnswerError"
    assert body["country"] is None, "the capped answer is the error's, never attached"
    assert client.asked == [PUBLIC_IP]


def test_a_capped_lookup_is_refused_when_the_middleware_fails_closed() -> None:
    assert CAPPED["expect"]["failClosed"] == "refuse"
    status, _ = get(
        app_with(
            client=serving(CAPPED["body"]),
            ip_selector=fixed_ip,
            block_condition={"is_vpn": True},
            fail_closed=True,
        )
    )
    assert status == 403


def test_a_capped_lookup_logs_one_error_naming_quota_exceeded_however_many_requests(
    caplog: pytest.LogCaptureFixture,
) -> None:
    log = CAPPED["expect"]["log"]
    app = app_with(client=serving(CAPPED["body"]), ip_selector=fixed_ip)

    with (
        caplog.at_level(logging.DEBUG, logger="internetdata"),
        TestClient(app, client=("127.0.0.1", 12345)) as visitor,
    ):
        for _ in range(6):
            assert visitor.get("/").status_code == 200

    logged = [r for r in caplog.records if r.levelno >= getattr(logging, log["level"].upper())]
    assert len(logged) == 1 and log["names"] in logged[0].getMessage()


# A key past its quota is refused with a 429 quota_exceeded and no answer (corpus
# `middleware.quotaSpent`): the same failed lookup as the capped answer above, which the same
# line reports.
SPENT = MIDDLEWARE["quotaSpent"]


def spent() -> AsyncInternetData:
    return serving(SPENT["body"], status=SPENT["status"], headers=SPENT["headers"])


def test_a_spent_quota_lets_the_request_through_with_nothing_attached() -> None:
    assert SPENT["expect"]["failOpen"] == {"passes": True, "attached": False}
    client = spent()

    status, body = get(
        app_with(client=client, ip_selector=fixed_ip, block_condition=SPENT["condition"])
    )

    assert status == 200
    assert body["error"] == "InternetDataError"
    assert body["country"] is None, "no answer is attached"
    assert client.asked == [PUBLIC_IP]


def test_a_spent_quota_is_refused_when_the_adapter_fails_closed() -> None:
    assert SPENT["expect"]["failClosed"]["passes"] is False
    status, _ = get(
        app_with(
            client=spent(),
            ip_selector=fixed_ip,
            block_condition=SPENT["condition"],
            fail_closed=True,
        )
    )
    assert status == 403


def test_a_spent_quota_logs_one_error_naming_quota_exceeded_however_many_requests(
    caplog: pytest.LogCaptureFixture,
) -> None:
    log = SPENT["expect"]["log"]
    app = app_with(client=spent(), ip_selector=fixed_ip)

    with (
        caplog.at_level(logging.DEBUG, logger="internetdata"),
        TestClient(app, client=("127.0.0.1", 12345)) as visitor,
    ):
        for _ in range(6):
            assert visitor.get("/").status_code == 200

    logged = [
        r
        for r in caplog.records
        if r.name == "internetdata" and r.levelno >= getattr(logging, log["level"].upper())
    ]
    assert len(logged) == 1 and log["names"] in logged[0].getMessage()


@pytest.mark.parametrize(
    ("status", "headers"),
    [(500, {}), (401, {}), (403, {}), (400, {}), (429, {"Retry-After": "7"})],
)
def test_a_failure_that_is_not_a_spent_quota_logs_no_quota_line(
    caplog: pytest.LogCaptureFixture, status: int, headers: dict[str, str]
) -> None:
    app = app_with(
        client=serving({"error": "no"}, status=status, headers=headers),
        ip_selector=fixed_ip,
        block_condition={"is_vpn": True},
    )
    with caplog.at_level(logging.DEBUG, logger="internetdata"):
        got, body = get(app)

    assert got == 200 and body["error"] == "InternetDataError"
    assert not [r for r in caplog.records if "quota_exceeded" in r.getMessage()]


# WebSocket handshakes. Starlette's test client reports a close before accept as a disconnect,
# and a response sent in place of the refusal as a denial.
ACCEPTED: list[str] = []


async def socket(websocket: WebSocket) -> None:
    await websocket.accept()
    found = lookup(websocket)
    ACCEPTED.append(websocket.url.path)
    await websocket.send_json({"attached": found is not None, "ip": found and found.ip})
    await websocket.close()


def socket_app(**options: Any) -> Starlette:
    app = Starlette(routes=[Route("/", index), WebSocketRoute("/ws", socket)])
    app.add_middleware(InternetDataMiddleware, **options)
    return app


def shake(app: Any, url: str = "/ws", headers: dict[str, str] | None = None) -> Any:
    """What a handshake gets: the body an accepted socket sends, the close code of a
    refused one, or the status and body of the response sent in its place."""
    with TestClient(app, client=("127.0.0.1", 12345)) as client:
        try:
            with client.websocket_connect(url, headers=headers or {}) as accepted:
                return accepted.receive_json()
        except WebSocketDenialResponse as denial:
            return denial.status_code, denial.content
        except WebSocketDisconnect as refused:
            return refused.code


def test_a_blocked_websocket_is_refused_before_it_is_accepted() -> None:
    ACCEPTED.clear()
    client = serving(FREE)
    assert (
        shake(socket_app(client=client, ip_selector=fixed_ip, block_condition=EMBARGO)) == 1008
    )
    assert ACCEPTED == [], "the endpoint ran"
    assert client.asked == [PUBLIC_IP]


def test_an_allowed_websocket_carries_the_answer() -> None:
    client = serving(ELSEWHERE)
    body = shake(socket_app(client=client, ip_selector=fixed_ip, block_condition=EMBARGO))
    assert body == {"attached": True, "ip": PUBLIC_IP}
    assert client.asked == [PUBLIC_IP]


def test_a_websocket_is_read_for_its_address_like_a_request() -> None:
    client = serving(FREE)
    shake(
        socket_app(client=client, ip_selector=header_ip_selector("CF-Connecting-IP")),
        headers={"CF-Connecting-IP": "45.83.91.9"},
    )
    assert client.asked == ["45.83.91.9"]


def test_skip_reads_a_handshake_as_a_get() -> None:
    client = serving(FREE)
    app = socket_app(
        client=client,
        ip_selector=fixed_ip,
        block_condition=EMBARGO,
        skip=lambda request: request.method == "OPTIONS",
    )
    assert shake(app) == 1008, "a skip reading the method must not break the handshake"

    client = serving(FREE)
    app = socket_app(
        client=client,
        ip_selector=fixed_ip,
        block_condition=EMBARGO,
        skip=lambda request: request.scope["type"] == "websocket",
    )
    assert shake(app) == {"attached": False, "ip": None}
    assert client.asked == []


def test_on_blocked_answers_the_handshake_where_the_server_can() -> None:
    app = socket_app(
        client=serving(FREE),
        ip_selector=fixed_ip,
        block_condition=EMBARGO,
        on_blocked=lambda request, found: JSONResponse(
            {"why": found.result.location.country}, status_code=451
        ),
    )
    assert shake(app) == (451, b'{"why":"AT"}')

    async def streamed(request: Request, found: Any) -> StreamingResponse:
        return StreamingResponse(iter([b"no"]), status_code=451)

    app = socket_app(
        client=serving(FREE), ip_selector=fixed_ip, block_condition=EMBARGO, on_blocked=streamed
    )
    assert shake(app) == (451, b"no")


def test_on_blocked_may_answer_a_handshake_with_a_file(tmp_path: pathlib.Path) -> None:
    page = tmp_path / "blocked.txt"
    page.write_bytes(b"not here")
    app = socket_app(
        client=serving(FREE),
        ip_selector=fixed_ip,
        block_condition=EMBARGO,
        on_blocked=lambda request, found: FileResponse(page, status_code=451),
    )
    assert shake(app) == (451, b"not here")


# A client that hangs up while a streamed answer is under way: a WebSocket then reads a
# disconnect at once, every time, so a response waiting for HTTP's would spin for good.
def test_a_streamed_answer_ends_when_the_client_hangs_up() -> None:
    async def chunks() -> Any:
        for _ in range(3):
            await asyncio.sleep(0.01)
            yield b"no"

    middleware = InternetDataMiddleware(
        Starlette(),
        client=serving(FREE),
        ip_selector=fixed_ip,
        block_condition=EMBARGO,
        on_blocked=lambda request, found: StreamingResponse(chunks(), status_code=451),
    )
    read: list[str] = []
    answered: list[Any] = []

    async def receive() -> dict[str, Any]:
        assert len(read) < 100, "the answer is spinning on the disconnect"
        read.append("websocket.disconnect" if read else "websocket.connect")
        return {"type": read[-1]}

    async def send(message: Any) -> None:
        answered.append(message)

    scope = {
        "type": "websocket",
        "path": "/ws",
        "headers": [],
        "query_string": b"",
        "extensions": {"websocket.http.response": {}},
    }
    asyncio.run(middleware(scope, receive, send))
    assert len(read) <= 2
    assert answered[0]["type"] == "websocket.http.response.start"
    assert answered[0]["status"] == 451


def test_without_that_extension_a_blocked_handshake_is_closed() -> None:
    called: list[str] = []

    def on_blocked(request: Request, found: Any) -> JSONResponse:
        called.append(found.ip)
        return JSONResponse({}, status_code=451)

    async def never(scope: Any, receive: Any, send: Any) -> None:
        raise AssertionError("the app ran for a blocked handshake")

    middleware = InternetDataMiddleware(
        never,
        client=serving(FREE),
        ip_selector=fixed_ip,
        block_condition=EMBARGO,
        on_blocked=on_blocked,
    )
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "websocket.connect"}

    async def send(message: Any) -> None:
        sent.append(message)

    scope = {"type": "websocket", "path": "/ws", "headers": [], "query_string": b""}
    asyncio.run(middleware(scope, receive, send))
    assert sent == [{"type": "websocket.close", "code": 1008}]
    assert called == []


def test_a_real_uvicorn_answers_a_blocked_handshake_403() -> None:
    client = serving(FREE)
    app = socket_app(client=client, ip_selector=fixed_ip, block_condition=EMBARGO)
    with under_uvicorn(app) as (server, _):
        port = server.servers[0].sockets[0].getsockname()[1]
        with pytest.raises(InvalidStatus) as refused:
            dial(f"ws://127.0.0.1:{port}/ws")
    assert refused.value.response.status_code == 403
    assert client.asked == [PUBLIC_IP]


def routed(client: AsyncInternetData, **options: Any) -> FastAPI:
    """A router holding an HTTP and a WebSocket route, both behind one ``block_if``."""
    app = FastAPI()
    router = APIRouter(dependencies=[Depends(block_if(EMBARGO))])
    router.add_api_route("/checkout", index)

    @router.websocket("/live")
    async def live(websocket: WebSocket) -> None:
        await socket(websocket)

    app.include_router(router)
    app.add_middleware(InternetDataMiddleware, client=client, ip_selector=fixed_ip, **options)
    return app


def test_block_if_covers_a_router_with_a_websocket_route() -> None:
    ACCEPTED.clear()
    app = routed(serving(FREE))
    assert shake(app, "/live") == 1008
    assert ACCEPTED == []
    status, body = fetch(app, "/checkout")
    assert (status, body) == (403, {"detail": "access denied"})

    app = routed(serving(ELSEWHERE))
    assert shake(app, "/live") == {"attached": True, "ip": PUBLIC_IP}
    status, _ = fetch(app, "/checkout")
    assert status == 200

    assert shake(routed(serving(FREE), skip=lambda request: True), "/live") == {
        "attached": False,
        "ip": None,
    }


# A failed lookup is logged by the core, at most once a minute, and the request passes or not by
# ``fail_closed``. Three requests each, so a line logged every time shows.
FAILED = MIDDLEWARE["failedLookups"]


@pytest.mark.parametrize("fail_closed", [False, True], ids=["failOpen", "failClosed"])
@pytest.mark.parametrize("case", FAILED["cases"], ids=lambda c: c["name"])
def test_corpus_failed_lookups(
    case: dict[str, Any], fail_closed: bool, caplog: pytest.LogCaptureFixture
) -> None:
    client = serving(case["body"], status=case["status"], headers=case["headers"])
    app = app_with(
        client=client,
        ip_selector=fixed_ip,
        block_condition=FAILED["condition"],
        fail_closed=fail_closed,
    )
    with (
        caplog.at_level(logging.DEBUG, logger="internetdata"),
        TestClient(app, client=("127.0.0.1", 12345)) as visitor,
    ):
        responses = [visitor.get("/") for _ in range(3)]

    expect = FAILED["expect"]["failClosed" if fail_closed else "failOpen"]
    for response in responses:
        assert response.status_code == (200 if expect["passes"] else 403)
        if expect["passes"]:
            body = response.json()
            assert body["country"] is None and body["error"], "nothing may be attached"
    told = [r for r in caplog.records if "a lookup raised" in r.getMessage()]
    if case["log"] is None:
        assert told == []
        return
    [line] = told
    message = line.getMessage()
    assert (
        line.levelno == {"error": logging.ERROR, "warn": logging.WARNING}[case["log"]["level"]]
    )
    assert f"a lookup raised {case['log']['names']}" in message
    assert f"was {'refused' if fail_closed else 'let through'}" in message
    assert PUBLIC_IP not in message
    assert not any(str(value) in message for value in case["body"].values())


@pytest.mark.parametrize("key", MIDDLEWARE["noKey"]["keys"], ids=repr)
def test_corpus_no_key(
    key: str | None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("INTERNETDATA_API_KEY", raising=False)
    case = MIDDLEWARE["noKey"]
    app = app_with(api_key=key)
    with caplog.at_level(logging.WARNING, logger="internetdata"):
        for _ in range(2):
            _, body = get(app)
            assert body["attached"] is True
    told = [r for r in caplog.records if case["names"] in r.getMessage()]
    assert len(told) == case["warnings"], [r.getMessage() for r in caplog.records]


def test_a_client_of_the_callers_is_warned_of_no_key_by_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="internetdata"):
        _, body = get(app_with(client=serving(FREE)))
    assert body["attached"] is True
    assert not [r for r in caplog.records if MIDDLEWARE["noKey"]["names"] in r.getMessage()]


# The agent travels in the lookup's URL, so it is cut to what the API reads. An ASGI server hands
# over a header's bytes as latin-1, so what is cut is the agent as the app reads it.
@pytest.mark.parametrize("agent", MIDDLEWARE["longAgent"]["agents"], ids=["quotes", "euros"])
def test_corpus_long_agent(agent: dict[str, Any]) -> None:
    case = MIDDLEWARE["longAgent"]
    sent: list[str | None] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.params.get("user_agent"))
        return httpx.Response(200, json={**FREE, "ip": case["ip"], "is_vpn": True})

    client = AsyncInternetData(cache=False, retries=0, transport=httpx.MockTransport(handle))
    app = app_with(
        client=client,
        ip_selector=lambda request: case["ip"],
        block_condition=case["condition"],
        allow_bots=True,
    )
    raw = (agent["prefix"] + agent["repeat"] * agent["times"]).encode()
    with TestClient(app, client=("127.0.0.1", 12345)) as visitor:
        response = visitor.get("/", headers={"User-Agent": raw})

    seen = raw.decode("latin-1")
    expected = seen.encode()[:1024].decode(errors="ignore")
    assert response.status_code == (403 if case["expect"]["blocked"] else 200)
    assert len(sent) == case["expect"]["requests"]
    assert sent == [expected]
    if seen == raw.decode():
        assert len(expected.encode()) == agent["sentBytes"]


# An on_blocked that only logs, or forgets its return, leaves the default refusal standing.
@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
def test_an_on_blocked_that_returns_nothing_still_refuses(asynchronous: bool) -> None:
    seen: list[str | None] = []

    def note(request: Request, found: Any) -> Any:
        seen.append(found.ip)

    async def note_async(request: Request, found: Any) -> Any:
        seen.append(found.ip)

    options: dict[str, Any] = {
        "client": serving(FREE),
        "ip_selector": fixed_ip,
        "block_condition": EMBARGO,
        "on_blocked": note_async if asynchronous else note,
    }
    assert get(app_with(**options)) == (403, {"error": "access denied"})

    ACCEPTED.clear()
    assert shake(socket_app(**options)) == (403, b'{"error":"access denied"}')
    with under_uvicorn(socket_app(**options)) as (server, _):
        port = server.servers[0].sockets[0].getsockname()[1]
        with pytest.raises(InvalidStatus) as refused:
            dial(f"ws://127.0.0.1:{port}/ws")
    assert refused.value.response.status_code == 403
    assert ACCEPTED == [], "the endpoint ran"
    assert seen == [PUBLIC_IP] * 3, "on_blocked was still asked"


# A Starlette response can be called, as an ASGI app, but not with a request and its answer.
@pytest.mark.parametrize(
    "on_blocked",
    ["refuse", True, JSONResponse({}, status_code=403)],
    ids=["a-string", "True", "a-response"],
)
def test_an_on_blocked_that_cannot_be_called_is_refused_where_it_is_built(
    on_blocked: Any,
) -> None:
    with pytest.raises(TypeError, match="on_blocked must be callable"):
        InternetDataMiddleware(Starlette(), on_blocked=on_blocked)
    with pytest.raises(TypeError, match="on_blocked must be callable"):
        start(on_blocked=on_blocked)


@pytest.mark.parametrize("unset", [None, False, ""])
def test_an_unset_on_blocked_leaves_the_403(unset: Any) -> None:
    app = app_with(
        client=serving(FREE), ip_selector=fixed_ip, block_condition=EMBARGO, on_blocked=unset
    )
    assert get(app) == (403, {"error": "access denied"})


@pytest.mark.parametrize("case", MIDDLEWARE["invalidConditions"], ids=lambda c: c["name"])
def test_corpus_a_condition_that_constrains_nothing_is_refused(case: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="constrains nothing"):
        start(block_condition=case["condition"])
    with pytest.raises(ValueError, match="constrains nothing"):
        block_if(case["condition"])


FORWARDED = MIDDLEWARE["forwardedPort"]


# Some proxies write a visitor's address with its port. uvicorn before 0.45, reading it from
# the header of a proxy it trusts, hands it on as request.client.host.
@pytest.mark.parametrize("through", ["xff", "default"])
@pytest.mark.parametrize("case", FORWARDED["cases"], ids=lambda c: c["name"])
def test_an_address_that_arrives_with_its_port_is_refused(
    case: dict[str, str], through: str
) -> None:
    served = serving(PAID)
    handed: list[str | None] = []
    options: dict[str, Any] = {
        "client": served,
        "block_condition": FORWARDED["condition"],
        "on_blocked": lambda request, found: handed.append(found.ip),
    }
    peer, headers = "127.0.0.1", {}
    if through == "xff":
        options["ip_selector"] = xff_ip_selector()
        headers["X-Forwarded-For"] = case["address"]
    else:
        peer = case["address"]

    with TestClient(app_with(**options), client=(peer, 12345)) as client:
        response = client.get("/", headers=headers)

    assert response.status_code == 403
    assert served.asked == [case["asked"]]  # type: ignore[attr-defined]
    assert handed == [case["asked"]]


README = (pathlib.Path(__file__).parent.parent / "README.md").read_text()


def test_the_readmes_registration_line_passes_a_type_check(tmp_path: pathlib.Path) -> None:
    [first, *_] = [
        block
        for block in re.findall(r"```python\n(.*?)```", README, re.DOTALL)
        if "app.add_middleware(" in block
    ]
    consumer = tmp_path / "consumer.py"
    consumer.write_text(
        f"{first}from starlette.middleware import Middleware\n\n"
        'Middleware(InternetDataMiddleware, api_key="k", block_condition={"is_vpn": True})\n'
    )

    out, err, status = mypy.api.run(
        ["--strict", "--cache-dir", str(tmp_path / "cache"), str(consumer)]
    )

    assert status == 0, out + err


# The core takes these, so the type checker has to as well: an ``ipaddress`` address from a
# selector, and an ``on_warn`` answering something.
def test_a_hook_the_core_takes_passes_a_type_check(
    tmp_path: pathlib.Path,
) -> None:
    consumer = tmp_path / "consumer.py"
    consumer.write_text(
        "import sys\n"
        "from ipaddress import IPv4Address\n\n"
        "from internetdata_fastapi import InternetDataMiddleware\n"
        "from starlette.applications import Starlette\n"
        "from starlette.requests import Request\n\n\n"
        "def selector(request: Request) -> IPv4Address:\n"
        '    return IPv4Address("45.83.91.1")\n\n\n'
        "Starlette().add_middleware(\n"
        "    InternetDataMiddleware, ip_selector=selector, on_warn=sys.stderr.write\n"
        ")\n"
    )

    out, err, status = mypy.api.run(
        ["--strict", "--cache-dir", str(tmp_path / "cache"), str(consumer)]
    )

    assert status == 0, out + err


def crawler_answers(
    verdict: str, bot: dict[str, Any] | None, sent: list[str | None]
) -> AsyncInternetData:
    """Answers carrying ``bot`` where the plan has it, and ``verdict`` for a sent agent,
    recording the agent each lookup sent in ``sent``."""

    async def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.params.get("user_agent"))
        body: dict[str, Any] = {**FREE, "ip": request.url.path.lstrip("/")}
        if bot is not None:
            body["bot"] = bot
        if "user_agent" in request.url.params:
            body["user_agent"] = {"agent": "Googlebot", "kind": "bot", "verdict": verdict}
        return httpx.Response(200, json=body)

    return AsyncInternetData(cache=False, retries=0, transport=httpx.MockTransport(handle))


@pytest.mark.parametrize(
    ("verdict", "bot", "status"),
    [
        ("spoofed", {}, 403),
        ("verified", {**PAID["bot"], "verified": True}, 200),
        ("verified", None, 200),
    ],
    ids=["a-forged-crawler", "a-real-one", "a-plan-without-bot"],
)
def test_the_readmes_check_refuses_a_forged_crawler_past_the_fourth_agent(
    verdict: str, bot: dict[str, Any] | None, status: int
) -> None:
    [block] = [
        code
        for code in re.findall(r"```python\n(.*?)```", README, re.DOTALL)
        if "def refuse_unchecked_crawlers" in code
    ]
    names: dict[str, Any] = {}
    exec(block, names)  # noqa: S102 - our own README
    sent: list[str | None] = []
    app = FastAPI(dependencies=[Depends(names["refuse_unchecked_crawlers"])])
    app.add_middleware(
        InternetDataMiddleware,
        client=crawler_answers(verdict, bot, sent),
        allow_bots=True,
        ip_selector=header_ip_selector("X-Test-IP"),
        block_condition={"user_agent": {"verdict": "spoofed"}},
    )
    app.get("/")(lambda: {"served": True})

    with TestClient(app) as client:

        def visit(agent: str, peer: str = PUBLIC_IP) -> int:
            return client.get("/", headers={"User-Agent": agent, "X-Test-IP": peer}).status_code

        assert [visit(f"Examplebot/{n}.0") for n in range(6)] == [status] * 6
        assert visit("Mozilla/5.0") == 200, "a browser claims no crawler"
        assert visit("Examplebot/1.0", "127.0.0.1") == 200, "a private address is local"
    assert sent == [*[f"Examplebot/{n}.0" for n in range(4)], None, None, None]
