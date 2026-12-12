"""A transport of ``sse_lib`` for the tests of the lite UI.

``sse_lib`` sends its calls with ``requests``, and the mock backend of these
tests is a FastAPI application, so :class:`ASGIBridge` hands every call to it
through ``httpx`` on an event loop of its own.  Everything above the transport
- the URL of an endpoint, the ``{status, body}`` envelope, the two channels of
an error, ``lang``, the token and the models - is the library's, which is what
the contract tests are meant to check.
"""

from __future__ import annotations

import asyncio
from typing import Any, Mapping, Optional

import httpx
from sse_lib.transport import Transport
from sse_lib.exceptions import SSETransportError

from app.core.config import Settings

HOST = "http://backend"


class ASGIBridge(Transport):
    """Sends the calls of ``sse_lib`` to an ASGI application instead of a socket."""

    def __init__(self, app: Any, settings: Settings, *, host: str = HOST) -> None:
        super().__init__(
            host,
            api_prefix=settings.api_prefix,
            timeout=settings.timeout_answer,
            verify=settings.verify_tls,
            max_retries=0,
            endpoints=settings.endpoints,
        )
        self._app = app

    def request(
        self,
        method: str,
        endpoint: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        json_body: Any = None,
        data: Any = None,
        files: Any = None,
        headers: Optional[Mapping[str, str]] = None,
        unwrap: bool = True,
    ) -> Any:
        url = self.url_for(endpoint)
        sent: dict[str, Any] = {
            "params": {k: v for k, v in (params or {}).items() if v is not None},
            # `Transport.request` is what puts the token in the header, and
            # this method replaced it
            "headers": self._build_headers(headers),
        }
        if json_body is not None:
            sent["json"] = json_body
        if data is not None:
            sent["data"] = data
        if files is not None:
            sent["files"] = files
        response = BridgeResponse(asyncio.run(self._send(method, url, **sent)))
        return self._handle_response(method, url, endpoint, response, unwrap)

    async def _send(self, method: str, url: str, **kwargs: Any):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self._app)
        ) as client:
            return await client.request(method, url, **kwargs)


class BridgeResponse:
    """The little part of a ``requests`` response which ``Transport`` reads."""

    def __init__(self, response: httpx.Response) -> None:
        self.status_code = response.status_code
        self.text = response.text
        self.reason = getattr(response, "reason", "") or ""
        self._response = response

    def json(self) -> Any:
        return self._response.json()


class OfflineTransport(Transport):
    """An engine which does not answer at all: every call is refused."""

    def request(self, method: str, endpoint: str, **kwargs: Any) -> Any:
        raise SSETransportError(
            f"Cannot reach the SSE API at {self.url_for(endpoint)}"
        )
