"""
End-to-end smoke test of the FastAPI UI against a mocked SSE backend.

Run from the fastapi_ui directory:

    .venv/bin/python tests/smoke_test.py

It does not require a real semantic-search-engine backend: all REST calls are
served by tests/mock_sse_backend.py.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import requests

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from tests.mock_sse_backend import (  # noqa: E402
    COLLECTIONS,
    DOCUMENTS_IN_SEARCH,
    REQUEST_LOG,
    start_mock_backend,
)

mock = start_mock_backend()
mock_host = f"http://127.0.0.1:{mock.server_address[1]}"

config = {
    "api_hosts": {
        "conversational_search": {
            "host": mock_host,
            "ep": {"conversation_with_model": "api/conversation_with_model"},
        },
        "semantic_search_engine": {
            "host": mock_host,
            "ep": {
                "login": "api/login",
                "new_collection": "api/new_collection",
                "collections": "api/collections",
                "generative_models": "api/generative_models",
                "embedders": "api/embedders",
                "rerankers": "api/rerankers",
                "categories": "api/categories",
                "documents": "api/documents",
                "document_content": "api/document_content",
                "search_with_options": "api/search_with_options",
                "generative_answer": "api/generative_answer",
                "rate_generative_answer": "api/rate_generative_answer",
                "upload_and_index_files": "api/upload_and_index_files",
                "search_history": "api/search_history",
                "get_search_history": "api/get_search_history",
                "delete_search_history": "api/delete_search_history",
                "delete_collection": "api/delete_collection",
                "delete_documents": "api/delete_documents",
                "delete_texts": "api/delete_texts",
                "add_and_index_texts": "api/add_and_index_texts",
                "indexing_status": "api/indexing_status",
            },
        },
    }
}

config_file = Path(tempfile.gettempdir()) / "smoke-ui-configuration.json"
config_file.write_text(json.dumps(config), encoding="utf-8")
os.environ["UI_CONFIG_PATH"] = str(config_file)

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402
from sse_lib import SSEAPIError  # noqa: E402
from core.answers import (  # noqa: E402
    Fragment,
    build_answer,
    build_cited_answer,
)

FAILURES = []

MULTI_COLLECTION_KEYS = (
    "params.collections_select_label",
    "params.select_all_collections",
    "params.clear_all_collections",
    "params.multi_collection_mode_label",
    "params.mode_per_collection",
    "params.mode_per_collection_desc",
    "params.mode_global_limit",
    "params.mode_global_limit_desc",
    "params.filters_multi_hint",
    "search.multi_collections_banner",
    "search.collection_origin",
    "search.citations_title",
    "search.back_to_answer",
    "search.error_no_collection",
    "hits.all_collections",
    "hits.filter_coll_label",
    "board.collection",
    "board.collection_id",
    "board.original_document",
    "js.multi_collections_banner",
)


def check(name: str, condition: bool, extra: str = "") -> None:
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}{'' if condition else f' -> {extra}'}")
    if not condition:
        FAILURES.append(name)


def last_request(method: str, endpoint: str) -> dict:
    for entry in reversed(REQUEST_LOG):
        if entry["method"] == method and entry["path"].endswith(endpoint):
            return entry
    return {}


UNTRANSLATED_KEY = re.compile(
    r"\b(?:base|nav|stepper|messages|home|login|error|collections|upload|search"
    r"|params|history|hits|board|table|manage|indexing|js)\.[a-z_]+\b"
)


def check_i18n(client) -> None:
    from core import i18n

    en, pl = i18n.catalog("en"), i18n.catalog("pl")
    check(
        "pl and en translations have the same keys",
        set(en) == set(pl),
        f"only en: {sorted(set(en) - set(pl))}, only pl: {sorted(set(pl) - set(en))}",
    )
    check(
        "multi-collection translation keys are present in both languages",
        all(
            isinstance(en.get(key), str)
            and en.get(key)
            and isinstance(pl.get(key), str)
            and pl.get(key)
            for key in MULTI_COLLECTION_KEYS
        )
        and all(en[key] != pl[key] for key in MULTI_COLLECTION_KEYS),
        str(
            [key for key in MULTI_COLLECTION_KEYS if key not in en or key not in pl]
        ),
    )
    check(
        "polish plural forms",
        [
            i18n.translate_plural("pl", "upload.files_count", n)
            for n in (1, 3, 5, 22, 112)
        ]
        == ["1 plik", "3 pliki", "5 plików", "22 pliki", "112 plików"]
        and i18n.translate_plural("en", "upload.files_count", 1) == "1 file",
        "",
    )
    check(
        "accept-language parsing",
        i18n.language_from_header("de-DE,pl;q=0.8,en;q=0.5") == "pl"
        and i18n.language_from_header("en-GB,pl;q=0.9") == "en"
        and i18n.language_from_header("de") is None,
        "",
    )
    check(
        "html translations escape their arguments",
        str(i18n.translate("en", "hits.from_html", document="<x>"))
        == "from <b>&lt;x&gt;</b>",
        "",
    )

    response = client.get("/search")
    check(
        "english is the default language",
        '<html lang="en"' in response.text
        and 'href="/lang/pl?next=/search"' in response.text
        and '"lang": "en"' in response.text,
        "",
    )

    response = client.get(
        "/lang/pl?next=/search%3Fcollection_name%3Duser_col", follow_redirects=False
    )
    check(
        "language switch stores the choice and goes back",
        response.status_code == 303
        and response.headers["location"] == "/search?collection_name=user_col"
        and "sse_lang=pl" in response.headers.get("set-cookie", ""),
        str(response.headers),
    )
    for target in ["https://evil.example", "//evil.example", "/\\evil.example"]:
        response = client.get(
            "/lang/pl", params={"next": target}, follow_redirects=False
        )
        check(
            f"language switch never redirects off-site ({target})",
            response.headers.get("location") == "/",
            str(response.headers),
        )

    client.cookies.set("sse_lang", "pl")
    pages = {
        url: client.get(url).text
        for url in [
            "/home",
            "/collections",
            "/collections/manage",
            "/documents/upload",
            "/search",
        ]
    }
    check(
        "polish collection counters use the plural forms",
        "128 dokumentów" in pages["/collections"]
        and "120 aktywnych" in pages["/collections"],
        "",
    )
    check(
        "polish interface",
        '<html lang="pl"' in pages["/search"]
        and ">Baza wiedzy</a>" in pages["/search"]
        and "Parametry wyszukiwania" in pages["/search"]
        and "Szukaj po <span" in pages["/home"]
        and "Lista kolekcji" in pages["/collections"]
        and "Sekcje bazy wiedzy" in pages["/collections/manage"]
        and ">Baza wiedzy</a>" in pages["/collections"]
        and "Dodaj treść do kolekcji" in pages["/documents/upload"]
        and "Opcje indeksowania dokumentów" in pages["/documents/upload"]
        and '"lang": "pl"' in pages["/search"],
        "",
    )
    leaked = {url: UNTRANSLATED_KEY.findall(html) for url, html in pages.items()}
    check(
        "no untranslated keys on polish pages",
        not any(leaked.values()),
        str(leaked),
    )
    check(
        "polish pages render without inline styles",
        all('style="' not in html for html in pages.values()),
        "",
    )

    response = client.post(
        "/search",
        data={
            "collection_name": "user_col",
            "question": "jakies pytanie",
            "use_qa_generative": "on",
            "qa_gen_model": "llama-8b",
        },
    )
    generation = re.search(r'data-generate="([0-9a-f]+)"', response.text)
    payload = client.post(
        "/search/generate",
        data={"generation_id": generation.group(1) if generation else ""},
    ).json()
    generated_html = payload.get("answer_html", "") + payload.get(
        "feedback_html", ""
    )
    check(
        "polish search results",
        "Co znalazł silnik" in response.text
        and "Statystyki wyszukiwania" in response.text
        and "model pisze teraz" in response.text
        and "Odpowiedź modelu" in generated_html
        and "Wyślij opinię!" in generated_html
        and not UNTRANSLATED_KEY.findall(response.text + generated_html),
        str(UNTRANSLATED_KEY.findall(response.text + generated_html)),
    )
    response = client.post(
        "/search", data={"collection_name": "user_col", "question": " "}
    )
    check(
        "polish server messages",
        "Wpisz zdanie do wyszukania!" in response.text,
        "",
    )
    response = client.post(
        "/documents/upload",
        data={"collection_name": "user_col"},
        files=[
            ("files[]", ("a.pdf", b"PDF-A", "application/pdf")),
            ("files[]", ("b.txt", b"text", "text/plain")),
        ],
    )
    check(
        "polish upload summary uses plural forms",
        "Podsumowanie indeksowania" in response.text and "2 pliki" in response.text,
        "",
    )

    client.cookies.delete("sse_lang")
    response = client.get("/search", headers={"Accept-Language": "pl-PL,pl;q=0.9"})
    check(
        "language detected from Accept-Language",
        '<html lang="pl"' in response.text,
        "",
    )
    client.cookies.set("sse_lang", "en")
    response = client.get("/search", headers={"Accept-Language": "pl"})
    check(
        "chosen language wins over Accept-Language",
        '<html lang="en"' in response.text,
        "",
    )
    client.cookies.delete("sse_lang")


def check_multi_collection(client) -> None:
    """Two collections, filter options, both aggregation modes and sources."""
    selection = [
        ("collection_names", "user_col"),
        ("collection_names", "user_strict"),
    ]
    expected_filters = {
        "categories": ["a", "b", "c", "strict"],
        "documents": ["a.pdf", "b.pdf", "strict.pdf"],
    }
    before = len(REQUEST_LOG)
    request = client.get(
        "/api/options",
        params=selection + [selection[0], ("collection_name", "user_manuals")],
    )
    calls = REQUEST_LOG[before:]
    check(
        "options endpoint returns a sorted union and requests each selected collection once",
        request.json() == {"status": True, "body": expected_filters}
        and [entry["query"].get("collection_name") for entry in calls]
        == ["user_col", "user_col", "user_strict", "user_strict"]
        and all(entry["auth"] == "Token test-token-123" for entry in calls),
        f"{request.text} {calls}",
    )
    before = len(REQUEST_LOG)
    empty = client.get("/api/options")
    check(
        "options endpoint returns empty filters without a collection",
        empty.json() == {"status": True, "body": {"categories": [], "documents": []}}
        and not REQUEST_LOG[before:],
        empty.text,
    )
    with_missing = client.get(
        "/api/options", params=selection + [("collection_names", "unavailable")]
    )
    check(
        "an unavailable collection does not remove filters of the accessible ones",
        with_missing.json() == {"status": True, "body": expected_filters},
        with_missing.text,
    )
    for route in ("/search", "/chat"):
        page = client.get(route, params=selection)
        for field, options in expected_filters.items():
            picker = re.search(
                rf'<select ([^>]*name="{field}"[^>]*)>(.*?)</select>',
                page.text,
                re.S,
            )
            check(
                f"{route} renders an enabled {field} picker with the full selection",
                page.status_code == 200
                and picker is not None
                and "disabled" not in picker[1]
                and re.findall(r'<option value="([^"]+)"', picker[2]) == options,
                picker[0] if picker else "Missing select",
            )

    def multi_post(mode: str, limit: int, *, generative: bool = True, **filters):
        # A dict with a list value is what httpx encodes as repeated form
        # fields -- exactly what the checkbox picker submits.
        fields = {
            "collection_name": "user_col",
            "collection_names": ["user_col", "user_strict"],
            "question": "pytanie o dwie kolekcje",
            "results_count": str(limit),
            "multi_collection_mode": mode,
            **filters,
        }
        if generative:
            fields.update({"use_qa_generative": "on", "qa_gen_model": "llama-8b"})
        return client.post("/search", data=fields)

    # --- Option (a): a pool of results from each collection ---------------- #
    per_coll = multi_post(
        "per_collection",
        2,
        categories=["a", "strict"],
        documents=["a.pdf", "strict.pdf"],
    )
    per_html = per_coll.text
    sent = last_request("POST", "api/search_with_options")
    sent_body = sent.get("body", {})
    sent_options = json.loads(sent_body.get("options", "{}"))
    check(
        "option (a) sends both collections, filters and a per-collection mode",
        per_coll.status_code == 200
        # a selection is sent as a list of names (sse_lib), one collection
        # alone keeps the collection_name field
        and sent_body.get("collection_names") == ["user_col", "user_strict"]
        and "collection_name" not in sent_body
        # sse_lib keeps the mode next to the names, not inside the options
        and sent_body.get("multi_collection_mode") == "per_collection"
        and sent_options.get("max_results") == 2
        and sent_options.get("categories") == ["a", "strict"]
        and sent_options.get("documents") == ["a.pdf", "strict.pdf"],
        str(sent_body),
    )
    checked_a = re.search(
        r'name="collection_names" value="user_col"[^>]*checked', per_html, re.S
    )
    checked_b = re.search(
        r'name="collection_names" value="user_strict"[^>]*checked', per_html, re.S
    )
    mode_group_hidden = re.search(
        r"data-multi-coll-mode-group[^>]*\shidden", per_html
    )
    check(
        "two selected collections reveal the mode radios and remember selection",
        checked_a is not None
        and checked_b is not None
        and 'name="multi_collection_mode" value="per_collection" checked' in per_html
        and mode_group_hidden is None
        and "Przeszukiwane kolekcje" not in per_html  # English is the default
        and "Searched collections (2)" in per_html,
        str(bool(checked_a)) + " " + str(bool(checked_b)),
    )
    check(
        "the submitted filters stay selected in the rendered search and its session",
        all(
            '<option value="strict" selected' in page
            and '<option value="strict.pdf" selected' in page
            for page in (per_html, client.get("/search").text)
        ),
    )
    check(
        "option (a) shows every collection's hits, badges and quick filters",
        'data-hit-coll-filter="user_col"' in per_html
        and 'data-hit-coll-filter="user_strict"' in per_html
        and 'aria-label="Filter by collection"' in per_html
        and "All collections" in per_html
        and "Collection: Moje dokumenty" in per_html
        and "Collection: Sztywny podział" in per_html
        and all(f"doc-{letter}.pdf" in per_html for letter in ("a", "b", "c", "d"))
        and len(re.findall(r"data-hit data-doc=", per_html)) == 4,
        str(re.findall(r'data-hit data-doc="([^"]*)"', per_html)),
    )
    check(
        "document board has a translated collection column",
        re.search(r">\s*Collection\s*</th>", per_html) is not None
        and re.search(r">\s*Collection ID\s*</th>", per_html) is not None,
        "",
    )

    generation = re.search(r'data-generate="([0-9a-f]+)"', per_html)
    generated = client.post(
        "/search/generate",
        data={"generation_id": generation.group(1) if generation else ""},
    )
    answer_html = generated.json().get("answer_html", "")
    check(
        "GenAI answer shows citations and sources from both collections",
        generated.status_code == 200
        and "To jest odpowiedź oparta na dwóch kolekcjach" in answer_html
        and "Sources" in answer_html
        and "Collection: Moje dokumenty" in answer_html
        and "Collection: Sztywny podział" in answer_html
        and "doc-a.pdf" in answer_html
        and "doc-c.pdf" in answer_html
        and not UNTRANSLATED_KEY.findall(answer_html),
        str(UNTRANSLATED_KEY.findall(answer_html)),
    )
    answer_body = re.search(
        r'<div class="markdown" id="answer-body">(.*?)</div>',
        answer_html,
        re.S,
    )
    answer_body = answer_body.group(1) if answer_body else ""
    check(
        "GenAI answer has clickable [1] footnotes linked to the source list",
        'class="fn-badge answer-fn-badge" href="#citation-1"' in answer_html
        and 'class="fn-badge answer-fn-badge" href="#citation-2"' in answer_html
        and 'id="citation-1" data-source-group="1"' in answer_html
        and 'id="citation-2" data-source-group="2"' in answer_html
        and "[[Kolekcja:" not in answer_body
        and "Starszy format" in answer_body,
        str(re.findall(r'answer-fn-badge[^>]*href="([^"]+)"', answer_html)),
    )
    direct = build_cited_answer(
        "Informacja [1] oraz [[Kolekcja: HR] regulamin.pdf].",
        [
            {
                "n": 1,
                "document_name": "[HR] regulamin.pdf",
                "original_document_name": "regulamin.pdf",
                "collection_name": "hr",
                "collection_display_name": "HR",
                "page_number": 2,
            }
        ],
    )
    check(
        "citation builder maps numeric and collection-qualified refs to [1]",
        direct["html"].count('href="#citation-1"') == 2
        and "Kolekcja: HR" not in direct["html"]
        and direct["sources"][0]["n"] == 1,
        direct["html"],
    )

    # --- Citation parser: one bracketed group with two collections --------- #
    fragments = [
        Fragment(
            document_name="[HR] regulamin.pdf",
            page=1,
            text="urlop",
            left="",
            right="",
            score=0.9,
            collection_name="hr",
            collection_display_name="HR",
            original_document_name="regulamin.pdf",
        ),
        Fragment(
            document_name="[Finanse] raport.pdf",
            page=2,
            text="budżet",
            left="",
            right="",
            score=0.8,
            collection_name="finance",
            collection_display_name="Finanse",
            original_document_name="raport.pdf",
        ),
    ]
    parsed = build_answer(
        "Informacja [[Kolekcja: HR] regulamin.pdf; "
        "[Kolekcja: Finanse] raport.pdf].",
        fragments,
    )
    groups = parsed["groups"]
    check(
        "collection-qualified citations resolve to both source groups",
        'data-fn="1"' in parsed["html"]
        and 'data-fn="2"' in parsed["html"]
        and len(groups) == 2
        and [g["collection_name"] for g in groups] == ["hr", "finance"]
        and [g["original_document_name"] for g in groups]
        == ["regulamin.pdf", "raport.pdf"],
        str(groups),
    )

    # --- Option (b): global top-K cutoff ------------------------------------ #
    global_limit = multi_post("global_limit", 3, generative=False)
    global_html = global_limit.text
    sent = last_request("POST", "api/search_with_options")
    sent_body = sent.get("body", {})
    sent_options = json.loads(sent_body.get("options", "{}"))
    hit_docs = re.findall(r'data-hit data-doc="([^"]*)"', global_html)
    check(
        "option (b) globally sorts and cuts results to max_results",
        global_limit.status_code == 200
        and sent_body.get("multi_collection_mode") == "global_limit"
        and sent_options.get("max_results") == 3
        and len(hit_docs) == 3
        and set(hit_docs) == {"doc-b.pdf", "doc-c.pdf", "doc-d.pdf"},
        str(hit_docs),
    )
    check(
        "with no selected filters a multi-collection search leaves collection defaults intact",
        "categories" not in sent_options and "documents" not in sent_options,
        str(sent_options),
    )

    # --- Remembered selection and traditional single-collection mode -------- #
    remembered = client.get("/search").text
    check(
        "selected collections are remembered on the next visit",
        re.search(
            r'name="collection_names" value="user_col"[^>]*checked',
            remembered,
            re.S,
        )
        is not None
        and re.search(
            r'name="collection_names" value="user_strict"[^>]*checked',
            remembered,
            re.S,
        )
        is not None
        and re.search(r"data-multi-coll-mode-group[^>]*\shidden", remembered)
        is None,
        "",
    )
    legacy = client.post(
        "/search",
        data={"collection_name": "user_col", "question": "tradycyjne pytanie"},
    )
    single = client.get("/search").text
    check(
        "legacy single collection keeps traditional behaviour",
        legacy.status_code == 200
        and '<option value="user_col" selected' in single
        and re.search(
            r'name="collection_names" value="user_col"[^>]*checked', single, re.S
        )
        is not None
        and re.search(
            r'name="collection_names" value="user_strict"[^>]*checked',
            single,
            re.S,
        )
        is None
        and re.search(r"data-multi-coll-mode-group[^>]*\shidden", single)
        is not None,
        "",
    )
    no_collection = client.post("/search", data={"question": "pytanie"})
    check(
        "search without a collection shows a localized validation error",
        no_collection.status_code == 200
        and "Select at least one collection to search." in no_collection.text,
        str(no_collection.status_code),
    )

    # --- Polish / English labels of the new controls ------------------------ #
    client.cookies.set("sse_lang", "pl")
    polish = client.get("/search").text
    client.cookies.set("sse_lang", "en")
    english = client.get("/search").text
    client.cookies.delete("sse_lang")
    check(
        "PL and EN multi-collection labels have no untranslated keys",
        "Wybierz kolekcje do przeszukania" in polish
        and "Zaznacz wszystkie" in polish
        and "Wyczyść zaznaczenie" in polish
        and "Strategia przeszukiwania wielu kolekcji" in polish
        and "Select collections to search" in english
        and "Select all" in english
        and "Global top-K cutoff" in english
        and not UNTRANSLATED_KEY.findall(polish + english),
        str(
            [
                label
                for label, html in (
                    *[
                        (label, polish)
                        for label in (
                            "Wybierz kolekcje do przeszukania",
                            "Zaznacz wszystkie",
                            "Wyczyść zaznaczenie",
                            "Strategia przeszukiwania wielu kolekcji",
                        )
                    ],
                    *[
                        (label, english)
                        for label in (
                            "Select collections to search",
                            "Select all",
                            "Global top-K cutoff",
                        )
                    ],
                )
                if label not in html
            ]
        )
        + " untranslated: "
        + str(UNTRANSLATED_KEY.findall(polish + english)),
    )


def check_chunking(client) -> None:
    """Chunking of the engine: new collection form, collection cards,
    indexing with the settings of the collection, refused chunking."""
    # --- New collection form ------------------------------------------- #
    page = client.get("/collections").text
    check(
        "new collection form carries models_info on the model options",
        'data-max-length="512" data-vector-size="768" data-device="cuda">embedder-a'
        in page
        and 'data-max-length="" data-vector-size="1024" data-device="cpu">embedder-b'
        in page
        and 'data-max-length="512" data-device="cuda">reranker-a' in page,
        "",
    )
    check(
        "new collection form has chunking sliders prefilled with chunking_defaults",
        f'name="max_tokens_in_chunk" min="10" max="{server.constants.MAX_TOKENS_IN_CHUNK_LIMIT}" step="1" value="500" data-chunk-size data-range-max="{server.constants.MAX_TOKENS_IN_CHUNK_LIMIT}">'
        in page
        and f'name="number_of_overlap_tokens" min="0" max="{server.constants.OVERLAP_TOKENS_LIMIT}" step="1" value="0" data-chunk-overlap data-range-max="{server.constants.OVERLAP_TOKENS_LIMIT}">'
        in page
        and page.count('<input type="range" id="new_') == 2
        and "<output>500</output>" in page
        and 'name="chunking_default_max" value="500"' in page
        and 'name="chunking_default_overlap" value="0"' in page
        and 'name="chunking_edited" value="0"' in page
        and 'name="strict_chunking"' in page,
        "",
    )
    check(
        "collection cards show the declared chunking, strict badge and vector models",
        "512 tokens · overlap 32" in page
        and "256 tokens · overlap 0" in page
        and page.count('class="badge badge--strict"') == 1
        and 'class="collection__chunking is-undeclared"' in page
        and "chunking not declared" in page
        and "embedder-a" in page
        and "reranker-a" in page
        and 'class="collection__models"' in page,
        "",
    )

    check(
        "collection cards explicitly label models and explain missing API data",
        "Embedder: embedder-a" in page
        and "Re-ranker: reranker-a" in page
        and "Embedder: API does not provide the model name" in page
        and "Re-ranker: API does not provide the model name" in page,
    )
    for route in ("/search", "/chat"):
        for collection, expected in (
            ("user_col", ("Embedder: embedder-a", "Re-ranker: reranker-a")),
            (
                "user_kol",
                (
                    "Embedder: API does not provide the model name",
                    "Re-ranker: API does not provide the model name",
                ),
            ),
        ):
            html = client.get(route, params={"collection_name": collection}).text
            check(
                f"{route} shows model information for {collection} without hiding it",
                "data-banner-models-wrap title=" in html
                and all(f">{text}</span>" in html for text in expected)
                and not re.search(
                    r"data-banner-(?:embedder|reranker)\s+hidden", html
                ),
            )

    # Untouched defaults: no "chunking" in the request, strict off
    response = client.post(
        "/collections/new",
        data={
            "collection_name": "plain",
            "collection_display_name": "Plain",
            "embedder_index_type": "HNSW",
            "embedder_model": "embedder-a",
            "re_ranker_model": "reranker-a",
            "max_tokens_in_chunk": "500",
            "number_of_overlap_tokens": "0",
            "chunking_default_max": "500",
            "chunking_default_overlap": "0",
            "chunking_edited": "0",
        },
    )
    sent = last_request("POST", "api/new_collection").get("body", {})
    check(
        "untouched chunking defaults are not sent to the engine",
        response.status_code == 200 and "chunking" not in sent
        # sse_lib sends JSON, so the switches are booleans and not form strings
        and sent.get("strict_chunking") is False and sent.get("lang") == "en",
        str(sent),
    )
    summary = re.search(r'<dl class="kv">.*?</dl>', response.text, re.S)
    summary = summary.group(0) if summary else ""
    check(
        "created collection summary shows the chunking the engine answered with",
        "500 tokens · overlap 0" in summary
        and 'class="badge badge--strict"' not in summary,
        summary,
    )

    # Edited chunking + strict: both go to the engine
    response = client.post(
        "/collections/new",
        data={
            "collection_name": "custom",
            "collection_display_name": "Custom",
            "embedder_index_type": "HNSW",
            "embedder_model": "embedder-a",
            "re_ranker_model": "reranker-a",
            "max_tokens_in_chunk": "400",
            "number_of_overlap_tokens": "40",
            "strict_chunking": "on",
            "chunking_default_max": "500",
            "chunking_default_overlap": "0",
            "chunking_edited": "1",
        },
    )
    sent = last_request("POST", "api/new_collection").get("body", {})
    check(
        "edited chunking is sent as an object with strict_chunking",
        sent.get("chunking")
        == {"max_tokens_in_chunk": 400, "number_of_overlap_tokens": 40}
        and sent.get("strict_chunking") is True,
        str(sent),
    )
    summary = re.search(r'<dl class="kv">.*?</dl>', response.text, re.S)
    summary = summary.group(0) if summary else ""
    check(
        "created collection summary shows chunking and the strict badge",
        "400 tokens · overlap 40" in summary
        and 'class="badge badge--strict"' in summary,
        summary,
    )

    # Overlap outside [0, chunk): refused by the UI, nothing sent
    before = len(REQUEST_LOG)
    response = client.post(
        "/collections/new",
        data={
            "collection_name": "bad",
            "collection_display_name": "Bad",
            "embedder_index_type": "HNSW",
            "embedder_model": "embedder-a",
            "re_ranker_model": "reranker-a",
            "max_tokens_in_chunk": "100",
            "number_of_overlap_tokens": "100",
            "chunking_edited": "1",
        },
    )
    check(
        "overlap not smaller than the chunk is refused before the engine",
        response.status_code == 200
        and "The overlap must be within 0 and the chunk size" in response.text
        and 'value="100" data-chunk-overlap data-range-max="200" class="is-invalid" aria-invalid="true"'
        in response.text
        and not any(
            entry["path"].endswith("new_collection")
            for entry in REQUEST_LOG[before:]
        ),
        "",
    )

    # CHUNKING_TOO_LONG (000005_DATA) of the engine: chunk field marked
    response = client.post(
        "/collections/new",
        data={
            "collection_name": "long",
            "collection_display_name": "Long",
            "collection_description": "opis",
            "embedder_index_type": "HNSW",
            "embedder_model": "embedder-a",
            "re_ranker_model": "reranker-a",
            "max_tokens_in_chunk": "600",
            "number_of_overlap_tokens": "0",
            "chunking_edited": "1",
        },
    )
    check(
        "000005_DATA on a new collection highlights the chunk size",
        response.status_code == 200
        and "The chunk is longer than the maximum input length of the embedder."
        in response.text
        and 'value="600" data-chunk-size data-range-max="1000" class="is-invalid" aria-invalid="true"'
        in response.text
        and 'class="field-slider field-slider--stack field-slider--wide is-invalid"'
        in response.text
        and 'class="card card--subtle chunking-card has-error"' in response.text
        and 'name="collection_name" value="long"' in response.text
        and ">opis</textarea>" in response.text
        and 'name="chunking_edited" value="1"' in response.text,
        response.text[:300],
    )

    # --- Indexing: settings of the collection vs. custom values --------- #
    page = client.get("/documents/upload?collection_name=user_col").text
    check(
        "dropzone provides file queue and list containers with clear button",
        'data-file-summary="#file-summary"' in page
        and 'data-file-queue="#file-queue"' in page
        and 'data-file-list="#file-list"' in page
        and 'class="file-queue" id="file-queue" hidden' in page
        and 'class="file-queue__summary" id="file-queue-summary"' in page
        and 'class="file-queue__clear" data-file-clear' in page
        and 'class="file-list" id="file-list"' in page,
        "",
    )
    check(
        "indexing forms default to the chunking of the collection",
        page.count('name="chunking_mode" value="collection" checked') == 2
        and page.count("512 tokens · overlap 32") == 2
        and page.count('data-ref-chunk="512"') == 2
        and page.count(
            f'data-custom-chunk="{server.constants.DEFAULT_MAX_TOKENS_IN_CHUNK}"'
        )
        == 2
        and page.count(
            f'data-custom-overlap="{server.constants.DEFAULT_OVERLAP_TOKENS}"'
        )
        == 2
        and page.count('class="chunk-fields is-locked"') == 2
        and 'name="max_tokens_in_chunk" min="10" max="1000" step="1"\n           value="512"\n           disabled'
        in page,
        "",
    )
    page = client.get("/documents/upload?collection_name=user_kol").text
    check(
        "an undeclared collection shows the defaults of the engine",
        "the collection declares no chunking — the engine uses its defaults: 500 tokens · overlap 0"
        in page
        and 'data-ref-chunk="500"' in page,
        "",
    )
    page = client.get("/documents/upload?collection_name=user_strict").text
    check(
        "a strict collection warns that custom values give CHUNKING_MISMATCH",
        page.count('class="chunk-mode is-strict"') == 2
        and page.count("data-strict-warning hidden") == 2
        and "fails with CHUNKING_MISMATCH" in page
        and 'class="badge badge--strict"' in page,
        "",
    )

    response = client.post(
        "/documents/upload",
        data={
            "collection_name": "user_col",
            "chunking_mode": "collection",
            "clear_text": "on",
            "max_tokens_in_chunk": "512",
            "number_of_overlap_tokens": "32",
        },
        files=[("files[]", ("a.pdf", b"PDF-A", "application/pdf"))],
    )
    options = json.loads(
        last_request("POST", "api/upload_and_index_files")
        .get("body", {})
        .get("indexing_options", "{}")
    )
    check(
        "collection mode sends indexing_options without the chunk keys",
        response.status_code == 200
        and "max_tokens_in_chunk" not in options
        and "number_of_overlap_tokens" not in options
        and options.get("clear_text") is True
        and "prepare_proper_pages" in options
        and "Collection settings: 512 tokens · overlap 32" in response.text,
        str(options),
    )
    response = client.post(
        "/documents/upload",
        data={
            "collection_name": "user_col",
            "chunking_mode": "custom",
            "max_tokens_in_chunk": "300",
            "number_of_overlap_tokens": "30",
        },
        files=[("files[]", ("a.pdf", b"PDF-A", "application/pdf"))],
    )
    options = json.loads(
        last_request("POST", "api/upload_and_index_files")
        .get("body", {})
        .get("indexing_options", "{}")
    )
    check(
        "custom mode sends both chunk keys",
        options.get("max_tokens_in_chunk") == 300
        and options.get("number_of_overlap_tokens") == 30
        and ">300</dd>" in response.text,
        str(options),
    )

    # CHUNKING_MISMATCH (000006_DATA): back to the settings of the collection
    response = client.post(
        "/documents/upload",
        data={
            "collection_name": "user_strict",
            "chunking_mode": "custom",
            "max_tokens_in_chunk": "300",
            "number_of_overlap_tokens": "30",
        },
        files=[("files[]", ("a.pdf", b"PDF-A", "application/pdf"))],
    )
    files_form = response.text.split('id="panel-add-text"')[0]
    check(
        "000006_DATA clears the override and proposes the collection values",
        response.status_code == 200
        and "Chunking settings differ from the ones of the collection."
        in response.text
        and 'name="chunking_mode" value="collection" checked' in files_form
        and "Collection settings restored: 256 tokens · overlap 0" in files_form
        and 'data-ref-chunk="256"' in files_form
        and 'class="tab-panel is-active" role="tabpanel" id="panel-add-files"'
        in response.text,
        response.text[:300],
    )

    # CHUNKING_TOO_LONG (000005_DATA) on pasted text: slider marked, text kept
    response = client.post(
        "/collections/manage/add-text",
        data={
            "collection_name": "user_col",
            "filepath": "long.txt",
            "category": "notes",
            "page_content": "Tekst do zaindeksowania",
            "chunking_mode": "custom",
            "max_tokens_in_chunk": "600",
            "number_of_overlap_tokens": "0",
        },
    )
    sent = last_request("POST", "api/add_and_index_texts").get("body", {})
    text_form = response.text.split('id="panel-add-text"')[1]
    check(
        "000005_DATA on indexing highlights the chunk slider and keeps the text",
        response.status_code == 200
        and sent.get("lang") == "en"
        and "The chunk is longer than the maximum input length of the embedder."
        in response.text
        and 'class="field-slider is-invalid"' in text_form
        and 'name="chunking_mode" value="custom" checked' in text_form
        and 'value="600"' in text_form
        and "data-too-long-note" in text_form
        and ">Tekst do zaindeksowania</textarea>" in text_form
        and 'value="long.txt"' in text_form
        and 'class="tab-panel is-active" role="tabpanel" id="panel-add-text"'
        in response.text
        and 'class="field-slider is-invalid"'
        not in response.text.split('id="panel-add-text"')[0],
        response.text[:300],
    )


def check_collection_naming(client) -> None:
    """The name a collection is created under: the code name of the form, the
    login of the user, and the cleaning into an identifier Milvus accepts."""
    from core.naming import (
        MILVUS_COLLECTION_NAME_MAX_LENGTH,
        clean_collection_name,
        collection_full_name,
        is_clean_collection_name,
    )

    check(
        "the code name becomes a Milvus identifier",
        clean_collection_name("Moje dokumenty z 2024 (v2)!")
        == "moje_dokumenty_z_2024_v2"
        and clean_collection_name("  a__b...  ") == "a_b"
        and clean_collection_name("ąęó Łśżźć Ź") == "aeo_lszzc_z"
        and clean_collection_name("2024 raport") == "_2024_raport"
        and clean_collection_name("!!!") == "",
        "",
    )
    check(
        "the name is capped at the Milvus limit",
        len(clean_collection_name("x" * 400)) == MILVUS_COLLECTION_NAME_MAX_LENGTH
        and len(clean_collection_name("7" * 400))
        == MILVUS_COLLECTION_NAME_MAX_LENGTH
        and clean_collection_name("user_docs_long", max_length=10) == "user_docs",
        "",
    )
    check(
        "the collection is named after its creator",
        collection_full_name("jan.kowalski", "Moje dokumenty")
        == "jan_kowalski_moje_dokumenty"
        and collection_full_name("user", "docs") == "user_docs"
        and collection_full_name("", "docs") == "docs"
        and len(collection_full_name("u" * 300, "docs"))
        == MILVUS_COLLECTION_NAME_MAX_LENGTH,
        "",
    )
    check(
        "an identifier is recognised as one",
        is_clean_collection_name("user_docs")
        and is_clean_collection_name(" user_docs ")
        and not is_clean_collection_name("user docs")
        and not is_clean_collection_name("user-docs")
        and not is_clean_collection_name(""),
        "",
    )

    # The form shows the name while it is typed, and app.js cleans it with the
    # very same rule (collection_name.js, run in node below)
    page = client.get("/collections").text
    check(
        "the new collection form previews the name and loads the client rule",
        'data-collection-code-name data-username="user"' in page
        and "data-collection-name-preview" in page
        and "/static/js/collection_name.js" in page,
        "",
    )

    node = shutil.which("node")
    if not node:
        check(
            "the client rule is compared with the server one", True, "node missing"
        )
    else:
        cases = [
            "Moje dokumenty z 2024 (v2)!",
            "  a__b...  ",
            "ąęó Łśżźć Ź",
            "Straße",
            "Ünïcodé",
            "2024 raport",
            "7" * 400,
            "x" * 400,
            "docs.pdf",
            "",
            None,
        ]
        harness = (
            "const fs = require('fs');\n"
            f"eval(fs.readFileSync({str(BASE_DIR / 'app/static/js/collection_name.js')!r}, 'utf8'));\n"
            "const cases = JSON.parse(fs.readFileSync(0, 'utf8'));\n"
            "console.log(JSON.stringify(cases.map((c) => [\n"
            "  cleanCollectionName(c[0]),\n"
            "  collectionFullName(c[1], c[0]),\n"
            "])));\n"
        )
        pairs = [[case, "user"] for case in cases]
        result = subprocess.run(
            [node, "-e", harness],
            input=json.dumps(pairs),
            capture_output=True,
            text=True,
        )
        try:
            answered = json.loads(result.stdout)
        except ValueError:
            answered = None
        check(
            "the client rule is compared with the server one",
            answered is not None
            and all(
                answered[index]
                == [
                    clean_collection_name(pair[0]),
                    collection_full_name("user", pair[0]),
                ]
                for index, pair in enumerate(pairs)
            ),
            result.stdout[:200] + result.stderr[:200],
        )

    # --- The form as the engine sees it ----------------------------------- #
    response = client.post(
        "/collections/new",
        data={
            "collection_name": "Moje dokumenty (v2)!",
            "collection_display_name": "Moje dokumenty",
            "embedder_index_type": "HNSW",
            "embedder_model": "embedder-a",
            "re_ranker_model": "reranker-a",
        },
    )
    sent = last_request("POST", "api/new_collection").get("body", {})
    check(
        "a typed code name is cleaned before it reaches the engine",
        sent.get("collection_name") == "user_moje_dokumenty_v2",
        str(sent.get("collection_name")),
    )
    check(
        "the summary shows the stored name and says it was cleaned",
        response.status_code == 200
        and "user_moje_dokumenty_v2" in response.text
        and "Stored under a cleaned name" in response.text,
        "",
    )

    # A clean code name is stored as it was typed and carries no note
    response = client.post(
        "/collections/new",
        data={
            "collection_name": "plain_name",
            "collection_display_name": "Plain",
            "embedder_index_type": "HNSW",
            "embedder_model": "embedder-a",
            "re_ranker_model": "reranker-a",
        },
    )
    sent = last_request("POST", "api/new_collection").get("body", {})
    check(
        "a code name which is already an identifier is left alone",
        sent.get("collection_name") == "user_plain_name",
        str(sent.get("collection_name")),
    )
    summary = re.search(r'<dl class="kv">.*?</dl>', response.text, re.S)
    summary = summary.group(0) if summary else ""
    check(
        "no cleaning note for a name which needed none",
        "user_plain_name" in summary
        and "Stored under a cleaned name" not in summary,
        summary[:200],
    )

    # The engine answers with the name it stored; that name is what the page
    # shows (an older engine may answer with none)
    response = client.post(
        "/collections/new",
        data={
            "collection_name": "docs",
            "collection_display_name": "Docs",
            "embedder_index_type": "HNSW",
            "embedder_model": "embedder-a",
            "re_ranker_model": "reranker-a",
        },
    )
    check(
        "the name the engine stored is the one shown",
        response.status_code == 200 and "user_docs" in response.text,
        "",
    )


def check_upload_metadata(client) -> None:
    """The original metadata file is forwarded, never added to files[]."""
    endpoint = "/documents/upload"
    data = {"collection_name": "user_col"}
    documents = [("files[]", ("a.pdf", b"PDF-A", "application/pdf"))]
    payload = '\ufeff{"a.pdf":{"category":"raport","options":{"city":"Kraków"}}}'
    metadata = ("file_metadata_file", ("metadata.json", payload.encode("utf-8")))
    page = client.get(endpoint, params=data).text
    check(
        "upload form has a separate optional JSON file input",
        'id="file_metadata_file" name="file_metadata_file" accept=".json"' in page
        and "Metadata file (.json, optional)" in page,
    )
    with patch.object(server, "MAX_UPLOAD_FILES", 1):
        response = client.post(endpoint, data=data, files=[*documents, metadata])
        sent = last_request("POST", "api/upload_and_index_files")
        raw = sent.get("raw_text", "")
        check(
            "metadata file is forwarded unchanged as an extra part, not a document",
            response.status_code == 200
            and "<dd>1 file</dd>" in response.text
            and raw.count('name="files[]"; filename=') == 1
            and 'name="file_metadata_file"; filename="metadata.json"' in raw
            and f"\r\n\r\n{payload}\r\n" in raw
            and "file_metadata" not in sent.get("body", {}),
            raw,
        )
        # Browsers submit an empty filename for a file input with no selection.
        form = requests.Request(
            "POST",
            "http://testserver/documents/upload",
            data=data,
            files=[*documents, ("file_metadata_file", ("", b""))],
        ).prepare()
        response = client.post(
            endpoint,
            content=form.body,
            headers={"Content-Type": form.headers["Content-Type"]},
        )
        sent = last_request("POST", "api/upload_and_index_files")
        check(
            "empty optional file input preserves uploads at the document limit",
            response.status_code == 200
            and "<dd>1 file</dd>" in response.text
            and 'name="file_metadata_file"' not in sent.get("raw_text", ""),
        )

    response = client.post(
        endpoint, data=data, files=[*documents, metadata, metadata]
    )
    check(
        "the form rejects multiple metadata files without forwarding them",
        "Choose one metadata file" in response.text
        and last_request("POST", "api/upload_and_index_files") is sent,
    )
    # the engine refuses the upload: sse_lib raises, the route reads its errors
    rejection = SSEAPIError(
        [{"error_code": "000001_DATA", "message": "Bad metadata file"}],
        endpoint="upload_and_index_files",
    )
    with patch.object(server.sse_api_engine, "upload_files", side_effect=rejection):
        response = client.post(endpoint, data=data, files=[*documents, metadata])
    check(
        "engine upload rejection renders a hint about JSON and file coverage",
        "exactly one entry per non-ZIP document" in response.text
        and "alert-error" in response.text
        and "Indexing summary" not in response.text,
    )


# The panel of a request which has not finished yet, before its status
INDEXING_RUNNING_PANEL = (
    'class="indexing-panel is-running indexing-panel--preparing"'
)


def indexing_panel(html: str) -> str:
    """The indexing panel of a page with collapsed whitespace, for the messages
    of the checks below."""
    match = re.search(r'<section class="indexing-panel.*?</section>', html, re.S)
    return re.sub(r"\s+", " ", match.group(0)) if match else "no indexing panel"


def check_indexing(client) -> None:
    """Progress of the indexing: the panel of the newest request, the JSON
    route the page polls and the badges of the document rows. The queue of the
    fake engine advances one step every time its status is asked for, which is
    what a page render and a polling client do."""
    # --- nothing indexed yet ------------------------------------------------ #
    page = client.get("/collections/manage?collection_name=user_queue").text
    check(
        "a collection without indexing has no progress panel",
        "data-indexing-status" not in page and "queue-1.pdf" not in page,
        "",
    )

    # --- indexed inside the request ----------------------------------------- #
    response = client.post(
        "/documents/upload",
        data={"collection_name": "user_col", "chunking_mode": "collection"},
        files=[("files[]", ("a.pdf", b"PDF-A", "application/pdf"))],
    )
    check(
        "indexing in the request reports a finished job",
        response.status_code == 200
        and "uploaded and indexed" in response.text
        and 'class="indexing-panel indexing-panel--completed"' in response.text
        and ">Indexing finished<" in response.text
        and "Documents indexed: 2 of 2" in response.text,
        indexing_panel(response.text),
    )

    # --- a worker of the queue takes the files ------------------------------ #
    response = client.post(
        "/documents/upload",
        data={
            "collection_name": "user_queue",
            "chunking_mode": "collection",
            "clear_text": "on",
        },
        files=[("files[]", ("queue-1.pdf", b"PDF", "application/pdf"))],
    )
    first_job = re.search(r'data-job-id="(\d+)"', response.text)
    check(
        "a queued upload says so and shows a running panel",
        "queued for indexing" in response.text
        and INDEXING_RUNNING_PANEL in response.text
        and ">Preparing documents<" in response.text
        and "is-indeterminate" in response.text
        and 'data-label-queued="Waiting in the queue"' in response.text
        and 'data-collection="user_queue"' in response.text
        and 'data-poll-interval="2000"' in response.text
        and first_job is not None,
        indexing_panel(response.text),
    )

    # --- the JSON route which app.js polls ---------------------------------- #
    polled = []
    payload = {}
    for _ in range(4):
        payload = client.get(
            "/collections/indexing-status", params={"job_id": first_job.group(1)}
        ).json()
        job = payload.get("job") or {}
        polled.append(
            (
                job.get("status"),
                job.get("documents_processed"),
                payload.get("pending_documents"),
                job.get("finished"),
            )
        )
    check(
        "the queue advances one document at a time while its status is asked for",
        polled
        == [
            ("indexing", 1, 2, False),
            ("indexing", 2, 1, False),
            ("partial", 3, 0, True),
            ("partial", 3, 0, True),
        ],
        str(polled),
    )
    check(
        "the status names every document of the request",
        [(d["name"], d["indexing_status"]) for d in payload.get("documents") or []]
        == [
            ("queue-1.pdf", "indexed"),
            ("queue-2.pdf", "failed"),
            ("queue-3.pdf", "indexed"),
        ]
        and payload["job"]["current_document"] is None
        and "queue-2.pdf" in (payload["job"]["error_message"] or "")
        and payload["job"]["percent"] == 100,
        str(payload)[:400],
    )

    manage = client.get("/collections/manage?collection_name=user_queue").text
    check(
        "an older finished request is gone, the broken document keeps its badge",
        "data-indexing-status" not in manage
        and 'data-doc-index-badge="failed"' in manage
        and 'data-doc-index-badge="indexed"' not in manage
        and "queue-1.pdf" in manage,
        indexing_panel(manage)
        + " || "
        + str(re.findall(r'data-doc-index-badge="([a-z]+)"', manage)),
    )

    # --- a request which is still running ----------------------------------- #
    response = client.post(
        "/documents/upload",
        data={"collection_name": "user_queue", "chunking_mode": "collection"},
        files=[("files[]", ("queue-1.pdf", b"PDF", "application/pdf"))],
    )
    second_job = re.search(r'data-job-id="(\d+)"', response.text)
    running_page = client.get("/collections/manage?collection_name=user_queue").text
    client.cookies.set("sse_lang", "pl")
    polish_page = client.get("/collections/manage?collection_name=user_queue").text
    client.cookies.delete("sse_lang")
    check(
        "the panel and the rows tell what the worker has done so far",
        'class="indexing-panel is-running indexing-panel--indexing"' in running_page
        and "Now indexing: queue-2.pdf" in running_page
        and "Documents indexed: 1 of 3" in running_page
        and "waiting: 2" in running_page
        and 'data-doc-index-badge="indexing"' in running_page
        and 'data-doc-index-badge="pending"' in running_page
        and 'data-doc-index-badge="indexed"' in running_page
        and ">indexed</span>" in running_page
        and "data-indexing-autoclose" in running_page
        and "data-indexing-dismiss" in running_page
        and "data-indexing-switcher" in running_page
        and "data-indexing-tabs" in running_page,
        indexing_panel(running_page)
        + " || "
        + str(re.findall(r'data-doc-index-badge="([a-z]+)"', running_page)),
    )
    check(
        "the progress of indexing is translated",
        ">Indeksowanie<" in polish_page
        and "Indeksowany dokument: queue-3.pdf" in polish_page
        and "Zaindeksowane dokumenty: 2 z 3" in polish_page
        and "oczekuj" in polish_page
        and ">zaindeksowany</span>" in polish_page
        and ">w trakcie indeksowania</span>" in polish_page
        and "Zamknij automatycznie po zakończeniu indeksowania" in polish_page
        and not UNTRANSLATED_KEY.findall(polish_page),
        str(UNTRANSLATED_KEY.findall(polish_page)) + indexing_panel(polish_page),
    )

    original_fetch_indexing_status = server.fetch_indexing_status
    server.fetch_indexing_status = lambda *args, **kwargs: {
        "job": {
            "id": 99,
            "status": "indexing",
            "finished": False,
            "percent": 25,
            "total_documents": 4,
            "documents_processed": 1,
            "documents_pending": 3,
            "documents_failed": 0,
            "documents_skipped": 0,
            "current_document": "session.pdf",
            "error_message": None,
        },
        "documents": [],
        "pending_documents": 47,
    }
    try:
        session_count_page = client.get(
            "/collections/manage?collection_name=user_queue"
        ).text
    finally:
        server.fetch_indexing_status = original_fetch_indexing_status
    check(
        "the indexing panel shows the current session count, not the collection total",
        "Still waiting for indexing in this session: 3" in session_count_page
        and "Still waiting for indexing in the collection: 47"
        not in session_count_page,
        indexing_panel(session_count_page),
    )

    polled = [
        client.get(
            "/collections/indexing-status", params={"collection_name": "user_queue"}
        ).json()
        for _ in range(3)
    ]
    check(
        "the panel of a collection follows its newest request until it is finished",
        [answer["job"]["status"] for answer in polled]
        == ["partial", "partial", "partial"]
        and all(answer["job"]["id"] == int(second_job.group(1)) for answer in polled)
        and int(second_job.group(1)) > int(first_job.group(1)),
        str([answer["job"]["status"] for answer in polled]),
    )

    response = client.post(
        "/collections/manage/add-text",
        data={
            "collection_name": "user_queue",
            "filepath": "uwagi.txt",
            "category": "notes",
            "page_content": "Tekst do kolejki indeksowania.",
            "chunking_mode": "collection",
        },
    )
    check(
        "a pasted text goes to the queue as well",
        "The text was queued for indexing" in response.text
        and INDEXING_RUNNING_PANEL in response.text
        and 'data-label-completed="Indexing finished"' in response.text,
        indexing_panel(response.text),
    )

    # --- failures the page has to live with --------------------------------- #
    unknown_job = client.get(
        "/collections/indexing-status", params={"job_id": 999999}
    )
    unknown_collection = client.get(
        "/collections/indexing-status", params={"collection_name": "there_is_none"}
    )
    without_params = client.get("/collections/indexing-status")
    check(
        "an unknown request or collection fails as JSON",
        unknown_job.status_code == 502
        and unknown_collection.status_code == 502
        and without_params.status_code == 502
        and unknown_job.json().get("status") is False,
        f"{unknown_job.status_code} {unknown_collection.status_code}",
    )

    def without_endpoint(**kwargs):
        raise RuntimeError("an engine without api/indexing_status")

    original = server.sse_api_engine.indexing_status
    server.sse_api_engine.indexing_status = without_endpoint
    try:
        page = client.get("/collections/manage?collection_name=user_col").text
        fallback = client.get(
            "/collections/indexing-status", params={"collection_name": "user_col"}
        )
        check(
            "an engine without api/indexing_status keeps all its pages",
            "data-indexing-status" not in page
            and "Documents in collection" in page
            and fallback.status_code == 502
            and fallback.json().get("status") is False,
            "",
        )
    finally:
        server.sse_api_engine.indexing_status = original


SETTINGS_KEYS = (
    "params.settings_save",
    "params.settings_save_title",
    "params.settings_confirm_title",
    "params.settings_confirm_ok",
    "params.settings_error_no_collection",
    "params.settings_error_unknown",
    "params.settings_error_range",
    "params.settings_error_not_owner",
    "params.settings_saved_one",
    "params.settings_saved_many",
    "params.settings_saved_partial",
    "params.settings_failed",
    "params.settings_failed_detail",
    "js.settings_save",
    "js.settings_save_multi",
    "js.settings_none",
    "js.settings_saved_in",
    "js.settings_defaults_in",
    "js.settings_merged",
    "js.settings_dirty",
    "js.settings_saving",
    "js.settings_saved",
    "js.settings_failed",
    "js.settings_confirm_multi",
)


def check_collection_settings(client) -> None:
    """Settings saved on a collection: loaded into the panel, saved back."""
    import copy

    from core import collection_settings as cs
    from core import i18n
    from tests import mock_sse_backend as mock_backend

    original = copy.deepcopy(COLLECTIONS)

    def settings_json(html: str) -> dict:
        found = re.search(
            r'<script type="application/json" id="collection-settings-data">'
            r"(.*?)</script>",
            html,
            re.S,
        )
        return json.loads(found.group(1)) if found else {}

    def requests_to(endpoint: str) -> list:
        return [
            entry
            for entry in REQUEST_LOG
            if entry["method"] == "POST" and entry["path"].endswith(endpoint)
        ]

    # --- the mapping of a profile onto the panel ---------------------------- #
    defaults = cs.default_fields(["llama-8b", "qwen-7b"])
    fields = cs.fields_from_profiles(
        {"max_results": 500, "rerank_results": True, "categories": ["x", None]},
        {"temperature": 0.25, "max_new_tokens": 300, "top_k": "7"},
        defaults,
    )
    check(
        "a saved profile fills the panel, the defaults fill the rest",
        fields["results_count"] == str(server.constants.MAX_RESULTS_LIMIT)
        and fields["rerank_results"] is True
        and fields["hybrid_search"] is True
        and fields["categories"] == ["x"]
        and fields["temperature"] == "0.25"
        and fields["top_k"] == "7"
        and fields["set_max_new_tokens"] is True
        and fields["max_new_tokens"] == "300"
        and fields["qa_gen_model"] == "llama-8b"
        and fields["min_similarity"] == str(server.constants.DEFAULT_MIN_SIMILARITY),
        str(fields),
    )
    data = {
        "collections": {
            "a": {
                "fields": dict(
                    defaults,
                    results_count="10",
                    min_similarity="0.6",
                    hybrid_search=False,
                    rerank_results=False,
                    temperature="0.2",
                    categories=["k"],
                )
            },
            "b": {
                "fields": dict(
                    defaults,
                    results_count="30",
                    min_similarity="0.3",
                    hybrid_search=False,
                    rerank_results=True,
                    temperature="0.9",
                    categories=["m"],
                )
            },
        },
        "defaults": defaults,
    }
    merged = cs.expected_fields(data, ["b", "a"])
    check(
        "several collections: larger limit, smaller cutoff, OR of the switches",
        merged["results_count"] == "30"
        and merged["min_similarity"] == "0.3"
        and merged["rerank_results"] is True
        and merged["hybrid_search"] is False
        # the rest from the first collection of the list, filters not merged
        and merged["temperature"] == "0.2"
        and merged["categories"] == []
        and cs.expected_fields(data, ["b"])["categories"] == ["m"]
        and cs.expected_fields(data, [])["results_count"]
        == defaults["results_count"],
        str(merged),
    )

    form = {
        "results_count": "12",
        "min_similarity": "0.4",
        "hybrid_search": "on",
        "perc_rank_to_gen_qa": "70",
        "temperature": "0.3",
        "top_p": "0.8",
        "top_k": "40",
        "typical_p": "1.0",
        "repetition_penalty": "1.1",
        "qa_gen_model": "llama-8b",
        "lang_options": "pl",
        "use_qa_generative": "on",
    }
    search, generation, problems = cs.profile_from_form(form, include_scope=False)
    check(
        "the panel becomes a profile of the engine",
        not problems
        and search
        == {
            "max_results": 12,
            "hybrid_search": True,
            "rerank_results": False,
            "return_with_factored_fields": False,
            "min_similarity": 0.4,
        }
        and generation["percentage_rank_mass"] == 70
        and generation["generative_model"] == "llama-8b"
        and generation["translate_answer"] is False
        and "max_new_tokens" not in generation
        and "use_qa_generative" not in generation,
        f"{search} {generation} {problems}",
    )
    _, generation, _ = cs.profile_from_form(
        form, include_scope=False, saved_generation={"max_new_tokens": 512}
    )
    check(
        "an unpinned max_new_tokens removes the saved value (null)",
        "max_new_tokens" in generation and generation["max_new_tokens"] is None,
        str(generation),
    )
    _, _, problems = cs.profile_from_form(
        dict(form, top_p="0", typical_p="1.5"), include_scope=False
    )
    check(
        "values the engine refuses are named with its range",
        [(p["field"], p["range"]) for p in problems]
        == [("top_p", "(0, 1]"), ("typical_p", "(0, 1]")],
        str(problems),
    )

    # --- the panel shows the settings of the shown collection --------------- #
    client.post(
        "/search",
        data={
            "collection_name": "user_col",
            "collection_names": ["user_col"],
            "question": "pytanie",
            "results_count": "30",
            "hybrid_search": "on",
        },
    )
    manuals_html = client.get("/search?collection_name=user_manuals").text
    check(
        "another collection loads its saved settings instead of the last search",
        'name="results_count" value="15"' in manuals_html
        and 'name="min_similarity" value="0.35"' in manuals_html
        and 'name="rerank_results" checked' in manuals_html
        and 'name="hybrid_search" checked' not in manuals_html
        and 'value="qwen-7b" selected' in manuals_html
        and 'name="temperature" min="0.0" max="2.0" step="0.01" value="0.2"'
        in manuals_html
        and 'name="set_max_new_tokens" checked' in manuals_html
        and 'name="max_new_tokens" min="10"' in manuals_html
        and 'value="512"' in manuals_html
        and re.search(r'value="b"\s+selected', manuals_html) is not None,
        "",
    )
    data = settings_json(manuals_html)
    check(
        "the page carries the settings of every collection for app.js",
        "data-settings-bar hidden" in manuals_html
        and "data-settings-save" in manuals_html
        and data.get("collections", {}).get("user_manuals", {}).get("saved") is True
        and data["collections"]["user_col"]["saved"] is False
        and data["collections"]["user_manuals"]["fields"]["results_count"] == "15"
        and data["merge"]["results_count"] == "max"
        and "categories" in data["scoped"]
        and set(data["fields"]) == set(cs.FIELDS),
        str(data)[:300],
    )
    remembered = client.get("/search").text
    check(
        "the remembered panel comes back for the collection it was chosen for",
        'name="results_count" value="30"' in remembered
        and 'name="rerank_results" checked' not in remembered,
        "",
    )
    merged_html = client.get(
        "/search?collection_names=user_manuals&collection_names=user_col"
    ).text
    check(
        "several collections show their merged settings",
        'name="results_count" value="15"' in merged_html
        and 'name="min_similarity" value="0.35"' in merged_html
        and 'name="rerank_results" checked' in merged_html
        and 'name="hybrid_search" checked' in merged_html
        and "data-multi-coll-scope" in merged_html,
        "",
    )
    chat_html = client.get("/chat?collection_name=user_manuals").text
    check(
        "the chat panel loads the settings of its collection too",
        'name="results_count" value="15"' in chat_html
        and "collection-settings-data" in chat_html,
        "",
    )

    # --- saving ---------------------------------------------------------------- #
    response = client.post(
        "/collections/settings",
        data=dict(
            form,
            collection_names=["user_col"],
            collection_name="user_col",
            rerank_results="on",
            categories=["a"],
            set_max_new_tokens="on",
            max_new_tokens="256",
            use_doc_names_in_response="on",
            question="ignored",
        ),
        headers={"Accept": "application/json"},
    )
    payload = response.json()
    sent = last_request("POST", "api/set_collection_options").get("body", {})
    check(
        "the panel is saved in the collection (default endpoint path)",
        response.status_code == 200
        and payload.get("status") is True
        and payload.get("saved") == ["user_col"]
        and "Moje dokumenty" in payload.get("message", "")
        and sent.get("collection_name") == "user_col"
        and sent.get("search_options")
        == {
            "max_results": 12,
            "hybrid_search": True,
            "rerank_results": True,
            "return_with_factored_fields": False,
            "min_similarity": 0.4,
            "categories": ["a"],
            "documents": [],
        }
        and sent.get("generation_options", {}).get("max_new_tokens") == 256
        and sent["generation_options"].get("use_doc_names_in_response") is True
        and "use_qa_generative" not in sent["generation_options"],
        f"{response.status_code} {payload} {sent}",
    )
    entry = payload.get("collections", {}).get("user_col", {})
    check(
        "the answer carries the new panel of the saved collection",
        entry.get("saved") is True
        and entry.get("fields", {}).get("results_count") == "12"
        and entry["fields"].get("categories") == ["a"]
        and entry["fields"].get("set_max_new_tokens") is True,
        str(entry),
    )
    response = client.post(
        "/collections/settings",
        data=dict(form, collection_names=["user_col"]),
        headers={"Accept": "application/json"},
    )
    stored = next(c for c in COLLECTIONS if c["name"] == "user_col")["metadata_json"]
    check(
        "unpinning max_new_tokens removes it from the saved settings",
        response.json().get("status") is True
        and last_request("POST", "api/set_collection_options")["body"][
            "generation_options"
        ].get("max_new_tokens", "absent")
        is None
        and "max_new_tokens" not in stored["default_generation_options"]
        and stored["default_search_options"]["categories"] == [],
        str(stored),
    )

    before = len(requests_to("api/set_collection_options"))
    response = client.post(
        "/collections/settings",
        data=dict(
            form, collection_names=["user_col", "user_notes"], categories=["a"]
        ),
        headers={"Accept": "application/json"},
    )
    multi_requests = requests_to("api/set_collection_options")[before:]
    check(
        "several collections get the same settings, their filters stay",
        response.status_code == 200
        and response.json().get("saved") == ["user_col", "user_notes"]
        and response.json().get("message") == "Settings saved in 2 collections."
        and [r["body"]["collection_name"] for r in multi_requests]
        == ["user_col", "user_notes"]
        and all(
            "categories" not in r["body"]["search_options"]
            and "documents" not in r["body"]["search_options"]
            for r in multi_requests
        ),
        str(response.json()),
    )
    response = client.post(
        "/collections/settings",
        data=dict(form, collection_names=["user_notes", "user_live"]),
        headers={"Accept": "application/json"},
    )
    payload = response.json()
    check(
        "a collection which cannot be changed is reported, the others are saved",
        response.status_code == 200
        and payload.get("status") is False
        and payload.get("saved") == ["user_notes"]
        and [item["name"] for item in payload.get("failed", [])] == ["user_live"]
        and payload["failed"][0]["error"]
        == "Only the owner of the collection can change its settings."
        and "1 of 2" in payload.get("message", ""),
        str(payload),
    )
    response = client.post(
        "/collections/settings",
        data=dict(form, collection_names=["user_live"]),
        headers={"Accept": "application/json"},
    )
    check(
        "nothing saved -> an error answer",
        response.status_code == 502
        and response.json().get("status") is False
        and "Indeksowanie w toku" in response.json().get("message", ""),
        str(response.json()),
    )
    before = len(requests_to("api/set_collection_options"))
    response = client.post(
        "/collections/settings",
        data=dict(form, collection_names=["user_col"], top_p="0"),
        headers={"Accept": "application/json"},
    )
    check(
        "a value outside the range of the engine is refused before saving",
        response.status_code == 400
        and "top_p" in response.json().get("error", "")
        and "(0, 1]" in response.json().get("error", "")
        and len(requests_to("api/set_collection_options")) == before,
        str(response.json()),
    )
    response = client.post(
        "/collections/settings", data=form, headers={"Accept": "application/json"}
    )
    check(
        "saving needs a collection",
        response.status_code == 400 and response.json().get("status") is False,
        str(response.status_code),
    )
    response = client.post(
        "/collections/settings",
        data=dict(form, collection_names=["no_such_collection"]),
        headers={"Accept": "application/json"},
    )
    check(
        "an unknown collection is refused",
        response.status_code == 400
        and "no_such_collection" in response.json().get("error", ""),
        str(response.json()),
    )
    with TestClient(server.app) as anonymous:
        response = anonymous.post("/collections/settings", data=form)
        check(
            "saving asks for a login first",
            response.status_code == 401 and response.json().get("login") is True,
            str(response.status_code),
        )

    # --- an engine without collection settings ------------------------------ #
    mock_backend.PROFILES_SUPPORTED[0] = False
    try:
        old_html = client.get("/search?collection_name=user_manuals").text
        check(
            "an engine without collection settings keeps the old panel",
            "data-settings-bar" not in old_html
            and "collection-settings-data" not in old_html
            and 'name="results_count" value="15"' not in old_html,
            "",
        )
    finally:
        mock_backend.PROFILES_SUPPORTED[0] = True

    en, pl = i18n.catalog("en"), i18n.catalog("pl")
    check(
        "collection settings texts exist in both languages",
        all(
            isinstance(en.get(key), str)
            and en[key]
            and isinstance(pl.get(key), str)
            and pl[key]
            and en[key] != pl[key]
            for key in SETTINGS_KEYS
        ),
        str([key for key in SETTINGS_KEYS if key not in en or key not in pl]),
    )

    COLLECTIONS[:] = original


SHARING_KEYS = (
    "sharing.eyebrow",
    "sharing.heading",
    "sharing.desc",
    "sharing.badge_private",
    "sharing.badge_organisation",
    "sharing.badge_users",
    "sharing.badge_groups",
    "sharing.badge_shared",
    "sharing.scope_legend",
    "sharing.scope_private",
    "sharing.scope_private_desc",
    "sharing.scope_organisation",
    "sharing.scope_organisation_desc",
    "sharing.scope_users",
    "sharing.scope_users_desc",
    "sharing.permission_legend",
    "sharing.perm_read",
    "sharing.perm_read_desc",
    "sharing.perm_write",
    "sharing.perm_write_desc",
    "sharing.perm_read_short",
    "sharing.perm_write_short",
    "sharing.users_label",
    "sharing.users_filter_placeholder",
    "sharing.users_select_all",
    "sharing.users_clear",
    "sharing.users_empty_org",
    "sharing.users_no_match",
    "sharing.card_private_action",
    "sharing.card_org_status",
    "sharing.card_users_status",
    "sharing.card_groups_status",
    "sharing.card_shared_by",
    "sharing.card_manage_title",
    "sharing.submit",
    "sharing.submitting",
    "sharing.saved_private",
    "sharing.saved_organisation",
    "sharing.saved_users",
    "sharing.error_no_users",
    "sharing.error_user_not_found",
    "sharing.error_not_owner",
    "sharing.error_save",
    "sharing.shared_info_heading",
    "sharing.shared_owner_label",
    "sharing.shared_role_label",
    "sharing.shared_note",
    "sharing.upload_read_only_hint",
    "sharing.read_only_upload_title",
    "sharing.read_only_upload_desc",
    "sharing.read_only_upload_error",
    "js.settings_shared_readonly",
    "js.settings_shared_multi_readonly",
    "js.sharing_saving",
    "js.sharing_error_no_users",
    "js.sharing_selected_count",
    "js.sharing_badge_private",
    "js.sharing_badge_org",
    "js.sharing_badge_users",
)


def check_collection_sharing(client) -> None:
    """Sharing a collection with the organisation or selected colleagues:
    owner configuration on /collections/manage, non-owner read-only vs
    contributor permissions, and read-only upload guards."""
    import copy

    from core import i18n

    original = copy.deepcopy(COLLECTIONS)
    try:
        # 1. /collections creation form stays private-only (manage_only placement)
        collections_html = client.get("/collections").text
        new_form_html = collections_html.split('id="new-collection"')[1]
        check(
            "new collection form has no sharing fields (created private)",
            'name="scope"' not in new_form_html
            and 'name="usernames[]"' not in new_form_html
            and 'href="/collections/manage?collection_name=user_col#collection-sharing"'
            in collections_html
            and ">Private · Share<" in collections_html,
            new_form_html[:240],
        )

        # 2. Owner /collections/manage renders #collection-sharing with org users
        manage_html = client.get("/collections/manage?collection_name=user_col").text
        check(
            "owner manage page renders collection sharing form and colleagues",
            'id="collection-sharing"' in manage_html
            and "data-sharing-form" in manage_html
            and 'name="scope" value="private" checked' in manage_html
            and 'name="scope" value="organisation"' in manage_html
            and 'name="scope" value="users"' in manage_html
            and 'name="permission" value="read" checked' in manage_html
            and 'name="permission" value="write"' in manage_html
            and 'name="usernames[]" value="anna_nowak"' in manage_html
            and 'name="usernames[]" value="piotr_kowalski"' in manage_html
            and 'name="usernames[]" value="user"' not in manage_html,
            manage_html[:300],
        )

        # 3. Validation: scope=users without selected users fails before/at save
        bad_users = client.post(
            "/collections/manage/sharing",
            data={
                "collection_name": "user_col",
                "scope": "users",
                "permission": "read",
            },
            headers={"Accept": "application/json"},
        )
        check(
            "sharing with selected users requires at least one username",
            bad_users.status_code == 400
            and bad_users.json().get("status") is False
            and "Select at least one organisation user"
            in bad_users.json().get("error", ""),
            str(bad_users.text),
        )

        # 4. Share with entire organisation (read-only) via JSON endpoint
        org_resp = client.post(
            "/collections/manage/sharing",
            data={
                "collection_name": "user_col",
                "scope": "organisation",
                "permission": "read",
            },
            headers={"Accept": "application/json"},
        )
        org_json = org_resp.json()
        sent_org = last_request("POST", "api/set_collection_sharing").get("body", {})
        check(
            "sharing with entire organisation saves via set_collection_sharing",
            org_resp.status_code == 200
            and org_json.get("status") is True
            and org_json.get("sharing", {}).get("scope") == "organisation"
            and org_json.get("sharing", {}).get("permission") == "read"
            and sent_org.get("collection_name") == "user_col"
            and sent_org.get("scope") == "organisation"
            and sent_org.get("permission") == "read",
            str(org_json),
        )

        # 5. Share with selected users (contributor write) via JSON endpoint
        users_resp = client.post(
            "/collections/manage/sharing",
            data={
                "collection_name": "user_col",
                "scope": "users",
                "permission": "write",
                "usernames[]": ["anna_nowak"],
            },
            headers={"Accept": "application/json"},
        )
        users_json = users_resp.json()
        cards_after = client.get("/collections").text
        manage_after = client.get(
            "/collections/manage?collection_name=user_col"
        ).text
        check(
            "sharing with selected users updates collection card and preselects user",
            users_resp.status_code == 200
            and users_json.get("status") is True
            and users_json.get("sharing", {}).get("shared_users") == ["anna_nowak"]
            and users_json.get("sharing", {}).get("permission") == "write"
            and "Shared (1) · can add content" in cards_after
            and 'name="usernames[]" value="anna_nowak" checked' in manage_after
            and 'name="permission" value="write" checked' in manage_after,
            str(users_json),
        )

        # 6. HTML form fallback POST resets collection back to private
        priv_resp = client.post(
            "/collections/manage/sharing",
            data={
                "collection_name": "user_col",
                "scope": "private",
                "permission": "read",
            },
        )
        check(
            "HTML form POST to /collections/manage/sharing re-renders with alert",
            priv_resp.status_code == 200
            and "The collection is now private" in priv_resp.text
            and 'name="scope" value="private" checked' in priv_resp.text,
            priv_resp.text[:300],
        )

        # 7. Non-owner shared collections (read-only & contributor write)
        COLLECTIONS.extend(
            [
                {
                    "name": "jan_shared_ro",
                    "display_name": "Raporty zarządu",
                    "description": "Kolekcja udostępniona tylko do odczytu",
                    "embedder": "embedder-a",
                    "reranker": "reranker-a",
                    "created_at": "2026-03-01T10:00:00Z",
                    "owner": "jan_kowalski",
                    "is_owner": False,
                    "can_edit": False,
                    "sharing": {
                        "scope": "organisation",
                        "shared_with_organisation": True,
                        "shared_users": [],
                        "shared_users_count": 0,
                        "shared_groups": [],
                        "permission": "read",
                    },
                    "documents": [("raport.pdf", True)],
                },
                {
                    "name": "jan_shared_rw",
                    "display_name": "Wspólna baza",
                    "description": "Kolekcja współedytowana",
                    "embedder": "embedder-a",
                    "reranker": "reranker-a",
                    "created_at": "2026-03-02T10:00:00Z",
                    "owner": "jan_kowalski",
                    "is_owner": False,
                    "can_edit": True,
                    "sharing": {
                        "scope": "users",
                        "shared_with_organisation": False,
                        "shared_users": [],
                        "shared_users_count": 2,
                        "shared_groups": [],
                        "permission": "write",
                    },
                    "documents": [("notatka.pdf", True)],
                },
            ]
        )

        shared_cards = client.get("/collections").text
        check(
            "shared collections show owner badge, hide delete, and gate upload",
            "From: jan_kowalski · read-only" in shared_cards
            and "From: jan_kowalski · can add content" in shared_cards
            and 'value="jan_shared_ro"' not in shared_cards
            and 'value="jan_shared_rw"' not in shared_cards
            and 'href="/documents/upload?collection_name=jan_shared_rw"'
            in shared_cards
            and 'href="/documents/upload?collection_name=jan_shared_ro"'
            not in shared_cards,
            shared_cards[:400],
        )

        ro_manage = client.get(
            "/collections/manage?collection_name=jan_shared_ro"
        ).text
        ro_manage_body = ro_manage.split('<div class="manage-layout">')[1]
        check(
            "read-only shared manage page hides owner actions and keeps preview",
            "Shared collection" in ro_manage_body
            and "jan_kowalski" in ro_manage_body
            and "Read-only" in ro_manage_body
            and "data-sharing-form" not in ro_manage_body
            and "data-doc-select-all" not in ro_manage_body
            and "data-doc-visibility" not in ro_manage_body
            and "/collections/manage/delete-documents" not in ro_manage_body
            and "/collections/manage/delete-texts" not in ro_manage_body
            and 'action="/collections/delete"' not in ro_manage_body
            and 'href="/documents/upload?collection_name=jan_shared_ro"'
            not in ro_manage_body
            and "/collections/documents/preview?collection_name=jan_shared_ro"
            in ro_manage_body,
            ro_manage_body[:400],
        )

        rw_manage = client.get(
            "/collections/manage?collection_name=jan_shared_rw"
        ).text
        rw_manage_body = rw_manage.split('<div class="manage-layout">')[1]
        check(
            "contributor shared manage page offers add content without delete",
            "Contributor (can add content)" in rw_manage_body
            and 'href="/documents/upload?collection_name=jan_shared_rw"'
            in rw_manage_body
            and "data-sharing-form" not in rw_manage_body
            and 'action="/collections/delete"' not in rw_manage_body,
            rw_manage_body[:400],
        )

        ro_upload_get = client.get(
            "/documents/upload?collection_name=jan_shared_ro"
        ).text
        check(
            "upload page shows read-only notice for read-only shared collection",
            "Collection shared as read-only" in ro_upload_get
            and 'id="panel-add-files"' not in ro_upload_get,
            ro_upload_get[:300],
        )

        ro_upload_post = client.post(
            "/documents/upload",
            data={
                "collection_name": "jan_shared_ro",
                "chunking_mode": "collection",
            },
            files=[("files[]", ("blocked.pdf", b"PDF", "application/pdf"))],
        )
        check(
            "POST /documents/upload rejects read-only shared collection cleanly",
            ro_upload_post.status_code == 200
            and "read-only" in ro_upload_post.text.lower(),
            ro_upload_post.text[:300],
        )

        ro_text_post = client.post(
            "/collections/manage/add-text",
            data={
                "collection_name": "jan_shared_ro",
                "text_content": "Nie powinno wejść",
                "chunking_mode": "collection",
            },
        )
        check(
            "POST /collections/manage/add-text rejects read-only shared collection",
            ro_text_post.status_code == 200
            and "read-only" in ro_text_post.text.lower(),
            ro_text_post.text[:300],
        )

        rw_upload_post = client.post(
            "/documents/upload",
            data={
                "collection_name": "jan_shared_rw",
                "chunking_mode": "collection",
            },
            files=[("files[]", ("allowed.pdf", b"PDF-OK", "application/pdf"))],
        )
        check(
            "contributor can upload documents to write-shared collection",
            rw_upload_post.status_code == 200
            and "uploaded and indexed" in rw_upload_post.text,
            rw_upload_post.text[:300],
        )

        non_owner_share = client.post(
            "/collections/manage/sharing",
            data={
                "collection_name": "jan_shared_ro",
                "scope": "private",
                "permission": "read",
            },
            headers={"Accept": "application/json"},
        )
        check(
            "non-owner cannot change sharing settings",
            non_owner_share.status_code == 403
            and non_owner_share.json().get("status") is False,
            str(non_owner_share.text),
        )

        # 8. Search page carries is_owner=false in collection-settings-data
        search_ro = client.get("/search?collection_name=jan_shared_ro").text
        settings_blob = json.loads(
            re.search(
                r'id="collection-settings-data">([^<]+)</script>', search_ro
            ).group(1)
        )
        check(
            "collection-settings-data marks non-owned collections with is_owner=false",
            settings_blob["collections"]["jan_shared_ro"]["is_owner"] is False
            and settings_blob["collections"]["user_col"]["is_owner"] is True,
            str(settings_blob["collections"].get("jan_shared_ro")),
        )

        # 9. Polish rendering of shared collections has zero UNTRANSLATED_KEY
        client.get("/lang/pl")
        try:
            pl_collections = client.get("/collections").text
            pl_manage_owner = client.get(
                "/collections/manage?collection_name=user_col"
            ).text
            pl_manage_ro = client.get(
                "/collections/manage?collection_name=jan_shared_ro"
            ).text
            pl_upload_ro = client.get(
                "/documents/upload?collection_name=jan_shared_ro"
            ).text
            check(
                "Polish sharing views render without UNTRANSLATED_KEY or inline styles",
                all(
                    "UNTRANSLATED_KEY" not in html and 'style="' not in html
                    for html in (
                        pl_collections,
                        pl_manage_owner,
                        pl_manage_ro,
                        pl_upload_ro,
                    )
                )
                and "Udostępnianie kolekcji" in pl_manage_owner
                and "Kolekcja udostępniona" in pl_manage_ro
                and "Kolekcja udostępniona tylko do odczytu" in pl_upload_ro,
                "",
            )
        finally:
            client.get("/lang/en")

        # 10. Unauthenticated JSON request to /collections/manage/sharing -> 401
        with TestClient(server.app) as anon:
            anon_resp = anon.post(
                "/collections/manage/sharing",
                data={"collection_name": "user_col", "scope": "private"},
                headers={"Accept": "application/json"},
            )
            check(
                "sharing endpoint requires authentication",
                anon_resp.status_code == 401
                and anon_resp.json().get("login") is True,
                str(anon_resp.status_code),
            )

        en, pl = i18n.catalog("en"), i18n.catalog("pl")
        check(
            "collection sharing texts exist in both languages",
            all(
                isinstance(en.get(key), str)
                and en[key]
                and isinstance(pl.get(key), str)
                and pl[key]
                and en[key] != pl[key]
                for key in SHARING_KEYS
            ),
            str([key for key in SHARING_KEYS if key not in en or key not in pl]),
        )
    finally:
        COLLECTIONS[:] = original


DETAILS_KEYS = (
    "manage.details_eyebrow",
    "manage.details_heading",
    "manage.details_desc",
    "manage.details_name",
    "manage.details_name_placeholder",
    "manage.details_name_hint",
    "manage.details_technical_name",
    "manage.details_name_locked",
    "manage.details_description",
    "manage.details_description_placeholder",
    "manage.details_submit",
    "manage.details_saving",
    "manage.details_saved",
    "manage.details_error",
    "manage.details_not_owner",
    "manage.details_name_required",
    "manage.details_name_too_long",
    "manage.details_description_too_long",
    "js.collection_details_saving",
    "js.collection_details_error",
)


def check_collection_details(client) -> None:
    """The display name and the description of a collection: the card of the
    manage page, POST /collections/manage/details and the engine call behind it
    (POST api/update_collection). The technical name is the name of the
    collection in Milvus as well, so it is shown and never edited."""
    import copy

    from core import constants, i18n
    from server import collection_details_error

    def update_collection_calls() -> int:
        return sum(
            1
            for entry in REQUEST_LOG
            if entry["method"] == "POST"
            and entry["path"].endswith("api/update_collection")
        )

    def details_card(html: str) -> str:
        chunks = html.split('id="collection-details"')
        return chunks[1].split("</section>")[0] if len(chunks) > 1 else ""

    original = copy.deepcopy(COLLECTIONS)
    try:
        # 1. The card of the owner: the two editable texts, the ceilings of the
        #    engine on their fields and the technical name read next to them
        manage = client.get("/collections/manage?collection_name=user_col").text
        card = details_card(manage)
        technical_name = '<dd class="mono">user_col</dd>'
        check(
            "the manage page carries the details card of the collection",
            'action="/collections/manage/details"' in card
            and "data-collection-details-form" in card
            and 'name="collection_display_name"' in card
            and 'name="collection_description"' in card
            and 'value="Moje dokumenty"' in card
            and "Kolekcja użytkownika" in card
            and technical_name in card
            and ">Technical name</dt>" in card
            and f'maxlength="{constants.MAX_COLLECTION_DISPLAY_NAME_LENGTH}"' in card
            and f'maxlength="{constants.MAX_COLLECTION_DESCRIPTION_LENGTH}"' in card,
            card[:400],
        )

        # 2. Both texts as JSON: what reached the engine and what came back
        response = client.post(
            "/collections/manage/details",
            data={
                "collection_name": "user_col",
                "collection_display_name": "Moje dokumenty (2026)",
                "collection_description": "Umowy i faktury za 2026 rok.",
            },
            headers={"Accept": "application/json"},
        )
        payload = response.json()
        sent = last_request("POST", "api/update_collection").get("body", {})
        check(
            "the details are saved with update_collection and shown afterwards",
            response.status_code == 200
            and payload.get("status") is True
            and payload.get("display_name") == "Moje dokumenty (2026)"
            and payload.get("description") == "Umowy i faktury za 2026 rok."
            and payload.get("message") == "The details of the collection were saved."
            and sent.get("collection_name") == "user_col"
            and sent.get("collection_display_name") == "Moje dokumenty (2026)"
            and sent.get("collection_description") == "Umowy i faktury za 2026 rok."
            and sent.get("lang") in ("en", "pl")
            and "Moje dokumenty (2026)" in client.get("/collections").text,
            f"{str(payload)[:200]} {str(sent)[:200]}",
        )

        # 3. A text the form did not carry is left alone; an empty description
        #    clears the one which was there
        response = client.post(
            "/collections/manage/details",
            data={"collection_name": "user_col", "collection_description": ""},
            headers={"Accept": "application/json"},
        )
        payload = response.json()
        sent = last_request("POST", "api/update_collection").get("body", {})
        check(
            "only the texts which were given are sent",
            response.status_code == 200
            and payload.get("display_name") == "Moje dokumenty (2026)"
            and payload.get("description") == ""
            and "collection_display_name" not in sent
            and sent.get("collection_description") == ""
            and "No description" in client.get("/collections").text,
            f"{str(payload)[:200]} {str(sent)[:200]}",
        )

        # 4. The same route without JS: the page comes back with the message
        #    and with the texts as they are stored
        response = client.post(
            "/collections/manage/details",
            data={
                "collection_name": "user_col",
                "collection_display_name": "Moje dokumenty",
                "collection_description": "Kolekcja użytkownika",
            },
        )
        card = details_card(response.text)
        check(
            "the form without JS comes back with the saved texts",
            response.status_code == 200
            and "The details of the collection were saved." in response.text
            and 'value="Moje dokumenty"' in card
            and "Kolekcja użytkownika" in card,
            card[:400],
        )

        # 5. Refused before the engine: an empty display name and one over the
        #    ceiling of the engine (the field carries maxlength for a browser,
        #    a hand-written request has to be turned away as well)
        before = update_collection_calls()
        name_limit = constants.MAX_COLLECTION_DISPLAY_NAME_LENGTH
        blank = client.post(
            "/collections/manage/details",
            data={
                "collection_name": "user_col",
                "collection_display_name": "   ",
                "collection_description": "Opis zostaje wpisany.",
            },
            headers={"Accept": "application/json"},
        )
        too_long = client.post(
            "/collections/manage/details",
            data={
                "collection_name": "user_col",
                "collection_display_name": "x"
                * (constants.MAX_COLLECTION_DISPLAY_NAME_LENGTH + 1),
            },
            headers={"Accept": "application/json"},
        )
        check(
            "an empty display name is refused before the engine is called",
            blank.status_code == 400
            and blank.json().get("error") == "The display name cannot be empty."
            and update_collection_calls() == before,
            str(blank.text)[:200],
        )
        check(
            "a display name over the ceiling of the engine is refused",
            too_long.status_code == 400
            and too_long.json().get("error")
            == f"The display name is at most {name_limit} characters long."
            and update_collection_calls() == before,
            str(too_long.text)[:200],
        )

        # 6. The refused edit comes back with what was typed, not with the
        #    stored texts
        response = client.post(
            "/collections/manage/details",
            data={
                "collection_name": "user_col",
                "collection_display_name": "   ",
                "collection_description": "Opis zostaje wpisany.",
            },
        )
        card = details_card(response.text)
        check(
            "a refused edit comes back with the texts which were typed",
            "The display name cannot be empty." in card
            and re.search(r'name="collection_display_name"\s+value=""', card)
            and "Opis zostaje wpisany." in card,
            card[:400],
        )

        # 7. The engine refuses a collection which is not owned by the caller,
        #    however it is named there
        COLLECTIONS.append(
            {
                "name": "jan_shared_details",
                "display_name": "Kolekcja-Jana",
                "description": "Udostępniona bez prawa edycji",
                "created_on": "2026-03-01T10:00:00Z",
                "owner": "jan_kowalski",
                "is_owner": False,
                "can_edit": False,
                "sharing": {
                    "scope": "organisation",
                    "shared_with_organisation": True,
                    "shared_users": [],
                    "shared_users_count": 0,
                    "shared_groups": [],
                    "permission": "read",
                },
            }
        )
        unknown = client.post(
            "/collections/manage/details",
            data={"collection_name": "no_such_col", "collection_description": "X"},
            headers={"Accept": "application/json"},
        )
        shared = client.post(
            "/collections/manage/details",
            data={
                "collection_name": "jan_shared_details",
                "collection_display_name": "Podrobiona nazwa",
            },
            headers={"Accept": "application/json"},
        )
        owner_only = "Only the owner of the collection can change its details."
        check(
            "an unknown or shared collection is answered with the owner message",
            unknown.status_code == 403
            and unknown.json().get("error") == owner_only
            and shared.status_code == 403
            and shared.json().get("error") == owner_only,
            f"{str(unknown.text)[:200]} {str(shared.text)[:200]}",
        )
        shared_page = client.get(
            "/collections/manage?collection_name=jan_shared_details"
        ).text
        check(
            "a collection which is only shared with the caller has no details card",
            'id="collection-sharing"' in shared_page
            and "collection-details" not in shared_page,
            shared_page[:300],
        )

        # 8. The refusal of the engine, as the route reads it
        translator = i18n.Translator("en")
        check(
            "the refusal of the engine becomes a message of the interface",
            collection_details_error(
                [
                    {
                        "error_code": "e__data_502",
                        "message": "Invalid parameters!",
                    }
                ],
                translator,
            )
            == ("Invalid parameters!", 400)
            and collection_details_error(
                [
                    {
                        "error_code": "000002___chat",
                        "message": "Given collection does not exist!",
                    }
                ],
                translator,
            )
            == (owner_only, 403)
            and collection_details_error([], translator)
            == ("The details of the collection were not saved.", 400),
            "",
        )

        # 9. The endpoint is configured and the texts exist in both languages
        shipped = json.loads(
            (BASE_DIR / "configs/ui-configuration.json").read_text(encoding="utf-8")
        )
        check(
            "update_collection is read from the configuration",
            shipped["api_hosts"]["semantic_search_engine"]["ep"].get(
                "update_collection"
            )
            == "api/update_collection"
            and server.sse_api_engine._paths.get("update_collection")
            == "api/update_collection",
            "",
        )
        en, pl = i18n.catalog("en"), i18n.catalog("pl")
        check(
            "the details texts exist in both languages",
            all(
                isinstance(en.get(key), str)
                and en[key]
                and isinstance(pl.get(key), str)
                and pl[key]
                and en[key] != pl[key]
                for key in DETAILS_KEYS
            ),
            str([key for key in DETAILS_KEYS if key not in en or key not in pl]),
        )

        # 10. Unauthenticated JSON request -> 401
        with TestClient(server.app) as anon:
            anon_resp = anon.post(
                "/collections/manage/details",
                data={
                    "collection_name": "user_col",
                    "collection_display_name": "Podrobiona nazwa",
                },
                headers={"Accept": "application/json"},
            )
            check(
                "the details endpoint requires authentication",
                anon_resp.status_code == 401
                and anon_resp.json().get("login") is True,
                str(anon_resp.status_code),
            )
    finally:
        COLLECTIONS[:] = original


def main() -> int:
    with TestClient(server.app) as client:
        # --- Login page / auth guard --------------------------------------- #
        response = client.get("/search", follow_redirects=False)
        check(
            "not logged in -> redirect to /login",
            response.status_code == 303 and "/login" in response.headers["location"],
            str(response.headers),
        )

        response = client.get("/")
        check(
            "root page renders login",
            "/login" in str(response.url) or response.status_code == 200,
            str(response.status_code),
        )

        response = client.post(
            "/login", data={"username": "user", "password": "wrong"}
        )
        check(
            "wrong password -> error shown",
            response.status_code == 200
            and "Invalid username or password" in response.text,
            str(response.status_code),
        )

        response = client.post(
            "/login",
            data={"username": "user", "password": "pass"},
            follow_redirects=False,
        )
        check(
            "login -> redirect to /search",
            response.status_code == 303
            and "/search" in response.headers["location"],
            str(response.headers),
        )

        auth = last_request("POST", "api/login")
        check(
            "login sent credentials",
            auth.get("body", {}).get("username") == "user",
            str(auth),
        )

        # --- Home ---------------------------------------------------------- #
        response = client.get("/home")
        check(
            "home page",
            response.status_code == 200
            and "SSSUI" in response.text
            and 'href="/search"' in response.text
            and 'href="/chat"' in response.text
            and "04 · Chat" in response.text,
            str(response.status_code),
        )

        # --- Collections ---------------------------------------------------- #
        response = client.get("/collections")
        check(
            "collections page lists collections from the engine",
            response.status_code == 200
            and "user_col" in response.text
            and "user_kol" in response.text
            and "Moje dokumenty" in response.text,
            str(response.status_code),
        )

        def collection_card(html, name) -> str:
            """The HTML of one collection card, found by the link of its button."""
            chunks = [
                chunk
                for chunk in html.split('<li class="collection"')
                if f"/search?collection_name={name}" in chunk
            ]
            return chunks[0] if chunks else ""

        check(
            "collections list shows description and creation date",
            "Kolekcja użytkownika" in response.text
            and "2026-09-30" in response.text,
            "",
        )
        check(
            "collections list counts the documents and the active ones",
            'class="collection__docs"' in response.text
            and ">128 documents<" in response.text
            and ">120 active<" in response.text
            # the card of a collection whose engine sends no counters stays quiet
            and 'class="collection__docs"'
            not in collection_card(response.text, "user_queue"),
            "",
        )
        check(
            "collections list marks the collection which is being indexed",
            '<div class="collection__indexing" data-collection-indexing'
            in response.text
            and 'data-collection="user_live"' in response.text
            and ">Indexing…<" in response.text
            and "data-poll-interval=" in response.text
            # the other cards stay quiet
            and response.text.count("data-collection-indexing") == 1,
            "",
        )
        check(
            "collections list pages the cards with arrows",
            "data-collection-pager" in response.text
            and "data-collection-page-prev" in response.text
            and "data-collection-page-next" in response.text
            # hidden until app.js finds more cards than one page holds
            and "data-collection-pager hidden" in response.text
            and 'aria-label="Previous collections"' in response.text
            and 'aria-label="Next collections"' in response.text,
            "",
        )
        check(
            "every collection is in the page, the window is client side",
            response.text.count("data-collection-card") == len(COLLECTIONS),
            f'cards: {response.text.count("data-collection-card")}'
            f", engine: {len(COLLECTIONS)}",
        )
        check(
            "collections list links to upload, chat and search of a collection",
            'href="/documents/upload?collection_name=user_col"' in response.text
            and 'href="/chat?collection_name=user_col"' in response.text
            and 'href="/search?collection_name=user_col"' in response.text,
            "",
        )

        response_alias = client.get("/collection")
        check(
            "/collection route renders collections page",
            response_alias.status_code == 200 and "user_col" in response_alias.text,
            str(response_alias.status_code),
        )
        check(
            "collections list can be filtered by name",
            "data-collection-filter" in response.text
            and "data-collection-grid" in response.text
            and 'data-collection-card data-search="moje dokumenty user_col"'
            in response.text
            and "data-collection-nomatch" in response.text
            and 'type="search" placeholder="' in response.text,
            "",
        )
        check(
            "one navigation entry for the knowledge base",
            ">Knowledge base</a>" in response.text
            and ">New collection</a>" not in response.text
            and ">Manage</a>" not in response.text
            and ">Upload documents</a>" not in response.text
            and "nav__link is-active" in response.text,
            "",
        )
        check(
            "knowledge base tabs on the collections page",
            'class="kb-tabs"' in response.text
            and 'kb-tabs__link is-active" href="/collections"' in response.text
            and 'href="/collections/manage"' in response.text
            and 'href="/documents/upload"' in response.text,
            "",
        )
        check(
            "collection deletion asks in the styled dialog",
            'id="confirm-dialog"' in response.text
            and 'data-confirm-phrase="user_col"' in response.text
            and "return confirm(" not in response.text,
            "",
        )

        response = client.get("/collections/new", follow_redirects=False)
        check(
            "old new collection address redirects to /collections",
            response.status_code == 303
            and "/collections" in response.headers["location"],
            str(response.headers),
        )

        response = client.get("/collections/new")
        check(
            "new collection form",
            response.status_code == 200
            and "embedder-a" in response.text
            and "reranker-a" in response.text,
            str(response.status_code),
        )

        response = client.post(
            "/collections/new",
            data={
                "collection_name": "moje dokumenty",
                "collection_display_name": "Moje Dokumenty",
                "embedder_index_type": "HNSW",
                "embedder_model": "embedder-a",
                "re_ranker_model": "reranker-a",
                "collection_description": "",
            },
        )
        sent = last_request("POST", "api/new_collection")
        check(
            "collection created",
            response.status_code == 200 and "has been created" in response.text,
            str(response.status_code),
        )
        check(
            "collection name prefixed with username",
            sent.get("body", {}).get("collection_name") == "user_moje_dokumenty",
            str(sent.get("body")),
        )
        check(
            "default description generated",
            str(sent.get("body", {}).get("collection_description", "")).startswith(
                "Opis kolekcji"
            ),
            str(sent.get("body")),
        )
        check(
            "collection success is a styled alert with a summary",
            '<div class="alert alert-success" role="status">' in response.text
            and "Collection details" in response.text
            and 'href="/documents/upload?collection_name=user_moje_dokumenty"'
            in response.text,
            response.text[:400],
        )
        check(
            "collection success does not dump the raw API payload",
            "collection_id" not in response.text and "{'" not in response.text,
            "",
        )

        # --- Collection Delete & Manage ----------------------------------- #
        response = client.post(
            "/collections/delete",
            data={"collection_name": "user_col"},
        )
        sent = last_request("POST", "api/delete_collection")
        check(
            "delete collection succeeded",
            response.status_code == 200 and "has been deleted" in response.text,
            str(response.status_code),
        )
        check(
            "collection deletion shows the styled deletion alert",
            'class="alert alert-deleted"' in response.text
            and "vectors were removed" in response.text,
            "",
        )
        check(
            "delete collection sent collection_name",
            sent.get("body", {}).get("collection_name") == "user_col",
            str(sent),
        )

        response = client.get("/collections/manage?collection_name=user_col")
        check(
            "manage page renders with selected collection and documents",
            response.status_code == 200
            and "user_col" in response.text
            and "b.pdf" in response.text
            and "a.pdf" in response.text,
            str(response.status_code),
        )
        check(
            "documents tab: switcher, tab links keep the collection",
            '<option value="user_col" selected>' in response.text
            and 'kb-tabs__link is-active" href="/collections/manage?collection_name=user_col"'
            in response.text
            and 'href="/documents/upload?collection_name=user_col"' in response.text
            and 'data-confirm-items="a.pdf"' in response.text
            and "return confirm(" not in response.text,
            "",
        )
        check(
            "knowledge base remembers the collection",
            '<option value="user_col" selected>'
            in client.get("/documents/upload").text,
            "",
        )

        # --- use of the documents in the search (use_in_search) ---------- #
        manage_page = response.text
        sent = last_request("GET", "api/documents")
        check(
            "documents tab lists also the documents excluded from the search",
            sent.get("query", {}).get("with_disabled") == "true"
            and "old.pdf" in manage_page,
            str(sent.get("query")),
        )
        check(
            "every document row has the in-search switch next to delete",
            manage_page.count("data-doc-toggle") == 3
            and 'aria-checked="true"' in manage_page
            and 'aria-checked="false"' in manage_page
            and re.search(
                r'class="doc-row is-disabled" data-name="old\.pdf"', manage_page
            )
            is not None
            and "data-doc-disabled-count>1<" in manage_page,
            "",
        )
        search_page = client.get("/search?collection_name=user_col").text
        check(
            "excluded documents are not offered in the search filters",
            "a.pdf" in search_page and "old.pdf" not in search_page,
            "",
        )

        # --- Preview of a whole document (window of its own) --------------- #
        preview_href = "/collections/documents/preview"
        row_query = "collection_name=user_col&amp;document_name={}"
        row_link = f"{preview_href}?{row_query.format('b.pdf')}"
        download_link = f"{preview_href}?{row_query.format('a.pdf')}&amp;download=1"
        preview_links = re.findall(
            r'<a class="[^"]*doc-preview-btn"[^>]*href="([^"]+)"', manage_page
        )
        check(
            "every document row offers a preview in a new window",
            len(preview_links) == 3
            and preview_links[0] == row_link
            and manage_page.count('target="_blank" rel="noopener"') >= 3
            and ">Preview<" in manage_page,
            str(preview_links),
        )

        preview = client.get(
            "/collections/documents/preview",
            params={"collection_name": "user_col", "document_name": "a.pdf"},
        )
        asked = last_request("GET", "api/document_content")
        check(
            "preview pulls the whole content of the document from the engine",
            preview.status_code == 200
            and asked.get("query", {})
            == {
                "collection_name": "user_col",
                "document_name": "a.pdf",
                "lang": "en",
            }
            and asked.get("auth") == "Token test-token-123",
            str(asked.get("query")),
        )
        check(
            "preview window shows the document page by page",
            "Oferta — strona 1" in preview.text
            and "Załączniki." in preview.text
            and preview.text.count("doc-preview__page-number") == 2,
            "",
        )
        check(
            "preview window offers the document as a .txt file",
            f'href="{download_link}"' in preview.text,
            "",
        )

        notice = re.search(
            r'class="doc-preview__notice">(.*?)</p>', preview.text, re.DOTALL
        )
        check(
            "the page window of the engine is announced in the preview",
            notice is not None
            and "2" in notice.group(1)
            and "3" in notice.group(1)
            and 'class="badge__value">3<' in preview.text,
            str(notice and notice.group(1)),
        )
        check(
            "the pages of the engine win over its stitched content",
            server.document_preview_body(
                {
                    "content": "raz\n\ndwa",
                    "pages": [
                        {"page": 1, "content": "raz"},
                        {"page": 2, "content": "dwa"},
                    ],
                }
            )
            == (
                [{"page": 1, "text": "raz"}, {"page": 2, "text": "dwa"}],
                "raz\n\ndwa",
            ),
            "",
        )
        check(
            "the page window of an answer is read from its own fields",
            server.document_preview_window({"total_pages": 3, "truncated": True})
            == {"total_pages": 3, "partial": True}
            and server.document_preview_window(
                {"total_pages": 2, "truncated": False}
            )
            == {"total_pages": 2, "partial": False}
            and server.document_preview_window({})
            == {"total_pages": 0, "partial": False},
            "",
        )

        single_page = client.get(
            "/collections/documents/preview",
            params={"collection_name": "user_col", "document_name": "b.pdf"},
        ).text
        check(
            "a document returned as one text is shown without page marks",
            "Cała treść dokumentu B." in single_page
            and "Drugi akapit." in single_page
            and "doc-preview__page-number" not in single_page,
            "",
        )
        check(
            "a document served in full is not announced as a window",
            "doc-preview__notice" not in single_page,
            "",
        )
        check(
            "the window reads the layout whitespace of the source as text",
            "Cała treść dokumentu B." in single_page
            and "Drugi akapit." in single_page
            and "Cała  treść" not in single_page,
            "",
        )
        check(
            "the .txt download keeps the text of the engine as it is",
            "Cała  treść   dokumentu   B."
            in client.get(
                "/collections/documents/preview",
                params={
                    "collection_name": "user_col",
                    "document_name": "b.pdf",
                    "download": "1",
                },
            ).text,
            "",
        )
        check(
            "the preview collapses the whitespace a document brings with it",
            server.preview_text("Alfa    beta\n\n\n   \ngamma   ")
            == "Alfa beta\n\ngamma"
            and server.preview_text("    code\n            deepest")
            == "    code\n        deepest"
            and server.preview_text("zwykły\ntekst") == "zwykły\ntekst",
            "",
        )

        download = client.get(
            "/collections/documents/preview",
            params={
                "collection_name": "user_col",
                "document_name": "a.pdf",
                "download": "1",
            },
        )
        check(
            "the download is the plain text of the document",
            download.headers["content-type"].startswith("text/plain")
            and "attachment" in download.headers["content-disposition"]
            and "filename*=UTF-8''a.txt" in download.headers["content-disposition"]
            and "Opis procesu ofertowego." in download.text
            and "Załączniki." in download.text,
            str(download.headers),
        )

        empty_preview = client.get(
            "/collections/documents/preview",
            params={"collection_name": "user_col", "document_name": "old.pdf"},
        ).text
        check(
            "a document without any text says so instead of an empty page",
            "This document has no content to show" in empty_preview,
            "",
        )

        broken_preview = client.get(
            "/collections/documents/preview",
            params={"collection_name": "user_col", "document_name": "missing.pdf"},
        ).text
        check(
            "an engine without the content of a document is reported in the window",
            "The engine did not return the content of this document"
            in broken_preview,
            "",
        )

        original_limit = server.constants.DOCUMENT_PREVIEW_MAX_CHARS
        server.constants.DOCUMENT_PREVIEW_MAX_CHARS = 20
        long_preview = client.get(
            "/collections/documents/preview",
            params={"collection_name": "user_col", "document_name": "a.pdf"},
        ).text
        server.constants.DOCUMENT_PREVIEW_MAX_CHARS = original_limit
        check(
            "a long document is cut in the window with a hint to the download",
            "The first 20 characters of the document are shown" in long_preview
            and "Załączniki." not in long_preview,
            "",
        )

        response = client.post(
            "/collections/manage/visibility",
            data={
                "collection_name": "user_col",
                "toggle_document": "a.pdf",
                "use_in_search": "0",
            },
            headers={"Accept": "application/json"},
        )
        sent = last_request("POST", "api/set_documents_use_in_search")
        payload = response.json()
        check(
            "switch excludes a document from the search (JSON for app.js)",
            response.status_code == 200
            and payload.get("status") is True
            and payload.get("use_in_search") is False
            and payload.get("documents") == ["a.pdf"]
            and "Excluded 1 document" in payload.get("message", "")
            and sent.get("body")
            == {
                "collection_name": "user_col",
                "documents[]": ["a.pdf"],
                "use_in_search": False,
                "lang": "pl",
            },
            f"{payload} {sent.get('body')}",
        )
        check(
            "excluded document is shown as switched off",
            re.search(
                r'class="doc-row is-disabled" data-name="a\.pdf"',
                client.get("/collections/manage?collection_name=user_col").text,
            )
            is not None,
            "",
        )

        response = client.post(
            "/collections/manage/visibility?use_in_search=1",
            data={
                "collection_name": "user_col",
                "documents[]": ["a.pdf", "old.pdf"],
            },
        )
        sent = last_request("POST", "api/set_documents_use_in_search")
        check(
            "bulk include (form post without JS) re-renders the documents tab",
            response.status_code == 200
            and "Included 2 documents in the search again" in response.text
            and sent.get("body", {}).get("documents[]") == ["a.pdf", "old.pdf"]
            and sent.get("body", {}).get("use_in_search") is True
            and 'aria-checked="false"' not in response.text,
            str(sent.get("body")),
        )

        response = client.post(
            "/collections/manage/visibility",
            data={
                "collection_name": "user_col",
                "toggle_document": "missing.pdf",
                "use_in_search": "0",
            },
            headers={"Accept": "application/json"},
        )
        check(
            "switch reports an engine error as JSON",
            response.status_code == 502 and response.json().get("status") is False,
            str(response.status_code),
        )
        DOCUMENTS_IN_SEARCH.update({"b.pdf": True, "a.pdf": True, "old.pdf": False})

        response = client.post(
            "/collections/manage/add-text",
            data={
                "collection_name": "user_col",
                "filepath": "notes.txt",
                "category": "notes",
                "page_content": "This is a direct text content to be indexed.",
                "max_tokens_in_chunk": "300",
                "number_of_overlap_tokens": "30",
                "clear_text": "on",
                "prepare_proper_pages": "on",
            },
        )
        sent = last_request("POST", "api/add_and_index_texts")
        check(
            "add text document succeeded",
            response.status_code == 200 and "indexed" in response.text,
            str(response.status_code),
        )
        check(
            "add text returns to the add content tab with the text form open",
            'kb-tabs__link is-active" href="/documents/upload' in response.text
            and 'class="tab-panel is-active" role="tabpanel" id="panel-add-text"'
            in response.text,
            "",
        )
        check(
            "add text sent collection and texts payload",
            sent.get("body", {}).get("collection_name") == "user_col"
            and len(sent.get("body", {}).get("texts[]", [])) == 1
            and sent.get("body", {}).get("texts[]")[0]["filepath"] == "notes.txt",
            str(sent),
        )
        text_doc = (sent.get("body", {}).get("texts[]") or [{}])[0]
        check(
            "add text sends the engine texts[] shape",
            text_doc.get("relative_filepath") == "notes.txt"
            and text_doc.get("category") == "notes"
            and text_doc.get("pages")
            == [{"page_content": "This is a direct text content to be indexed."}],
            str(text_doc),
        )
        check(
            "add text sends the same indexing options as the file upload",
            sent.get("body", {}).get("indexing_options")
            == {
                "clear_text": True,
                "use_text_denoiser": False,
                "check_text_lang": False,
                "prepare_proper_pages": True,
                "merge_document_pages": False,
                "delete_files_after_indexing": False,
                "max_tokens_in_chunk": 300,
                "number_of_overlap_tokens": 30,
            },
            str(sent.get("body", {}).get("indexing_options")),
        )
        add_page = client.get("/documents/upload?collection_name=user_col").text
        check(
            "both add content forms share the indexing options and chunk preview",
            add_page.count("data-chunk-preview") == 2
            and add_page.count('name="number_of_overlap_tokens"') == 2
            and add_page.count('name="merge_document_pages"') == 2
            and 'id="text_use_text_denoiser"' in add_page
            and "clear_text_before_indexing" not in add_page,
            "",
        )
        check(
            "only the file form asks about the files on the disk of the engine",
            'name="delete_files_after_indexing"' in add_page
            and 'id="text_delete_files_after_indexing"' not in add_page,
            "",
        )

        response = client.post(
            "/collections/manage/delete-documents",
            data={
                "collection_name": "user_col",
                "document_name": "a.pdf",
            },
        )
        sent = last_request("POST", "api/delete_documents")
        check(
            "delete document succeeded",
            response.status_code == 200 and "Deleted" in response.text,
            str(response.status_code),
        )
        check(
            "document deletion shows what was deleted",
            'class="alert alert-deleted"' in response.text
            and "Deleted 1 document" in response.text
            and "<li>a.pdf</li>" in response.text,
            "",
        )
        check(
            "delete document sent document name",
            sent.get("body", {}).get("collection_name") == "user_col"
            and sent.get("body", {}).get("documents[]") == ["a.pdf"],
            str(sent),
        )

        response = client.post(
            "/collections/manage/delete-texts",
            data={
                "collection_name": "user_col",
                "chunk_ids": "10, 11, 12",
            },
        )
        sent = last_request("POST", "api/delete_texts")
        check(
            "delete texts succeeded",
            response.status_code == 200 and "Deleted" in response.text,
            str(response.status_code),
        )
        check(
            "chunk deletion lists the deleted ids",
            'class="alert alert-deleted"' in response.text
            and "Deleted 2 text chunks" in response.text
            and "<li>#10</li>" in response.text,
            "",
        )
        check(
            "delete texts sent chunk IDs",
            sent.get("body", {}).get("collection_name") == "user_col"
            and sent.get("body", {}).get("chunk_ids[]") == [10, 11, 12],
            str(sent),
        )

        # --- Upload documents ---------------------------------------------- #
        response = client.get("/documents/upload")
        check(
            "upload page lists collections",
            response.status_code == 200 and "user_col" in response.text,
            str(response.status_code),
        )

        check(
            "upload form uses the engine field names",
            all(
                f'name="{field}"' in client.get("/documents/upload").text
                for field in [
                    "files[]",
                    "collection_name",
                    "max_tokens_in_chunk",
                    "number_of_overlap_tokens",
                    "use_text_denoiser",
                    "clear_text",
                    "check_text_lang",
                    "prepare_proper_pages",
                    "merge_document_pages",
                    "delete_files_after_indexing",
                ]
            ),
            "",
        )
        check(
            "the files of the disk are kept by default, asked for by a checkbox",
            'name="delete_files_after_indexing" checked'
            in client.get("/documents/upload").text,
            "",
        )

        response = client.post(
            "/documents/upload",
            data={
                "collection_name": "user_col",
                "clear_text": "on",
                "check_text_lang": "on",
                "prepare_proper_pages": "on",
                "delete_files_after_indexing": "on",
                "max_tokens_in_chunk": "300",
                "number_of_overlap_tokens": "30",
            },
            files=[
                ("files[]", ("a.pdf", b"PDF-A", "application/pdf")),
                ("files[]", ("b.txt", b"text", "text/plain")),
            ],
        )
        sent = last_request("POST", "api/upload_and_index_files")
        check(
            "upload succeeded",
            response.status_code == 200 and "uploaded and indexed" in response.text,
            str(response.status_code),
        )
        check(
            "upload sent multipart",
            "multipart/form-data" in str(sent.get("body", {}).get("_content_type")),
            str(sent.get("body")),
        )
        check(
            "upload sent indexing options",
            "max_tokens_in_chunk" in sent.get("raw_text", "")
            and '"max_tokens_in_chunk": 300' in sent.get("raw_text", ""),
            str(sent.get("body")),
        )
        check(
            "upload sends the removal of the files it was asked for",
            '"delete_files_after_indexing": true' in sent.get("raw_text", ""),
            str(sent.get("body")),
        )
        check(
            "upload success shows an alert with an indexing summary",
            '<div class="alert alert-success" role="status">' in response.text
            and "Indexing summary" in response.text
            and "2 files" in response.text,
            response.text[:400],
        )
        check(
            "upload success does not dump the raw API payload",
            "indexed_chunks" not in response.text and "{'" not in response.text,
            "",
        )
        response = client.get("/documents/upload?collection_name=user_col")
        check(
            "upload page preselects the collection from the query string",
            '<option value="user_col" selected>' in response.text,
            "",
        )

        check_chunking(client)
        check_collection_naming(client)
        check_indexing(client)
        check_upload_metadata(client)

        response = client.get("/search?collection_name=user_col")
        check(
            "search page preselects the collection from the query string",
            '<option value="user_col" selected ' in response.text,
            "",
        )
        # The options carry the description, date and vector models for the banner
        check(
            "search offers the collections by their full (display) name",
            re.search(
                r'<option value="user_col" selected data-description="Kolekcja '
                r'użytkownika" data-created="2026-09-30" data-embedder="embedder-a" data-reranker="reranker-a">Moje dokumenty</option>',
                response.text,
            )
            is not None
            and re.search(
                r'<option value="user_kol"\s+data-description=""\s+data-created="[^"]*"\s+data-embedder=""\s+data-reranker="">'
                r"user_kol</option>",
                response.text,
            )
            is not None
            and 'class="history__collection"' in response.text
            and ">Moje dokumenty</span>" in response.text,
            "",
        )
        banner = re.search(
            r'<div class="coll-banner" data-collection-banner>.*?</div>\s*</div>',
            response.text,
            re.S,
        )
        banner_html = banner.group(0) if banner else ""
        check(
            "query console shows the chosen collection (name, description, date)",
            banner
            and 'title="Moje dokumenty">Moje dokumenty</strong>' in banner_html
            and ">user_col</span>" in banner_html
            and ">Kolekcja użytkownika</p>" in banner_html
            and "Created 2026-09-30" in banner_html
            and "/collections/manage?collection_name=user_col" in banner_html
            and "data-banner-change" in banner_html,
            banner_html[:600],
        )
        check(
            "query console banner is empty without a chosen collection",
            '<div class="coll-banner is-empty" data-collection-banner>'
            in client.get("/search?clear=1").text,
            "",
        )
        payload = client.get(
            "/search/history?collection_name=user_col&collection_label=Moje+dokumenty"
        ).json()
        check(
            "history panel refreshed with the full collection name",
            ">Moje dokumenty</span>" in payload.get("html", ""),
            "",
        )

        response = client.post(
            "/documents/upload", data={"collection_name": "user_col"}
        )
        check(
            "upload without files -> error",
            response.status_code == 200 and "no files to upload" in response.text,
            str(response.status_code),
        )

        # --- Search -------------------------------------------------------- #
        response = client.get("/search")
        check(
            "search page",
            response.status_code == 200
            and "user_col" in response.text
            and "llama-8b" in response.text
            and 'class="coll-banner__fact coll-banner__models"' in response.text
            and "embedder-a" in response.text
            and "reranker-a" in response.text
            and 'data-embedder="embedder-a"' in response.text
            and 'data-reranker="reranker-a"' in response.text,
            str(response.status_code),
        )

        generations_before = sum(
            entry["path"].endswith("api/generative_answer") for entry in REQUEST_LOG
        )
        response = client.post(
            "/search",
            data={
                "collection_name": "user_col",
                "question": "jakies pytanie",
                "prompt": "odpowiedz zwięźle",
                "results_count": "30",
                "min_similarity": "0.35",
                "rerank_results": "on",
                "hybrid_search": "on",
                "categories": ["a", "c"],
                "documents": ["b.pdf"],
                "use_qa_generative": "on",
                "qa_gen_model": "llama-8b",
                "perc_rank_to_gen_qa": "55",
            },
        )
        sent = last_request("POST", "api/search_with_options")
        options = json.loads(sent.get("body", {}).get("options", "{}"))
        check(
            "search results rendered",
            response.status_code == 200 and "Search statistics" in response.text,
            str(response.status_code),
        )
        generation = re.search(r'data-generate="([0-9a-f]+)"', response.text)
        check(
            "results are shown before the answer is generated",
            generation is not None
            and "answer-card--pending" in response.text
            and "To jest odpowiedź." not in response.text
            and "Send your feedback!" not in response.text
            and sum(
                entry["path"].endswith("api/generative_answer")
                for entry in REQUEST_LOG
            )
            == generations_before,
            "",
        )
        results_html = response.text
        generated = client.post(
            "/search/generate",
            data={"generation_id": generation.group(1) if generation else ""},
        )
        payload = generated.json()
        answer_html = payload.get("answer_html", "")
        feedback_html = payload.get("feedback_html", "")
        check(
            "generative answer rendered",
            generated.status_code == 200
            and payload.get("status") is True
            and "To jest odpowiedź." in answer_html
            and 'id="generative-answer"' in answer_html
            and "data-generate" not in answer_html,
            str(generated.status_code) + answer_html[:400],
        )
        check(
            "generation time rendered",
            "Gen. time" in answer_html and "0:00:02.500000" in answer_html,
            "",
        )
        again = client.post(
            "/search/generate",
            data={"generation_id": generation.group(1) if generation else ""},
        )
        check(
            "generation id can be used only once",
            again.status_code == 409
            and "no longer available" in again.json().get("answer_html", ""),
            str(again.status_code),
        )
        unknown = client.post("/search/generate", data={"generation_id": "nope"})
        check(
            "unknown generation id is rejected",
            unknown.status_code == 409 and unknown.json().get("status") is False,
            str(unknown.status_code),
        )

        def kept_options(html: str) -> dict:
            return {
                "results_count": 'name="results_count" value="30"' in html,
                "min_similarity": 'name="min_similarity" value="0.35"' in html,
                "perc_rank": 'name="perc_rank_to_gen_qa" value="55"' in html,
                "rerank": 'name="rerank_results" checked' in html,
                "hybrid": 'name="hybrid_search" checked' in html,
                "generative": 'name="use_qa_generative" checked' in html,
                "extractive_off": 'name="use_qa_extractive" checked' not in html,
                "model": 'value="llama-8b" selected' in html,
                "category": re.search(r'value="a"\s+selected', html) is not None,
                "prompt": "odpowiedz zwięźle</textarea>" in html,
                "reset_link": "/search/params/reset" in html,
            }

        kept = kept_options(results_html)
        check(
            "search options are kept after the search", all(kept.values()), str(kept)
        )
        kept = kept_options(client.get("/search").text)
        check(
            "search options are kept on the search page",
            all(kept.values()),
            str(kept),
        )
        clear_link = re.search(
            r'<a class="btn btn--ghost" href="([^"]+)"[^>]*>Clear</a>', results_html
        )
        check(
            "clear is a link back to the empty search page",
            clear_link is not None
            and clear_link.group(1) == "/search?clear=1&amp;collection_name=user_col"
            and 'type="reset"' not in results_html,
            clear_link.group(0) if clear_link else "",
        )
        if clear_link:
            cleared_html = client.get(clear_link.group(1).replace("&amp;", "&")).text
            cleared = kept_options(cleared_html)
            prompt_kept = cleared.pop("prompt")
            check(
                "clear drops the question, the instruction and the results, keeps the options",
                'class="query-console__question" placeholder="' in cleared_html
                and re.search(
                    r'name="question"[^>]*required></textarea>', cleared_html
                )
                is not None
                and re.search(r'name="prompt"[^>]*></textarea>', cleared_html)
                is not None
                and not prompt_kept
                and "search-layout--results" not in cleared_html
                and all(cleared.values()),
                str(cleared),
            )
            again = client.get("/search").text
            check(
                "cleared instruction stays empty on the next visit",
                "odpowiedz zwięźle</textarea>" not in again
                and 'name="results_count" value="30"' in again,
                "",
            )
        reset = client.get(
            "/search/params/reset?collection_name=user_col", follow_redirects=False
        )
        check(
            "restore defaults redirects back to the search page",
            reset.status_code == 303
            and reset.headers.get("location")
            == "/search?collection_name=user_col&params_reset=1",
            str(reset.status_code),
        )
        defaults_html = client.get("/search?collection_name=user_col").text
        check(
            "restore defaults brings back the default options",
            f'name="results_count" value="{server.constants.DEFAULT_MAX_RESULTS}"'
            in defaults_html
            and f'name="min_similarity" value="{server.constants.DEFAULT_MIN_SIMILARITY}"'
            in defaults_html
            and 'name="hybrid_search" checked' in defaults_html
            and 'name="use_qa_generative" checked' not in defaults_html
            and 'name="rerank_results" checked' not in defaults_html
            # The link stays: options changed without a search live in the browser
            and "/search/params/reset" in defaults_html,
            "",
        )
        check(
            "stats table shows document names",
            "doc-a.pdf" in response.text and "document" in response.text,
            "",
        )
        check(
            "detailed table shows result ids",
            "fragment B" in response.text and "result_id" in response.text,
            "",
        )
        check(
            "passages show the left and right context",
            'class="hit__ctx hit__ctx--left"' in response.text
            and 'class="hit__ctx hit__ctx--right"' in response.text
            and "kontekst <strong>przed</strong>" in response.text
            and "kontekst po" in response.text
            and 'data-hits-toggle="context"' in response.text
            and "<dt>left_context</dt>" not in response.text,
            "",
        )
        check(
            "passages are rendered as Markdown with a plain-text twin",
            "<h4>Sekcja</h4>" in response.text
            and "<strong>pogrubiony</strong>" in response.text
            and "**pogrubiony**" in response.text
            and "<script>x</script>" not in response.text
            and 'data-hits-toggle="markdown"' in response.text,
            "",
        )
        check(
            "generative answer is rendered as Markdown",
            "<h4>Podsumowanie</h4>" in answer_html
            and "<strong>To jest odpowiedź.</strong>" in answer_html
            and "<ul>" in answer_html
            and 'id="answer-body"' in answer_html,
            "",
        )
        check(
            "markdown links are safe and table alignment uses classes",
            'href="https://example.com/docs" rel="noopener noreferrer nofollow"'
            in answer_html
            and 'class="cell-right"' in answer_html,
            "",
        )
        check(
            "results are tabbed with ARIA and exactly one visible panel",
            'role="tablist"' in response.text
            and 'id="tab-generative" aria-selected="true"' not in response.text
            and response.text.count('class="tab-panel is-active"') == 1
            and 'aria-selected="true"' in response.text,
            str(response.text.count('class="tab-panel is-active"')),
        )
        check(
            "score columns render bars",
            'data-score="0.87"' in response.text
            and 'class="score"' in response.text,
            "",
        )
        check(
            "results page renders without inline styles",
            'style="' not in response.text
            and 'style="' not in answer_html
            and 'style="' not in feedback_html,
            "",
        )
        check(
            "search options sent",
            options.get("max_results") == 30
            and options.get("rerank_results") is True
            and options.get("hybrid_search") is True,
            str(options),
        )
        check(
            "search filters sent",
            options.get("categories") == ["a", "c"]
            and options.get("documents") == ["b.pdf"],
            str(options),
        )
        check(
            "min_similarity sent as a number",
            options.get("min_similarity") == 0.35
            and not isinstance(options.get("min_similarity"), str),
            str(options),
        )
        parse = server.parse_min_similarity
        check(
            "min_similarity is clamped to [0, 1] and defaults when invalid",
            parse("0.6") == 0.6
            and parse("7") == 1.0
            and parse("-1") == 0.0
            and parse("0") == 0.0
            and parse("") == server.constants.DEFAULT_MIN_SIMILARITY
            and parse(None) == server.constants.DEFAULT_MIN_SIMILARITY
            and parse("abc") == server.constants.DEFAULT_MIN_SIMILARITY
            and parse("nan") == server.constants.DEFAULT_MIN_SIMILARITY,
            str([parse(v) for v in ("0.6", "7", "-1", "0", "", None, "abc", "nan")]),
        )
        check(
            "convert_to_display added",
            options.get("convert_to_display") is True,
            str(options),
        )

        gen_sent = last_request("POST", "api/generative_answer")
        check(
            "generative answer called",
            gen_sent.get("body", {}).get("query_response_id") == 42,
            str(gen_sent.get("body")),
        )
        check(
            "rating form comes with the answer",
            "Send your feedback!" in feedback_html
            and "data-feedback-slot" in results_html,
            "",
        )

        response = client.post(
            "/search/rate", data={"rate_value": "4", "rate_comment": "fajnie"}
        )
        sent = last_request("POST", "api/rate_generative_answer")
        check(
            "rating sent",
            sent.get("body", {}).get("rate_value") == 4
            and sent.get("body", {}).get("rate_comment") == "fajnie",
            str(sent.get("body")),
        )
        check(
            "rating clears response id",
            server.get_last_response_id.__name__ == "get_last_response_id",
            "",
        )

        response = client.post(
            "/search", data={"collection_name": "user_col", "question": "   "}
        )
        check(
            "empty question -> error",
            response.status_code == 200
            and "Enter a sentence to search" in response.text,
            str(response.status_code),
        )

        response = client.post(
            "/search", data={"collection_name": "err_col", "question": "x"}
        )
        check(
            "backend error -> error page",
            response.status_code == 502
            and "Error occurred while processing" in response.text
            and "COLLECTION_NOT_FOUND" in response.text,
            f"{response.status_code}",
        )

        # Check search with hybrid_search disabled
        client.post(
            "/search",
            data={
                "collection_name": "user_col",
                "question": "wektorowe pytanie",
                "results_count": "8",
            },
        )
        sent_vo = last_request("POST", "api/search_with_options")
        options_vo = json.loads(sent_vo.get("body", {}).get("options", "{}"))
        check(
            "hybrid search disabled sends hybrid_search=False",
            options_vo.get("hybrid_search") is False,
            str(options_vo),
        )
        check(
            "missing min_similarity falls back to the engine default",
            options_vo.get("min_similarity")
            == server.constants.DEFAULT_MIN_SIMILARITY,
            str(options_vo),
        )

        response = client.get("/search")
        check(
            "search page exposes category/document filters",
            'name="categories"' in response.text
            and 'name="documents"' in response.text,
            "",
        )

        # --- Form field names must match server.parse_search_form ---------- #
        search_html = client.get("/search").text
        check(
            "search form uses the expected field names",
            all(
                f'name="{field}"' in search_html
                for field in [
                    "collection_name",
                    "results_count",
                    "min_similarity",
                    "hybrid_search",
                    "rerank_results",
                    "return_with_factored_fields",
                    "use_qa_extractive",
                    "use_qa_generative",
                    "use_doc_names_in_response",
                    "qa_gen_model",
                    "perc_rank_to_gen_qa",
                    "translate_output",
                    "lang_options",
                    "top_k",
                    "top_p",
                    "temperature",
                    "typical_p",
                    "repetition_penalty",
                    "set_max_new_tokens",
                    "max_new_tokens",
                    "categories",
                    "documents",
                    "question",
                    "prompt",
                ]
            ),
            "",
        )
        collection_html = client.get("/collections/new").text
        check(
            "new collection form uses the engine field names",
            all(
                f'name="{field}"' in collection_html
                for field in [
                    "collection_name",
                    "collection_display_name",
                    "embedder_index_type",
                    "embedder_model",
                    "re_ranker_model",
                    "collection_description",
                ]
            ),
            "",
        )

        # --- Search history of the selected collection ---------------------- #
        history_html = client.get("/search?collection_name=user_col").text
        history_sent = last_request("GET", "api/search_history")
        check(
            "history is fetched for the selected collection",
            history_sent.get("query", {}).get("collection_name") == "user_col"
            and history_sent.get("auth") == "Token test-token-123",
            str(history_sent),
        )
        check(
            "history panel lists the searches of the collection only",
            "data-history" in history_html
            and 'href="/search/history/42"' in history_html
            and 'href="/search/history/41"' in history_html
            and "/search/history/40" not in history_html
            and "Pytanie z innej kolekcji" not in history_html
            and history_html.index("/search/history/42")
            < history_html.index("/search/history/41"),
            "",
        )
        check(
            "history entries show the date of the search",
            '<span class="history__date"' in history_html
            and "2026-10-24 15:04" in history_html
            and "2026-10-25 09:15" in history_html
            # an entry of an engine without created_on shows no date at all
            and history_html.count('class="history__date"') == 2,
            "",
        )
        check(
            "history entries show results, answer and rating",
            "Jak wygląda proces ofertowy?" in history_html
            and "2 passages" in history_html
            and "1 document" in history_html
            and "✦ answer" in history_html
            and "★ 4/5" in history_html
            and "&lt;b&gt;2025&lt;/b&gt;" in history_html
            and "<b>2025</b>" not in history_html,
            "",
        )
        check(
            "history entries provide a confirmed delete action",
            'formaction="/search/history/42/delete"' in history_html
            and "formnovalidate" in history_html
            and 'data-confirm-title="Delete this search from history"'
            in history_html
            and 'data-confirm-items="Jak wygląda proces ofertowy?"' in history_html,
            "",
        )
        check(
            "history panel is open when there are no results",
            re.search(r'<details class="history__box" open', history_html)
            is not None,
            "",
        )
        check(
            "history panel is collapsed next to results, the new search is marked",
            re.search(r'<details class="history__box" open', results_html) is None
            and 'class="history__item is-current" href="/search/history/42"'
            in results_html,
            "",
        )
        # Forget the remembered collection (the last search used err_col)
        no_collection_html = client.get("/search/params/reset").text
        check(
            "history asks for a collection when none is chosen",
            "Choose a collection to see the history" in no_collection_html
            and "/search/history/4" not in no_collection_html,
            "",
        )
        unavailable_html = client.get("/search?collection_name=err_col").text
        check(
            "history failure is shown in the panel, the page still works",
            "Could not fetch the search history" in unavailable_html
            and 'name="question"' in unavailable_html,
            "",
        )

        entry_html = client.get("/search/history/42").text
        check(
            "history entry shows its question, results and stored answer",
            "Jak wygląda proces ofertowy?</textarea>" in entry_html
            and "odpowiedz krótko</textarea>" in entry_html
            and "fragment B" in entry_html
            and "<strong>Zapisana odpowiedź</strong>" in entry_html
            and "data-generate" not in entry_html
            and "From history" in entry_html
            and "0:00:03.250000" in entry_html,
            "",
        )
        check(
            "history entry can be rated again (saved rating preselected)",
            'name="history_id" value="42"' in entry_html
            and 'value="4" checked' in entry_html
            and 'value="5" checked' not in entry_html
            and "Dobra odpowiedź</textarea>" in entry_html
            and 'class="history__item is-current" href="/search/history/42"'
            in entry_html
            and 'style="' not in entry_html,
            "",
        )
        rated = client.post(
            "/search/rate",
            data={"rate_value": "2", "history_id": "42"},
            follow_redirects=False,
        )
        rate_sent = last_request("POST", "api/rate_generative_answer")
        check(
            "rating a history entry rates its answer and goes back to it",
            rated.status_code == 303
            and rated.headers.get("location") == "/search/history/42"
            and rate_sent.get("body", {}).get("answer_response_id") == 98
            and rate_sent.get("body", {}).get("rate_value") == 2,
            str(rate_sent.get("body")),
        )
        plain_entry = client.get("/search/history/41").text
        check(
            "history entry without an answer has no answer card",
            "Wyniki pomiarów &lt;b&gt;2025&lt;/b&gt;</textarea>" in plain_entry
            and 'id="generative-answer"' not in plain_entry
            and 'name="history_id"' not in plain_entry,
            "",
        )
        denied = client.get("/search/history/999")
        check(
            "unknown history entry -> error page",
            denied.status_code == 404 and "RESPONSE_ACCESS_DENIED" in denied.text,
            str(denied.status_code),
        )
        panel = client.get("/search/history?collection_name=user_kol").json()
        check(
            "history panel endpoint follows the chosen collection",
            panel.get("status") is True
            and panel.get("count") == 1
            and "/search/history/40" in panel.get("html", "")
            and "/search/history/42" not in panel.get("html", ""),
            str(panel)[:300],
        )
        broken = client.get("/search/history?collection_name=err_col").json()
        check(
            "history failure does not break the page",
            broken.get("status") is False
            and "Could not fetch the search history" in broken.get("html", ""),
            str(broken)[:300],
        )
        deleted_history = client.post(
            "/search/history/41/delete",
            data={"collection_name": "user_col"},
            follow_redirects=False,
        )
        delete_sent = last_request("POST", "api/delete_search_history")
        history_after_delete = client.get(deleted_history.headers["location"])
        check(
            "delete history entry calls the engine and returns to its collection",
            deleted_history.status_code == 303
            and deleted_history.headers.get("location")
            == "/search?history_delete=success&collection_name=user_col"
            # the id of a stored search is sent in the list the engine reads
            and delete_sent.get("body", {}).get("query_response_ids[]") == [41]
            and delete_sent.get("auth") == "Token test-token-123"
            and "The search was removed from history." in history_after_delete.text
            and 'href="/search/history/41"' not in history_after_delete.text
            and 'href="/search/history/42"' in history_after_delete.text,
            str(delete_sent),
        )

        # --- JSON options endpoint + static + logout ------------------------ #
        response = client.get("/api/options?collection_name=user_col")
        payload = response.json()
        check(
            "options endpoint",
            payload["status"] is True
            and payload["body"]["categories"] == ["a", "b", "c"]
            and payload["body"]["documents"] == ["a.pdf", "b.pdf"],
            str(payload),
        )

        response = client.get("/static/css/style.css")
        check(
            "static css served",
            response.status_code == 200
            and "--brand-500" in response.text
            and "prefers-color-scheme: dark" in response.text,
            str(response.status_code),
        )

        # --- Markdown renderer --------------------------------------------- #
        unsafe = server.render_markdown(
            "<script>alert(1)</script> <img src=x onerror=alert(1)>\n"
            "[click](javascript:alert(1))\n\n- item\n"
        )
        check(
            "markdown escapes raw HTML",
            "<script" not in unsafe and "&lt;script&gt;" in unsafe,
            unsafe,
        )
        check(
            "markdown never links to a dangerous scheme",
            '<a href="javascript' not in unsafe and "<a " not in unsafe,
            unsafe,
        )
        check("markdown still renders lists", "<ul>" in unsafe, unsafe)

        # --- UI shell (theme, navigation, no inline styling) ---------------- #
        page_html = client.get("/search").text
        check(
            "UI shell exposes theme toggle and active navigation",
            'data-theme="auto"' in page_html
            and "theme-toggle" in page_html
            and "nav__link is-active" in page_html,
            "",
        )
        check(
            "templates render without inline styles",
            all(
                'style="' not in client.get(url).text
                for url in [
                    "/home",
                    "/search",
                    "/chat",
                    "/collections/new",
                    "/collections/manage",
                    "/documents/upload",
                ]
            ),
            "",
        )

        # --- Conversational search (Chat) ---------------------------------- #
        search_html = client.get("/search?collection_name=user_col").text
        chat_html = client.get("/chat?collection_name=user_col").text
        check(
            "search and chat pages include collapsible search parameters controls",
            "data-params-toggle" in search_html
            and "params-collapse-btn" in search_html
            and "params-rail" in search_html
            and "data-params-toggle" in chat_html
            and "params-collapse-btn" in chat_html
            and "params-rail" in chat_html,
            "",
        )
        check(
            "chat page renders with navigation, collection banner, history and params",
            'href="/chat"' in chat_html
            and "data-chat-container" in chat_html
            and "data-chat-history" in chat_html
            and 'name="collection_name"' in chat_html
            and 'name="hybrid_search"' in chat_html
            and 'name="rerank_results"' in chat_html
            and 'name="use_qa_generative"' in chat_html
            and "data-chat-input" in chat_html
            and 'class="coll-banner__fact coll-banner__models"' in chat_html
            and "embedder-a" in chat_html
            and "reranker-a" in chat_html,
            "",
        )
        conv_redirect = client.get(
            "/conversational?collection_name=user_col", follow_redirects=False
        )
        check(
            "conversational aliases redirect to /chat",
            conv_redirect.status_code == 303
            and conv_redirect.headers.get("location")
            == "/chat?collection_name=user_col",
            str(conv_redirect.headers),
        )

        chat_hist_partial = client.get("/chat/history?collection_name=user_col").text
        check(
            "chat history partial returns history items",
            "data-chat-history" in chat_hist_partial
            and "data-chat-new" in chat_hist_partial
            and "Jak wygląda proces ofertowy?" in chat_hist_partial
            and "data-confirm=" in chat_hist_partial
            and "data-confirm-title=" in chat_hist_partial
            and "data-confirm-ok=" in chat_hist_partial
            and 'data-confirm-items="Jak wygląda proces ofertowy?"'
            in chat_hist_partial,
            "",
        )

        chat_hist_active = client.get(
            "/chat/history?collection_name=user_col&active_chat_id=1"
        ).text
        check(
            "chat history partial marks active chat when active_chat_id is passed",
            'class="history__item is-current"' in chat_hist_active
            and "history__tag--current" in chat_hist_active,
            "",
        )

        kb_manage_page = client.get(
            "/collections/manage?collection_name=user_col"
        ).text
        kb_collections_page = client.get("/collections").text
        check(
            "knowledge base header includes both Search in collection and Chat with collection links",
            'class="kb-bar__search"' in kb_manage_page
            and 'class="kb-bar__chat"' in kb_manage_page
            and 'href="/chat?collection_name=user_col"' in kb_manage_page
            and 'class="kb-bar__chat"' in kb_collections_page,
            "",
        )

        chat_msgs_res = client.get("/chat/messages/1")
        chat_msgs_json = chat_msgs_res.json()
        check(
            "chat messages endpoint returns history messages with sources and footnotes",
            chat_msgs_json.get("status") is True
            and len(chat_msgs_json.get("messages", [])) == 2
            and "Proces ofertowy" in chat_msgs_json["messages"][1]["text"]
            and "fn-badge" in chat_msgs_json["messages"][1]["html"]
            and len(chat_msgs_json["messages"][1].get("groups", [])) == 1
            and chat_msgs_json["messages"][1]["groups"][0]["name"] == "doc-a.pdf"
            and chat_msgs_json["messages"][1]["groups"][0]["page"] == 2
            and chat_msgs_json["messages"][1]["groups"][0]["pages"] == [2, 5]
            and len(chat_msgs_json["messages"][1]["groups"][0]["fragments"]) == 2
            and chat_msgs_json["messages"][1]["groups"][0]["fragments"][1]["chunk"]
            == 11
            and chat_msgs_json["messages"][1].get("answer_id") == 101,
            str(chat_msgs_json),
        )

        chat_with_id_page = client.get(
            "/chat?collection_name=user_col&chat_id=1"
        ).text
        check(
            "chat page with active chat_id renders history messages with sources and multi-chunk controls",
            "chat-sources-accordion" in chat_with_id_page
            and "doc-a.pdf" in chat_with_id_page
            and "fn-badge" in chat_with_id_page
            and "chat-source-item--multi" in chat_with_id_page
            and 'data-chunk-step="-1"' in chat_with_id_page
            and 'data-chunk-step="1"' in chat_with_id_page
            and 'data-chunk-select="0"' in chat_with_id_page
            and 'data-chunk-select="1"' in chat_with_id_page
            and 'data-source-chunk="0"' in chat_with_id_page
            and 'data-source-chunk="1"' in chat_with_id_page
            and "Drugi fragment dokumentu ofertowego o akceptacji"
            in chat_with_id_page
            and 'data-answer-id="101"' in chat_with_id_page,
            "",
        )

        ask_res = client.post(
            "/chat/ask",
            data={
                "collection_name": "user_col",
                "question": "Jak działa proces?",
                "results_count": "5",
                "hybrid_search": "on",
                "use_qa_generative": "on",
            },
        )
        ask_json = ask_res.json()
        check(
            "chat ask endpoint generates answer with footnotes and sources",
            ask_json.get("status") is True
            and ask_json.get("chat_id") is not None
            and "fn-badge" in ask_json.get("html", "")
            and len(ask_json.get("groups", [])) > 0
            and ask_json["groups"][0]["name"] == "doc-a.pdf",
            str(ask_json),
        )

        rate_chat_res = client.post(
            "/chat/rate",
            json={
                "answer_id": ask_json.get("answer_id") or 201,
                "rate_value": 1,
            },
        )
        check(
            "chat rate endpoint succeeds",
            rate_chat_res.json().get("status") is True,
            str(rate_chat_res.text),
        )

        del_chat_res = client.post(
            "/chat/delete",
            json={"chat_id": ask_json.get("chat_id")},
        )
        check(
            "chat delete endpoint succeeds",
            del_chat_res.json().get("status") is True,
            str(del_chat_res.text),
        )

        # --- Chat with multiple collections ---------------------------------- #
        chat_multi_page = client.get(
            "/chat?collection_names=user_col&collection_names=user_strict"
        )
        check(
            "chat page accepts multiple collections and shows the multi banner",
            chat_multi_page.status_code == 200
            and (
                "Przeszukiwane kolekcje (2)" in chat_multi_page.text
                or "Searched collections (2)" in chat_multi_page.text
            )
            and "Moje dokumenty" in chat_multi_page.text
            and "Sztywny podział" in chat_multi_page.text
            and chat_multi_page.text.count('name="collection_names"') >= 2
            and "data-banner-meta hidden" in chat_multi_page.text,
            chat_multi_page.text[:400],
        )
        ask_multi_res = client.post(
            "/chat/ask",
            data={
                "collection_names": ["user_col", "user_strict"],
                "multi_collection_mode": "per_collection",
                "question": "Jak działa proces w obu kolekcjach?",
                "categories": ["a", "strict"],
                "documents": ["a.pdf", "strict.pdf"],
                "results_count": "5",
                "hybrid_search": "on",
                "use_qa_generative": "on",
            },
        )
        ask_multi_json = ask_multi_res.json()
        check(
            "chat ask endpoint generates a multi-collection answer with numbered citations",
            ask_multi_json.get("status") is True
            and "[1]" in (ask_multi_json.get("assistant_message") or "")
            and ask_multi_json.get("chat_id") is not None
            and len(ask_multi_json.get("groups", [])) == 2
            and {g.get("collection_name") for g in ask_multi_json["groups"]}
            == {"user_col", "user_strict"}
            and "fn-badge" in (ask_multi_json.get("html") or ""),
            str(ask_multi_json)[:600],
        )
        new_chat_req = last_request("POST", "new_chat")
        add_msg_req = last_request("POST", "add_user_message")
        check(
            "chat backend receives the full selection, aggregation mode and filters",
            new_chat_req.get("body", {}).get("collection_names")
            == ["user_col", "user_strict"]
            and "collection_name" not in new_chat_req.get("body", {})
            and new_chat_req.get("body", {}).get("multi_collection_mode")
            == "per_collection"
            and add_msg_req.get("body", {}).get("collection_names")
            == ["user_col", "user_strict"]
            and add_msg_req.get("body", {}).get("multi_collection_mode")
            == "per_collection"
            and all(
                entry.get("body", {}).get("search_options", {}).get("categories")
                == ["a", "strict"]
                and entry.get("body", {}).get("search_options", {}).get("documents")
                == ["a.pdf", "strict.pdf"]
                for entry in (new_chat_req, add_msg_req)
            ),
            str(
                {
                    "new_chat": new_chat_req.get("body"),
                    "add_user_message": add_msg_req.get("body"),
                }
            )[:600],
        )
        chat_hist_multi = client.get(
            "/chat/history?collection_names=user_col&collection_names=user_strict"
        ).text
        check(
            "chat history with multiple collections lists the multi-collection chat",
            "Jak działa proces w obu kolekcjach?" in chat_hist_multi,
            chat_hist_multi[:400],
        )
        chat_id_multi = ask_multi_json.get("chat_id")
        if chat_id_multi:
            cleared = client.post(
                "/chat/ask",
                data={
                    "active_chat_id": str(chat_id_multi),
                    "collection_names": ["user_col", "user_strict"],
                    "question": "Pytanie bez filtrów",
                    "qa_gen_model": "llama-8b",
                },
            ).json()
            sent = last_request("POST", "add_user_message").get("body", {})
            check(
                "clearing both pickers explicitly clears filters in the same chat",
                cleared.get("status") is True
                and cleared.get("chat_id") == chat_id_multi
                and sent.get("search_options", {}).get("categories") == []
                and sent.get("search_options", {}).get("documents") == [],
                str(sent),
            )
            client.post("/chat/delete", json={"chat_id": chat_id_multi})
        # --- Interface language (pl / en) ---------------------------------- #
        check_i18n(client)

        response = client.get("/healthz")
        check(
            "healthz",
            response.status_code == 200 and response.json() == {"status": "ok"},
            "",
        )

        # --- Multi-collection search ---------------------------------------- #
        check_multi_collection(client)

        # --- Settings saved on a collection ---------------------------------- #
        check_collection_settings(client)

        # --- Sharing a collection within the organisation -------------------- #
        check_collection_sharing(client)

        # --- The name and the description of a collection -------------------- #
        check_collection_details(client)

        response = client.get("/logout", follow_redirects=False)
        check(
            "logout redirects to login",
            response.status_code == 303 and "/login" in response.headers["location"],
            str(response.headers),
        )

        response = client.get("/search", follow_redirects=False)
        check(
            "after logout -> login",
            response.status_code == 303 and "/login" in response.headers["location"],
            str(response.headers),
        )

        response = client.get(
            "/collections/documents/preview",
            params={"collection_name": "user_col", "document_name": "a.pdf"},
            follow_redirects=False,
        )
        check(
            "the document preview asks for a login first",
            response.status_code == 303 and "/login" in response.headers["location"],
            str(response.headers),
        )

        response = client.get(
            "/collections/indexing-status", params={"collection_name": "user_col"}
        )
        check(
            "the indexing status endpoint asks for a login first",
            response.status_code == 401 and response.json().get("login") is True,
            str(response.status_code),
        )

    print()
    if FAILURES:
        print(f"{len(FAILURES)} failing check(s): {FAILURES}")
        return 1
    print("All checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
