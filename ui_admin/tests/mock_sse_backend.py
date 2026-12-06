"""
Tiny fake of the radlab-semantic-search-engine REST API used by the smoke test.

It implements the endpoints from configs/ui-configuration.json with the same
response shapes as the real backend: {"status": True, "body": {...}} and
{"status": False, "errors": [...]}.
"""

import email.policy
import json
import threading
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

# The rule of the engine (sse_api/data/core/naming.py): a collection is named
# in Milvus with an identifier, so POST new_collection cleans what it was
# given and answers with the name it stored.
from core.naming import clean_collection_name

VALID_CREDENTIALS = {"user": "pass"}

MOCK_CHATS = {
    1: {
        "id": 1,
        "collection_name": "user_col",
        "title": "Jak wygląda proces ofertowy?",
        "created_on": "2026-10-24T15:04:05.123456Z",
        "messages": [
            {
                "id": 1,
                "role": "user",
                "text": "Jak wygląda proces ofertowy?",
                "date_time": "2026-10-24T15:04:05.123456Z",
                "state": {
                    "rag_message_state": {
                        "sse_answer": {
                            "id": 101,
                            "generation_time": "00:00:01.42",
                            "rate_value": 1,
                        },
                        "sse_response": {
                            "detailed_results_json": {
                                "1": {
                                    "document_name": "doc-a.pdf",
                                    "page_number": 2,
                                    "text_number": 4,
                                    "text_str": "Fragment dokumentu ofertowego",
                                    "score": 0.95,
                                },
                                "2": {
                                    "document_name": "doc-a.pdf",
                                    "page_number": 5,
                                    "text_number": 11,
                                    "text_str": "Drugi fragment dokumentu ofertowego o akceptacji",
                                    "score": 0.82,
                                },
                            }
                        },
                    }
                },
            },
            {
                "id": 2,
                "role": "assistant",
                "text": "Proces ofertowy składa się z przygotowania oferty i jej akceptacji [doc-a.pdf].",
                "date_time": "2026-10-24T15:04:08.123456Z",
                "prev_message": 1,
                "generation_time": "00:00:01.42",
                "state": {
                    "rag_message_state": {
                        "sse_answer": {
                            "id": 101,
                            "generation_time": "00:00:01.42",
                            "rate_value": 1,
                        },
                        "sse_response": {
                            "detailed_results_json": {
                                "1": {
                                    "document_name": "doc-a.pdf",
                                    "page_number": 2,
                                    "text_number": 4,
                                    "text_str": "Fragment dokumentu ofertowego",
                                    "score": 0.95,
                                },
                                "2": {
                                    "document_name": "doc-a.pdf",
                                    "page_number": 5,
                                    "text_number": 11,
                                    "text_str": "Drugi fragment dokumentu ofertowego o akceptacji",
                                    "score": 0.82,
                                },
                            }
                        },
                    }
                },
            },
        ],
    },
    2: {
        "id": 2,
        "collection_name": "user_kol",
        "title": "Pytanie w innej kolekcji",
        "created_on": "2026-10-25T10:00:00Z",
        "messages": [
            {
                "id": 1,
                "role": "user",
                "text": "Pytanie w innej kolekcji",
                "date_time": "2026-10-25T10:00:00Z",
            },
            {
                "id": 2,
                "role": "assistant",
                "text": "Odpowiedź w innej kolekcji.",
                "date_time": "2026-10-25T10:00:03Z",
            },
        ],
    },
}

# Generative models answer with Markdown, so the fake backend does the same.
GENEATIVE_ANSWER = """## Podsumowanie

**To jest odpowiedź.** Wynika ona z dwóch dokumentów:

- `doc-a.pdf` — opis procesu
- `doc-b.pdf` — wyniki pomiarów

| Dokument | Score |
| --- | ---: |
| doc-a.pdf | 0.87 |

Więcej w [dokumentacji](https://example.com/docs).
"""

#: Scores and human-readable names used by the multi-collection fake.  Each
#: collection has a distinct score range, so a global cutoff is observable by
#: the UI smoke test and a per-collection pool keeps both collections visible.
MULTI_COLLECTION_CONTEXT = {}
MULTI_COLLECTION_FIXTURE = {
    "user_col": {
        "display_name": "Moje dokumenty",
        "documents": [
            ("doc-a.pdf", 0.31),
            ("doc-b.pdf", 0.87),
        ],
    },
    "user_strict": {
        "display_name": "Sztywny podział",
        "documents": [
            ("doc-c.pdf", 0.62),
            ("doc-d.pdf", 0.74),
        ],
    },
}


def _multi_collection_response(collection_ids, mode="global_limit", limit=3):
    """Merge fake per-collection results like the real engine endpoint."""
    hits = []
    stats = {}
    for index, name in enumerate(collection_ids, start=1):
        fixture = MULTI_COLLECTION_FIXTURE[name]
        display = fixture["display_name"]
        for doc_name, score in fixture["documents"]:
            document_label = f"[{display}] {doc_name}"
            hits.append(
                {
                    "score": score,
                    "text": f"Fragment z {display}: {doc_name}",
                    "page": index,
                    "document_name": document_label,
                    "original_document_name": doc_name,
                    "collection_name": name,
                    "collection_display_name": display,
                }
            )
            stats[document_label] = {
                "score_weighted": score,
                "pages": index,
                "original_document_name": doc_name,
                "collection_name": name,
                "collection_display_name": display,
            }
    if mode == "global_limit":
        hits = sorted(hits, key=lambda hit: -hit["score"])[:limit]
    elif mode == "per_collection":
        pooled = []
        for name in collection_ids:
            pooled.extend(
                [hit for hit in hits if hit["collection_name"] == name][:limit]
            )
        hits = pooled
    kept_names = {hit["document_name"] for hit in hits}
    stats = {key: value for key, value in stats.items() if key in kept_names}
    total = sum(value["score_weighted"] for value in stats.values()) or 1.0
    for value in stats.values():
        value["score_weighted_scaled"] = value["score_weighted"] / total
    return {
        "query_response_id": 43,
        "results": {
            "stats": stats,
            "detailed_results": {
                str(index): hit for index, hit in enumerate(hits, start=1)
            },
        },
    }


def _multi_collection_answer(collections, mode):
    """Markdown answer with both citation forms the UI must parse."""
    source_parts = [
        "[[Kolekcja: {}] {}; [Kolekcja: {}] {}]".format(
            MULTI_COLLECTION_FIXTURE[collections[0]]["display_name"],
            MULTI_COLLECTION_FIXTURE[collections[0]]["documents"][0][0],
            MULTI_COLLECTION_FIXTURE[collections[1]]["display_name"],
            MULTI_COLLECTION_FIXTURE[collections[1]]["documents"][0][0],
        )
    ]
    citations = [
        {
            "n": index,
            "document_name": f"[{MULTI_COLLECTION_FIXTURE[name]['display_name']}] {doc_name}",
            "original_document_name": doc_name,
            "collection_name": name,
            "collection_display_name": MULTI_COLLECTION_FIXTURE[name][
                "display_name"
            ],
            "page_number": index,
            "text_str": f"Fragment z {name}",
        }
        for index, (name, (doc_name, _score)) in enumerate(
            [
                (name, MULTI_COLLECTION_FIXTURE[name]["documents"][0])
                for name in collections
            ],
            start=1,
        )
    ]
    return {
        "answer": (
            "To jest odpowiedź oparta na dwóch kolekcjach [1][2]. "
            f"Starszy format {source_parts[0]} również prowadzi do [1]. "
            f"Tryb: {mode}."
        ),
        "generation_time": 1.25,
        "citations": citations,
    }


SEARCH_RESPONSE = {
    "query_response_id": 42,
    "results": {
        "stats": {
            "doc-a.pdf": {"score_weighted": 0.31, "pages": 12},
            "doc-b.pdf": {"score_weighted": 0.87, "pages": 3},
        },
        "detailed_results": {
            "1": {"score": 0.11, "text": "fragment A", "page": 2},
            "2": {
                "score": 0.94,
                "text": "fragment B\n\n## Sekcja\n\n**pogrubiony** <script>x</script>",
                "page": 7,
                "left_context": "kontekst **przed**",
                "right_context": [{"text_number": 9, "text_str": "kontekst po"}],
            },
        },
    },
}

# SearchQueryController.format_search_history_entry (newest first)
SEARCH_HISTORY = [
    {
        "query_id": 12,
        "query_response_id": 42,
        "query": "Jak wygląda proces ofertowy?",
        "query_str": "Jak wygląda proces ofertowy?",
        "created_on": "2026-10-24T15:04:05.123456Z",
        "collection_id": 1,
        "collection_name": "user_col",
        "query_options": {"max_results": 8},
        "results": {
            "query": "Jak wygląda proces ofertowy?",
            "stats": SEARCH_RESPONSE["results"]["stats"],
            "detailed_results": SEARCH_RESPONSE["results"]["detailed_results"],
            "structured_results": [],
        },
        "stats": SEARCH_RESPONSE["results"]["stats"],
        "detailed_results": SEARCH_RESPONSE["results"]["detailed_results"],
        "structured_results": [],
        "answers": [
            {
                "id": 98,
                "response_id": 98,
                "is_generative": True,
                "answer_options": {},
                "query_instruction_prompt": "odpowiedz krótko",
                "generated_answer": "**Zapisana odpowiedź** z historii.",
                "generated_answer_translated": None,
                "rate_value": 4,
                "rate_value_max": 5,
                "rate_comment": "Dobra odpowiedź",
                "generation_time": 3.25,
            }
        ],
        "generated_answer": "**Zapisana odpowiedź** z historii.",
    },
    {
        "query_id": 11,
        "query_response_id": 41,
        "query": "Wyniki pomiarów <b>2025</b>",
        "created_on": "2026-10-25T09:15:00+02:00",
        "collection_id": 1,
        "collection_name": "user_col",
        "query_options": {},
        "results": {
            "stats": {"doc-b.pdf": {"score_weighted": 0.5}},
            "detailed_results": {"1": {"score": 0.5, "text": "pomiar"}},
        },
        "answers": [],
    },
    {
        "query_id": 10,
        "query_response_id": 40,
        "query": "Pytanie z innej kolekcji",
        "collection_id": 2,
        "collection_name": "user_kol",
        "results": {"stats": {}, "detailed_results": {}},
        "answers": [],
    },
]

# CollectionOfDocumentsSerializer: id, name, display_name, description,
# created_on, metadata_json (chunking declared on the collection; null = none)
COLLECTIONS = [
    {
        "id": 1,
        "name": "user_col",
        "display_name": "Moje dokumenty",
        "description": "Kolekcja użytkownika",
        "created_on": "2026-09-30T11:20:33.123456+02:00",
        "document_count": 128,
        "active_document_count": 120,
        "model_embedder": "embedder-a",
        "model_reranker": "reranker-a",
        "metadata_json": {
            "chunking": {"max_tokens_in_chunk": 512, "number_of_overlap_tokens": 32},
            "strict_chunking": False,
        },
    },
    {
        "id": 2,
        "name": "user_kol",
        "display_name": "",
        "description": "",
        "created_on": None,
        "document_count": 0,
        "active_document_count": 0,
        "metadata_json": None,
    },
    {
        "id": 3,
        "name": "user_strict",
        "display_name": "Sztywny podział",
        "description": "Kolekcja z wymuszonym podziałem",
        "created_on": "2026-10-01T08:00:00Z",
        "document_count": 3,
        "active_document_count": 3,
        "model_embedder": "embedder-b",
        "model_reranker": "reranker-a",
        "metadata_json": {
            "chunking": {"max_tokens_in_chunk": 256, "number_of_overlap_tokens": 0},
            "strict_chunking": True,
        },
    },
    # indexed by a worker of the queue ("async": true), see
    # ASYNC_INDEXING_COLLECTIONS below
    {
        "id": 4,
        "name": "user_queue",
        "display_name": "Indeksowanie w kolejce",
        "description": "Kolekcja indeksowana przez workera Celery",
        "created_on": "2026-10-16T09:30:00+02:00",
        "metadata_json": None,
    },
    # More collections than one page of the list (COLLECTIONS_PER_PAGE = 6 in
    # app.js): the list shows a page at a time and the arrows appear below it
    {
        "id": 5,
        "name": "user_notes",
        "display_name": "Notatki",
        "description": "Notatki ze spotkań",
        "created_on": "2026-10-18T10:15:00+02:00",
        "document_count": 41,
        "active_document_count": 41,
        "metadata_json": None,
    },
    {
        "id": 6,
        "name": "user_invoices",
        "display_name": "Faktury",
        "description": "Faktury kosztowe",
        "created_on": "2026-10-19T12:00:00+02:00",
        "document_count": 214,
        "active_document_count": 200,
        "metadata_json": None,
    },
    {
        "id": 7,
        "name": "user_manuals",
        "display_name": "Instrukcje",
        "description": "Dokumentacja sprzętu",
        "created_on": "2026-10-20T08:45:00+02:00",
        "document_count": 12,
        "active_document_count": 12,
        # settings saved with set_collection_options (see COLLECTION_PROFILES)
        "metadata_json": {
            "default_search_options": {
                "max_results": 15,
                "hybrid_search": False,
                "rerank_results": True,
                "min_similarity": 0.35,
                "categories": ["b"],
            },
            "default_generation_options": {
                "generative_model": "qwen-7b",
                "temperature": 0.2,
                "top_p": 0.9,
                "max_new_tokens": 512,
                "percentage_rank_mass": 60,
            },
        },
    },
    {
        "id": 8,
        "name": "user_contracts",
        "display_name": "Umowy",
        "description": "Umowy z dostawcami",
        "created_on": "2026-10-21T15:30:00+02:00",
        "document_count": 7,
        "active_document_count": 5,
        "metadata_json": None,
    },
    # indexed the whole time (see FROZEN_INDEXING_JOB below): the card of this
    # collection carries the bar of a job which is still running
    {
        "id": 9,
        "name": "user_live",
        "display_name": "Indeksowanie w toku",
        "description": "Kolekcja z zadaniem indeksacji w kolejce",
        "created_on": "2026-10-22T11:00:00+02:00",
        "document_count": 30,
        "active_document_count": 12,
        "metadata_json": None,
    },
]

# Settings of a collection (POST set_collection_options). GET collections of
# the engine (0.1.9+) completes what a collection saved in metadata_json with
# the defaults of the engine (GLOBAL_DEFAULT_*_OPTIONS of semantic-search-engine).
ENGINE_SEARCH_DEFAULTS = {
    "max_results": 40,
    "hybrid_search": True,
    "rerank_results": False,
    "rerank_max_results": 80,
    "dense_weight": 0.6,
    "lexical_weight": 0.4,
    "rrf_k": 60,
    "min_similarity": None,
    "max_chunks_per_document": 2,
}
ENGINE_GENERATION_DEFAULTS = {
    "generative_model": "",
    "temperature": 0.7,
    "repetition_penalty": 1.2,
    "top_p": 0.99,
    "top_k": 50,
    "typical_p": 1.0,
    "max_new_tokens": 1024,
    "percentage_rank_mass": 40,
    "system_prompt": None,
    "answer_language": "pl",
    "translate_answer": False,
}
COLLECTION_PROFILES = {
    "search": ("default_search_options", ENGINE_SEARCH_DEFAULTS),
    "generation": ("default_generation_options", ENGINE_GENERATION_DEFAULTS),
}
# False = an engine before set_collection_options: GET collections without
# the profiles (the UI must keep its old panel then)
PROFILES_SUPPORTED = [True]
# Collections the user may read but not change (only the owner may)
SETTINGS_REFUSED = {"user_live"}


ORGANISATION_USERS = [
    {
        "username": "anna_nowak",
        "display_name": "Anna Nowak",
        "email": "anna.nowak@radlab.pl",
        "is_self": False,
    },
    {
        "username": "piotr_kowalski",
        "display_name": "Piotr Kowalski",
        "email": "piotr.kowalski@radlab.pl",
        "is_self": False,
    },
    {
        "username": "user",
        "display_name": "Administrator",
        "email": "user@radlab.pl",
        "is_self": True,
    },
]


def _default_sharing():
    return {
        "scope": "private",
        "shared_with_organisation": False,
        "shared_users": [],
        "shared_users_count": 0,
        "shared_groups": [],
        "permission": "read",
    }


def _listed_collection(entry):
    listed = dict(entry)
    listed.setdefault("owner", "user")
    listed.setdefault("is_owner", listed["owner"] == "user")
    sharing = dict(_default_sharing())
    if isinstance(entry.get("sharing"), dict):
        sharing.update(entry["sharing"])
    listed["sharing"] = sharing
    if "can_edit" not in listed:
        listed["can_edit"] = bool(
            listed["is_owner"] or sharing.get("permission") == "write"
        )
    if not PROFILES_SUPPORTED[0]:
        return listed
    metadata = entry.get("metadata_json") or {}
    for key, defaults in COLLECTION_PROFILES.values():
        listed[key] = {**defaults, **(metadata.get(key) or {})}
    return listed


def _save_collection_sharing(body):
    name = body.get("collection_name")
    collection = next((c for c in COLLECTIONS if c["name"] == name), None)
    if collection is None or collection.get("is_owner", True) is False:
        return {
            "status": False,
            "errors": [
                {
                    "error_code": "000002___chat",
                    "message": "Given collection does not exist!",
                }
            ],
        }
    scope = str(body.get("scope") or "").strip()
    if scope not in ("private", "organisation", "users"):
        return {
            "status": False,
            "errors": [
                {"error_code": "000001_GENERAL", "message": "Invalid params"}
            ],
        }
    permission = str(body.get("permission") or "read").strip()
    if permission not in ("read", "write"):
        return {
            "status": False,
            "errors": [
                {"error_code": "000001_GENERAL", "message": "Invalid params"}
            ],
        }
    raw_users = body.get("usernames[]") or body.get("usernames") or []
    if isinstance(raw_users, str):
        raw_users = [raw_users]
    target_users = [
        str(u).strip()
        for u in raw_users
        if str(u).strip() and str(u).strip() != "user"
    ]
    known_colleagues = {
        u["username"] for u in ORGANISATION_USERS if not u.get("is_self")
    }
    if scope == "users":
        if not target_users:
            return {
                "status": False,
                "errors": [
                    {
                        "error_code": "000009_DATA",
                        "message": "Select at least one organisation user.",
                    }
                ],
            }
        if any(u not in known_colleagues for u in target_users):
            return {
                "status": False,
                "errors": [
                    {
                        "error_code": "000010_DATA",
                        "message": "Specified users not found in organisation.",
                    }
                ],
            }
    sharing = {
        "scope": scope,
        "shared_with_organisation": scope == "organisation",
        "shared_users": sorted(set(target_users)) if scope == "users" else [],
        "shared_users_count": (len(set(target_users)) if scope == "users" else 0),
        "shared_groups": [],
        "permission": "read" if scope == "private" else permission,
    }
    collection["sharing"] = sharing
    return _ok({"collection_name": name, "sharing": sharing})


def _save_collection_options(body):
    name = body.get("collection_name")
    collection = next((c for c in COLLECTIONS if c["name"] == name), None)
    # The errors of the engine: {"error_code", "message"}; a collection the
    # user does not own is "not found" for set_collection_options
    if collection is None or name in SETTINGS_REFUSED:
        return {
            "status": False,
            "errors": [
                {
                    "error_code": "000002___chat",
                    "message": "Given collection does not exist!",
                }
            ],
        }
    generation = body.get("generation_options") or {}
    top_p = generation.get("top_p")
    if top_p is not None and not 0.0 < float(top_p) <= 1.0:
        return {
            "status": False,
            "errors": [
                {"error_code": "000001_GENERAL", "message": "Invalid params"}
            ],
        }
    metadata = dict(collection.get("metadata_json") or {})
    for section in ("search", "generation"):
        key = COLLECTION_PROFILES[section][0]
        sent = body.get(f"{section}_options")
        if not isinstance(sent, dict):
            continue
        profile = dict(metadata.get(key) or {})
        for option, value in sent.items():
            # null removes a saved value: the default decides again
            if value is None:
                profile.pop(option, None)
            else:
                profile[option] = value
        metadata[key] = profile
    collection["metadata_json"] = metadata
    listed = _listed_collection(collection)
    return _ok(
        {
            "collection_name": name,
            "default_search_options": listed.get("default_search_options"),
            "default_generation_options": listed.get("default_generation_options"),
        }
    )


# The ceilings an edit of the details of a collection may carry
# (MAX_COLLECTION_DISPLAY_NAME_LENGTH / MAX_COLLECTION_DESCRIPTION_LENGTH of
# the engine). The technical name of a collection is not among them: it is the
# name of the collection in Milvus as well and does not change after the
# collection is created.
MAX_COLLECTION_DISPLAY_NAME_LENGTH = 200
MAX_COLLECTION_DESCRIPTION_LENGTH = 4000


def _update_collection(body):
    """POST update_collection: the display name and the description.

    The engine looks the collection up by its owner, so a collection which is
    merely shared with the caller comes back as not found; a text is changed
    only when it was sent, and an empty description clears it.
    """
    name = body.get("collection_name")
    collection = next((c for c in COLLECTIONS if c["name"] == name), None)
    invalid = {
        "status": False,
        "errors": [{"error_code": "e__data_502", "message": "Invalid parameters!"}],
    }
    if collection is None or collection.get("is_owner", True) is False:
        return {
            "status": False,
            "errors": [
                {
                    "error_code": "000002___chat",
                    "message": "Given collection does not exist!",
                }
            ],
        }

    display_name = body.get("collection_display_name")
    description = body.get("collection_description")
    if display_name is None and description is None:
        return invalid
    if display_name is not None:
        display_name = str(display_name).strip()
        # A collection without a display name is read under its technical one,
        # but an edit may not empty the field which holds it
        if (
            not display_name
            or len(display_name) > MAX_COLLECTION_DISPLAY_NAME_LENGTH
        ):
            return invalid
    if description is not None:
        description = str(description).strip()
        if len(description) > MAX_COLLECTION_DESCRIPTION_LENGTH:
            return invalid

    if display_name is not None:
        collection["display_name"] = display_name
    if description is not None:
        collection["description"] = description
    return _ok(
        {
            "collection_name": name,
            "display_name": collection.get("display_name") or "",
            "description": collection.get("description") or "",
        }
    )


# GET filter_options: what the engine uses for an undeclared collection
CHUNKING_DEFAULTS = {"max_tokens_in_chunk": 500, "number_of_overlap_tokens": 0}

# GET embedders / rerankers: "models" (names) plus "models_info"
EMBEDDERS_INFO = [
    {
        "name": "embedder-a",
        "vector_size": 768,
        "max_model_length": 512,
        "device": "cuda",
    },
    {
        "name": "embedder-b",
        "vector_size": 1024,
        "max_model_length": None,
        "device": "cpu",
    },
]
RERANKERS_INFO = [{"name": "reranker-a", "max_model_length": 512, "device": "cuda"}]

# errors[] of the engine (HTTP 200, status False), messages per language
CHUNKING_ERRORS = {
    "CHUNKING_TOO_LONG": {
        "error_code": "000005_DATA",
        "pl": "Chunk jest dłuższy niż maksymalna długość wejścia embedera.",
        "en": "The chunk is longer than the maximum input length of the embedder.",
    },
    "CHUNKING_MISMATCH": {
        "error_code": "000006_DATA",
        "pl": "Parametry fragmentowania są niezgodne z ustawionymi dla kolekcji.",
        "en": "Chunking settings differ from the ones of the collection.",
    },
}


def _chunking_error(name, lang):
    error = CHUNKING_ERRORS[name]
    return {
        "status": False,
        "errors": [
            {
                "error_code": error["error_code"],
                "message": error.get(lang if lang in ("pl", "en") else "pl"),
            }
        ],
    }


def _collection(name):
    return next((c for c in COLLECTIONS if c["name"] == name), None)


def _refused_chunking(collection_name, indexing_options, lang):
    """Chunking checks of upload_and_index_files / add_and_index_texts."""
    options = indexing_options
    if isinstance(options, str):
        try:
            options = json.loads(options)
        except ValueError:
            options = {}
    if not isinstance(options, dict):
        options = {}
    collection = _collection(collection_name) or {}
    metadata = collection.get("metadata_json") or {}
    declared = metadata.get("chunking") or CHUNKING_DEFAULTS
    requested = options.get("max_tokens_in_chunk")
    overlap = options.get("number_of_overlap_tokens")
    if requested is None and overlap is None:
        return None
    if requested is None:
        requested = declared["max_tokens_in_chunk"]
    if overlap is None:
        overlap = declared["number_of_overlap_tokens"]
    if metadata.get("strict_chunking") and (
        requested != declared["max_tokens_in_chunk"]
        or overlap != declared["number_of_overlap_tokens"]
    ):
        return _chunking_error("CHUNKING_MISMATCH", lang)
    if requested > EMBEDDERS_INFO[0]["max_model_length"]:
        return _chunking_error("CHUNKING_TOO_LONG", lang)
    return None


def _multipart_fields(raw: bytes, content_type: str) -> dict:
    """Text fields of a multipart/form-data body (file parts are skipped)."""
    message = BytesParser(policy=email.policy.HTTP).parsebytes(
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
        + raw
    )
    fields = {}
    for part in message.iter_parts():
        if part.get_filename():
            continue
        name = part.get_param("name", header="content-disposition")
        if name:
            fields[name] = part.get_payload(decode=True).decode("utf-8", "replace")
    return fields


# Documents of the collection with their use_in_search flag; GET documents
# lists only the enabled ones, unless with_disabled=true is asked for
DOCUMENTS_IN_SEARCH = {"b.pdf": True, "a.pdf": True, "old.pdf": False}
EXTRA_COLLECTION_DOCUMENTS = {
    "user_strict": {"strict.pdf": True, "strict-hidden.pdf": False},
    "user_manuals": {"manual.pdf": True},
}
EXTRA_COLLECTION_CATEGORIES = {"user_strict": "strict", "user_manuals": "manuals"}

# Indexing (api/indexing_status).
#
# Collections listed here are indexed by a worker - the upload answers with
# "async": true and a queued job - the other ones index in the request and
# answer with a finished job. A queued job moves one step forward every time
# its status is asked for, which is what a polling client does.
ASYNC_INDEXING_COLLECTIONS = {"user_queue"}
INDEXING_QUEUE_DOCUMENTS = ["queue-1.pdf", "queue-2.pdf", "queue-3.pdf"]
INDEXING_BROKEN_DOCUMENTS = {"queue-2.pdf"}
INDEXING_FINISHED = ("completed", "partial", "failed")

# job id -> job (status, counters and the documents with their own status)
INDEXING_JOBS = {}
# name of a document -> indexing_status of GET documents
DOCUMENT_INDEXING = {}
# collection -> documents created by its indexing requests
INDEXED_DOCUMENTS = {}
_NEXT_JOB_ID = [1]

REQUEST_LOG = []


def _ok(body):
    return {"status": True, "body": body}


def _indexing_document_rows(job):
    return [dict(document) for document in job["documents"]]


def _indexing_payload(job):
    """One job as api/indexing_status answers with it (job_payload of the engine)."""
    processed = (
        job["documents_indexed"] + job["documents_failed"] + job["documents_skipped"]
    )
    total = job["total_documents"]
    return {
        "id": job["id"],
        "kind": job["kind"],
        "status": job["status"],
        "total_documents": total,
        "documents_indexed": job["documents_indexed"],
        "documents_failed": job["documents_failed"],
        "documents_skipped": job["documents_skipped"],
        "documents_pending": max(0, total - processed),
        "documents_processed": processed,
        "current_document": job["current_document"],
        "error_message": job["error_message"],
        "percent": int(round(100.0 * processed / total)) if total else 0,
        "finished": job["status"] in INDEXING_FINISHED,
        "created_on": "2026-10-16T10:00:00+02:00",
        "started_on": "2026-10-16T10:00:01+02:00" if job["steps"] else None,
        "finished_on": (
            "2026-10-16T10:05:00+02:00"
            if job["status"] in INDEXING_FINISHED
            else None
        ),
    }


def _start_indexing_job(collection_name, kind, documents, queued):
    """Registers a new indexing request; ``queued`` = a worker does the work."""
    job_id = _NEXT_JOB_ID[0]
    _NEXT_JOB_ID[0] += 1
    job = {
        "id": job_id,
        "kind": kind,
        "collection_name": collection_name,
        "status": "queued" if queued else "indexing",
        # what is indexed stays unknown until a worker has read the files
        "total_documents": 0 if queued else len(documents),
        "documents_indexed": 0,
        "documents_failed": 0,
        "documents_skipped": 0,
        "current_document": None,
        "error_message": None,
        "steps": 0,
        "documents": [
            {
                "id": 900 + number,
                "name": name,
                "indexing_status": "pending" if queued else "indexed",
            }
            for number, name in enumerate(documents, start=1)
        ],
    }
    if not queued:
        job["status"] = "completed"
        job["documents_indexed"] = len(documents)
    INDEXING_JOBS[job_id] = job
    if queued:
        # only the worker adds documents to the collection here: an indexing
        # inside the request rewrites documents the fake already knows
        created = INDEXED_DOCUMENTS.setdefault(collection_name, {})
        for name in documents:
            created[name] = True
    _remember_indexing_statuses(job)
    return job


def _remember_indexing_statuses(job):
    for document in job["documents"]:
        DOCUMENT_INDEXING[document["name"]] = document["indexing_status"]


def _advance_indexing(job):
    """One step of the queue per status question: queued -> preparing (the
    worker stores the documents of the upload) -> indexing one document at a
    time -> partial, because one document of the queue is broken."""
    if job["status"] in INDEXING_FINISHED or job.get("frozen"):
        # "frozen" jobs stay in the state they were created with, so a client
        # which asks often sees the same running job as the page it came from
        return job
    job["steps"] += 1
    documents = job["documents"]
    if job["steps"] == 1:
        # the worker is reading the files: how many documents it will be is
        # not known until they are stored (mark_job_indexing of the engine)
        job["status"] = "preparing"
        for document in documents:
            document["indexing_status"] = "pending"
    else:
        job["total_documents"] = job["total_documents"] or len(documents)
        total = len(documents)
        done = min(job["steps"] - 1, total)
        job["status"] = "indexing"
        for index, document in enumerate(documents):
            if index < done:
                document["indexing_status"] = (
                    "failed"
                    if document["name"] in INDEXING_BROKEN_DOCUMENTS
                    else "indexed"
                )
            elif index == done and done < total:
                document["indexing_status"] = "indexing"
            else:
                document["indexing_status"] = "pending"
        if done >= total:
            broken = [
                document["name"]
                for document in documents
                if document["indexing_status"] == "failed"
            ]
            job["status"] = "partial" if broken else "completed"
            if broken:
                job["error_message"] = (
                    f"The embedder refused the text of {broken[0]}; "
                    "the other documents are indexed."
                )
    indexed = [d for d in documents if d["indexing_status"] == "indexed"]
    failed = [d for d in documents if d["indexing_status"] == "failed"]
    running = [d for d in documents if d["indexing_status"] == "indexing"]
    job["documents_indexed"] = len(indexed)
    job["documents_failed"] = len(failed)
    job["current_document"] = running[0]["name"] if running else None
    _remember_indexing_statuses(job)
    return job


def _latest_indexing_job(collection_name):
    jobs = [
        job
        for job in INDEXING_JOBS.values()
        if job["collection_name"] == collection_name
    ]
    return max(jobs, key=lambda job: job["id"]) if jobs else None


def _collection_documents(collection_name):
    """GET documents of a collection: the documents it always had plus the ones
    its indexing requests have created."""
    return {
        **DOCUMENTS_IN_SEARCH,
        **EXTRA_COLLECTION_DOCUMENTS.get(collection_name, {}),
        **(INDEXED_DOCUMENTS.get(collection_name) or {}),
    }


# GET document_content: the whole text of one document (the preview of a row
# of the documents tab), in the shape of the engine: the stitched "content" and
# the same text page by page ("pages[]"), with the window of pages the answer
# covers ("from_page", "total_pages", "truncated", "next_page").  A document
# without any page is answered with a single text, an empty one with an empty
# text.
PREVIEW_PAGE_WINDOW = 2
DOCUMENT_CONTENT = {
    "a.pdf": {
        "document_id": 11,
        "relative_path": "/2025/oferty",
        "category": "oferty",
        "use_in_search": True,
        "chunk_type": "clear_texts",
        "chunk_types": ["clear_texts", "raw_text"],
        "pages": [
            {"page": 1, "content": "Oferta — strona 1\n\nOpis procesu ofertowego."},
            {"page": 2, "content": "Oferta — strona 2\n\nZałączniki."},
            {"page": 3, "content": "Oferta — strona 3\n\nPodsumowanie."},
        ],
    },
    # the layout whitespace an indexed PDF leaves behind: the window reads it
    # as text, the .txt download keeps it as the engine has it
    "b.pdf": {
        "content": "Cała  treść   dokumentu   B.\n\n\n    \n\nDrugi   akapit.   "
    },
    "old.pdf": {"content": ""},
}


def _document_content_body(name, query):
    """Body of ``GET document_content`` for one document of the collection.

    The pages of a document are served in a window, as the engine does:
    ``from_page`` where to start, ``max_pages`` how many at most, and
    :data:`PREVIEW_PAGE_WINDOW` by default — the rest of the document is then
    announced with ``truncated`` and ``next_page``.
    """
    entry = dict(DOCUMENT_CONTENT.get(name) or {"content": ""})
    entry.setdefault("document_name", name)
    pages = entry.get("pages")
    if not isinstance(pages, list):
        return entry

    try:
        first = int(query.get("from_page") or 1)
    except ValueError:
        first = 1
    try:
        window = int(query.get("max_pages") or PREVIEW_PAGE_WINDOW)
    except ValueError:
        window = PREVIEW_PAGE_WINDOW
    served = [page for page in pages if int(page.get("page") or 0) >= first][:window]
    left = [
        page
        for page in pages
        if int(page.get("page") or 0) > int(served[-1].get("page") or 0)
    ]
    content = "\n\n".join(page["content"] for page in served)
    entry.update(
        {
            "pages": served,
            "content": content,
            "characters": len(content),
            "chunks": len(served),
            "from_page": first,
            "total_pages": len(pages),
            "truncated": bool(left),
            "next_page": left[0]["page"] if left else None,
        }
    )
    return entry


def _indexing_body(job):
    payload = _indexing_payload(job) if job else None
    return {
        "job": payload,
        "documents": _indexing_document_rows(job) if job else [],
        "pending_documents": payload["documents_pending"] if payload else 0,
    }


# A worker of the queue is still reading the texts of one collection: the job
# never advances, so the collections list always shows its bar and the pages
# of the other collections stay exactly as they were.  The documents of the
# job are not added to the collection - a worker which has not stored them
# yet has nothing to show for them.
FROZEN_INDEXING_JOB = {
    "id": 900,
    "kind": "files",
    "collection_name": "user_live",
    "status": "indexing",
    "total_documents": 30,
    "documents_indexed": 12,
    "documents_failed": 0,
    "documents_skipped": 0,
    "current_document": "nota-13.pdf",
    "error_message": None,
    "steps": 1,
    "frozen": True,
    "documents": [],
}
INDEXING_JOBS[FROZEN_INDEXING_JOB["id"]] = dict(FROZEN_INDEXING_JOB)


class MockHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silence the default logging
        pass

    def _send(self, payload, status=200):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b""
        content_type = self.headers.get("Content-Type", "")
        if content_type.startswith("application/x-www-form-urlencoded"):
            parsed = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
            # Most fields are single-valued; repeated fields (the collection
            # picker checkboxes) are kept as lists for request assertions.
            return {
                k: (values if len(values) > 1 else values[-1])
                for k, values in parsed.items()
            }
        if "application/json" in content_type:
            try:
                parsed_json = json.loads(raw.decode("utf-8"))
                if isinstance(parsed_json, dict):
                    return parsed_json
            except Exception:
                pass
        body = {"_raw": raw, "_content_type": content_type}
        if content_type.startswith("multipart/form-data"):
            try:
                body.update(_multipart_fields(raw, content_type))
            except Exception:
                pass
        return body

    def _route(self):
        parsed = urlparse(self.path)
        body = self._read_body()
        REQUEST_LOG.append(
            {
                "method": self.command,
                "path": parsed.path,
                "query": {k: v[-1] for k, v in parse_qs(parsed.query).items()},
                "auth": self.headers.get("Authorization", ""),
                "body": {
                    k: (f"<{len(v)} bytes>" if k == "_raw" else v)
                    for k, v in body.items()
                },
                "raw_text": (
                    body.get("_raw", b"").decode("utf-8", errors="replace")
                    if isinstance(body.get("_raw", b""), bytes)
                    else ""
                ),
            }
        )
        return parsed.path.rstrip("/"), body

    def do_GET(self):  # noqa: N802
        path, _body = self._route()
        ep = path.split("/")[-1]
        query = REQUEST_LOG[-1]["query"]
        if ep == "search_history":
            name = query.get("collection_name")
            if name == "err_col":
                return self._send({"status": False, "errors": [{"msg": "boom"}]})
            return self._send(
                _ok(
                    {
                        "history": [
                            entry
                            for entry in SEARCH_HISTORY
                            if not name or entry["collection_name"] == name
                        ]
                    }
                )
            )
        if ep == "get_search_history":
            for entry in SEARCH_HISTORY:
                if str(entry["query_response_id"]) == query.get("query_response_id"):
                    return self._send(_ok(entry))
            return self._send(
                {
                    "status": False,
                    "errors": [
                        {"code": "RESPONSE_ACCESS_DENIED", "msg": "Access denied"}
                    ],
                }
            )
        if ep == "collections":
            return self._send(
                _ok({"collections": [_listed_collection(c) for c in COLLECTIONS]})
            )
        if ep == "organisation_users":
            return self._send(
                _ok(
                    {
                        "organisation": "RadLab",
                        "current_user": "user",
                        "users": ORGANISATION_USERS,
                    }
                )
            )
        if ep == "generative_models":
            return self._send(
                _ok({"llama-8b": {"ctx": 4096}, "qwen-7b": {"ctx": 8192}})
            )
        if ep == "embedders":
            return self._send(
                _ok(
                    {
                        "models": ["embedder-a", "embedder-b"],
                        "models_info": EMBEDDERS_INFO,
                    }
                )
            )
        if ep == "rerankers":
            return self._send(
                _ok({"models": ["reranker-a"], "models_info": RERANKERS_INFO})
            )
        if ep == "filter_options":
            return self._send(
                _ok(
                    {
                        "templates": {},
                        "urls": [],
                        "categories": ["a", "b"],
                        "chunking_defaults": CHUNKING_DEFAULTS,
                    }
                )
            )
        if (
            ep in {"categories", "documents"}
            and _collection(query.get("collection_name")) is None
        ):
            return self._send({"status": False, "body": None})
        if ep == "categories":
            categories = ["b", "a", None, "c"]
            extra = EXTRA_COLLECTION_CATEGORIES.get(query.get("collection_name"))
            if extra:
                categories.append(extra)
            return self._send(_ok({"categories": categories}))
        if ep == "indexing_status":
            job = None
            if str(query.get("job_id") or "").isdigit():
                job = INDEXING_JOBS.get(int(query["job_id"]))
                if job is None:
                    return self._send(
                        {
                            "status": False,
                            "errors": [
                                {
                                    "error_code": "000007_DATA",
                                    "message": "This indexing process was not found.",
                                }
                            ],
                        }
                    )
            else:
                name = query.get("collection_name")
                if _collection(name) is None:
                    return self._send(
                        {
                            "status": False,
                            "errors": [
                                {
                                    "error_code": "000002_DATA",
                                    "message": "Collection not found!",
                                }
                            ],
                        }
                    )
                job = _latest_indexing_job(name)
            # every question moves the fake queue one step forward
            if job is not None:
                _advance_indexing(job)
            return self._send(_ok(_indexing_body(job)))
        if ep == "document_content":
            name = query.get("document_name")
            if name not in _collection_documents(query.get("collection_name")):
                return self._send(
                    {
                        "status": False,
                        "errors": [
                            {
                                "error_code": "000021_DATA",
                                "message": "Document not found!",
                            }
                        ],
                    }
                )
            return self._send(_ok(_document_content_body(name, query)))
        if ep == "documents":
            if query.get("with_disabled") == "true":
                return self._send(
                    _ok(
                        {
                            "documents": [
                                {
                                    "id": index,
                                    "name": name,
                                    "use_in_search": used,
                                    # null = indexed before the feature existed
                                    "indexing_status": DOCUMENT_INDEXING.get(name),
                                }
                                for index, (name, used) in enumerate(
                                    _collection_documents(
                                        query.get("collection_name")
                                    ).items(),
                                    start=1,
                                )
                            ]
                        }
                    )
                )
            return self._send(
                _ok(
                    {
                        "documents": [
                            {"name": name}
                            for name, used in _collection_documents(
                                query.get("collection_name")
                            ).items()
                            if used
                        ]
                    }
                )
            )
        if ep == "chats":
            query_col = query.get("collection_name")
            history = []
            for chat_id, chat in sorted(
                MOCK_CHATS.items(), key=lambda x: x[0], reverse=True
            ):
                if query_col and chat.get("collection_name") not in (
                    None,
                    "",
                    query_col,
                ):
                    continue
                history.append(
                    {
                        "chat_id": chat_id,
                        "collection_name": chat.get("collection_name"),
                        "collection_names": chat.get("collection_names")
                        or [name for name in [chat.get("collection_name")] if name],
                        "multi_collection_mode": (
                            (chat.get("search_options") or {}).get(
                                "multi_collection_mode"
                            )
                            if isinstance(chat.get("search_options"), dict)
                            else None
                        ),
                        "title": chat.get("title"),
                        "created_on": chat.get("created_on"),
                        "is_read_only": False,
                        "chat_history": chat["messages"],
                    }
                )
            return self._send(_ok({"history": history}))
        return self._send(_ok({}))

    def do_POST(self):  # noqa: N802
        path, body = self._route()
        ep = path.split("/")[-1]
        if ep == "login":
            if VALID_CREDENTIALS.get(body.get("username")) == body.get("password"):
                return self._send({"token": "test-token-123"})
            return self._send({"detail": "Invalid credentials"}, status=401)
        if ep == "new_collection":
            # Optional "chunking" (JSON string in the form) and strict_chunking
            chunking = body.get("chunking")
            if isinstance(chunking, str):
                chunking = json.loads(chunking)
            if not isinstance(chunking, dict):
                chunking = dict(CHUNKING_DEFAULTS)
            if (
                chunking["max_tokens_in_chunk"]
                > EMBEDDERS_INFO[0]["max_model_length"]
            ):
                return self._send(
                    _chunking_error("CHUNKING_TOO_LONG", body.get("lang"))
                )
            strict = str(body.get("strict_chunking", "false")).lower() == "true"
            return self._send(
                _ok(
                    {
                        "collection_id": 7,
                        "collection_name": clean_collection_name(
                            body.get("collection_name")
                        ),
                        "chunking": chunking,
                        "strict_chunking": strict,
                    }
                )
            )
        if ep == "delete_search_history":
            # the engine reads the list of identifiers (sse_lib sends it), the
            # singular fields are its aliases
            wanted = {
                str(value)
                for key in ("query_response_ids[]", "query_response_id")
                for value in (
                    body.get(key)
                    if isinstance(body.get(key), list)
                    else [body.get(key)]
                )
                if value is not None
            }
            before = len(SEARCH_HISTORY)
            SEARCH_HISTORY[:] = [
                entry
                for entry in SEARCH_HISTORY
                if str(entry.get("query_response_id")) not in wanted
            ]
            if len(SEARCH_HISTORY) == before:
                return self._send(
                    {
                        "status": False,
                        "errors": [{"code": "NOT_FOUND", "msg": "Search not found"}],
                    }
                )
            return self._send(_ok({"deleted": True}))
        if ep == "upload_and_index_files":
            target = _collection(body.get("collection_name"))
            if (
                target is not None
                and _listed_collection(target).get("can_edit") is False
            ):
                return self._send(
                    {
                        "status": False,
                        "errors": [
                            {
                                "error_code": "000008_DATA",
                                "message": "Collection is shared as read-only.",
                            }
                        ],
                    }
                )
            refused = _refused_chunking(
                body.get("collection_name"),
                body.get("indexing_options"),
                body.get("lang"),
            )
            if refused is not None:
                return self._send(refused)
            name = body.get("collection_name")
            # A collection with a queue: the files are only stored here, a
            # worker indexes them and the client follows the job.
            queued = name in ASYNC_INDEXING_COLLECTIONS
            job = _start_indexing_job(
                name,
                "files",
                INDEXING_QUEUE_DOCUMENTS if queued else ["a.pdf", "b.pdf"],
                queued,
            )
            response_body = {
                "documents": job["total_documents"],
                "indexed_chunks": 42,
                "indexing_job": _indexing_payload(job),
            }
            if queued:
                response_body["async"] = True
                response_body.pop("indexed_chunks")
            return self._send(_ok(response_body))
        if ep == "search_with_options":
            if body.get("collection_name") == "err_col":
                return self._send(
                    {
                        "status": False,
                        "errors": [
                            {
                                "code": "COLLECTION_NOT_FOUND",
                                "msg": "Collection not found!",
                                "required_params": ["collection_name"],
                            }
                        ],
                    }
                )
            raw_names = body.get("collection_names")
            try:
                names = (
                    json.loads(raw_names)
                    if isinstance(raw_names, str)
                    else list(raw_names or [])
                )
            except (TypeError, ValueError):
                names = []
            names = [name for name in names if name in MULTI_COLLECTION_FIXTURE]
            if len(names) > 1:
                options = {}
                try:
                    options = json.loads(body.get("options") or "{}")
                except (TypeError, ValueError):
                    pass
                try:
                    limit = max(1, int(options.get("max_results") or 3))
                except (TypeError, ValueError):
                    limit = 3
                # the mode is a field of the request; the options carry it too
                mode = (
                    body.get("multi_collection_mode")
                    or options.get("multi_collection_mode")
                    or "global_limit"
                )
                MULTI_COLLECTION_CONTEXT.update(
                    {"collections": names, "mode": mode, "limit": limit}
                )
                return self._send(
                    _ok(_multi_collection_response(names, mode=mode, limit=limit))
                )
            MULTI_COLLECTION_CONTEXT.clear()
            return self._send(_ok(SEARCH_RESPONSE))
        if ep == "generative_answer":
            if MULTI_COLLECTION_CONTEXT:
                return self._send(
                    _ok(
                        {
                            "response_id": 99,
                            **_multi_collection_answer(
                                MULTI_COLLECTION_CONTEXT["collections"],
                                MULTI_COLLECTION_CONTEXT["mode"],
                            ),
                        }
                    )
                )
            return self._send(
                _ok(
                    {
                        "response_id": 99,
                        "answer": GENEATIVE_ANSWER,
                        "generation_time": 2.5,
                    }
                )
            )
        if ep == "rate_generative_answer":
            return self._send(_ok({"rated": True}))
        if ep == "delete_collection":
            return self._send(
                _ok(
                    {
                        "deleted": {"documents": 2, "pages": 10, "texts": 42},
                        "dropped_collection": True,
                    }
                )
            )
        if ep == "delete_documents":
            return self._send(
                _ok(
                    {
                        "deleted": {"documents": 1, "pages": 5, "texts": 20},
                        "deleted_vectors": 20,
                        "not_found": [],
                    }
                )
            )
        if ep == "delete_texts":
            return self._send(
                _ok(
                    {
                        "deleted": {"texts": 2},
                        "deleted_vectors": 2,
                        "not_found": [],
                    }
                )
            )
        if ep == "set_collection_options":
            return self._send(_save_collection_options(body))
        if ep == "set_collection_sharing":
            return self._send(_save_collection_sharing(body))
        if ep == "update_collection":
            return self._send(_update_collection(body))
        if ep == "set_documents_use_in_search":
            names = body.get("documents[]") or []
            found = [name for name in names if name in DOCUMENTS_IN_SEARCH]
            if not found:
                return self._send(
                    {
                        "status": False,
                        "errors": [
                            {
                                "code": "DOCUMENT_NOT_FOUND",
                                "msg": "Document not found",
                            }
                        ],
                    }
                )
            for name in found:
                DOCUMENTS_IN_SEARCH[name] = bool(body.get("use_in_search"))
            return self._send(
                _ok(
                    {
                        "updated_documents": len(found),
                        "use_in_search": bool(body.get("use_in_search")),
                        "not_found": [n for n in names if n not in found],
                    }
                )
            )
        if ep == "add_and_index_texts":
            target = _collection(body.get("collection_name"))
            if (
                target is not None
                and _listed_collection(target).get("can_edit") is False
            ):
                return self._send(
                    {
                        "status": False,
                        "errors": [
                            {
                                "error_code": "000008_DATA",
                                "message": "Collection is shared as read-only.",
                            }
                        ],
                    }
                )
            refused = _refused_chunking(
                body.get("collection_name"),
                body.get("indexing_options"),
                body.get("lang"),
            )
            if refused is not None:
                return self._send(refused)
            name = body.get("collection_name")
            queued = name in ASYNC_INDEXING_COLLECTIONS
            texts = [
                item
                for item in body.get("texts[]") or [{}]
                if isinstance(item, dict)
            ]
            names = [str(item.get("filepath") or "document.txt") for item in texts]
            job = _start_indexing_job(name, "texts", names, queued)
            response_body = {
                "indexed_documents": job["total_documents"],
                "indexed_chunks": 3,
                "indexing_job": _indexing_payload(job),
            }
            if queued:
                response_body["async"] = True
                response_body.pop("indexed_chunks")
            return self._send(_ok(response_body))
        if ep == "new_chat":
            chat_id = max(MOCK_CHATS.keys(), default=0) + 1
            col = body.get("collection_name", "user_col")
            names = body.get("collection_names") or [col]
            if not isinstance(names, list):
                names = [str(names)]
            names = list(dict.fromkeys(str(name) for name in names if str(name)))
            col = names[0] if names else col
            MOCK_CHATS[chat_id] = {
                "id": chat_id,
                "collection_name": col,
                "collection_names": names,
                "title": "",
                "created_on": "2026-11-08T19:00:00Z",
                "options": body.get("options", {}),
                "search_options": body.get("search_options", {}),
                "messages": [],
            }
            return self._send(_ok({"chat": {"id": chat_id}}))
        if ep == "add_user_message":
            chat_id = int(body.get("chat_id", 1))
            if chat_id not in MOCK_CHATS:
                col = body.get("collection_name", "user_col")
                names = body.get("collection_names") or [col]
                if not isinstance(names, list):
                    names = [str(names)]
                names = list(dict.fromkeys(str(name) for name in names if str(name)))
                col = names[0] if names else col
                MOCK_CHATS[chat_id] = {
                    "id": chat_id,
                    "collection_name": col,
                    "collection_names": names,
                    "title": "",
                    "created_on": "2026-11-08T19:00:00Z",
                    "options": body.get("options", {}),
                    "search_options": body.get("search_options", {}),
                    "messages": [],
                }
            chat = MOCK_CHATS[chat_id]
            names = body.get("collection_names") or chat.get("collection_names")
            if not names:
                names = [body.get("collection_name") or chat.get("collection_name")]
            if not isinstance(names, list):
                names = [str(names)]
            names = list(dict.fromkeys(str(name) for name in names if str(name)))
            chat["collection_names"] = names
            chat["collection_name"] = (
                names[0] if names else chat.get("collection_name")
            )
            if isinstance(chat.get("search_options"), dict):
                chat["search_options"] = dict(
                    chat["search_options"], collection_names=names
                )
            question = body.get("user_message", "")
            if not chat["title"]:
                chat["title"] = question[:80]
            user_msg = {
                "id": len(chat["messages"]) + 1,
                "role": "user",
                "text": question,
                "date_time": "2026-11-08T19:00:00Z",
            }
            chat["messages"].append(user_msg)

            answer_id = 200 + len(chat["messages"])
            if len(names) > 1:
                answer_text = (
                    f"Odpowiedź na pytanie: {question} na podstawie [1][2]."
                )
                msg_state = {
                    "rag_message_state": {
                        "sse_answer": {
                            "id": answer_id,
                            "generation_time": "00:00:01.25",
                        },
                        "sse_response": {
                            "detailed_results_json": {
                                "1": {
                                    "n": 1,
                                    "document_name": "[Moje dokumenty] doc-a.pdf",
                                    "original_document_name": "doc-a.pdf",
                                    "collection_name": "user_col",
                                    "collection_display_name": "Moje dokumenty",
                                    "page_number": 2,
                                    "text_number": 4,
                                    "text_str": "Fragment dokumentu z kolekcji Moje dokumenty",
                                    "score": 0.95,
                                },
                                "2": {
                                    "n": 2,
                                    "document_name": "[Sztywny podział] doc-c.pdf",
                                    "original_document_name": "doc-c.pdf",
                                    "collection_name": "user_strict",
                                    "collection_display_name": "Sztywny podział",
                                    "page_number": 3,
                                    "text_number": 7,
                                    "text_str": "Fragment dokumentu z kolekcji Sztywny podział",
                                    "score": 0.82,
                                },
                            }
                        },
                    }
                }
            else:
                answer_text = (
                    f"Odpowiedź na pytanie: {question} na podstawie [doc-a.pdf]."
                )
                msg_state = {
                    "rag_message_state": {
                        "sse_answer": {
                            "id": answer_id,
                            "generation_time": "00:00:01.25",
                        },
                        "sse_response": {
                            "detailed_results_json": {
                                "1": {
                                    "document_name": "doc-a.pdf",
                                    "page_number": 2,
                                    "text_number": 4,
                                    "text_str": "Fragment dokumentu ofertowego",
                                    "score": 0.95,
                                },
                                "2": {
                                    "document_name": "doc-a.pdf",
                                    "page_number": 5,
                                    "text_number": 11,
                                    "text_str": "Drugi fragment dokumentu ofertowego o akceptacji",
                                    "score": 0.82,
                                },
                            }
                        },
                    }
                }
            user_msg["state"] = msg_state
            asst_msg = {
                "id": answer_id,
                "role": "assistant",
                "text": answer_text,
                "date_time": "2026-11-08T19:00:03Z",
                "prev_message": user_msg["id"],
                "generation_time": "00:00:01.25",
                "state": msg_state,
            }
            chat["messages"].append(asst_msg)

            rag_response = {
                "generated_assistant_message": answer_text,
                "generation_time": 1.25,
                "history": chat["messages"],
                "last_state": [msg_state],
            }
            return self._send(_ok(rag_response))
        if ep == "delete_chat":
            ids = list(body.get("chat_ids[]") or [])
            if body.get("chat_id") is not None:
                ids.append(body.get("chat_id"))
            deleted_chats = 0
            not_found = []
            for cid in ids:
                try:
                    cid_int = int(cid)
                except (TypeError, ValueError):
                    continue
                if MOCK_CHATS.pop(cid_int, None) is not None:
                    deleted_chats += 1
                else:
                    not_found.append(cid_int)
            return self._send(
                _ok(
                    {
                        "deleted": {
                            "chats": deleted_chats,
                            "messages": deleted_chats * 2,
                            "message_states": deleted_chats,
                            "rag_states": deleted_chats,
                            "content_supervisor_states": 0,
                        },
                        "not_found": {"chat_ids": not_found},
                    }
                )
            )
        return self._send(_ok({}))


def start_mock_backend(port: int = 0):
    server = HTTPServer(("127.0.0.1", port), MockHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


if __name__ == "__main__":
    started = start_mock_backend(8271)
    print(
        f"Mock SSE backend listening on http://127.0.0.1:{started.server_address[1]}"
    )
    threading.Event().wait()
