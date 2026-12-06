"""
FastAPI + Jinja2 web interface for Semantic Search Engine.

Application routes:
    /home              -> Home page with project description
    /login, /logout    -> User authentication (Django token)
    /collections       -> Knowledge base: collections management
    /collections/manage-> Knowledge base: document and chunk management
    /collections/documents/preview -> Whole content of one document (new window)
    /documents/upload  -> Knowledge base: document upload and text indexing
    /search            -> Semantic & hybrid search, generative QA, and rating
    /search/history    -> Search history per collection

Run with:
    cd ui_admin && bash run.sh
or:
    cd ui_admin && uvicorn server:app --host 0.0.0.0 --port 8123
"""

import datetime
import json
import logging
import os
import re
import uuid
from urllib.parse import quote, urlencode

import pandas as pd
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from starlette.datastructures import FormData, UploadFile
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import (
    HTMLResponse,
    PlainTextResponse,
    RedirectResponse,
)

from core import collection_settings, constants, i18n
from core.answers import (
    build_answer,
    build_cited_answer,
    extract_results,
    extract_state_results,
    render_plain,
)
from core.api import SemanticSearchEngineAPI
from core.markdown import render_markdown
from core.naming import collection_full_name, is_clean_collection_name
from core.state_store import (
    LAST_QUERY_RESPONSE_ID,
    LAST_SEARCH_PARAMS,
    PENDING_GENERATIONS,
)
from core.state_store import clear_state, get_state, set_state

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
)
logger = logging.getLogger("sse_ui")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.environ.get(
    "UI_CONFIG_PATH", os.path.join(BASE_DIR, "configs", "ui-configuration.json")
)

app = FastAPI(title="Semantic Search Engine UI (FastAPI)", docs_url="/docs")
app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ.get("UI_SECRET_KEY", "change-me-in-production"),
    session_cookie="sse_ui_session",
    max_age=60 * 60 * 24 * 7,
)
app.mount(
    "/static",
    StaticFiles(directory=os.path.join(BASE_DIR, "app", "static")),
    name="static",
)

templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "app", "templates"))
templates.env.globals["constants"] = constants
templates.env.globals["languages"] = i18n.LANGUAGES

# Engine answers arrive as Markdown; render_markdown() escapes raw HTML, so the
# result can be marked safe (see core/markdown.py).
templates.env.filters["markdown"] = lambda text: Markup(render_markdown(text))
templates.env.filters["render_plain"] = lambda text: Markup(render_plain(text))

# Single API client shared by all routes (mirrors pages/src/constants.py)
sse_api_engine = SemanticSearchEngineAPI(config_path=CONFIG_PATH)


# --------------------------------------------------------------------------- #
# Session helpers
# --------------------------------------------------------------------------- #
def get_token(request: Request) -> str | None:
    token = request.session.get("sse_token")
    if token is None or not str(token).strip():
        return None
    return token


def get_username(request: Request) -> str | None:
    username = request.session.get("sse_login")
    if username is None or not str(username).strip():
        return None
    return username


def require_login(request: Request) -> RedirectResponse | None:
    """Return a redirect to the login page when the user is not logged in."""
    if get_token(request) is None or get_username(request) is None:
        return RedirectResponse(url="/login", status_code=303)
    return None


def clear_session_state(request: Request) -> None:
    """Drop the per-session engine state (id of the last generated answer)."""
    clear_state(request)


def get_last_response_id(request: Request):
    return get_state(request).get(LAST_QUERY_RESPONSE_ID)


# --------------------------------------------------------------------------- #
# Interface language (pl / en), see core/i18n.py
# --------------------------------------------------------------------------- #
def get_language(request: Request) -> str:
    """Cookie chosen with the language switch, then Accept-Language."""
    return (
        i18n.normalize_language(request.cookies.get(i18n.LANGUAGE_COOKIE))
        or i18n.language_from_header(request.headers.get("accept-language"))
        or i18n.DEFAULT_LANGUAGE
    )


def translator(request: Request) -> i18n.Translator:
    return i18n.Translator(get_language(request))


def safe_next_url(value: str | None) -> str:
    """Local path to return to after switching the language."""
    target = str(value or "").strip()
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    return target


def render_page(
    request: Request, name: str, status_code: int = 200, **context
) -> HTMLResponse:
    t = translator(request)
    context.setdefault("t", t)
    context.setdefault("lang", t.lang)
    context.setdefault("js_i18n", {"lang": t.lang, "texts": t.section("js")})
    context.setdefault("username", get_username(request))
    context.setdefault("is_logged_in", get_token(request) is not None)
    # Only the search and chat consoles can ask several collections at once;
    # other pages keep the traditional single-collection controls.
    if name in ("search.html", "chat.html"):
        context.setdefault("allow_multi_collection", True)
        context.setdefault("multi_collection_mode", "global_limit")
        selected = context.get("selected_collections")
        if selected is None:
            primary = context.get("selected_collection") or ""
            selected = [primary] if primary else []
            context["selected_collections"] = selected
        context.setdefault(
            "selected_collection_labels",
            collection_labels(context.get("collections", []), selected),
        )
    return templates.TemplateResponse(
        request, name, context, status_code=status_code
    )


def render_api_error(
    request: Request, result, status_code: int = 502
) -> HTMLResponse:
    """Render error response page."""
    errors = result.get("errors", []) if isinstance(result, dict) else []
    return render_page(
        request,
        "error.html",
        status_code=status_code,
        error_result=result,
        errors=errors,
    )


# Upload limits (in MB, per single uploaded file/part)
MAX_UPLOAD_SIZE_MB = float(os.environ.get("UI_MAX_UPLOAD_SIZE_MB", "6000"))
MAX_UPLOAD_FILES = int(os.environ.get("UI_MAX_UPLOAD_FILES", "500"))
# Size limit of the optional metadata JSON file (bytes)
MAX_METADATA_FILE_BYTES = int(
    os.environ.get("UI_MAX_METADATA_FILE_BYTES", str(10 * 1024 * 1024))
)
UPLOAD_REJECTED_CODES = frozenset({"000001_DATA", "UPLOAD_REJECTED"})


async def _parse_form(request: Request, max_files: int) -> FormData:
    limit = int(MAX_UPLOAD_SIZE_MB * 1024 * 1024)
    try:
        return await request.form(max_files=max_files, max_part_size=limit)
    except TypeError:  # older Starlette without the size limit argument
        return await request.form(max_files=max_files)


async def parsed_form(request: Request) -> FormData:
    """Form (with uploaded files) resolved before the sync endpoint runs."""
    return await _parse_form(request, MAX_UPLOAD_FILES)


async def parsed_upload_form(request: Request) -> FormData:
    # The browser sends a separate part even if the metadata input is empty.
    return await _parse_form(request, MAX_UPLOAD_FILES + 1)


# --------------------------------------------------------------------------- #
# Chunking: how the texts of a collection are split (engine contract)
# --------------------------------------------------------------------------- #
MAX_TOKENS_KEY = "max_tokens_in_chunk"
OVERLAP_KEY = "number_of_overlap_tokens"
# errors[].error_code of the engine (HTTP 200, status False)
CHUNKING_TOO_LONG = "000005_DATA"  # chunk > max_model_length of the embedder
CHUNKING_MISMATCH = "000006_DATA"  # strict collection, other values requested
CHUNKING_ERROR_CODES = {CHUNKING_TOO_LONG: "too_long", CHUNKING_MISMATCH: "mismatch"}


def as_int(value) -> int | None:
    """Integer of a form field / JSON value, ``None`` when empty or invalid."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def clean_collection_names(raw, fallback: str | None = None) -> list[str]:
    """Normalise a ``collection_names`` form / JSON value to a unique list."""
    if raw is None and fallback:
        raw = [fallback]
    elif raw is None:
        raw = []
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            values: list[object] = []
        else:
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError):
                parsed = text
            values = parsed if isinstance(parsed, list) else [parsed]
    elif isinstance(raw, (list, tuple)):
        values = list(raw)
    else:
        values = []
    names = [str(value).strip() for value in values if str(value).strip()]
    if not names and fallback:
        names = [str(fallback).strip()]
    return list(dict.fromkeys(names))


def parse_chunking(value) -> dict | None:
    """``{max_tokens_in_chunk, number_of_overlap_tokens}`` with integers, or
    ``None`` when the chunk size is missing (the overlap defaults to 0)."""
    if not isinstance(value, dict):
        return None
    max_tokens = as_int(value.get(MAX_TOKENS_KEY))
    if max_tokens is None:
        return None
    return {
        MAX_TOKENS_KEY: max_tokens,
        OVERLAP_KEY: as_int(value.get(OVERLAP_KEY)) or 0,
    }


def collection_chunking(metadata) -> dict:
    """Chunking declared on a collection (``metadata_json`` of GET collections).

    ``metadata_json`` is ``null`` for collections which never declared a
    chunking (the engine then uses its defaults and binds them on the first
    indexing), otherwise ``{"chunking": {...}, "strict_chunking": bool}``.
    Returns ``chunking`` (dict or None) and ``strict_chunking`` (bool or None
    when undeclared).
    """
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            metadata = None
    if not isinstance(metadata, dict):
        return {"chunking": None, "strict_chunking": None}
    strict = metadata.get("strict_chunking")
    if isinstance(strict, str):
        strict = strict.strip().lower() in ("true", "1", "yes")
    return {
        "chunking": parse_chunking(metadata.get("chunking")),
        "strict_chunking": bool(strict) if strict is not None else None,
    }


def fetch_chunking_defaults(token: str) -> dict | None:
    """``chunking_defaults`` of GET filter_options: what the engine uses for
    a collection without a declared chunking. ``None`` when unavailable."""
    try:
        result = sse_api_engine.filter_options(token=token)
    except Exception as error:  # the page is still usable without them
        logger.warning("Cannot fetch chunking defaults: %s", error)
        return None
    if not isinstance(result, dict) or not result.get("status"):
        return None
    body = result.get("body") or {}
    return (
        parse_chunking(body.get("chunking_defaults"))
        if isinstance(body, dict)
        else None
    )


def chunking_error(result) -> dict | None:
    """First chunking error of an engine answer.

    Returns ``{"code": "too_long" | "mismatch", "message": str}`` - the message
    comes from the engine (already in the language asked for with ``lang``) -
    or ``None`` when the answer carries no such error.
    """
    if not isinstance(result, dict):
        return None
    for error in result.get("errors") or []:
        if not isinstance(error, dict):
            continue
        code = CHUNKING_ERROR_CODES.get(str(error.get("error_code") or "").strip())
        if code:
            return {"code": code, "message": str(error.get("message") or "").strip()}
    return None


READ_ONLY_ERROR_CODES = frozenset({"000008_DATA", "COLLECTION_READ_ONLY"})
SHARING_ERROR_CODES = {
    "000009_DATA": "no_users",
    "NO_SHARED_USERS": "no_users",
    "000010_DATA": "user_not_found",
    "SHARED_USER_NOT_FOUND": "user_not_found",
    "000002___chat": "not_owner",
    "COLLECTION_NOT_FOUND": "not_owner",
}
# An edit of a collection is owner-only, so the engine reports a collection
# which is merely shared with the caller (and an unknown name) the same way
COLLECTION_NOT_OWNED_CODES = frozenset({"000002___chat", "COLLECTION_NOT_FOUND"})


def is_read_only_error(result) -> bool:
    """True when the engine refused indexing on a read-only shared collection."""
    if not isinstance(result, dict):
        return False
    for error in result.get("errors") or []:
        if not isinstance(error, dict):
            continue
        raw = str(error.get("error_code") or error.get("code") or "").strip()
        if raw in READ_ONLY_ERROR_CODES:
            return True
    return False


def sharing_error_info(result) -> dict | None:
    """Mapped sharing error ``{"code": ..., "message": ...}`` from engine reply."""
    if not isinstance(result, dict):
        return None
    for error in result.get("errors") or []:
        if not isinstance(error, dict):
            continue
        raw = str(error.get("error_code") or error.get("code") or "").strip()
        mapped = SHARING_ERROR_CODES.get(raw)
        if mapped:
            msg = str(error.get("message") or error.get("msg") or "").strip()
            return {"code": mapped, "message": msg}
    return None


def collection_details_error(result, t) -> tuple[str, int]:
    """Why ``POST update_collection`` was refused: the message shown to the
    person and the HTTP status of the JSON answer.

    The engine answers with a message in the language of the caller, which is
    the better text for a refused text; a collection which is not owned comes
    back as "does not exist" though, so it is answered with a message of the
    UI which says what happened.
    """
    if isinstance(result, dict):
        for error in result.get("errors") or []:
            if not isinstance(error, dict):
                continue
            code = str(error.get("error_code") or error.get("code") or "").strip()
            if code in COLLECTION_NOT_OWNED_CODES:
                return t("manage.details_not_owner"), 403
            message = str(error.get("message") or error.get("msg") or "").strip()
            if message:
                return message, 400
            break
    return t("manage.details_error"), 400


def parse_indexing_options(form: FormData) -> dict:
    """indexing_options of the engine, the same for uploaded files and texts.

    The chunk keys are optional: without them the engine splits the texts as
    the collection declares (or with its defaults). ``chunking_mode`` of the
    form says whether the user keeps the settings of the collection
    (``collection``) or overrides them (``custom``), in which case both keys
    are sent. Forms without the mode send the keys they carry.
    """
    options = {
        "clear_text": form.get("clear_text") is not None,
        "use_text_denoiser": form.get("use_text_denoiser") is not None,
        "check_text_lang": form.get("check_text_lang") is not None,
        "prepare_proper_pages": form.get("prepare_proper_pages") is not None,
        "merge_document_pages": form.get("merge_document_pages") is not None,
        # The file of an uploaded document disappears from the disk of the
        # engine once its embeddings are stored (a document which fails
        # indexing keeps its file).  The form of the pasted texts has no such
        # switch: those texts were never files here.
        "delete_files_after_indexing": form.get("delete_files_after_indexing")
        is not None,
    }
    if form.get("chunking_mode") == "collection":
        return options
    max_tokens = as_int(form.get(MAX_TOKENS_KEY))
    overlap = as_int(form.get(OVERLAP_KEY))
    if max_tokens is not None and overlap is not None:
        options[MAX_TOKENS_KEY] = max_tokens
        options[OVERLAP_KEY] = overlap
    return options


# --------------------------------------------------------------------------- #
# Data preparation
# --------------------------------------------------------------------------- #
def format_count(value) -> str:
    """Count with a space as the thousands separator ("12 000")."""
    try:
        return f"{int(value):,}".replace(",", " ")
    except (TypeError, ValueError):
        return str(value)


def format_generation_time(seconds) -> str | None:
    if seconds is None:
        return None
    try:
        return str(datetime.timedelta(seconds=float(seconds)))
    except (TypeError, ValueError):
        return str(seconds)


def fetch_collections(token: str) -> dict:
    return sse_api_engine.list_user_collections(token=token)


def format_created_on(value) -> str:
    """Engine timestamps are ISO strings; the date is all the list shows.

    The engine emits ``...Z`` (UTC) suffixes, which ``fromisoformat`` accepts
    only from Python 3.11 on, so the designator is normalised first.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        return datetime.datetime.fromisoformat(iso).strftime("%Y-%m-%d")
    except ValueError:
        return text


def format_created_on_time(value) -> str:
    """Engine timestamp as ``YYYY-MM-DD HH:MM``, or an empty string.

    The history of the searches happens during a day, so the time of day is
    what tells two searches apart; the same ``Z`` suffix of the engine is
    normalised as in :func:`format_created_on`.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        return datetime.datetime.fromisoformat(iso).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return text


def collection_models(entry: dict) -> dict:
    """Embedder and reranker model names assigned to the collection.

    Checks top-level fields as well as ``metadata_json`` if present.
    """
    metadata = entry.get("metadata_json")
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            metadata = None
    if not isinstance(metadata, dict):
        metadata = {}

    sources = [
        entry,
        entry.get("models"),
        entry.get("vector_models"),
        entry.get("index"),
        entry.get("indexing"),
        entry.get("config"),
        metadata,
        metadata.get("models"),
        metadata.get("vector_models"),
        metadata.get("index"),
        metadata.get("indexing"),
        metadata.get("config"),
    ]

    embedder_keys = (
        "model_embedder",
        "embedder",
        "embedder_model",
        "embedder_name",
        "embedding_model",
        "embeddings_model",
        "model_embedding",
    )
    reranker_keys = (
        "model_reranker",
        "reranker",
        "re_ranker_model",
        "reranker_model",
        "reranker_name",
        "re_ranker",
        "model_re_ranker",
        "rerank_model",
        "re_rank_model",
    )

    embedder = None
    for src in sources:
        if isinstance(src, dict):
            for k in embedder_keys:
                val = src.get(k)
                if val:
                    embedder = val
                    break
            if embedder:
                break

    reranker = None
    for src in sources:
        if isinstance(src, dict):
            for k in reranker_keys:
                val = src.get(k)
                if val:
                    reranker = val
                    break
            if reranker:
                break

    return {
        "model_embedder": str(embedder).strip() if embedder else None,
        "model_reranker": str(reranker).strip() if reranker else None,
    }


def collection_row(entry) -> dict | None:
    """One entry of ``collections`` as a table row.

    Same fields as ``sse_lib.models.Collection``, i.e. what
    ``SSEClient.list_collections()`` of ../semantic-search-engine/sse_lib
    returns; entries without a name are skipped.
    """
    if not isinstance(entry, dict):
        entry = {"name": entry}
    name = str(entry.get("name") or "").strip()
    if not name:
        return None
    return {
        "id": entry.get("id"),
        "name": name,
        "display_name": str(entry.get("display_name") or "").strip() or name,
        "description": str(entry.get("description") or "").strip(),
        "created_on": format_created_on(entry.get("created_on")),
        # counters of GET collections: None = an engine which does not send
        # them yet (before 0.1.5), the card then shows nothing instead of a 0
        "document_count": as_int(entry.get("document_count")),
        "active_document_count": as_int(entry.get("active_document_count")),
        # chunking: None = no declaration yet (metadata_json is null)
        **collection_chunking(entry.get("metadata_json")),
        # vector models: embedder and reranker assigned to the collection
        **collection_models(entry),
        # search / RAG settings saved on the collection (set_collection_options)
        **collection_profiles(entry),
        # ownership and organisation/user sharing state
        **collection_sharing(entry),
    }


def collection_sharing(entry: dict) -> dict:
    """Ownership, write access and sharing state reported by ``GET collections``."""
    raw_is_owner = entry.get("is_owner")
    is_owner = bool(raw_is_owner) if isinstance(raw_is_owner, bool) else True
    raw_can_edit = entry.get("can_edit")
    can_edit = bool(raw_can_edit) if isinstance(raw_can_edit, bool) else is_owner
    owner = str(entry.get("owner") or "").strip()

    raw_sharing = entry.get("sharing")
    sharing_dict = raw_sharing if isinstance(raw_sharing, dict) else {}
    shared_users = [
        str(u).strip()
        for u in (sharing_dict.get("shared_users") or [])
        if isinstance(u, str) and str(u).strip()
    ]
    shared_groups = [
        str(g).strip()
        for g in (sharing_dict.get("shared_groups") or [])
        if isinstance(g, str) and str(g).strip()
    ]
    scope = str(sharing_dict.get("scope") or "private").strip()
    if scope not in ("private", "organisation", "users", "groups"):
        scope = "private"
    permission = str(sharing_dict.get("permission") or "read").strip()
    if permission not in ("read", "write"):
        permission = "read"
    raw_count = as_int(sharing_dict.get("shared_users_count"))
    return {
        "owner": owner,
        "is_owner": is_owner,
        "can_edit": True if is_owner else can_edit,
        "sharing": {
            "scope": scope,
            "shared_with_organisation": bool(
                sharing_dict.get("shared_with_organisation")
            )
            or scope == "organisation",
            "shared_users": shared_users,
            "shared_users_count": (
                len(shared_users) if raw_count is None else max(0, raw_count)
            ),
            "shared_groups": shared_groups,
            "permission": permission,
        },
    }


def fetch_organisation_users(token: str, lang: str = "pl") -> list[dict]:
    """Colleagues in the caller's organisation for the sharing user picker."""
    try:
        result = sse_api_engine.list_organisation_users(token=token, lang=lang)
    except Exception:
        return []
    if not isinstance(result, dict) or not result.get("status"):
        return []
    body = result.get("body") if isinstance(result.get("body"), dict) else {}
    current_user = str(body.get("current_user") or "").strip()
    colleagues = []
    for entry in body.get("users") or []:
        if not isinstance(entry, dict):
            continue
        username = str(entry.get("username") or "").strip()
        if not username or entry.get("is_self") or username == current_user:
            continue
        display_name = str(entry.get("display_name") or "").strip() or username
        email = str(entry.get("email") or "").strip()
        colleagues.append(
            {
                "username": username,
                "display_name": display_name,
                "email": email if email and email != username else "",
            }
        )
    return colleagues


def collection_profiles(entry: dict) -> dict:
    """The settings a collection saved, as ``GET collections`` reports them.

    ``metadata_json`` holds only what was saved; the complete
    ``default_search_options`` / ``default_generation_options`` of the entry
    are filled with the defaults of the engine, so they are only the sign
    that the engine keeps settings on its collections at all.
    """
    search, generation = collection_settings.saved_profiles(
        entry.get("metadata_json")
    )
    return {
        "search_profile": search,
        "generation_profile": generation,
        "profiles_supported": (
            "default_search_options" in entry
            or "default_generation_options" in entry
        ),
    }


def fetch_collection_rows(token: str) -> dict:
    """Collections of the user (and of its organisation) prepared for display.

    Wraps ``GET api/collections`` - the call behind
    ``sse_lib.SSEClient.list_collections()`` - and keeps the order returned by
    the engine (own collections first, then the organisational ones).
    """
    result = fetch_collections(token)
    if "status" in result and not result["status"]:
        return {"error": result}
    body = result.get("body") or {}
    entries = body.get("collections") if isinstance(body, dict) else []
    rows = [row for row in (collection_row(entry) for entry in entries or []) if row]
    return {"collections": rows}


def collection_indexing(token: str, collection_name: str) -> dict | None:
    """The running job of a collection as the bar of its card.

    ``None`` when the engine has no ``api/indexing_status``, the call fails,
    the collection has never been indexed or its newest job has finished -
    the card then shows no bar.  A running job answers with its ``job_id``
    and the numbers ``app.js`` watches (``percent`` and ``finished``) so it
    can reload the page only when something changed.
    """
    status = fetch_indexing_status(token, collection_name)
    if not status:
        return None
    job = status.get("job")
    if not isinstance(job, dict) or job.get("finished"):
        return None
    return {
        "job_id": as_int(job.get("id")),
        "status": str(job.get("status") or "indexing"),
        "percent": as_int(job.get("percent")) or 0,
        "finished": bool(job.get("finished")),
    }


def fetch_collection_filters(token: str, collection_names: list[str]) -> dict:
    """Unions of the filter names used in search in the selected collections."""
    categories: set[str] = set()
    documents: set[str] = set()
    for name in collection_names:
        categories_result = sse_api_engine.list_categories_from_collection(
            token=token, collection_name=name
        )
        if categories_result.get("status"):
            raw = (categories_result.get("body") or {}).get("categories") or []
            categories.update(cat for cat in raw if isinstance(cat, str) and cat)

        documents_result = sse_api_engine.list_documents_from_collection(
            token=token, collection_name=name
        )
        if documents_result.get("status"):
            raw = (documents_result.get("body") or {}).get("documents") or []
            documents.update(
                doc["name"]
                for doc in raw
                if doc.get("name") and doc.get("use_in_search", True) is not False
            )

    return {"categories": sorted(categories), "documents": sorted(documents)}


def document_row(entry) -> dict | None:
    """One document of the collection with its ``use_in_search`` flag.

    An engine which does not report the flag lists only the documents used in
    the search, so a missing flag means "enabled".
    """
    if not isinstance(entry, dict):
        entry = {"name": entry}
    name = str(entry.get("name") or "").strip()
    if not name:
        return None
    flag = entry.get("use_in_search", True)
    if isinstance(flag, str):
        flag = flag.strip().lower() not in ("false", "0", "no", "off", "")
    return {**entry, "name": name, "use_in_search": bool(flag)}


def fetch_indexing_status(
    token: str, collection_name: str = "", job_id: int | None = None
) -> dict | None:
    """Progress of the indexing of a collection (its newest job) or of one job.

    Wraps ``GET api/indexing_status``. ``None`` when the question cannot be
    answered - an engine without the endpoint, a failing call, a collection
    without indexing - so a page is rendered without the progress panel.
    """
    if not collection_name and job_id is None:
        return None
    try:
        response = sse_api_engine.indexing_status(
            token=token, collection_name=collection_name, job_id=job_id
        )
    except Exception as error:  # the panel must not break the page
        logger.warning("Cannot fetch the indexing status: %s", error)
        return None
    if not isinstance(response, dict) or response.get("status") is False:
        return None
    body = response.get("body")
    if not isinstance(body, dict):
        return None
    return {
        "job": body.get("job") if isinstance(body.get("job"), dict) else None,
        "documents": [
            document
            for document in body.get("documents") or []
            if isinstance(document, dict)
        ],
        "pending_documents": int(body.get("pending_documents") or 0),
    }


def fetch_manage_collection_context(token: str, collection_name: str = "") -> dict:
    """All data required to render the collection management page."""
    data = fetch_collection_rows(token)
    if "error" in data:
        return {"error": data["error"]}
    collections = data["collections"]
    if not collections:
        return {
            "collections": [],
            "selected_collection": "",
            "active_coll_info": None,
            "documents": [],
            "categories": [],
            "indexing": None,
        }

    valid_names = [c["name"] for c in collections]
    if not collection_name or collection_name not in valid_names:
        selected_collection = collections[0]["name"]
    else:
        selected_collection = collection_name

    active_coll_info = next(
        (c for c in collections if c["name"] == selected_collection), None
    )

    # The progress is read before the documents: the badges of the rows and the
    # panel of the page then describe the same moment of the indexing.
    indexing = fetch_indexing_status(token, selected_collection)

    documents: list = []
    docs_result = sse_api_engine.list_documents_from_collection(
        token=token, collection_name=selected_collection, with_disabled=True
    )
    if docs_result.get("status"):
        raw_docs = docs_result.get("body", {}).get("documents", []) or []
        documents = [doc for doc in (document_row(d) for d in raw_docs) if doc]

    categories: list = []
    categories_result = sse_api_engine.list_categories_from_collection(
        token=token, collection_name=selected_collection
    )
    if categories_result.get("status"):
        raw_cats = categories_result.get("body", {}).get("categories", []) or []
        categories = sorted(c for c in raw_cats if c is not None and len(c))

    return {
        "collections": collections,
        "selected_collection": selected_collection,
        "active_coll_info": active_coll_info,
        "documents": documents,
        "disabled_count": sum(1 for doc in documents if not doc["use_in_search"]),
        "categories": categories,
        # ``None`` when the engine has no api/indexing_status
        "indexing": indexing,
    }


# --------------------------------------------------------------------------- #
# Preview of a whole document: the engine may return it as one text or as the
# pieces it is built of (its pages, or the text chunks of the index).
# --------------------------------------------------------------------------- #
DOCUMENT_TEXT_KEYS = (
    "content",
    "text",
    "text_str",
    "page_content",
    "document_content",
)
DOCUMENT_PIECE_LIST_KEYS = ("pages", "texts", "chunks")
DOCUMENT_PIECE_NUMBER_KEYS = (
    "page",
    "page_number",
    "text_number",
    "chunk_number",
    "id",
)


# The whitespace an indexed document brings with it: a PDF sets the words of a
# line apart with a run of spaces and leaves whole empty lines between the
# blocks of its page.  A preview window reads a document, it does not
# reproduce the layout of its source, so the preview makes one space of a run
# of them, shows at most one empty line in a row and caps an indentation no
# author meant.  The words and the line breaks stay where the engine has them,
# and the .txt download carries the text of the engine as it is.
PREVIEW_INNER_SPACE = re.compile(r"(?<=\S)[ \t]{2,}(?=\S)")
PREVIEW_TRAILING_SPACE = re.compile(r"[ \t]+$", re.MULTILINE)
PREVIEW_EMPTY_LINES = re.compile(r"\n{3,}")
PREVIEW_INDENT = re.compile(r"^[ \t]{9,}", re.MULTILINE)
PREVIEW_INDENT_LIMIT = " " * 8
PREVIEW_TEXT_TAIL = re.compile(r"\s+$")


def preview_text(text: str) -> str:
    """Text of a document as the preview window shows it."""
    text = PREVIEW_INNER_SPACE.sub(" ", text)
    text = PREVIEW_TRAILING_SPACE.sub("", text)
    text = PREVIEW_EMPTY_LINES.sub("\n\n", text)
    text = PREVIEW_INDENT.sub(PREVIEW_INDENT_LIMIT, text)
    return PREVIEW_TEXT_TAIL.sub("", text)


def document_piece_text(piece) -> str | None:
    """Text of one page / chunk of the engine response, ``None`` when the
    entry carries none."""
    if isinstance(piece, str):
        return piece
    if not isinstance(piece, dict):
        return None
    for key in DOCUMENT_TEXT_KEYS:
        value = piece.get(key)
        if isinstance(value, str):
            return value
    return None


def document_preview_pages(pieces) -> list:
    """Pages / chunks of the response as ``[{page, text}]`` in their own order.

    The chunks keep the number the engine gives them, so the stitched text of a
    document reads the same way as the document itself.
    """
    rows: list = []
    for position, piece in enumerate(pieces or [], start=1):
        text = document_piece_text(piece)
        if text is None:
            continue
        number = position
        if isinstance(piece, dict):
            for key in DOCUMENT_PIECE_NUMBER_KEYS:
                if piece.get(key) is not None:
                    number = piece[key]
                    break
        try:
            number = int(number)
        except (TypeError, ValueError):
            number = position
        rows.append({"page": number, "text": text})
    return rows


def document_preview_body(result) -> tuple[list, str]:
    """``(pages, whole text)`` of a ``GET api/document_content`` response.

    The engine answers with the stitched ``content`` and the very same text
    page by page (``pages[]``); the pages win, so that the window can number
    them and the text reads identically in both.  The other shapes an engine
    may answer with are still accepted: a text field of ``body``, the list of
    its pages or of its text chunks, or a text as ``body`` itself.
    """
    body = result.get("body") if isinstance(result, dict) else None
    if isinstance(body, str):
        return [], body
    if not isinstance(body, dict):
        return [], ""
    candidates = [body]
    if isinstance(body.get("document"), dict):
        candidates.append(body["document"])
    for key in DOCUMENT_PIECE_LIST_KEYS:
        for entry in candidates:
            value = entry.get(key)
            if isinstance(value, list):
                pages = document_preview_pages(value)
                if pages:
                    return pages, "\n\n".join(page["text"] for page in pages)
    for entry in candidates:
        for key in DOCUMENT_TEXT_KEYS:
            value = entry.get(key)
            if isinstance(value, str) and value.strip():
                return [], value
    return [], ""


def document_preview_window(result) -> dict:
    """Page window of a ``GET api/document_content`` answer.

    The engine reads a document in a window of pages and says what is left:
    ``total_pages`` how many pages the document has and ``truncated`` that the
    answer is only a part of it (``next_page`` says where the next part
    starts).  The caller compares the window with the pages it was able to
    show, so a complete answer never warns about a missing rest.
    """
    body = result.get("body") if isinstance(result, dict) else None
    if not isinstance(body, dict):
        return {"total_pages": 0, "partial": False}
    entry = body.get("document") if isinstance(body.get("document"), dict) else body
    total_pages = entry.get("total_pages")
    try:
        total_pages = int(total_pages)
    except (TypeError, ValueError):
        total_pages = 0
    return {
        "total_pages": total_pages if total_pages > 0 else 0,
        "partial": bool(entry.get("truncated")),
    }


def fetch_document_preview(
    token: str, collection_name: str, document_name: str
) -> dict:
    """Whole text of one document of a collection (the preview of a row).

    ``error`` is ``"engine"`` when the engine refused or has no
    ``api/document_content``, and ``"empty"`` when it answered without any text,
    so the window explains what happened instead of showing a blank page.
    """
    try:
        result = sse_api_engine.document_content(
            token=token,
            collection_name=collection_name,
            document_name=document_name,
        )
    except Exception as error:  # the preview must not break the window
        logger.warning("Cannot fetch the content of %s: %s", document_name, error)
        return {"error": "engine"}
    if not isinstance(result, dict) or not result.get("status"):
        logger.warning("The engine refused the content of %s", document_name)
        return {"error": "engine"}

    pages, text = document_preview_body(result)
    if not text.strip():
        return {
            "error": "empty",
            "pages": [],
            "text": "",
            "total_pages": 0,
            "partial": False,
        }

    body = result.get("body")
    entry = body.get("document") if isinstance(body, dict) else None
    entry = entry if isinstance(entry, dict) else (body or {})
    relative_path = entry.get("relative_path")
    window = document_preview_window(result)
    return {
        "pages": pages,
        "text": text,
        "relative_path": relative_path if isinstance(relative_path, str) else "",
        "total_pages": window["total_pages"],
        "partial": window["partial"],
    }


def preview_filename(document_name: str) -> str:
    """Name of the .txt file downloaded from the preview window."""
    stem = os.path.splitext(os.path.basename(document_name))[0]
    stem = re.sub(r"[^\w.\-]+", "_", stem, flags=re.UNICODE).strip("._")
    return f"{stem or 'document'}.txt"


def fetch_generative_models(token: str) -> list:
    generative_models_result = sse_api_engine.list_generative_models(token=token)
    if generative_models_result.get("status"):
        return list(generative_models_result["body"].keys())
    return []


def fetch_page_context(token: str, collection_names: list[str]) -> dict:
    """Collections, models and filters required to render Search or Chat."""
    data = fetch_collection_rows(token)
    if "error" in data:
        return {"error": data["error"]}

    # Rows with the full (display) name; the internal name is the value sent
    collections = data["collections"]
    primary = collection_names[0] if collection_names else ""
    selected = next((c for c in collections if c["name"] == primary), None)
    generative_models = fetch_generative_models(token)
    context = {
        "collections": collections,
        "selected_collection_label": selected["display_name"] if selected else "",
        "generative_models": generative_models,
        # The panel of every collection, loaded by app.js when another
        # collection is chosen (None: an engine without collection settings)
        "collection_settings": collection_settings.settings_data(
            collections, generative_models
        ),
    }
    context.update(fetch_collection_filters(token, collection_names))
    return context


def parse_min_similarity(raw) -> float:
    """Cosine similarity cutoff of the form, a number clamped to [0, 1].

    The engine falls back to its own default for anything outside that range,
    so a mistyped value is tamed here instead of being silently ignored there.
    """
    try:
        value = float(str(raw).strip()) if raw not in (None, "") else None
    except (TypeError, ValueError):
        value = None
    if value is None or value != value:  # None or NaN
        return float(constants.DEFAULT_MIN_SIMILARITY)
    return round(min(1.0, max(0.0, value)), 2)


MULTI_COLLECTION_MODES = ("per_collection", "global_limit")


def collection_labels(rows, names) -> list[str]:
    """Display names of the selected collections, falling back to their ids."""
    by_name = {}
    for row in rows or []:
        if isinstance(row, dict) and row.get("name"):
            by_name[str(row["name"])] = str(row.get("display_name") or row["name"])
    return [by_name.get(str(name), str(name)) for name in names or []]


def parse_search_form(form: FormData) -> dict:
    """Build (search_options, answer_options, run_models_options) from the HTML
    form."""
    results_count = int(form.get("results_count") or constants.DEFAULT_MAX_RESULTS)
    min_similarity = parse_min_similarity(form.get("min_similarity"))
    rerank_results = form.get("rerank_results") is not None
    hybrid_search = form.get("hybrid_search") is not None
    use_content_supervisor = form.get("use_content_supervisor") is not None
    # The RAG supervisor switch defaults to "on",
    # so an absent field (checkbox not rendered) means True.
    if "use_rag_supervisor" in form:
        use_rag_supervisor = form.get("use_rag_supervisor") is not None
    else:
        use_rag_supervisor = True
    return_with_factored_fields = form.get("return_with_factored_fields") is not None
    use_qa_extractive = form.get("use_qa_extractive") is not None
    use_gen_qa = form.get("use_qa_generative") is not None
    use_doc_names_in_response = form.get("use_doc_names_in_response") is not None
    qa_gen_model = form.get("qa_gen_model") or ""
    perc_rank_to_gen_qa = int(
        form.get("perc_rank_to_gen_qa") or constants.DEFAULT_PERC_RANK_TO_GEN_QA
    )
    translate_output = form.get("translate_output") is not None
    lang_options = (
        (form.get("lang_options") or constants.ANSWER_LANGUAGES[0])
        if translate_output
        else ""
    )
    top_k = int(float(form.get("top_k") or constants.DEFAULT_TOP_K))
    top_p = float(form.get("top_p") or constants.DEFAULT_TOP_P)
    temperature = float(form.get("temperature") or constants.DEFAULT_TEMPERATURE)
    typical_p = float(form.get("typical_p") or constants.DEFAULT_TYPICAL_P)
    repetition_penalty = float(
        form.get("repetition_penalty") or constants.DEFAULT_REPETITION_PENALTY
    )
    set_max_new_tokens = form.get("set_max_new_tokens") is not None
    max_new_tokens = (
        int(float(form.get("max_new_tokens") or constants.DEFAULT_MAX_NEW_TOKENS))
        if set_max_new_tokens
        else None
    )

    search_options = {
        "categories": form.getlist("categories"),
        "documents": form.getlist("documents"),
        "max_results": results_count,
        "min_similarity": min_similarity,
        "rerank_results": rerank_results,
        "hybrid_search": hybrid_search,
        "return_with_factored_fields": return_with_factored_fields,
    }
    run_models_options = {
        "use_qa_extractive": use_qa_extractive,
        "use_qa_generative": use_gen_qa,
    }
    answer_options = {
        "use_qa_extractive": use_qa_extractive,
        "use_qa_generative": use_gen_qa,
        "generative_model": qa_gen_model,
        "percentage_rank_mass": perc_rank_to_gen_qa,
        "answer_language": lang_options,
        "translate_answer": translate_output,
        "use_doc_names_in_response": use_doc_names_in_response,
        "top_k": top_k,
        "top_p": top_p,
        "temperature": temperature,
        "typical_p": typical_p,
        "repetition_penalty": repetition_penalty,
        "use_content_supervisor": use_content_supervisor,
        "use_rag_supervisor": use_rag_supervisor,
    }
    if max_new_tokens is not None:
        answer_options["max_new_tokens"] = max_new_tokens

    return {
        "search_options": search_options,
        "answer_options": answer_options,
        "run_models_options": run_models_options,
    }


def _frame(data, sort_by: str, index_label: str = "id") -> list:
    """Render an engine table as a list of row dicts.

    The engine returns the results as a dict keyed by document/result id;
    a flat list is accepted as well so a different response shape does not
    break the page.
    """
    if isinstance(data, str):
        data = json.loads(data)

    df = (
        pd.DataFrame.from_dict(data)
        if isinstance(data, dict)
        else pd.DataFrame(data)
    )
    if isinstance(data, dict):
        # The index of the transposed frame is the document / result name and
        # has to stay visible in the table.
        df = df.transpose()
        df.index.name = index_label
        df = df.reset_index()
    if sort_by in df.columns:
        df = df.sort_values(sort_by, ascending=False)
    # A column present in only some rows becomes NaN in pandas.  In a template
    # ``nan`` is truthy and would be rendered as a literal "nan" badge, so
    # missing provenance fields are returned as None instead.
    return df.astype(object).where(pd.notnull(df), None).to_dict(orient="records")


def prepare_stats_dataframe(stats) -> list:
    """Transposed dataframe sorted by score_weighted."""
    return _frame(stats, "score_weighted", index_label="document")


def prepare_detailed_results_dataframe(results) -> list:
    return _frame(results, "score", index_label="result_id")


# --------------------------------------------------------------------------- #
# Search history (engine: search_history / get_search_history)
# --------------------------------------------------------------------------- #
# The history panel lists at most that many searches (newest first)
HISTORY_LIMIT = 50


def _size(data) -> int:
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return 0
    return len(data) if isinstance(data, (dict, list)) else 0


def _history_results(entry: dict) -> tuple:
    """Stats and detailed results of a history entry (both shapes)."""
    results = entry.get("results") if isinstance(entry.get("results"), dict) else {}
    stats = entry.get("stats") or results.get("stats") or {}
    detailed = entry.get("detailed_results") or results.get("detailed_results") or {}
    return stats, detailed


def _history_answers(entry: dict) -> list:
    return [
        answer for answer in entry.get("answers") or [] if isinstance(answer, dict)
    ]


def _history_generated_answer(entry: dict) -> dict | None:
    """The newest generated answer of a history entry."""
    for answer in reversed(_history_answers(entry)):
        if answer.get("is_generative", True) and answer.get("generated_answer"):
            return answer
    if entry.get("generated_answer"):
        return {"generated_answer": entry["generated_answer"]}
    return None


def history_row(entry) -> dict | None:
    """One search of the history panel."""
    if not isinstance(entry, dict) or entry.get("query_response_id") is None:
        return None
    stats, detailed = _history_results(entry)
    answer = _history_generated_answer(entry)
    rated = next(
        (
            item
            for item in reversed(_history_answers(entry))
            if item.get("rate_value") is not None
        ),
        None,
    )
    return {
        "id": entry["query_response_id"],
        "query": str(entry.get("query") or entry.get("query_str") or "").strip(),
        # when the search was made; an engine which does not know the field
        # yet leaves it empty and the panel shows no date
        "created_on": format_created_on_time(entry.get("created_on")),
        "collection_name": entry.get("collection_name"),
        "documents": _size(stats),
        "snippets": _size(detailed),
        "answered": answer is not None,
        "rate_value": rated.get("rate_value") if rated else None,
        "rate_value_max": (rated.get("rate_value_max") if rated else None)
        or constants.MAX_VAL_RATING_GENERATIVE_ANSWER,
    }


def fetch_search_history(token: str, collection_name: str) -> list | None:
    """Searches of the user in the collection; ``None`` when unavailable."""
    if not collection_name:
        return []
    try:
        response = sse_api_engine.search_history(
            token=token, collection_name=collection_name
        )
    except Exception:  # noqa: BLE001 - the history must not break the page
        logger.exception("Cannot fetch the search history")
        return None
    if not isinstance(response, dict) or response.get("status") is False:
        return None
    body = response.get("body") if isinstance(response.get("body"), dict) else {}
    rows = [row for row in map(history_row, body.get("history") or []) if row]
    rows = [
        row for row in rows if row["collection_name"] in (None, "", collection_name)
    ]
    return rows[:HISTORY_LIMIT]


def chat_history_row(entry: dict) -> dict | None:
    if not isinstance(entry, dict):
        return None
    chat_id = (
        entry.get("chat_id") if entry.get("chat_id") is not None else entry.get("id")
    )
    if chat_id is None:
        return None
    history_msgs = entry.get("chat_history") or entry.get("messages") or []
    if not isinstance(history_msgs, list):
        history_msgs = []

    first_user_msg = ""
    for msg in history_msgs:
        if isinstance(msg, dict) and msg.get("role") == "user":
            first_user_msg = str(
                msg.get("text") or msg.get("user_message") or ""
            ).strip()
            break

    title = str(
        entry.get("title")
        or entry.get("query")
        or first_user_msg
        or f"Czat #{chat_id}"
    ).strip()
    created_raw = entry.get("created_on")
    if not created_raw and history_msgs and isinstance(history_msgs[0], dict):
        created_raw = history_msgs[0].get("date_time")

    # the newest message tells when the chat was last used; the list is
    # ordered by it (and falls back to the creation date / id)
    last_raw = None
    if history_msgs and isinstance(history_msgs[-1], dict):
        last_raw = history_msgs[-1].get("date_time")

    return {
        "id": chat_id,
        "title": title,
        "created_on": format_created_on_time(created_raw),
        "collection_name": entry.get("collection_name") or entry.get("collection"),
        "collection_names": entry.get("collection_names") or [],
        "multi_collection_mode": entry.get("multi_collection_mode"),
        "messages_count": len(history_msgs),
        "chat_history": history_msgs,
        "sort_key": (str(last_raw or created_raw or ""), str(chat_id).zfill(12)),
    }


def _chat_matches_collections(row: dict, collection_names: list[str]) -> bool:
    if not collection_names:
        return True
    selected = {str(name) for name in collection_names}
    primary = row.get("collection_name")
    if primary in selected:
        return True
    saved = row.get("collection_names")
    if isinstance(saved, list):
        return any(str(name) in selected for name in saved)
    return False


def fetch_chat_history(
    token: str,
    collection_name: str | None = None,
    collection_names: list[str] | None = None,
) -> list | None:
    """Chats of the user; ``None`` when unavailable."""
    try:
        response = sse_api_engine.list_chats(token=token)
    except Exception:  # noqa: BLE001
        logger.exception("Cannot fetch chat history")
        return None
    if not isinstance(response, dict) or response.get("status") is False:
        return None
    body = response.get("body") if isinstance(response.get("body"), dict) else {}
    raw_history = body.get("history") or body.get("chats") or []
    rows = [row for row in map(chat_history_row, raw_history) if row]
    selected_names = [str(name) for name in (collection_names or []) if str(name)]
    if collection_name and not selected_names:
        selected_names = [str(collection_name)]
    if selected_names:
        rows = [
            row for row in rows if _chat_matches_collections(row, selected_names)
        ]
    # newest first: ISO timestamps sort lexicographically, ids break ties
    rows.sort(key=lambda row: row["sort_key"], reverse=True)
    return rows[:HISTORY_LIMIT]


def fetch_chat_by_id(token: str, chat_id: int) -> dict | None:
    try:
        response = sse_api_engine.list_chats(token=token)
    except Exception:
        return None
    if not isinstance(response, dict) or response.get("status") is False:
        return None
    body = response.get("body") if isinstance(response.get("body"), dict) else {}
    raw_history = body.get("history") or body.get("chats") or []
    for item in raw_history:
        if isinstance(item, dict) and (
            item.get("chat_id") == chat_id or item.get("id") == chat_id
        ):
            return chat_history_row(item)
    return None


def _parse_generation_seconds(raw_val) -> float | None:
    if raw_val is None or raw_val == "":
        return None
    if isinstance(raw_val, (int, float)):
        return float(raw_val) if float(raw_val) > 0 else None
    text = str(raw_val).strip()
    if not text:
        return None
    try:
        val = float(text)
        return val if val > 0 else None
    except ValueError:
        pass
    parts = text.split(":")
    if len(parts) == 3:
        try:
            hours = int(parts[0])
            minutes = int(parts[1])
            seconds = float(parts[2])
            total = hours * 3600 + minutes * 60 + seconds
            return round(total, 2) if total > 0 else None
        except ValueError:
            return None
    return None


def format_chat_history_messages(raw_messages: list) -> list[dict]:
    """Turn serialized chat_history messages into display dicts with footnotes and sources."""
    by_id: dict[int, dict] = {}
    for m in raw_messages or []:
        if isinstance(m, dict) and m.get("id") is not None:
            try:
                by_id[int(m["id"])] = m
            except (TypeError, ValueError):
                pass

    messages: list[dict] = []
    last_user_state = None
    for m in raw_messages or []:
        if not isinstance(m, dict):
            continue
        role = m.get("role", "user")
        text = str(m.get("text") or m.get("user_message") or "")
        date_time = format_created_on_time(m.get("date_time"))

        if role == "user":
            last_user_state = m.get("state")
            messages.append(
                {
                    "id": m.get("id"),
                    "role": role,
                    "text": text,
                    "html": render_plain(text),
                    "date_time": date_time,
                }
            )
        else:
            state = m.get("state")
            if not state and m.get("prev_message") is not None:
                try:
                    prev_m = by_id.get(int(m["prev_message"]))
                    if prev_m:
                        state = prev_m.get("state")
                except (TypeError, ValueError):
                    pass
            if not state:
                state = last_user_state
            last_user_state = None

            fragments, answer_id, _rag_ran = extract_state_results(state)
            rag = (
                (state or {}).get("rag_message_state")
                if isinstance(state, dict)
                else None
            )
            ans_obj = rag.get("sse_answer") if isinstance(rag, dict) else None
            rate_value = (
                ans_obj.get("rate_value") if isinstance(ans_obj, dict) else None
            )

            gen_time = _parse_generation_seconds(m.get("generation_time"))
            if gen_time is None and isinstance(ans_obj, dict):
                gen_time = _parse_generation_seconds(ans_obj.get("generation_time"))

            if fragments:
                built = build_answer(text, fragments)
                messages.append(
                    {
                        "id": m.get("id"),
                        "role": role,
                        "text": text,
                        "html": built["html"],
                        "plain": built["plain"],
                        "groups": built["groups"],
                        "documents_used": built["documents_used"],
                        "fragments_count": built["fragments"],
                        "answer_id": answer_id,
                        "rate_value": rate_value,
                        "generation_time": gen_time,
                        "date_time": date_time,
                    }
                )
            else:
                messages.append(
                    {
                        "id": m.get("id"),
                        "role": role,
                        "text": text,
                        "html": render_plain(text),
                        "plain": text,
                        "groups": [],
                        "documents_used": 0,
                        "fragments_count": 0,
                        "answer_id": answer_id,
                        "rate_value": rate_value,
                        "generation_time": gen_time,
                        "date_time": date_time,
                    }
                )
    return messages


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #
@app.get("/", include_in_schema=False)
def index(request: Request):
    if get_token(request) is None:
        return RedirectResponse(url="/login", status_code=303)
    return RedirectResponse(url="/search", status_code=303)


# --- Home ------------------------------------------------------------------- #
@app.get("/home", include_in_schema=False)
def home(request: Request):
    redirect = require_login(request)
    if redirect is not None:
        return redirect
    return render_page(request, "home.html")


# --- Login ------------------------------------------------------------------ #
@app.get("/login", include_in_schema=False)
def login_page(request: Request):
    if get_token(request) is not None and get_username(request) is not None:
        return RedirectResponse(url="/search", status_code=303)
    return render_page(request, "login.html", username="")


@app.post("/login", include_in_schema=False)
def login_submit(
    request: Request,
    form: FormData = Depends(parsed_form),
):
    username = (form.get("username") or "").strip()
    password = form.get("password") or ""

    token = sse_api_engine.login(username=username, password=password)
    if token is None:
        return render_page(
            request,
            "login.html",
            error=translator(request)("login.invalid_credentials"),
            username=username,
        )

    request.session["sse_token"] = token
    request.session["sse_login"] = username
    clear_session_state(request)
    return RedirectResponse(url="/search", status_code=303)


@app.get("/lang/{code}", include_in_schema=False)
def switch_language(request: Request, code: str, next: str = "/"):
    """Remember the interface language and go back to the previous page."""
    response = RedirectResponse(url=safe_next_url(next), status_code=303)
    lang = i18n.normalize_language(code)
    if lang is not None:
        response.set_cookie(
            i18n.LANGUAGE_COOKIE,
            lang,
            max_age=60 * 60 * 24 * 365,
            samesite="lax",
            httponly=True,
        )
    return response


@app.get("/logout", include_in_schema=False)
def logout(request: Request):
    clear_session_state(request)
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)


# --- Knowledge base: collections, documents, adding content ----------------- #
# The three pages share one header with tabs and a collection switcher; the
# collection chosen on one of them is remembered for the others.
KB_COLLECTION = "kb_collection"


def kb_collection_name(request: Request, explicit: str = "") -> str:
    """Collection asked for in the request, else the last one used."""
    name = str(explicit or "").strip()
    if name:
        set_state(request, **{KB_COLLECTION: name})
        return name
    return get_state(request).get(KB_COLLECTION) or ""


def render_kb_page(
    request: Request, name: str, collection_name: str = "", **extra
) -> HTMLResponse:
    """Documents / add content tab of the selected collection."""
    token = get_token(request)
    context = fetch_manage_collection_context(
        token, kb_collection_name(request, collection_name)
    )
    if "error" in context:
        return render_api_error(request, context["error"])
    if name == "upload_documents.html":
        # The indexing forms show what the collection splits its texts with;
        # a collection without a declaration uses the defaults of the engine
        context["chunking_defaults"] = fetch_chunking_defaults(token)
    elif name == "manage_collection.html":
        active = context.get("active_coll_info")
        if active and active.get("is_owner", True):
            context.setdefault(
                "organisation_users",
                fetch_organisation_users(token, lang=translator(request).lang),
            )
        else:
            context.setdefault("organisation_users", [])
    return render_page(request, name, **{**context, **extra})


# --- Collections ------------------------------------------------------------ #
def models_info_by_name(models_info: list) -> dict:
    """``models_info`` of GET embedders / rerankers keyed by the model name.

    Each entry keeps ``max_model_length`` (``None`` = no limit known),
    ``vector_size`` (embedders only) and ``device``.
    """
    info = {}
    for entry in models_info or []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        info[name] = {
            "max_model_length": as_int(entry.get("max_model_length")),
            "vector_size": as_int(entry.get("vector_size")),
            "device": str(entry.get("device") or "").strip(),
        }
    return info


def render_collections_page(request: Request, **context) -> HTMLResponse:
    """List of the collections plus the form that creates a new one."""
    token = get_token(request)
    embedders = sse_api_engine.embedders(token=token, with_info=True)
    if not isinstance(embedders, dict) or "models" not in embedders:
        return render_api_error(request, embedders)
    rerankers = sse_api_engine.rerankers(token=token, with_info=True)
    if not isinstance(rerankers, dict) or "models" not in rerankers:
        return render_api_error(request, rerankers)

    data = fetch_collection_rows(token)
    if "error" in data:
        return render_api_error(request, data["error"])

    # The bar of the card: one status question per collection, so a running
    # job is visible from the list (the details stay on the documents page)
    for row in data["collections"]:
        row["indexing"] = collection_indexing(token, row["name"])

    remembered = kb_collection_name(request)
    names = [row["name"] for row in data["collections"]]
    return render_page(
        request,
        "collections.html",
        embedders=embedders["models"],
        embedder_info=models_info_by_name(embedders["models_info"]),
        rerankers=rerankers["models"],
        reranker_info=models_info_by_name(rerankers["models_info"]),
        chunking_defaults=fetch_chunking_defaults(token),
        collections=data["collections"],
        selected_collection=remembered if remembered in names else "",
        **context,
    )


@app.get("/collection", include_in_schema=False)
@app.get("/collections", include_in_schema=False)
def collections_page(request: Request):
    redirect = require_login(request)
    if redirect is not None:
        return redirect
    return render_collections_page(request)


@app.get("/collections/new", include_in_schema=False)
def new_collection_page(request: Request):
    """Old address of the form, which now lives on the Collections page."""
    return RedirectResponse(url="/collections#new-collection", status_code=303)


@app.post("/collections/new", include_in_schema=False)
def new_collection_submit(request: Request, form: FormData = Depends(parsed_form)):
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    token = get_token(request)
    username = get_username(request)
    t = translator(request)

    # The code name is what the person typed; the collection is created under
    # "<username>_<code name>" cleaned into an identifier Milvus accepts, and
    # app.js shows the same name while it is typed (core/naming.py).
    code_name = str(form.get("collection_name") or "")
    collection_params = {
        "collection_name": collection_full_name(username or "", code_name),
        "collection_display_name": form.get("collection_display_name", ""),
        "embedder_index_type": form.get("embedder_index_type", "IVF_FLAT"),
        "collection_description": form.get("collection_description", "")
        or f"Opis kolekcji {form.get('collection_display_name', '')}",
        "model_reranker": form.get("re_ranker_model", ""),
        "model_embedder": form.get("embedder_model", ""),
        "strict_chunking": form.get("strict_chunking") is not None,
    }

    # The form is re-rendered with what was typed when the chunking is refused
    form_values = {
        key: form.get(key, "")
        for key in (
            "collection_name",
            "collection_display_name",
            "collection_description",
            "embedder_index_type",
            "embedder_model",
            "re_ranker_model",
            MAX_TOKENS_KEY,
            OVERLAP_KEY,
        )
    }
    form_values["strict_chunking"] = collection_params["strict_chunking"]

    # "chunking" goes to the engine only when the user edited the prefilled
    # defaults (app.js flags it; the values rendered with the form are the
    # fallback), otherwise the collection follows the defaults of the engine
    submitted = parse_chunking(
        {
            MAX_TOKENS_KEY: form.get(MAX_TOKENS_KEY),
            OVERLAP_KEY: form.get(OVERLAP_KEY),
        }
    )
    rendered = parse_chunking(
        {
            MAX_TOKENS_KEY: form.get("chunking_default_max"),
            OVERLAP_KEY: form.get("chunking_default_overlap"),
        }
    )
    edited = submitted is not None and (
        form.get("chunking_edited") == "1" or submitted != rendered
    )
    if edited:
        if not 0 <= submitted[OVERLAP_KEY] < submitted[MAX_TOKENS_KEY]:
            return render_collections_page(
                request,
                error=t("collections.chunking_overlap_error"),
                chunking_error={"code": "overlap"},
                form_values=form_values,
            )
        collection_params["chunking"] = submitted

    result = sse_api_engine.new_collection(
        token=token, collection_params=collection_params, lang=t.lang
    )
    if not result.get("status"):
        problem = chunking_error(result)
        if problem is not None:
            return render_collections_page(
                request,
                error=problem["message"] or t("collections.chunking_too_long"),
                chunking_error=problem,
                form_values=form_values,
            )
        return render_api_error(request, result)

    # The engine answers with the chunking the collection was created with
    body = result.get("body") if isinstance(result.get("body"), dict) else {}
    created = dict(collection_params)
    # The engine answers with the name it stored; an older one may name none
    created["collection_name"] = (
        str(body.get("collection_name") or "").strip() or created["collection_name"]
    )
    created["name_cleaned"] = not is_clean_collection_name(code_name)
    created["chunking"] = parse_chunking(
        body.get("chunking")
    ) or collection_params.get("chunking")
    if "strict_chunking" in body:
        created["strict_chunking"] = bool(body.get("strict_chunking"))

    return render_collections_page(
        request, success=t("collections.created"), created=created
    )


@app.post("/collections/delete", include_in_schema=False)
def delete_collection_submit(
    request: Request, form: FormData = Depends(parsed_form)
):
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    token = get_token(request)
    collection_name = (form.get("collection_name") or "").strip()
    if not collection_name:
        return RedirectResponse(url="/collections", status_code=303)

    result = sse_api_engine.delete_collection(
        token=token, collection_name=collection_name
    )
    if not result.get("status"):
        return render_api_error(request, result)

    if get_state(request).get(KB_COLLECTION) == collection_name:
        set_state(request, **{KB_COLLECTION: None})

    t = translator(request)
    return render_collections_page(
        request,
        deleted={
            "title": t("collections.deleted_success", name=collection_name),
            "note": t("collections.deleted_note"),
        },
    )


# --- Manage Collection ---------------------------------------------------- #
@app.get("/collections/manage", include_in_schema=False)
def manage_collection_page(request: Request):
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    return render_kb_page(
        request,
        "manage_collection.html",
        request.query_params.get("collection_name", ""),
    )


def collection_details_form(form: FormData) -> dict:
    """The two editable texts of the details card of the manage page.

    A field the form did not carry is ``None`` and the engine leaves that text
    alone; a field it carried empty was sent empty, which for the description
    clears it and for the display name is refused (a collection which has no
    display name of its own is read under its technical name).
    """

    def text(key: str) -> str | None:
        raw = form.get(key)
        return None if raw is None else str(raw).strip()

    return {
        "display_name": text("collection_display_name"),
        "description": text("collection_description"),
    }


@app.post("/collections/manage/details", include_in_schema=False)
def manage_collection_details_submit(
    request: Request, form: FormData = Depends(parsed_form)
):
    """Change what a collection is read under: its display name and its
    description.

    The technical name is not one of them - it is the name of the collection
    in Milvus as well, so renaming it would mean recreating every vector - so
    only the two texts of the card reach the engine (``POST
    api/update_collection``). app.js sends the form as JSON and keeps the page
    as it is; without JS the page comes back with a message and with the texts
    as they were typed.
    """
    wants_json = "application/json" in request.headers.get("accept", "")
    redirect = require_login(request)
    if redirect is not None:
        if wants_json:
            return JSONResponse({"status": False, "login": True}, status_code=401)
        return redirect

    token = get_token(request)
    t = translator(request)
    collection_name = (form.get("collection_name") or "").strip()
    if not collection_name:
        if wants_json:
            return JSONResponse(
                {"status": False, "error": t("manage.details_error")},
                status_code=400,
            )
        return RedirectResponse(url="/collections/manage", status_code=303)

    details = collection_details_form(form)

    def refused(message: str, status_code: int = 400):
        """The reason, answered as JSON or with the page and the typed texts."""
        if wants_json:
            return JSONResponse(
                {"status": False, "error": message}, status_code=status_code
            )
        return render_kb_page(
            request,
            "manage_collection.html",
            collection_name,
            error=message,
            details_error=message,
            details_draft=details,
        )

    # The ceilings of the engine, checked here so that a text which is too
    # long is not sent only to be answered with "invalid parameters"
    name = details["display_name"]
    description = details["description"]
    if name is not None:
        if not name:
            return refused(t("manage.details_name_required"))
        if len(name) > constants.MAX_COLLECTION_DISPLAY_NAME_LENGTH:
            return refused(
                t(
                    "manage.details_name_too_long",
                    limit=constants.MAX_COLLECTION_DISPLAY_NAME_LENGTH,
                )
            )
    if (
        description is not None
        and len(description) > constants.MAX_COLLECTION_DESCRIPTION_LENGTH
    ):
        return refused(
            t(
                "manage.details_description_too_long",
                limit=constants.MAX_COLLECTION_DESCRIPTION_LENGTH,
            )
        )

    result = sse_api_engine.update_collection(
        token=token,
        collection_name=collection_name,
        display_name=name,
        description=description,
        lang=t.lang,
    )
    if not (isinstance(result, dict) and result.get("status")):
        message, status_code = collection_details_error(result, t)
        return refused(message, status_code)

    body = result.get("body") if isinstance(result.get("body"), dict) else {}
    message = t("manage.details_saved")
    if wants_json:
        return JSONResponse(
            {
                "status": True,
                "message": message,
                "collection_name": collection_name,
                # What the engine stores, which is what the page shows from
                # then on (an older engine may answer with nothing)
                "display_name": str(body.get("display_name") or name or "").strip(),
                "description": str(body.get("description") or ""),
            }
        )
    return render_kb_page(
        request,
        "manage_collection.html",
        collection_name,
        success=message,
    )


def _sharing_summary_message(t, sharing: dict) -> str:
    scope = str(sharing.get("scope") or "private")
    perm = str(sharing.get("permission") or "read")
    perm_label = (
        t("sharing.perm_write_short")
        if perm == "write"
        else t("sharing.perm_read_short")
    )
    if scope == "organisation":
        return t("sharing.saved_organisation", permission=perm_label)
    if scope == "users":
        count = int(
            sharing.get("shared_users_count")
            or len(sharing.get("shared_users") or [])
        )
        return t(
            "sharing.saved_users",
            users=t.plural("sharing.users_count", count),
            permission=perm_label,
        )
    return t("sharing.saved_private")


@app.post("/collections/manage/sharing", include_in_schema=False)
def manage_sharing_submit(request: Request, form: FormData = Depends(parsed_form)):
    """Configure collection sharing (private / whole organisation / selected users)."""
    wants_json = "application/json" in request.headers.get("accept", "")
    redirect = require_login(request)
    if redirect is not None:
        if wants_json:
            return JSONResponse({"status": False, "login": True}, status_code=401)
        return redirect

    token = get_token(request)
    t = translator(request)
    collection_name = (form.get("collection_name") or "").strip()
    if not collection_name:
        if wants_json:
            return JSONResponse(
                {"status": False, "error": t("sharing.error_save")}, status_code=400
            )
        return RedirectResponse(url="/collections/manage", status_code=303)

    scope = (form.get("scope") or "private").strip()
    if scope not in ("private", "organisation", "users"):
        scope = "private"
    permission = (form.get("permission") or "read").strip()
    if permission not in ("read", "write"):
        permission = "read"

    usernames: list[str] = []
    for key in ("usernames[]", "usernames"):
        for raw_u in form.getlist(key):
            cleaned = str(raw_u or "").strip()
            if cleaned and cleaned not in usernames:
                usernames.append(cleaned)

    draft = {
        "scope": scope,
        "permission": permission,
        "shared_users": usernames,
    }

    if scope == "users" and not usernames:
        msg = t("sharing.error_no_users")
        if wants_json:
            return JSONResponse(
                {"status": False, "code": "no_users", "error": msg},
                status_code=400,
            )
        return render_kb_page(
            request,
            "manage_collection.html",
            collection_name,
            error=msg,
            sharing_error=msg,
            sharing_draft=draft,
        )

    result = sse_api_engine.set_collection_sharing(
        token=token,
        collection_name=collection_name,
        scope=scope,
        permission=permission,
        usernames=usernames if scope == "users" else [],
        lang=t.lang,
    )
    ok = isinstance(result, dict) and bool(result.get("status"))
    if not ok:
        problem = sharing_error_info(result)
        if problem is not None:
            key_map = {
                "no_users": "sharing.error_no_users",
                "user_not_found": "sharing.error_user_not_found",
                "not_owner": "sharing.error_not_owner",
            }
            msg = problem["message"] or t(
                key_map.get(problem["code"], "sharing.error_save")
            )
            http_status = 403 if problem["code"] == "not_owner" else 400
        else:
            msg = t("sharing.error_save")
            http_status = 400
        if wants_json:
            return JSONResponse(
                {"status": False, "error": msg}, status_code=http_status
            )
        return render_kb_page(
            request,
            "manage_collection.html",
            collection_name,
            error=msg,
            sharing_error=msg,
            sharing_draft=draft,
        )

    body = result.get("body") if isinstance(result.get("body"), dict) else {}
    updated_sharing = collection_sharing(
        {"is_owner": True, "sharing": body.get("sharing")}
    )["sharing"]
    summary = _sharing_summary_message(t, updated_sharing)
    if wants_json:
        return JSONResponse(
            {
                "status": True,
                "message": summary,
                "sharing": updated_sharing,
            }
        )
    return render_kb_page(
        request,
        "manage_collection.html",
        collection_name,
        success=summary,
    )


@app.get("/collections/documents/preview", include_in_schema=False)
def document_preview_page(request: Request):
    """The whole text of one document, opened in a new window from a row of the
    documents tab; ``?download=1`` answers with the text as a .txt file.

    The content always comes from the engine (``GET api/document_content``), so
    the preview shows the document as it was indexed, not the upload form.
    """
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    token = get_token(request)
    collection_name = request.query_params.get("collection_name", "").strip()
    document_name = request.query_params.get("document_name", "").strip()
    if not collection_name or not document_name:
        return RedirectResponse(url="/collections/manage", status_code=303)

    preview = fetch_document_preview(token, collection_name, document_name)
    text = preview.get("text") or ""

    if request.query_params.get("download") == "1":
        filename = preview_filename(document_name)
        return PlainTextResponse(
            text,
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
            },
        )

    # the window reads the document, the download above hands out the text of
    # the engine as it is
    shown = preview_text(text)
    limit = constants.DOCUMENT_PREVIEW_MAX_CHARS
    truncated = len(shown) > limit
    # the pages are only rendered for a document shown in full
    pages = (
        []
        if truncated
        else [
            {"page": page["page"], "text": preview_text(page["text"])}
            for page in preview.get("pages") or []
        ]
    )
    total_pages = preview.get("total_pages") or 0
    return render_page(
        request,
        "document_preview.html",
        collection_name=collection_name,
        document_name=document_name,
        relative_path=preview.get("relative_path", ""),
        pages=pages,
        # the engine served a window of pages of a longer document
        partial_window=bool(preview.get("partial"))
        and bool(pages)
        and total_pages > len(pages),
        total_pages=total_pages,
        pages_count=total_pages or len(pages),
        content=shown[:limit],
        characters=len(shown),
        characters_text=format_count(len(shown)),
        truncated=truncated,
        limit_text=format_count(limit),
        error=preview.get("error"),
        manage_url=f"/collections/manage?collection_name={quote(collection_name)}",
    )


@app.post("/collections/manage/add-text", include_in_schema=False)
def manage_add_text_submit(request: Request, form: FormData = Depends(parsed_form)):
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    token = get_token(request)
    t = translator(request)
    collection_name = (form.get("collection_name") or "").strip()
    filepath = (form.get("filepath") or "").strip() or "document.txt"
    category = (form.get("category") or "").strip()
    page_content = form.get("page_content") or ""

    indexing_options = parse_indexing_options(form)

    # Shape of one texts[] element expected by the engine
    # (sse_lib.options.text_document)
    texts = [
        {
            "filepath": filepath,
            "relative_filepath": filepath,
            "category": category,
            "pages": [{"page_content": page_content}],
        }
    ]

    result = sse_api_engine.add_and_index_texts(
        token=token,
        collection_name=collection_name,
        texts=texts,
        indexing_options=indexing_options,
        lang=t.lang,
    )
    if not result.get("status"):
        if is_read_only_error(result):
            return render_kb_page(
                request,
                "upload_documents.html",
                collection_name,
                add_method="text",
                error=t("sharing.read_only_upload_error"),
            )
        problem = chunking_error(result)
        if problem is not None:
            # Back to the text form with the typed text and the refused
            # chunking marked (see indexing_options_feedback)
            return render_kb_page(
                request,
                "upload_documents.html",
                collection_name,
                add_method="text",
                error=problem["message"] or t("upload.chunking_refused"),
                chunking_error=indexing_options_feedback(
                    problem, "text", indexing_options
                ),
                text_draft={
                    "filepath": filepath,
                    "category": category,
                    "page_content": page_content,
                },
            )
        return render_api_error(request, result)

    body = result.get("body") or {}
    indexed_chunks = body.get("indexed_chunks", 1)
    # "async": true - the engine only queued the text, a worker indexes it
    queued = bool(body.get("async"))

    return render_kb_page(
        request,
        "upload_documents.html",
        collection_name,
        add_method="text",
        success=(
            t("manage.add_text_queued")
            if queued
            else t("manage.add_text_success", chunks=indexed_chunks)
        ),
        # The panel of the job just submitted is shown also when it has already
        # finished (indexing in the request ends before this line is reached)
        indexing_show=True,
    )


@app.post("/collections/manage/delete-documents", include_in_schema=False)
def manage_delete_documents_submit(
    request: Request, form: FormData = Depends(parsed_form)
):
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    token = get_token(request)
    t = translator(request)
    collection_name = (form.get("collection_name") or "").strip()

    single_doc = (form.get("document_name") or "").strip()
    selected_docs = [d.strip() for d in form.getlist("documents[]") if d.strip()]

    doc_names = [single_doc] if single_doc else selected_docs
    if not doc_names:
        return RedirectResponse(
            url=f"/collections/manage?collection_name={collection_name}",
            status_code=303,
        )

    result = sse_api_engine.delete_documents(
        token=token,
        collection_name=collection_name,
        document_names=doc_names,
    )
    if not result.get("status"):
        return render_api_error(request, result)

    body = result.get("body") or {}
    deleted = body.get("deleted") or {}
    docs_count = deleted.get("documents", len(doc_names))
    texts_count = deleted.get("texts", 0)
    vectors_count = body.get("deleted_vectors", 0)

    return render_kb_page(
        request,
        "manage_collection.html",
        collection_name,
        deleted={
            "title": t.plural("manage.deleted_docs", docs_count),
            "items": doc_names,
            "stats": [
                t.plural("manage.deleted_chunks", texts_count),
                t.plural("manage.deleted_vectors", vectors_count),
            ],
        },
    )


TRUE_VALUES = ("1", "true", "on", "yes")


@app.post("/collections/manage/visibility", include_in_schema=False)
def manage_visibility_submit(
    request: Request, form: FormData = Depends(parsed_form)
):
    """Enable / disable documents in the search (switch of a document row or
    the bulk buttons). app.js asks for JSON and updates the row in place."""
    wants_json = "application/json" in request.headers.get("accept", "")
    redirect = require_login(request)
    if redirect is not None:
        if wants_json:
            return JSONResponse({"status": False, "login": True}, status_code=401)
        return redirect

    token = get_token(request)
    t = translator(request)
    collection_name = (form.get("collection_name") or "").strip()
    flag = form.get("use_in_search")
    if flag is None:
        flag = request.query_params.get("use_in_search", "")
    use_in_search = str(flag).strip().lower() in TRUE_VALUES

    single_doc = (form.get("toggle_document") or "").strip()
    selected_docs = [d.strip() for d in form.getlist("documents[]") if d.strip()]
    doc_names = [single_doc] if single_doc else selected_docs
    if not collection_name or not doc_names:
        if wants_json:
            return JSONResponse(
                {"status": False, "error": t("manage.visibility_error")},
                status_code=400,
            )
        return RedirectResponse(
            url=f"/collections/manage?collection_name={collection_name}",
            status_code=303,
        )

    result = sse_api_engine.set_documents_use_in_search(
        token=token,
        collection_name=collection_name,
        document_names=doc_names,
        use_in_search=use_in_search,
    )
    ok = isinstance(result, dict) and bool(result.get("status"))
    if not ok:
        if wants_json:
            return JSONResponse(
                {
                    "status": False,
                    "error": t("manage.visibility_error"),
                    "errors": (
                        result.get("errors", []) if isinstance(result, dict) else []
                    ),
                },
                status_code=502,
            )
        return render_api_error(request, result)

    body = result.get("body") or {}
    not_found = [str(name) for name in body.get("not_found") or []]
    changed = [name for name in doc_names if name not in not_found]
    updated = body.get("updated_documents", len(changed))
    message = t.plural(
        (
            "manage.visibility_enabled"
            if use_in_search
            else "manage.visibility_disabled"
        ),
        updated,
    )

    if wants_json:
        return JSONResponse(
            {
                "status": True,
                "use_in_search": use_in_search,
                "documents": changed,
                "not_found": not_found,
                "message": message,
            }
        )
    return render_kb_page(
        request,
        "manage_collection.html",
        collection_name,
        success=message,
    )


@app.post("/collections/manage/delete-texts", include_in_schema=False)
def manage_delete_texts_submit(
    request: Request, form: FormData = Depends(parsed_form)
):
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    token = get_token(request)
    t = translator(request)
    collection_name = (form.get("collection_name") or "").strip()
    chunk_ids_str = form.get("chunk_ids") or ""

    chunk_ids = []
    for part in re.split(r"[,\s]+", chunk_ids_str.strip()):
        if part.isdigit():
            chunk_ids.append(int(part))

    if not chunk_ids:
        return RedirectResponse(
            url=f"/collections/manage?collection_name={collection_name}",
            status_code=303,
        )

    result = sse_api_engine.delete_texts(
        token=token,
        collection_name=collection_name,
        chunk_ids=chunk_ids,
    )
    if not result.get("status"):
        return render_api_error(request, result)

    body = result.get("body") or {}
    deleted = body.get("deleted") or {}
    texts_count = deleted.get("texts", len(chunk_ids))
    vectors_count = body.get("deleted_vectors", 0)
    not_found = {str(chunk_id) for chunk_id in body.get("not_found") or []}

    return render_kb_page(
        request,
        "manage_collection.html",
        collection_name,
        deleted={
            "title": t.plural("manage.deleted_texts", texts_count),
            "items": [
                f"#{chunk_id}"
                for chunk_id in chunk_ids
                if str(chunk_id) not in not_found
            ],
            "stats": [t.plural("manage.deleted_vectors", vectors_count)],
            "note": (
                t(
                    "manage.not_found",
                    ids=", ".join(f"#{chunk_id}" for chunk_id in sorted(not_found)),
                )
                if not_found
                else ""
            ),
        },
    )


# --- Upload documents ------------------------------------------------------- #
def indexing_options_feedback(problem: dict, form_name: str, options: dict) -> dict:
    """Context of ``partials/indexing_options.html`` after a refused indexing.

    ``form_name`` (``files`` / ``text``) says which of the two forms was sent;
    ``requested`` keeps the chunking the user asked for, so that a too long
    chunk can be shown (``too_long``). After a ``mismatch`` the form goes back
    to the settings of the collection, the only ones a strict collection
    accepts.
    """
    return {**problem, "form": form_name, "requested": parse_chunking(options)}


@app.get("/documents/upload", include_in_schema=False)
def upload_documents_page(request: Request):
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    return render_kb_page(
        request,
        "upload_documents.html",
        request.query_params.get("collection_name", ""),
    )


@app.post("/documents/upload", include_in_schema=False)
def upload_documents_submit(
    request: Request, form: FormData = Depends(parsed_upload_form)
):
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    token = get_token(request)
    t = translator(request)
    collection_name = form.get("collection_name", "")
    uploaded_files = [
        item
        for item in form.getlist("files[]")
        if isinstance(item, UploadFile) and item.filename
    ]

    def page(**kwargs):
        return render_kb_page(
            request, "upload_documents.html", collection_name, **kwargs
        )

    if not uploaded_files:
        return page(error=t("upload.error_no_files"))
    if len(uploaded_files) > MAX_UPLOAD_FILES:
        return page(error=t("upload.error_too_many_files", limit=MAX_UPLOAD_FILES))

    metadata_parts = [
        item
        for item in form.getlist("file_metadata_file")
        if not (
            isinstance(item, UploadFile) and item.filename == "" and item.size == 0
        )
    ]
    metadata_file = None
    if metadata_parts:
        candidate = metadata_parts[0]
        if (
            len(metadata_parts) != 1
            or not isinstance(candidate, UploadFile)
            or not (candidate.filename or "").lower().endswith(".json")
        ):
            return page(error=t("upload.metadata_error_file"), metadata_error=True)
        if candidate.size is not None and candidate.size > MAX_METADATA_FILE_BYTES:
            return page(error=t("upload.metadata_error_size"), metadata_error=True)
        metadata_file = candidate

    # Forward the original file. The engine alone validates the JSON mapping
    # against the parsed document filenames before storing anything.
    indexing_options = parse_indexing_options(form)
    upload_response = sse_api_engine.upload_files(
        token=token,
        files_to_upload=uploaded_files,
        collection_name=collection_name,
        indexing_options=indexing_options,
        lang=t.lang,
        file_metadata_file=metadata_file,
    )
    if upload_response is None or upload_response.get("status") is False:
        if is_read_only_error(upload_response):
            return page(
                add_method="files",
                error=t("sharing.read_only_upload_error"),
            )
        if metadata_file is not None and (
            UPLOAD_REJECTED_CODES & engine_error_codes(upload_response)
        ):
            return page(error=t("upload.metadata_error_rejected"))
        problem = chunking_error(upload_response)
        if problem is not None:
            return page(
                add_method="files",
                error=problem["message"] or t("upload.chunking_refused"),
                chunking_error=indexing_options_feedback(
                    problem, "files", indexing_options
                ),
            )
        return page(error=t("upload.error_upload"))

    body = (
        upload_response.get("body")
        if isinstance(upload_response.get("body"), dict)
        else {}
    )
    return page(
        # "async": true - the files are stored, a worker indexes them now
        success=t("upload.queued") if body.get("async") else t("upload.success"),
        uploaded={
            "collection_name": collection_name,
            "files": len(uploaded_files),
            # None = the texts were split as the collection declares
            "chunking": parse_chunking(indexing_options),
        },
        # see manage_add_text_submit: the panel of the submitted job is shown
        indexing_show=True,
    )


# --- Semantic search engine ------------------------------------------------- #
@app.get("/search", include_in_schema=False)
def search_page(request: Request):
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    params = get_search_params(request)
    if request.query_params.get("clear"):
        # "Clear" empties the question and the instruction, other options stay
        params.values.pop("prompt", None)
        set_state(request, **{LAST_SEARCH_PARAMS: params.values or None})

    query_coll = request.query_params.get("collection_name")
    explicit_colls = [
        str(value).strip()
        for value in request.query_params.getlist("collection_names")
        if str(value).strip()
    ]
    remembered_colls = params.values.get("collection_names") or []
    if explicit_colls:
        selected_collections = explicit_colls
    elif query_coll:
        selected_collections = [query_coll]
    else:
        selected_collections = [
            str(c).strip() for c in remembered_colls if str(c).strip()
        ]
        if not selected_collections:
            legacy = params.value("collection_name", "")
            selected_collections = [legacy] if legacy else []
    # A repeated checkbox or a stale session must never search a collection
    # twice; the first selection is also the collection of the query banner.
    selected_collections = list(dict.fromkeys(selected_collections))
    collection_name = selected_collections[0] if selected_collections else ""

    multi_collection_mode = request.query_params.get(
        "multi_collection_mode"
    ) or params.value("multi_collection_mode", "global_limit")
    if multi_collection_mode not in MULTI_COLLECTION_MODES:
        multi_collection_mode = "global_limit"

    token = get_token(request)
    data = fetch_page_context(token, selected_collections)
    if "error" in data:
        return render_api_error(request, data["error"])
    t = translator(request)
    selected_collection_labels = collection_labels(
        data.get("collections", []), selected_collections
    )
    delete_status = request.query_params.get("history_delete")
    return render_page(
        request,
        "search.html",
        selected_collection=collection_name,
        selected_collections=selected_collections,
        selected_collection_labels=selected_collection_labels,
        multi_collection_mode=multi_collection_mode,
        prompt=params.value("prompt", ""),
        search_params=panel_search_params(
            params, selected_collections, data.get("collection_settings")
        ),
        history=fetch_search_history(token, collection_name),
        success=t("history.deleted") if delete_status == "success" else None,
        error=t("history.delete_failed") if delete_status == "error" else None,
        **data,
    )


@app.get("/search/params/reset", include_in_schema=False)
def search_params_reset(request: Request):
    """Forget the remembered sidebar options (back to the defaults).

    ``params_reset=1`` tells the browser to drop its own copy of the sidebar
    (app.js remembers the fields and the folded groups in local storage).
    """
    redirect = require_login(request)
    if redirect is not None:
        return redirect
    set_state(request, **{LAST_SEARCH_PARAMS: None})
    collection_name = request.query_params.get("collection_name", "")
    next_url = str(request.query_params.get("next") or "/search")
    if not (next_url == "/search" or next_url == "/chat"):
        next_url = "/search"
    query = {"collection_name": collection_name} if collection_name else {}
    query["params_reset"] = "1"
    return RedirectResponse(url=next_url + "?" + urlencode(query), status_code=303)


class SearchParams:
    """Options of the last search, used to fill the parameters sidebar again.

    ``values`` maps a form field to its submitted values. Empty means that
    nothing was submitted yet and the template defaults apply.
    """

    # Filters whose options depend on the selected collections.
    COLLECTION_FIELDS = ("categories", "documents")

    def __init__(self, values: dict[str, list[str]] | None = None) -> None:
        self.values = values or {}

    @classmethod
    def from_form(cls, form: FormData) -> "SearchParams":
        values: dict[str, list[str]] = {}
        for key in form.keys():
            if key == "question":
                continue
            texts = [value for value in form.getlist(key) if isinstance(value, str)]
            if texts:
                values[key] = texts
        return cls(values)

    def __bool__(self) -> bool:
        return bool(self.values)

    def value(self, name: str, default=""):
        texts = [text for text in self.values.get(name, []) if text != ""]
        return texts[0] if texts else default

    def checked(self, name: str, default: bool = False) -> bool:
        return name in self.values if self.values else default

    def selected(self, name: str, value) -> bool:
        return str(value) in self.values.get(name, [])

    def for_selection(self, names: list[str]) -> "SearchParams":
        """Copy without the filters when the collection selection differs."""
        if set(self.selection()) == set(names):
            return self
        return SearchParams(
            {
                key: texts
                for key, texts in self.values.items()
                if key not in self.COLLECTION_FIELDS
            }
        )

    def selection(self) -> list[str]:
        """The collections these options were chosen for."""
        names = [
            text.strip()
            for text in self.values.get("collection_names", [])
            if text.strip()
        ]
        if not names:
            primary = self.value("collection_name", "")
            names = [primary] if primary else []
        return list(dict.fromkeys(names))


#: Switches of the panel which are not settings of a collection, with their
#: template defaults that are on (the others default to off): kept when the
#: panel is filled with the settings of a collection.
UI_SWITCH_DEFAULTS = {"use_rag_supervisor": ["on"]}


def panel_search_params(
    params: SearchParams, selection: list[str], settings: dict | None
) -> SearchParams:
    """The parameters panel shown for the selected collections.

    The panel remembered from the last search (or the last saving) is shown
    again when it was chosen for the same collections.  Another selection
    shows the settings of its collections instead - what they saved, the
    defaults for the rest, merged for several collections - while the
    switches which are not settings of a collection (generative answer on or
    off, ...) stay as they were.  An engine without collection settings
    (``settings`` is ``None``) keeps the old behaviour.
    """
    if not settings:
        return params.for_selection(selection)
    if params and set(params.selection()) == set(selection):
        return params
    if params:
        values = {
            key: list(texts)
            for key, texts in params.values.items()
            if key not in collection_settings.FIELDS
        }
    else:
        values = {key: list(texts) for key, texts in UI_SWITCH_DEFAULTS.items()}
    values.update(
        collection_settings.form_values(
            collection_settings.expected_fields(settings, selection)
        )
    )
    return SearchParams(values)


def get_search_params(request: Request) -> SearchParams:
    return SearchParams(get_state(request).get(LAST_SEARCH_PARAMS))


def remember_search_params(
    request: Request, form: FormData, overrides: dict | None = None
) -> SearchParams:
    """Remember the sidebar of the last search, with server-side corrections.

    ``overrides`` holds the normalized collection selection / mode: a legacy
    POST with only ``collection_name`` must still restore one checked box on
    the next visit to ``/search``.
    """
    params = SearchParams.from_form(form)
    for key, value in (overrides or {}).items():
        if isinstance(value, (list, tuple)):
            params.values[key] = [str(item) for item in value]
        elif value is not None:
            params.values[key] = [str(value)]
    set_state(request, **{LAST_SEARCH_PARAMS: params.values})
    return params


@app.post("/search", include_in_schema=False)
def search_submit(request: Request, form: FormData = Depends(parsed_form)):
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    token = get_token(request)
    t = translator(request)
    raw_coll_names = form.getlist("collection_names")
    collection_names = [str(c).strip() for c in raw_coll_names if str(c).strip()]
    collection_name = str(form.get("collection_name", "") or "").strip()
    if not collection_names and collection_name:
        collection_names = [collection_name]
    collection_names = list(dict.fromkeys(collection_names))
    # The checkboxes are authoritative; the hidden native <select> exists only
    # for clients without JavaScript and for the legacy single-collection API.
    collection_name = collection_names[0] if collection_names else ""

    multi_collection_mode = str(
        form.get("multi_collection_mode", "global_limit") or "global_limit"
    )
    if multi_collection_mode not in MULTI_COLLECTION_MODES:
        multi_collection_mode = "global_limit"

    question = form.get("question", "")
    prompt = form.get("prompt", "")

    options = parse_search_form(form)
    search_options = options["search_options"]
    answer_options = options["answer_options"]
    run_models_options = options["run_models_options"]
    if len(collection_names) > 1:
        # A nonempty picker is an explicit filter across the selection. With
        # no choice, keep the filters defined in each collection's profile.
        for field in SearchParams.COLLECTION_FIELDS:
            if not search_options[field]:
                search_options.pop(field)
    # The sidebar keeps the chosen options instead of the defaults
    search_params = remember_search_params(
        request,
        form,
        overrides={
            "collection_names": collection_names,
            "collection_name": collection_name,
            "multi_collection_mode": multi_collection_mode,
        },
    )

    def page(**kwargs):
        data = fetch_page_context(token, collection_names)
        if "error" in data:
            return render_api_error(request, data["error"])
        return render_page(
            request,
            "search.html",
            selected_collection=collection_name,
            selected_collections=collection_names,
            selected_collection_labels=collection_labels(
                data.get("collections", []), collection_names
            ),
            multi_collection_mode=multi_collection_mode,
            question=question,
            prompt=prompt,
            search_params=search_params,
            # Fetched after the search, so the new one is already listed
            history=fetch_search_history(token, collection_name),
            **{**data, **kwargs},
        )

    if not collection_names:
        return page(error=t("search.error_no_collection"))

    if not question or not len(question.strip()):
        return page(error=t("search.error_empty_question"))

    results = sse_api_engine.search_answer_with_options(
        token=token,
        collection_name=(
            collection_names if len(collection_names) > 1 else collection_name
        ),
        question=question,
        options=search_options,
        multi_collection_mode=multi_collection_mode,
    )
    if results.get("status") is False:
        return render_api_error(request, results)

    if "body" not in results or "results" not in results["body"]:
        return page(error=t("search.error_no_results_section"))

    if not len(results["body"]["results"]):
        return page(warning=t("search.warning_no_results"))

    body = results["body"]
    stats = []
    detailed = []
    try:
        if "stats" in body["results"]:
            stats = prepare_stats_dataframe(body["results"]["stats"])
        if "detailed_results" in body["results"]:
            detailed = prepare_detailed_results_dataframe(
                body["results"]["detailed_results"]
            )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Cannot prepare results dataframes")
        return page(error=t("search.error_prepare", error=exc))

    qa_results = []
    if run_models_options["use_qa_extractive"]:
        # Extractive QA is handled on the engine side
        pass

    # The generative answer is not awaited here: the results are shown right
    # away and the page fetches the answer from /search/generate afterwards.
    generation_id = None
    set_state(request, **{LAST_QUERY_RESPONSE_ID: None})
    if run_models_options["use_qa_generative"]:
        generation_id = add_pending_generation(
            request,
            {
                "query_response_id": body["query_response_id"],
                "prompt": prompt,
                "answer_options": answer_options,
            },
        )

    return page(
        stats=stats,
        detailed=detailed,
        qa_results=qa_results,
        generation_id=generation_id,
        history_current=body.get("query_response_id"),
    )


# Searches waiting for their generative answer (per browser session). A few
# are kept so that searches run in parallel tabs do not cancel each other.
MAX_PENDING_GENERATIONS = 5


def add_pending_generation(request: Request, job: dict) -> str:
    generation_id = uuid.uuid4().hex
    pending = dict(get_state(request).get(PENDING_GENERATIONS) or {})
    pending[generation_id] = job
    while len(pending) > MAX_PENDING_GENERATIONS:
        pending.pop(next(iter(pending)))
    set_state(request, **{PENDING_GENERATIONS: pending})
    return generation_id


def pop_pending_generation(request: Request, generation_id: str) -> dict | None:
    pending = dict(get_state(request).get(PENDING_GENERATIONS) or {})
    job = pending.pop(generation_id, None)
    set_state(request, **{PENDING_GENERATIONS: pending})
    return job


@app.post("/search/generate", include_in_schema=False)
def search_generate(request: Request, form: FormData = Depends(parsed_form)):
    """Generative answer of an already rendered search, as HTML fragments."""
    if require_login(request) is not None:
        return JSONResponse(
            {"status": False, "error": "unauthorized"}, status_code=401
        )

    t = translator(request)

    def fragment(status_code: int = 200, **context) -> JSONResponse:
        context.setdefault("t", t)
        env = templates.env
        answer_html = env.get_template("partials/generative_answer.html").render(
            **context
        )
        feedback_html = ""
        if context.get("last_response_id") is not None:
            feedback_html = env.get_template("partials/feedback.html").render(
                **context
            )
        return JSONResponse(
            {
                "status": status_code == 200,
                "answer_html": answer_html,
                "feedback_html": feedback_html,
            },
            status_code=status_code,
        )

    job = pop_pending_generation(request, str(form.get("generation_id") or ""))
    if job is None:
        return fragment(status_code=409, gen_error=t("search.answer_expired"))

    result = sse_api_engine.generative_answer_from_results(
        token=get_token(request),
        query_response_id=job["query_response_id"],
        query_prompt=job["prompt"],
        query_options=job["answer_options"],
    )
    if not isinstance(result, dict) or not result.get("status"):
        errors = result.get("errors", []) if isinstance(result, dict) else []
        return fragment(
            status_code=502,
            gen_error=t("messages.error_processing"),
            errors=errors,
            error_result=result,
        )

    qa_gen_results = result.get("body") or {}
    set_state(request, **{LAST_QUERY_RESPONSE_ID: qa_gen_results.get("response_id")})
    built_answer = build_cited_answer(
        qa_gen_results.get("answer") or "",
        qa_gen_results.get("citations") or [],
    )
    return fragment(
        qa_gen_results=qa_gen_results,
        answer_body_html=built_answer["html"],
        answer_sources=built_answer["sources"],
        qa_gen_results_time=format_generation_time(
            qa_gen_results.get("generation_time")
        ),
        last_response_id=get_last_response_id(request),
    )


@app.post("/search/rate", include_in_schema=False)
def rate_submit(request: Request, form: FormData = Depends(parsed_form)):
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    last_response_id = get_last_response_id(request)
    if last_response_id is None:
        return RedirectResponse(url="/search", status_code=303)

    rate_value = int(form.get("rate_value") or 0)
    rate_comment = form.get("rate_comment") or ""

    sse_api_engine.set_rating_for_generative_answer(
        token=get_token(request),
        answer_response_id=last_response_id,
        rate_value=rate_value,
        rate_value_max=constants.MAX_VAL_RATING_GENERATIVE_ANSWER,
        rate_comment=rate_comment,
    )
    logger.info("Starring with %s for response %s", rate_value, last_response_id)
    set_state(request, **{LAST_QUERY_RESPONSE_ID: None})
    # A search opened from the history is shown again (with its new rating)
    history_id = str(form.get("history_id") or "")
    if history_id.isdigit():
        return RedirectResponse(url=f"/search/history/{history_id}", status_code=303)
    return RedirectResponse(url="/search", status_code=303)


@app.get("/search/history", include_in_schema=False)
def search_history_panel(
    request: Request, collection_name: str = "", collection_label: str = ""
):
    """History panel of a collection (HTML fragment, used when it changes)."""
    if require_login(request) is not None:
        return JSONResponse(
            {"status": False, "error": "unauthorized"}, status_code=401
        )
    history = fetch_search_history(get_token(request), collection_name)
    html = templates.env.get_template("partials/search_history.html").render(
        t=translator(request),
        history=history,
        selected_collection=collection_name,
        selected_collection_label=collection_label,
        history_open=True,
    )
    return JSONResponse(
        {"status": history is not None, "count": len(history or []), "html": html}
    )


@app.post("/search/history/{query_response_id}/delete", include_in_schema=False)
async def delete_search_history(request: Request, query_response_id: int):
    """Delete one history entry and return to its collection's history."""
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    form = await request.form()
    collection_name = str(form.get("collection_name") or "")
    try:
        response = sse_api_engine.delete_search_history(
            token=get_token(request), query_response_id=query_response_id
        )
    except Exception:  # noqa: BLE001 - keep API failures within the search flow
        logger.exception("Cannot delete search history entry %s", query_response_id)
        response = None

    deleted = isinstance(response, dict) and response.get("status") is True
    if deleted:
        set_state(request, **{LAST_QUERY_RESPONSE_ID: None})
    query = {"history_delete": "success" if deleted else "error"}
    if collection_name:
        query["collection_name"] = collection_name
    return RedirectResponse(url="/search?" + urlencode(query), status_code=303)


@app.get("/search/history/{query_response_id}", include_in_schema=False)
def search_history_entry(request: Request, query_response_id: int):
    """A search from the history: its question, results and generated answer."""
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    token = get_token(request)
    t = translator(request)
    response = sse_api_engine.get_search_history(
        token=token, query_response_id=query_response_id
    )
    if not isinstance(response, dict) or response.get("status") is False:
        status_code = 404 if isinstance(response, dict) else 502
        return render_api_error(request, response, status_code=status_code)
    entry = response.get("body") if isinstance(response.get("body"), dict) else {}

    collection_name = entry.get("collection_name") or ""
    stats_raw, detailed_raw = _history_results(entry)
    error = None
    try:
        stats = prepare_stats_dataframe(stats_raw) if stats_raw else []
        detailed = (
            prepare_detailed_results_dataframe(detailed_raw) if detailed_raw else []
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Cannot prepare results dataframes of a history entry")
        stats, detailed = [], []
        error = t("search.error_prepare", error=exc)

    answer = _history_generated_answer(entry) or {}
    qa_gen_results = None
    last_response_id = None
    if answer:
        last_response_id = answer.get("response_id") or answer.get("id")
        qa_gen_results = {
            "response_id": last_response_id,
            "answer": answer.get("generated_answer") or "",
            "answer_translated": answer.get("generated_answer_translated"),
            "generation_time": answer.get("generation_time"),
        }
    # The stored answer can be rated (again) with the feedback form
    set_state(request, **{LAST_QUERY_RESPONSE_ID: last_response_id})

    params = get_search_params(request)
    selection = [collection_name] if collection_name else []
    data = fetch_page_context(token, selection)
    if "error" in data:
        return render_api_error(request, data["error"])
    return render_page(
        request,
        "search.html",
        selected_collection=collection_name,
        question=str(entry.get("query") or entry.get("query_str") or ""),
        prompt=answer.get("query_instruction_prompt") or params.value("prompt", ""),
        search_params=panel_search_params(
            params,
            selection,
            data.get("collection_settings"),
        ),
        history=fetch_search_history(token, collection_name),
        history_current=query_response_id,
        history_view=True,
        error=error,
        stats=stats,
        detailed=detailed,
        qa_results=[],
        qa_gen_results=qa_gen_results,
        qa_gen_results_time=format_generation_time(answer.get("generation_time")),
        last_response_id=last_response_id,
        rated_value=answer.get("rate_value"),
        rated_comment=answer.get("rate_comment") or "",
        **data,
    )


# --- Conversational Search (Chat) ------------------------------------------- #
@app.get("/chat", include_in_schema=False)
def chat_page(request: Request):
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    params = get_search_params(request)
    query_coll = request.query_params.get(
        "collection_name"
    ) or request.query_params.get("collection")
    explicit_colls = [
        str(value).strip()
        for value in request.query_params.getlist("collection_names")
        if str(value).strip()
    ]
    remembered_colls = params.values.get("collection_names") or []
    remembered_primary = params.value("collection_name", "")

    token = get_token(request)
    active_chat_id_raw = request.query_params.get("chat_id")
    active_chat_id = as_int(active_chat_id_raw)
    active_chat_title = None
    active_chat_messages = []
    chat_obj = fetch_chat_by_id(token, active_chat_id) if active_chat_id else None

    if explicit_colls:
        selected_collections = explicit_colls
    elif query_coll:
        selected_collections = [query_coll]
    elif chat_obj and chat_obj.get("collection_names"):
        selected_collections = list(chat_obj["collection_names"])
    elif chat_obj and chat_obj.get("collection_name"):
        selected_collections = [str(chat_obj["collection_name"])]
    else:
        selected_collections = [
            str(c).strip() for c in remembered_colls if str(c).strip()
        ]
        if not selected_collections and remembered_primary:
            selected_collections = [remembered_primary]
    selected_collections = list(dict.fromkeys(selected_collections))
    collection_name = selected_collections[0] if selected_collections else ""

    multi_collection_mode = request.query_params.get(
        "multi_collection_mode"
    ) or params.value(
        "multi_collection_mode",
        (chat_obj or {}).get("multi_collection_mode") or "global_limit",
    )
    if multi_collection_mode not in MULTI_COLLECTION_MODES:
        multi_collection_mode = "global_limit"

    data = fetch_page_context(token, selected_collections)
    if "error" in data:
        return render_api_error(request, data["error"])
    selected_collection_labels = collection_labels(
        data.get("collections", []), selected_collections
    )

    if chat_obj:
        active_chat_title = chat_obj["title"]
        active_chat_messages = format_chat_history_messages(
            chat_obj.get("chat_history", [])
        )

    chat_history = fetch_chat_history(
        token, collection_name, collection_names=selected_collections
    )

    sample_questions = [
        "Jakie są najważniejsze informacje w tej kolekcji?",
        "Podsumuj główne ustalenia i procedury.",
        "Czym różnią się opisane w dokumentach procesy?",
    ]

    return render_page(
        request,
        "chat.html",
        selected_collection=collection_name,
        selected_collections=selected_collections,
        selected_collection_labels=selected_collection_labels,
        multi_collection_mode=multi_collection_mode,
        search_params=panel_search_params(
            params, selected_collections, data.get("collection_settings")
        ),
        chat_history=chat_history,
        active_chat_id=active_chat_id,
        active_chat_title=active_chat_title,
        active_chat_messages=active_chat_messages,
        sample_questions=sample_questions,
        **data,
    )


@app.get("/conversational", include_in_schema=False)
@app.get("/conversational-search", include_in_schema=False)
def conversational_search_redirect(request: Request):
    query_str = ("?" + str(request.url.query)) if request.url.query else ""
    return RedirectResponse(url="/chat" + query_str, status_code=303)


@app.get("/chat/history", include_in_schema=False)
def chat_history_panel(
    request: Request,
    collection_name: str = "",
    collection_label: str = "",
    active_chat_id: str = "",
):
    """Panel of the chats for the chosen collection, reloaded by JS."""
    redirect = require_login(request)
    if redirect is not None:
        return redirect

    token = get_token(request)
    collection_name = str(collection_name or "").strip()
    collection_names = [
        str(value).strip()
        for value in request.query_params.getlist("collection_names")
        if str(value).strip()
    ]
    if not collection_names and collection_name:
        collection_names = [collection_name]
    if not collection_name and collection_names:
        collection_name = collection_names[0]
    if not collection_label:
        if len(collection_names) > 1:
            collection_label = ", ".join(collection_names)
        else:
            collection_label = collection_name
    history = fetch_chat_history(
        token, collection_name, collection_names=collection_names
    )
    t = translator(request)
    return templates.TemplateResponse(
        request,
        "partials/chat_history.html",
        {
            "t": t,
            "lang": t.lang,
            "chat_history": history,
            "selected_collection": collection_name,
            "selected_collections": collection_names,
            "selected_collection_label": collection_label or collection_name,
            "chat_history_open": bool(history),
            "active_chat_id": as_int(active_chat_id),
        },
    )


@app.get("/chat/messages/{chat_id}", include_in_schema=False)
def chat_messages_json(request: Request, chat_id: int):
    redirect = require_login(request)
    if redirect is not None:
        return JSONResponse(
            {"status": False, "error": "unauthorized"}, status_code=401
        )

    token = get_token(request)
    chat_obj = fetch_chat_by_id(token, chat_id)
    if not chat_obj:
        return JSONResponse({"status": False, "error": "not_found"}, status_code=404)

    messages = format_chat_history_messages(chat_obj.get("chat_history", []))

    return JSONResponse(
        {
            "status": True,
            "chat_id": chat_id,
            "title": chat_obj["title"],
            "messages": messages,
            "collection_name": chat_obj.get("collection_name"),
        }
    )


@app.post("/chat/ask", include_in_schema=False)
async def chat_ask(request: Request):
    redirect = require_login(request)
    if redirect is not None:
        return JSONResponse(
            {"status": False, "error": "unauthorized"}, status_code=401
        )

    token = get_token(request)
    content_type = request.headers.get("content-type", "")

    if "application/json" in content_type:
        body_json = await request.json()
        question = str(body_json.get("question") or "").strip()
        active_chat_id = as_int(
            body_json.get("active_chat_id") or body_json.get("chat_id")
        )
        collection_name = str(body_json.get("collection_name") or "").strip()
        collection_names = clean_collection_names(
            body_json.get("collection_names"), collection_name
        )
        prompt = str(body_json.get("prompt") or "").strip()
        search_options = body_json.get("search_options") or {}
        answer_options = (
            body_json.get("options") or body_json.get("answer_options") or {}
        )
        multi_collection_mode = str(
            body_json.get("multi_collection_mode")
            or (search_options or {}).get("multi_collection_mode")
            or "global_limit"
        )
    else:
        form = await request.form()
        question = str(form.get("question") or "").strip()
        active_chat_id = as_int(form.get("active_chat_id") or form.get("chat_id"))
        collection_name = str(form.get("collection_name") or "").strip()
        collection_names = clean_collection_names(
            form.getlist("collection_names"), collection_name
        )
        prompt = str(form.get("prompt") or "").strip()
        options = parse_search_form(form)
        search_options = options["search_options"]
        answer_options = options["answer_options"]
        multi_collection_mode = str(
            form.get("multi_collection_mode", "global_limit") or "global_limit"
        )
        if multi_collection_mode not in MULTI_COLLECTION_MODES:
            multi_collection_mode = "global_limit"
        remember_search_params(
            request,
            form,
            overrides={
                "collection_names": collection_names,
                "collection_name": collection_names[0] if collection_names else "",
                "multi_collection_mode": multi_collection_mode,
            },
        )
    search_options = dict(search_options or {})
    if not collection_names:
        collection_names = clean_collection_names(
            search_options.get("collection_names"), ""
        )
    if multi_collection_mode not in MULTI_COLLECTION_MODES:
        multi_collection_mode = "global_limit"
    collection_name = collection_names[0] if collection_names else collection_name
    is_multi = len(collection_names) > 1
    if is_multi:
        search_options["multi_collection_mode"] = multi_collection_mode
        search_options["collection_names"] = collection_names
    elif collection_names and search_options.get("collection_names") is None:
        search_options["collection_names"] = collection_names

    if not question:
        return JSONResponse(
            {"status": False, "error": "empty_question"}, status_code=400
        )

    # Ensure a valid generative_model is set if none was selected
    if not answer_options.get("generative_model"):
        models = fetch_generative_models(token)
        if models:
            answer_options["generative_model"] = models[0]

    # Ensure default RAG/chat flags expected by conversational engine
    answer_options.setdefault("use_qa_generative", True)
    answer_options.setdefault("use_rag_supervisor", True)
    answer_options.setdefault("user_msg_is_rag_question", True)
    if is_multi:
        # Multi-collection chat answers use the numbered source list below the
        # message; document names inline would duplicate those sources.
        answer_options["use_doc_names_in_response"] = False
    else:
        answer_options.setdefault("use_doc_names_in_response", True)

    if is_multi:
        citation_instruction = (
            "The context for this answer comes from several collections. After "
            "each sentence based on the source fragments, cite only the used "
            "source numbers in square brackets, e.g. [1] or [1][2]. Do not "
            "write collection or document names in the answer; the source "
            "list below the answer shows them."
        )
    else:
        # Ensure citation instruction in system prompt like in ui_lite
        citation_instruction = (
            "After each sentence based on the documents, give the full name of the document "
            "the information comes from in square brackets, e.g. [Annual report 2025.pdf]. "
            "Cite only documents from the context. Do not give page numbers."
        )
    if prompt:
        system_prompt = f"{prompt}\n\n{citation_instruction}"
    else:
        system_prompt = citation_instruction

    if not collection_name:
        data = fetch_collection_rows(token)
        colls = data.get("collections", [])
        if colls:
            collection_name = colls[0]["name"]
    if collection_name and not collection_names:
        collection_names = [collection_name]
        search_options["collection_names"] = collection_names

    chat_id = active_chat_id
    if chat_id:
        chat_obj = fetch_chat_by_id(token, chat_id)
        if chat_obj:
            saved_names = clean_collection_names(
                chat_obj.get("collection_names"), ""
            )
            if not saved_names and chat_obj.get("collection_name"):
                saved_names = [str(chat_obj["collection_name"])]
            if collection_names and saved_names != collection_names:
                chat_id = None

    if not chat_id:
        try:
            new_chat_res = sse_api_engine.new_chat(
                token=token,
                collection_name=collection_name,
                collection_names=collection_names,
                multi_collection_mode=multi_collection_mode if is_multi else None,
                options=answer_options,
                search_options=search_options,
                lang=get_language(request),
            )
        except Exception as exc:
            logger.exception("Failed to create new chat")
            return JSONResponse(
                {"status": False, "error": str(exc)}, status_code=502
            )

        if not isinstance(new_chat_res, dict) or new_chat_res.get("status") is False:
            errors = (
                new_chat_res.get("errors", [])
                if isinstance(new_chat_res, dict)
                else []
            )
            err_msg = (
                errors[0].get("message")
                if errors and isinstance(errors[0], dict)
                else "Failed to start chat"
            )
            return JSONResponse({"status": False, "error": err_msg}, status_code=502)

        body = (
            new_chat_res.get("body")
            if isinstance(new_chat_res.get("body"), dict)
            else {}
        )
        chat_id = (
            body.get("chat", {}).get("id") or body.get("chat_id") or body.get("id")
        )
        if not chat_id:
            chat_id = 1

    try:
        msg_res = sse_api_engine.add_user_message(
            token=token,
            chat_id=int(chat_id),
            user_message=question,
            options=answer_options,
            search_options=search_options,
            system_prompt=system_prompt,
            collection_name=collection_name if collection_name else None,
            collection_names=collection_names,
            multi_collection_mode=multi_collection_mode if is_multi else None,
            lang=get_language(request),
        )
    except Exception as exc:
        logger.exception("Failed to send user message to chat")
        return JSONResponse({"status": False, "error": str(exc)}, status_code=502)

    if not isinstance(msg_res, dict) or msg_res.get("status") is False:
        errors = msg_res.get("errors", []) if isinstance(msg_res, dict) else []
        err_msg = (
            errors[0].get("message")
            if errors and isinstance(errors[0], dict)
            else "Failed to get answer"
        )
        return JSONResponse({"status": False, "error": err_msg}, status_code=502)

    msg_body = msg_res.get("body") if isinstance(msg_res.get("body"), dict) else {}
    fragments, answer_id, rag_ran = extract_results(msg_body)
    assistant_text = str(
        msg_body.get("generated_assistant_message")
        or msg_body.get("assistant_message")
        or (
            msg_body.get("history", [])[-1].get("text")
            if msg_body.get("history")
            else ""
        )
        or ""
    )

    built = build_answer(assistant_text, fragments)

    return JSONResponse(
        {
            "status": True,
            "chat_id": int(chat_id),
            "answer_id": answer_id,
            "assistant_message": assistant_text,
            "html": built["html"],
            "plain": built["plain"],
            "groups": built["groups"],
            "documents_used": built["documents_used"],
            "fragments_count": built["fragments"],
            "generation_time": msg_body.get("generation_time"),
            "title": question[:80],
        }
    )


@app.post("/chat/delete", include_in_schema=False)
async def chat_delete(request: Request):
    redirect = require_login(request)
    if redirect is not None:
        return JSONResponse(
            {"status": False, "error": "unauthorized"}, status_code=401
        )

    token = get_token(request)
    chat_id = None
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        body = await request.json()
        chat_id = as_int(body.get("chat_id") or body.get("id"))
    else:
        form = await request.form()
        chat_id = as_int(form.get("chat_id") or form.get("id"))

    if not chat_id:
        return JSONResponse(
            {"status": False, "error": "missing_chat_id"}, status_code=400
        )

    try:
        del_res = sse_api_engine.delete_chat(
            token=token, chat_id=chat_id, lang=get_language(request)
        )
    except Exception as exc:
        logger.exception("Failed to delete chat")
        return JSONResponse({"status": False, "error": str(exc)}, status_code=502)

    if not isinstance(del_res, dict) or del_res.get("status") is False:
        errors = del_res.get("errors", []) if isinstance(del_res, dict) else []
        err_msg = (
            errors[0].get("message") or errors[0].get("msg")
            if errors and isinstance(errors[0], dict)
            else "Failed to delete chat"
        )
        return JSONResponse(
            {"status": False, "error": err_msg, "result": del_res},
            status_code=502,
        )

    return JSONResponse({"status": True, "chat_id": chat_id, "result": del_res})


@app.post("/chat/rate", include_in_schema=False)
async def chat_rate(request: Request):
    redirect = require_login(request)
    if redirect is not None:
        return JSONResponse(
            {"status": False, "error": "unauthorized"}, status_code=401
        )

    token = get_token(request)
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        body = await request.json()
        answer_id = as_int(body.get("answer_id") or body.get("response_id"))
        rate_value = as_int(body.get("rate_value"))
        rate_value_max = as_int(
            body.get("rate_value_max") or constants.MAX_VAL_RATING_GENERATIVE_ANSWER
        )
        rate_comment = str(body.get("rate_comment") or "").strip()
    else:
        form = await request.form()
        answer_id = as_int(form.get("answer_id") or form.get("response_id"))
        rate_value = as_int(form.get("rate_value"))
        rate_value_max = as_int(
            form.get("rate_value_max") or constants.MAX_VAL_RATING_GENERATIVE_ANSWER
        )
        rate_comment = str(form.get("rate_comment") or "").strip()

    if not answer_id or rate_value is None:
        return JSONResponse(
            {"status": False, "error": "invalid_parameters"}, status_code=400
        )

    try:
        res = sse_api_engine.set_rating_for_generative_answer(
            token=token,
            answer_response_id=answer_id,
            rate_value=rate_value,
            rate_value_max=rate_value_max,
            rate_comment=rate_comment,
        )
    except Exception as exc:
        logger.exception("Failed to rate answer")
        return JSONResponse({"status": False, "error": str(exc)}, status_code=502)

    return JSONResponse({"status": True, "result": res})


# --- JSON endpoints (used by the page JS) ----------------------------------- #
@app.get("/api/options", include_in_schema=False)
def api_options(request: Request, collection_name: str = ""):
    redirect_target = require_login(request)
    if redirect_target is not None:
        return JSONResponse({"error": "unauthorized"}, status_code=401)

    names = clean_collection_names(
        request.query_params.getlist("collection_names"), collection_name
    )
    filters = fetch_collection_filters(get_token(request), names)
    return JSONResponse({"status": True, "body": filters})


def engine_error_codes(result) -> set[str]:
    """The ``error_code`` of every error of an answer of the engine."""
    errors = result.get("errors") if isinstance(result, dict) else None
    return {
        str(error.get("error_code") or error.get("code") or "").strip()
        for error in (errors if isinstance(errors, list) else [])
        if isinstance(error, dict)
    } - {""}


def engine_error_text(result, fallback: str) -> str:
    """The messages of an error answer of the engine, in one line.

    The engine answers ``{"errors": [{"error_code": ..., "message": ...}]}``;
    ``code`` / ``msg`` are accepted too.
    """
    texts = []
    if isinstance(result, dict):
        errors = result.get("errors")
        for error in errors if isinstance(errors, list) else []:
            if isinstance(error, dict):
                message = str(error.get("message") or error.get("msg") or "").strip()
                code = str(
                    error.get("error_code") or error.get("code") or ""
                ).strip()
                text = f"{message} ({code})" if message and code else message or code
            else:
                text = str(error).strip()
            if text:
                texts.append(text)
        if not texts and result.get("detail"):
            texts.append(str(result["detail"]).strip())
    return "; ".join(dict.fromkeys(texts)) or fallback


#: ``set_collection_options`` answers a collection the user may read but does
#: not own - only its owner may change its settings - with the "collection
#: not found" error of the engine (000002___chat).
COLLECTION_NOT_OWNED_CODES = {"000002___chat", "COLLECTION_NOT_FOUND"}


@app.post("/collections/settings", include_in_schema=False)
def collection_settings_submit(
    request: Request, form: FormData = Depends(parsed_form)
):
    """Save the parameters panel as the settings of the chosen collection(s).

    ``app.js`` posts the form of the panel and gets JSON back: the collections
    which were saved, the ones which failed (e.g. a collection of the
    organisation - only its owner may change it) and the new panel of every
    saved collection, so switching between collections loads the saved
    values at once.  Several collections get the same settings except their
    category and document filters, which belong to one collection and stay
    as they are.
    """
    if require_login(request) is not None:
        return JSONResponse({"status": False, "login": True}, status_code=401)
    token = get_token(request)
    t = translator(request)
    names = clean_collection_names(
        form.getlist("collection_names"),
        str(form.get("collection_name") or "").strip(),
    )
    if not names:
        return JSONResponse(
            {"status": False, "error": t("params.settings_error_no_collection")},
            status_code=400,
        )

    listed = fetch_collection_rows(token)
    if "error" in listed:
        return JSONResponse(
            {
                "status": False,
                "error": engine_error_text(
                    listed["error"], t("params.settings_failed")
                ),
            },
            status_code=502,
        )
    rows = {row["name"]: row for row in listed["collections"]}
    unknown = [name for name in names if name not in rows]
    if unknown:
        return JSONResponse(
            {
                "status": False,
                "error": t(
                    "params.settings_error_unknown", names=", ".join(unknown)
                ),
            },
            status_code=400,
        )

    # The filters of one collection are saved only for one collection
    include_scope = len(names) == 1
    _, _, problems = collection_settings.profile_from_form(form, include_scope)
    if problems:
        return JSONResponse(
            {
                "status": False,
                "error": "; ".join(
                    t(
                        "params.settings_error_range",
                        field=problem["field"],
                        value=problem["value"],
                        range=problem["range"],
                    )
                    for problem in problems
                ),
                "problems": problems,
            },
            status_code=400,
        )

    saved, failed = [], []
    for name in names:
        row = rows[name]
        search, generation, _ = collection_settings.profile_from_form(
            form, include_scope, saved_generation=row.get("generation_profile")
        )
        try:
            result = sse_api_engine.set_collection_options(
                token=token,
                collection_name=name,
                search_options=search,
                generation_options=generation,
            )
        except (
            Exception
        ) as exc:  # noqa: BLE001 - e.g. an engine without the endpoint
            logger.exception("Cannot save the settings of the collection %s", name)
            result = {"status": False, "errors": [{"msg": str(exc)}]}
        if isinstance(result, dict) and result.get("status"):
            saved.append(name)
        else:
            # The collection is on the list of the user, so "not found" means
            # it belongs to someone else (e.g. to the organisation)
            not_owned = bool(engine_error_codes(result) & COLLECTION_NOT_OWNED_CODES)
            failed.append(
                {
                    "name": name,
                    "label": row["display_name"],
                    "error": (
                        t("params.settings_error_not_owner")
                        if not_owned
                        else engine_error_text(result, t("params.settings_failed"))
                    ),
                }
            )

    collections = {}
    if saved:
        # The panel stays as it was saved on the next visit as well
        remember_search_params(
            request,
            form,
            overrides={"collection_names": names, "collection_name": names[0]},
        )
        # Read the collections back: the new panel of every saved collection
        refreshed = fetch_collection_rows(token)
        data = (
            collection_settings.settings_data(
                refreshed["collections"], fetch_generative_models(token)
            )
            if "error" not in refreshed
            else None
        )
        if data:
            collections = {
                name: data["collections"][name]
                for name in saved
                if name in data["collections"]
            }

    failures = "; ".join(f"{item['label']}: {item['error']}" for item in failed)
    if not failed:
        message = (
            t("params.settings_saved_one", name=rows[saved[0]]["display_name"])
            if len(saved) == 1
            else t("params.settings_saved_many", n=len(saved))
        )
    elif saved:
        message = t(
            "params.settings_saved_partial",
            ok=len(saved),
            n=len(names),
            failed=failures,
        )
    else:
        message = t("params.settings_failed_detail", failed=failures)
    return JSONResponse(
        {
            "status": not failed,
            "message": message,
            "saved": saved,
            "failed": failed,
            "collections": collections,
        },
        status_code=200 if saved else 502,
    )


@app.get("/collections/indexing-status", include_in_schema=False)
def indexing_status_json(
    request: Request, collection_name: str = "", job_id: str = ""
):
    """JSON of the indexing progress panel (app.js polls it).

    ``collection_name`` reports the newest indexing request of the collection,
    ``job_id`` one request exactly (the id the upload answered with). The
    answer is the body of ``GET api/indexing_status``: the job with its
    counters and current document, its documents with their statuses, and how
    many documents of the collection are still waiting.
    """
    redirect = require_login(request)
    if redirect is not None:
        return JSONResponse({"status": False, "login": True}, status_code=401)

    status = fetch_indexing_status(
        get_token(request),
        str(collection_name or "").strip(),
        as_int(job_id),
    )
    if status is None:
        return JSONResponse(
            {"status": False, "error": "indexing_status_unavailable"},
            status_code=502,
        )
    return JSONResponse({"status": True, **status})


@app.get("/healthz", include_in_schema=False)
def healthz():
    return JSONResponse({"status": "ok"})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception(
        "Unhandled exception on %s %s", request.method, request.url.path
    )
    if request.url.path.startswith("/api/"):
        return JSONResponse(
            status_code=500, content={"status": False, "errors": [{"msg": str(exc)}]}
        )
    return render_page(
        request,
        "error.html",
        status_code=500,
        error_result={"status": False, "errors": [{"msg": str(exc)}]},
        errors=[{"msg": str(exc), "code": "UNHANDLED"}],
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=os.environ.get("UI_HOST", "0.0.0.0"),
        port=int(os.environ.get("UI_PORT", "8000")),
    )
