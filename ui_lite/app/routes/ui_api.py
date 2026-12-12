"""Proxy layer for the browser interface (`/ui-api/*`).

Routes call RadLab backend endpoints with the session token, through
:mod:`app.core.api_client`, which is ``sse_lib`` awaited.
The route → endpoint map is in the README (the "Endpoint map" section).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sse_lib.models import ChatHistory, Collection

from app.core.answers import (
    build_rag_answer,
    filetype,
    rag_query_options,
    render_plain,
    stem,
)
from app.core.api_client import ApiError
from app.routes.common import lang_of

router = APIRouter(prefix="/ui-api")

STATUS = {
    "auth": 401,
    "forbidden": 403,
    "not_found": 404,
    "timeout": 504,
    "unavailable": 503,
    "backend": 502,
}


def _error(exc: ApiError) -> JSONResponse:
    return JSONResponse(
        {"error": exc.kind, "code": exc.code, "message": exc.message},
        status_code=STATUS.get(exc.kind, 502),
    )


async def backend(request: Request, method: str, *args: Any, **kwargs: Any) -> Any:
    """One call of the engine with the session token of the caller.

    ``method`` is a method of :class:`~app.core.api_client.ApiClient`: the
    token of the caller and the language of the messages come first, and the
    answer is a model of ``sse_lib``.  In SSO mode one token-refresh attempt
    follows a 401.
    """
    token = request.session.get("token")
    if not token:
        raise ApiError("auth", 401)
    api = request.app.state.api
    lang = lang_of(request)
    try:
        return await getattr(api, method)(token, lang, *args, **kwargs)
    except ApiError as exc:
        refresh = request.session.get("refresh_token")
        if exc.kind != "auth" or not refresh:
            raise
        try:
            token, refresh = await api.refresh(refresh, lang)
        except ApiError:
            request.session.pop("token", None)
            raise exc from None
        request.session["token"] = token
        if refresh:
            request.session["refresh_token"] = refresh
        return await getattr(api, method)(token, lang, *args, **kwargs)


def _sid(request: Request) -> str:
    return request.session.get("sid") or ""


# ---------- Knowledge bases and documents ----------


@router.get("/collections")
async def collections(request: Request):
    """GET collections → knowledge base cards (call name, display name, description, document count)."""
    try:
        found = await backend(request, "collections")
    except ApiError as exc:
        return _error(exc)
    return {"collections": [collection_card(c) for c in found if c.name]}


def collection_card(collection: Collection) -> dict[str, Any]:
    """One knowledge base as the browser shows it."""
    return {
        "name": collection.name,
        "display_name": collection.display_name or collection.name,
        "description": collection.description or "",
        "document_count": collection.document_count,
        "active_document_count": (
            collection.active_document_count
            if collection.active_document_count is not None
            else collection.document_count
        ),
    }


@router.get("/documents")
async def documents(request: Request, collection: str):
    """GET documents?collection_name → documents enabled for search (the Documents panel)."""
    try:
        found = await backend(request, "documents", collection)
    except ApiError as exc:
        return _error(exc)
    raw_docs = [d for d in found if d.name and d.use_in_search is not False]
    raw_docs.sort(
        key=lambda d: (
            str(d.name).lower(),
            str(d.raw.get("relative_path") or "").lower(),
            str(d.raw.get("category") or "").lower(),
            d.id or 0,
        )
    )
    items: list[dict[str, Any]] = []
    for d in raw_docs:
        n = str(d.name)
        item: dict[str, Any] = {
            "name": n,
            "stem": stem(n),
            "filetype": filetype(n),
        }
        if d.id is not None:
            item["id"] = d.id
        rel_path = str(d.raw.get("relative_path") or "").strip()
        if rel_path and rel_path != "/" and rel_path != n and rel_path != f"/{n}":
            item["relative_path"] = rel_path
        cat = str(d.raw.get("category") or "").strip()
        if cat:
            item["category"] = cat
        items.append(item)
    return {"documents": items}


@router.get("/document")
async def document(
    request: Request,
    collection: str,
    name: str,
    from_page: int = 1,
    document_id: int | None = None,
):
    """GET document_content → document text pages starting from the given page."""
    s = request.app.state.settings
    window: dict[str, Any] = {
        "from_page": max(1, from_page),
        "max_pages": s.preview_pages,
    }
    if document_id is not None:
        window["document_id"] = document_id
    try:
        preview = await backend(
            request, "document_content", collection, name, **window
        )
    except ApiError as exc:
        return _error(exc)
    return {
        "name": preview.document_name or name,
        "pages": [
            {"page": page.page, "content": page.content or ""}
            for page in preview.pages
        ],
        "total_pages": preview.total_pages,
        "next_page": preview.next_page,
        "truncated": bool(preview.truncated),
    }


# ---------- Chat ----------


CollectionMode = Literal["global_limit", "per_collection"]
NUMBERED_CITATIONS = (
    "After each sentence based on the documents, cite only the numbered sources "
    "from the context, for example [1] or [1][2]. Do not write filenames or page numbers."
)


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=8000)
    collection: str | None = None  # legacy single-collection request
    collection_names: list[str] | None = None
    multi_collection_mode: CollectionMode | None = None
    chat_id: int | None = None
    documents: list[str] | None = None
    # null = clear a document selection; [] = skip it for this question.
    # An omitted collection keeps its existing filter/defaults.
    documents_by_collection: dict[str, list[str] | None] | None = None
    format: str | None = None


def _collection_names(values, single=None) -> list[str]:
    names = dict.fromkeys(
        name.strip()
        for name in (values if isinstance(values, list) else [])
        if isinstance(name, str) and name.strip()
    )
    return list(names) or (
        [single.strip()] if isinstance(single, str) and single.strip() else []
    )


def _mode(value) -> CollectionMode:
    return "per_collection" if value == "per_collection" else "global_limit"


def _document_names(names: list[str] | None) -> list[str] | None:
    return (
        None
        if names is None
        else list(dict.fromkeys(name for name in names if name.strip()))
    )


async def _generative_model(request: Request) -> str:
    s = request.app.state.settings
    if s.options.get("generative_model"):
        return s.options["generative_model"]
    cache = request.app.state.model_cache
    if "model" not in cache:
        models = await backend(request, "generative_models")
        names = (
            list(models.keys()) if isinstance(models, dict) else list(models or [])
        )
        if not names:
            raise ApiError(
                "backend", 0, "NO_MODELS", "The backend returned no generative model"
            )
        cache["model"] = names[0]
    return cache["model"]


@router.post("/ask")
async def ask(request: Request, data: AskIn):
    """Create a chat with its collection set and search within that scope."""
    s = request.app.state.settings
    store = request.app.state.store
    names = (
        _collection_names(data.collection_names)
        if data.collection_names is not None
        else _collection_names(None, data.collection)
    )
    if not names and (data.chat_id is None or data.collection_names is not None):
        return JSONResponse({"error": "no_collection"}, status_code=400)
    is_multi = len(names) > 1
    mode = _mode(
        data.multi_collection_mode or s.search_options.get("multi_collection_mode")
    )
    fmt = s.format(data.format)
    docs = _document_names(data.documents)
    # Explicit null differs from an omitted field when clearing a saved filter.
    fields_set = (
        data.model_fields_set
        if hasattr(data, "model_fields_set")
        else data.__fields_set__
    )
    has_document_filter = "documents" in fields_set
    if docs == []:
        return JSONResponse({"error": "no_documents"}, status_code=400)

    search = dict(s.search_options)
    per_collection = dict(search.get("collection_search_options") or {})
    scoped_docs = data.documents_by_collection
    if (is_multi and docs is not None) or (
        scoped_docs is not None
        and (not is_multi or not set(scoped_docs).issubset(names))
    ):
        return JSONResponse({"error": "invalid_document_scope"}, status_code=400)

    def document_filter(name: str, items: list[str] | None) -> list[str]:
        if items is not None:
            return items
        configured = per_collection.get(name, {}).get("documents")
        return (
            configured
            if configured is not None
            else (s.search_options.get("documents") or [])
        )

    if len(names) == 1 and has_document_filter:
        name = names[0]
        if docs is not None or data.chat_id is not None:
            # Clearing a previous user selection must be explicit; omission
            # and None both leave the engine's stored document filter in place.
            selection = document_filter(name, docs)
            search["documents"] = selection
            if name in per_collection:
                per_collection[name] = {
                    **per_collection[name],
                    "documents": selection,
                }

    if not names and docs is not None:
        search["documents"] = docs  # legacy follow-up with an implicit collection

    scope_count = len(docs) if docs is not None else None
    turn_names = names
    if scoped_docs is not None:
        scoped_docs = {
            name: _document_names(items) for name, items in scoped_docs.items()
        }
        # An empty engine filter means 'all documents', not 'none'. Skip a
        # collection with zero checked documents for this question only.
        turn_names = [name for name in names if scoped_docs.get(name) != []]
        if not turn_names:
            return JSONResponse({"error": "no_documents"}, status_code=400)
        if all(scoped_docs.get(name) is not None for name in names):
            scope_count = sum(len(items or []) for items in scoped_docs.values())
        for name, items in scoped_docs.items():
            if items != [] and (items is not None or data.chat_id is not None):
                per_collection[name] = {
                    **per_collection.get(name, {}),
                    "documents": document_filter(name, items),
                }
    if per_collection:
        search["collection_search_options"] = per_collection

    try:
        options = {
            **s.options,
            "generative_model": await _generative_model(request),
            "max_new_tokens": fmt.get("max_new_tokens"),
        }
        options = {k: v for k, v in options.items() if v is not None}
        if is_multi:
            options.update(
                use_doc_names_in_response=False,
                system_prompt_with_enumerated_documents=True,
            )
        chat_id = data.chat_id
        if chat_id is None:
            chat = await backend(
                request,
                "new_chat",
                collection_names=names,
                multi_collection_mode=mode,
                options=options,
                search_options=search,
            )
            chat_id = int(chat.id)
        instruction = NUMBERED_CITATIONS if is_multi else s.citation_instruction
        system_prompt = "\n\n".join(
            p for p in (fmt.get("system_prompt"), instruction) if p
        )
        reply = await backend(
            request,
            "send_message",
            chat_id,
            data.question.strip(),
            collection_names=turn_names,
            multi_collection_mode=mode,
            options=options,
            search_options=search,
            system_prompt=system_prompt,
            timeout=s.timeout_answer,
        )
    except ApiError as exc:
        return _error(exc)

    answer = build_rag_answer(
        reply.assistant_message,
        reply.raw,
        default_collection=turn_names[0] if len(turn_names) == 1 else None,
    )
    message_id = next(
        (m.id for m in reversed(reply.history) if m.role == "assistant"),
        None,
    )
    answer.update(
        {
            "message_id": message_id,
            "generation_time": reply.generation_time,
            "format": fmt["id"],
            "question": data.question.strip(),
            "scope_count": scope_count,
        }
    )
    sid = _sid(request)
    if message_id is not None:
        store.put(sid, f"answer:{message_id}", answer)
    if names:
        key = f"chat:{chat_id}"
        previous = store.get(sid, key) or {}
        meta = {"collection_names": names, "multi_collection_mode": mode}
        if is_multi:
            saved_docs = (
                previous.get("documents_by_collection")
                if previous.get("collection_names") == names
                else None
            )
            updates = {**(saved_docs or {}), **(scoped_docs or {})}
            if updates:
                meta["documents_by_collection"] = updates
        elif has_document_filter:
            meta["documents"] = docs
        elif (
            "documents" in previous
            and _collection_names(
                previous.get("collection_names"), previous.get("collection")
            )
            == names
        ):
            meta["documents"] = previous["documents"]
        store.put(sid, key, meta)
    return {"chat_id": chat_id, "answer": answer}


def _chat_scope(chat: ChatHistory, meta: dict) -> dict[str, Any]:
    # Current engines return the saved selection. Keep the memory fallback
    # for older engines which return only messages or a primary collection.
    names = (
        _collection_names(chat.collection_names)
        or _collection_names(meta.get("collection_names"), meta.get("collection"))
        or _collection_names(None, chat.collection_name)
    )
    return {
        "collection": names[0] if names else None,
        "collection_names": names,
        "multi_collection_mode": _mode(
            chat.multi_collection_mode or meta.get("multi_collection_mode")
        ),
    }


def _history_document_scope(
    names: list[str], query: dict[str, Any]
) -> dict[str, Any]:
    """Restore the most recent search's document filters if history exposes them."""
    targets = _collection_names(query.get("collection_names"))
    flat = query.get("documents") or None
    if len(names) == 1:
        return {"documents": flat}
    if not targets or not set(targets).issubset(names):
        return {}
    per_collection = query.get("collection_search_options") or {}
    return {
        "documents_by_collection": {
            name: (
                (per_collection.get(name, {}).get("documents", flat) or None)
                if name in targets
                else []
            )
            for name in names
        }
    }


@router.get("/chats")
async def chats(request: Request):
    """GET chats → list for the history (title = first question, date = last message)."""
    s = request.app.state.settings
    try:
        history = await backend(request, "chats")
    except ApiError as exc:
        return _error(exc)
    store, sid = request.app.state.store, _sid(request)
    out = []
    for chat in history:
        messages = sorted(chat.messages, key=lambda m: m.number or 0)
        first = next((m for m in messages if m.role == "user"), None)
        if not first:
            continue
        meta = store.get(sid, f"chat:{chat.chat_id}") or {}
        out.append(
            {
                "chat_id": chat.chat_id,
                "title": _title(first.text or ""),
                "updated": (messages[-1].date_time if messages else None),
                **_chat_scope(chat, meta),
            }
        )
    out.sort(key=lambda c: c["updated"] or "", reverse=True)
    return {"chats": out[: s.history_limit * 4]}


@router.get("/chats/{chat_id}")
async def chat_detail(request: Request, chat_id: int):
    """Resume the saved collection set and recover sources from message state."""
    try:
        history = await backend(request, "chats")
    except ApiError as exc:
        return _error(exc)
    entry = next((c for c in history if c.chat_id == chat_id), None)
    if entry is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    store, sid = request.app.state.store, _sid(request)
    meta = store.get(sid, f"chat:{chat_id}") or {}
    scope = _chat_scope(entry, meta)
    names = scope["collection_names"]
    default_collection = names[0] if len(names) == 1 else None
    messages = []
    last_question = ""
    last_user_state = None
    last_query = {}
    for m in sorted(entry.messages, key=lambda x: x.number or 0):
        if m.role == "user":
            last_question = m.text or ""
            last_user_state = m.state
            messages.append({"role": "user", "text": last_question})
        elif m.role == "assistant":
            state = m.state or last_user_state
            last_user_state = None
            rag_body = {"last_state": [state]} if state else {}
            last_query = rag_query_options(rag_body) or last_query
            stored = store.get(sid, f"answer:{m.id}")
            if stored:
                messages.append({"role": "assistant", "answer": stored})
                continue
            text = m.text or ""
            ans = build_rag_answer(text, rag_body, default_collection)
            if not ans["no_sources"]:
                ans["message_id"] = m.id
                ans["question"] = last_question
                messages.append({"role": "assistant", "answer": ans})
            else:
                messages.append(
                    {
                        "role": "assistant",
                        "legacy": True,
                        "html": render_plain(text),
                        "plain": text,
                        "question": last_question,
                    }
                )
    doc_scope = {"documents": None, "documents_by_collection": None}
    doc_scope.update(_history_document_scope(names, last_query))
    # Session metadata also covers turns in which the backend didn't run RAG.
    if "documents" in meta:
        doc_scope["documents"] = meta["documents"]
    if meta.get("documents_by_collection"):
        doc_scope["documents_by_collection"] = {
            **(doc_scope["documents_by_collection"] or {}),
            **meta["documents_by_collection"],
        }
    return {
        "chat_id": chat_id,
        **scope,
        **doc_scope,
        "messages": messages,
        "read_only": bool(entry.is_read_only),
    }


class RateIn(BaseModel):
    answer_id: int
    value: int = Field(ge=0, le=1)
    comment: str | None = Field(default=None, max_length=2000)


@router.post("/rate")
async def rate(request: Request, data: RateIn):
    """POST rate_generative_answer (👍 = 1, 👎 = 0, scale 0–1)."""
    comment = (data.comment or "").strip() or None
    try:
        await backend(request, "rate", data.answer_id, data.value, comment)
    except ApiError as exc:
        return _error(exc)
    return {"ok": True}


@router.get("/health")
async def health(request: Request):
    """Backend GET healthz – the "service unavailable" banner."""
    try:
        healthy = await request.app.state.api.health(lang_of(request))
    except ApiError as exc:
        return JSONResponse({"ok": False, "error": exc.kind}, status_code=503)
    return {"ok": bool(healthy)}


def _title(text: str, limit: int = 90) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
