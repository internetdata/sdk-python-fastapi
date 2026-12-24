"""Starlette before 0.44 gives its test client a fixed peer, ``testclient``, which is no
address. This adds the ``client`` argument later releases have, so the suite runs on the
oldest Starlette the package supports too."""

from __future__ import annotations

import inspect
from typing import Any

from starlette import testclient

if "client" not in inspect.signature(testclient.TestClient.__init__).parameters:

    class _TestClient(testclient.TestClient):
        def __init__(
            self, app: Any, *args: Any, client: Any = ("testclient", 50000), **kwargs: Any
        ) -> None:
            async def from_peer(scope: Any, receive: Any, send: Any) -> None:
                if scope["type"] in ("http", "websocket"):
                    scope["client"] = client
                await app(scope, receive, send)

            super().__init__(from_peer, *args, **kwargs)

    testclient.TestClient = _TestClient  # type: ignore[misc]
