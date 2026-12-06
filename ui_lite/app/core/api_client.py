"""Client for the semantic-search-engine backend API.

All calls go out from the frontend server: the backend has no CORS, and the
token stays on the server side.

What the backend expects - the ``{status, body}`` envelope, the two channels
of a refusal (an HTTP status and ``{"status": false, "errors": [...]}``), the
``lang`` of every call, the token and the payload of each of its endpoints -
is the contract of `sse_lib`, the client which lives next to the engine
(``../semantic-search-engine/sse_lib``) and answers with dataclasses.  So this
module composes it instead of carrying a second copy of it: the calls are the
methods of an ``SSEClient``, the endpoint names are those of
``sse_lib.endpoints`` and a deployment may point one of them somewhere else
through the ``ep`` section of the configuration (``endpoint_paths``).

``sse_lib`` sends its calls with ``requests`` and the routes of this UI are
``async``, so every call runs in a worker thread
(``anyio.to_thread.run_sync``) - the pool Starlette runs a synchronous route
in.  A client of ``sse_lib`` carries the language it sends with every call and
the token it authenticates with, so one is kept per token, language and
timeout; the language of the interface changes per request, so it is part of
the key.

A refusal comes back as :class:`ApiError` with the kind the interface shows an
employee (session, no access, timeout, unavailable), mapped from the exception
of ``sse_lib`` - ``SSEAuthenticationError`` for a 401/403,
``SSEAPIError`` for an answer which reports ``errors[]``,
``SSETransportError`` for an engine which did not answer.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Sequence

import requests
from anyio.to_thread import run_sync
from sse_lib import SSEClient, endpoints
from sse_lib.exceptions import (
    SSEAPIError,
    SSEAuthenticationError,
    SSEError,
    SSEHTTPError,
    SSETransportError,
)
from sse_lib.models import (
    Chat,
    ChatHistory,
    ChatReply,
    Collection,
    DocumentPreview,
    DocumentRef,
)
from sse_lib.transport import Transport

from app.core.config import Settings

log = logging.getLogger("ui.api")

# How long the "service unavailable" banner waits for the engine before it
# gives up: a probe, not a call a person waits for.
PROBE_TIMEOUT = 5.0


class ApiError(Exception):
    """Backend call error.

    kind: auth | forbidden | timeout | unavailable | not_found | backend
    """

    def __init__(
        self, kind: str, status: int = 0, code: str = "", message: str = ""
    ) -> None:
        super().__init__(f"{kind} {status} {code} {message}".strip())
        self.kind = kind
        self.status = status
        self.code = code
        self.message = message


def api_error(exc: BaseException) -> ApiError:
    """The error of the interface a refusal of ``sse_lib`` becomes.

    The message a person reads is the first of the ``errors[]`` of the engine,
    which it answers in the language of the caller; ``str()`` of the exception
    only adds the endpoint.
    """
    message = str(exc)
    code = ""
    if isinstance(exc, SSEAPIError) and exc.errors:
        first = exc.errors[0]
        code = str(first.get("error_code") or first.get("code") or "")
        message = str(first.get("message") or first.get("msg") or message)

    if isinstance(exc, SSEAuthenticationError):
        status = exc.status_code or 401
        kind = "forbidden" if status == 403 else "auth"
    elif isinstance(exc, SSEHTTPError):
        status = exc.status_code or 502
        kind = (
            "not_found"
            if status == 404
            else ("unavailable" if status in (502, 503, 504) else "backend")
        )
    elif isinstance(exc, SSETransportError):
        # A timeout is a refusal of its own: the engine is up, it is slow.
        kind = (
            "timeout"
            if isinstance(exc.__cause__, requests.exceptions.Timeout)
            else "unavailable"
        )
        status = 0
    else:
        kind = "backend"
        status = int(getattr(exc, "status_code", 0) or 0)

    if not message:
        message = str(exc)
    log.warning("API call refused (%s): %s", kind, message)
    return ApiError(kind, status, code, message)


class ApiClient:
    """The engine as this UI calls it: ``sse_lib``, awaited.

    Every method takes the token of the caller and the language of the
    messages, and answers with the models of ``sse_lib``; the routes shape them
    for the browser.  A method which needs no token - a login, a probe - builds
    a client of its own and closes it, so nothing keeps a session it no longer
    needs.
    """

    def __init__(
        self, settings: Settings, transport: Transport | None = None
    ) -> None:
        self.settings = settings
        self._transport = transport
        self._clients: dict[tuple[str, str, float], SSEClient] = {}
        self._lock = threading.Lock()

    async def close(self) -> None:
        """Release the sessions of the clients which were built here."""
        with self._lock:
            clients = list(self._clients.values())
            self._clients.clear()
        for client in clients:
            client.close()

    # --- the client of a token, a language and a timeout --------------------
    def _build(self, token: str | None, language: str, seconds: float) -> SSEClient:
        """A client which holds ``token``, speaks ``language``, waits ``seconds``.

        The paths of the endpoints come from the configuration, so a deployment
        can point one of them somewhere else; the endpoints the configuration
        does not name keep their default under the prefix of the API.
        """
        return SSEClient(
            self.settings.api_host,
            api_prefix=self.settings.api_prefix,
            token=token or None,
            language=language,
            verify=self.settings.verify_tls,
            timeout=seconds,
            endpoint_paths=self.settings.endpoints,
            transport=self._transport,
        )

    def _client(
        self,
        token: str | None,
        lang: str | None = None,
        *,
        timeout: float | None = None,
    ) -> SSEClient:
        """The client which holds ``token`` and speaks ``lang``, from the cache."""
        seconds = float(timeout or self.settings.timeout_default)
        language = str(lang or self.settings.default_language)
        key = (str(token or ""), language, seconds)
        with self._lock:
            client = self._clients.get(key)
            if client is None:
                client = self._build(token, language, seconds)
                self._clients[key] = client
            return client

    async def _run(
        self,
        token: str | None,
        lang: str | None,
        call: Callable[[SSEClient], Any],
        *,
        timeout: float | None = None,
    ) -> Any:
        """One call of ``sse_lib``, in a worker thread, as an error of the UI."""
        client = self._client(token, lang, timeout=timeout)
        try:
            return await run_sync(call, client)
        except SSEError as exc:
            raise api_error(exc) from exc

    async def _anonymous(
        self, call: Callable[[SSEClient], Any], lang: str | None
    ) -> Any:
        """A call which needs no token, on a client which is closed after it.

        A login answers outside the envelope and its caller needs more than
        ``SSEClient.login`` returns, so the answer is read as it comes.  The
        client is built here and not taken from the cache, because the one this
        method closes would otherwise go on answering the next caller.
        """
        language = str(lang or self.settings.default_language)
        client = self._build(None, language, self.settings.timeout_default)
        try:
            return await run_sync(call, client)
        except SSEError as exc:
            raise api_error(exc) from exc
        finally:
            client.close()

    # --- authentication ------------------------------------------------------
    async def login(self, username: str, password: str, lang: str) -> dict:
        """``POST login`` with a user and a password; the answer keeps its token."""
        return (
            await self._anonymous(
                lambda client: client.post(
                    endpoints.LOGIN, {"username": username, "password": password}
                ),
                lang,
            )
            or {}
        )

    async def login_url(self, lang: str) -> str:
        """The address of the identity provider (``POST login_url``)."""
        return await self._anonymous(lambda client: client.login_url(), lang)

    async def login_with_code(
        self, code: str, state: str, session_state: str | None, lang: str
    ) -> tuple[str, str | None]:
        """Exchange an SSO ``code`` for a token (``POST login``)."""

        def exchange(client: SSEClient) -> tuple[str, str | None]:
            token = client.login_with_code(code, state, session_state or None)
            return token, client.refresh_token

        return await self._anonymous(exchange, lang)

    async def refresh(self, refresh_token: str, lang: str) -> tuple[str, str | None]:
        """A new token for a session whose token expired (``POST refresh_token``)."""

        def rotate(client: SSEClient) -> tuple[str, str | None]:
            token = client.refresh_access_token(refresh_token)
            return token, client.refresh_token

        return await self._anonymous(rotate, lang)

    async def logout(self, token: str, lang: str) -> None:
        """Invalidate the token server side (``POST logout``)."""
        await self._run(token, lang, lambda client: client.logout())

    # --- knowledge bases and documents ---------------------------------------
    async def collections(self, token: str, lang: str) -> list[Collection]:
        """The knowledge bases the caller sees (``GET collections``)."""
        return await self._run(token, lang, lambda client: client.list_collections())

    async def documents(
        self, token: str, lang: str, collection: str
    ) -> list[DocumentRef]:
        """The documents of a collection with their identifiers."""
        return await self._run(
            token, lang, lambda client: client.list_document_details(collection)
        )

    async def document_content(
        self,
        token: str,
        lang: str,
        collection: str,
        document: str,
        *,
        document_id: int | None = None,
        from_page: int = 1,
        max_pages: int | None = None,
    ) -> DocumentPreview:
        """The text of one document, page by page (``GET document_content``)."""
        target: str | int = document_id if document_id is not None else document
        return await self._run(
            token,
            lang,
            lambda client: client.document_content(
                collection, target, from_page=from_page, max_pages=max_pages
            ),
        )

    async def generative_models(self, token: str, lang: str) -> dict:
        """The models which can answer (``GET generative_models``)."""
        return await self._run(
            token, lang, lambda client: client.list_generative_models()
        )

    # --- chat ----------------------------------------------------------------
    async def new_chat(
        self,
        token: str,
        lang: str,
        *,
        collection_names: Sequence[str],
        multi_collection_mode: str | None,
        options: dict,
        search_options: dict,
    ) -> Chat:
        """Open a chat with its collection set (``POST new_chat``).

        An empty selection sends no scope at all, so the chat is bound to the
        collections of the caller.
        """
        return await self._run(
            token,
            lang,
            lambda client: client.new_chat(
                collection_names=collection_names or None,
                multi_collection_mode=multi_collection_mode,
                options=options,
                search_options=search_options,
            ),
        )

    async def send_message(
        self,
        token: str,
        lang: str,
        chat_id: int,
        message: str,
        *,
        collection_names: Sequence[str],
        multi_collection_mode: str | None,
        options: dict,
        search_options: dict,
        system_prompt: str,
        timeout: float | None = None,
    ) -> ChatReply:
        """One question and its answer (``POST add_user_message``).

        An empty selection is not a scope of its own: the message runs in the
        collections the chat was created with, which is what a follow-up
        question of a history whose scope is unknown asks for.
        """
        return await self._run(
            token,
            lang,
            lambda client: client.send_chat_message(
                chat_id,
                message,
                options,
                collection_names=collection_names or None,
                multi_collection_mode=multi_collection_mode,
                search_options=search_options,
                system_prompt=system_prompt,
            ),
            timeout=timeout,
        )

    async def chats(self, token: str, lang: str) -> list[ChatHistory]:
        """The chats of the caller (``GET chats``)."""
        return await self._run(token, lang, lambda client: client.list_chats())

    async def rate(
        self, token: str, lang: str, answer_id: int, value: int, comment: str | None
    ) -> None:
        """Rate an answer (``POST rate_generative_answer``, a scale of 0-1)."""
        await self._run(
            token,
            lang,
            lambda client: client.rate_answer(answer_id, value, 1, comment),
        )

    # --- service -------------------------------------------------------------
    async def health(self, lang: str) -> bool:
        """Whether the engine and its dependencies are up (``GET healthz``)."""
        # `health()` rather than `is_healthy()`: an engine which does not answer
        # is the case the banner of the interface shows, so it has to be an
        # error and not a `False`.
        body = await self._run(
            None, lang, lambda client: client.health(), timeout=PROBE_TIMEOUT
        )
        return bool((body or {}).get("healthy", True))
