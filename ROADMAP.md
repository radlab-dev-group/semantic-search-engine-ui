# Planned changes

What is worth doing next in this repository, in the order the work is worth
doing it: the first item is the one worth the most, the rest are smaller. No
dates — the point is that the reason for a change stands next to the code it
changes, and not only in a conversation.

## 1. One client of the engine: `sse_lib` in `ui_admin` and `ui_lite`

**The most valuable item on this list.**

`semantic-search-engine/sse_lib` is a pip-installable, typed and tested client
of exactly the REST API both UIs call: 3.6k lines (`client.py` 1652,
`models.py` 840, `options.py` 474, `transport.py` 308, `endpoints.py` 129,
`exceptions.py` 119, `__init__.py` 129), 233 tests, `requests` as its only
dependency, a `py.typed`. It knows the `{status, body}` envelope, both error
channels (HTTP statuses and `{"status": false, "errors": [...]}`), the `lang`
parameter, the token, the retries of idempotent calls, and it answers with
dataclasses: `Collection`, `DocumentRef`, `IndexingStatus`, `Answer`, `Chat`,
`SearchOptions`, `GenerativeOptions`, `CollectionSharing` and the rest.

Both UIs reimplement it:

| code | transport | the API contract | what comes back |
|---|---|---|---|
| `sse_lib` | `requests`, retries, envelope, `lang` | 50 endpoint methods | dataclasses |
| `ui_admin/core/api.py` (904 lines) | `requests` (`BaseApiInterface`), envelope, `lang` per call | 30 endpoint methods | `dict` |
| `ui_lite/app/core/api_client.py` (135) + `routes/ui_api.py` (627) | `httpx` async, envelope, `ApiError` kinds | payloads built at the call sites | `dict` |

Three implementations of one contract. Every endpoint the engine gains has to
be written three times. The two releases which are out are the example: 0.1.9
added `set_collection_sharing`, `organisation_users` and the per-file
metadata of an upload, 0.1.10 `update_collection`; the two sharing
endpoints landed in `sse_lib` alone, `update_collection` and the metadata in
`ui_admin` and in `sse_lib`, and `ui_lite` has none of them — the cost of
three implementations: which endpoints a UI knows depends on which of them
someone got to. It shows in the error handling alone: `sharing_error_info`,
`is_read_only_error`, `chunking_error`, `collection_details_error` and
`ui_lite`'s `_first_error` all dig the same `errors[]` list out of a dict, and
the same key (`error_code`) is read out of it six times in `server.py` and
once in `ui_lite`.

### What `sse_lib` already covers

Nothing is missing for either UI:

| `ui_admin/core/api.py` | `sse_lib` |
|---|---|
| `login` | `login` |
| `new_collection` | `create_collection` (with `chunking`, `strict_chunking`) |
| `update_collection` | `update_collection` |
| `upload_files` | `upload_files` (with `file_metadata_file`) |
| `add_and_index_texts` | `index_documents` |
| `list_user_collections` | `list_collections`, `get_collection`, `collection_exists` |
| `list_categories_from_collection` | `list_categories` |
| `list_documents_from_collection` | `list_documents`, `list_document_details` |
| `document_content` | `document_content` (pages) |
| `filter_options` | `list_filter_options` |
| `embedders` / `rerankers` | `list_embedders` / `list_rerankers`, `embedders_info` / `rerankers_info` |
| `list_generative_models` | `list_generative_models` |
| `search_answer_with_options` | `search`, `generative_answer_with_citations` |
| `generative_answer_from_results` | `generate_answer` |
| `set_rating_for_generative_answer` | `rate_answer` |
| `search_history`, `get_search_history`, `delete_search_history` | `list_search_history`, `get_search_history`, `delete_search_history` |
| `delete_collection`, `delete_documents`, `delete_texts` | `delete_collection`, `delete_documents`, `delete_texts` |
| `set_documents_use_in_search` | `set_documents_use_in_search`, `activate_documents`, `deactivate_documents` |
| `set_collection_options` | `set_collection_options` |
| `list_organisation_users`, `set_collection_sharing` | `list_organisation_users`, `set_collection_sharing` |
| `indexing_status` | `indexing_status` |
| `new_chat`, `add_user_message`, `list_chats`, `delete_chat` | `new_chat`, `send_chat_message`, `list_chats`, `delete_chat`, `save_chat`, `get_chat_by_hash` |

and `ui_lite`'s SSO mode maps onto `login_url`, `login_with_code`,
`refresh_access_token` and `logout`, which no UI has today. What else comes
for free: `list_question_templates`, `rewrite_query`, `rate_knowledge`,
`document_preview`, `health` / `is_healthy`, the retries of idempotent calls.

### Steps

1. **The dependency.** `pip install ../semantic-search-engine/sse_lib` (`-e`
   for development, or the wheel in `sse_lib/dist`), a line in the
   `requirements.txt` of both apps. The library needs nothing but `requests`,
   which `ui_admin` already carries; `ui_lite` would need it as well unless the
   async transport below is chosen.
2. **`ui_admin` first — it is the easy one.** Its routes are synchronous, so a
   `requests`-based client runs in FastAPI's threadpool exactly as today.
   `core/api.py` shrinks to what `sse_lib` does not carry: the reading of
   `configs/ui-configuration.json` and the composition of a client
   (`SSEClient(host, api_prefix="api", language=…, token=…)`).
   `collection_row`, `collection_sharing`, `collection_profiles`,
   `collection_chunking`, `collection_models` and `document_row` stop being
   dict-massaging and become a mapping of `Collection` / `DocumentRef` onto the
   template context; the error helpers read `SSEAPIError.errors` and
   `.error_names` instead of a dict.
3. **`ui_lite` second — the one decision the item needs.** `sse_lib` is
   synchronous, `ui_lite` is `httpx` + `async`. Either run the client in a
   worker thread (`anyio.to_thread.run_sync`, a client per token,
   `Transport.set_token`) and keep everything UI-side, or give `sse_lib` an
   `AsyncTransport` — an `httpx` twin of `Transport` with the same errors — in
   the engine, so both UIs share one library and one contract. The second is
   the better shape, the first the smaller change.
4. **Endpoint names.** Both apps let an administrator point an endpoint
   somewhere else through the `ep` section of their
   `configs/ui-configuration.json` (`settings.ep()` in `ui_lite`). `sse_lib`
   builds its URLs from the constants of `endpoints.py`, so either the UIs
   accept the standard `api/<name>` paths — which every shipped configuration
   uses, the `ep` sections only repeat them — or `sse_lib` gains an endpoint
   override, a small addition next to `Transport.url_for`.
5. **Language and token.** `SSEClient` takes `language` once and sends `lang`
   with every call, so a UI which switches the interface language per request
   sets `client.language` (or builds the client per request). The token stays
   where the UI keeps it today (the session and the state store) and goes in as
   `token=` / `set_token()`.
6. **The tests are the safety net.** `ui_admin/tests/mock_sse_backend.py`
   answers the shapes of the real engine and `tests/smoke_test.py` walks 312
   checks through it, so a swapped client either keeps them green or is caught;
   `ui_lite` has `tests/test_contract.py` against its own mock backend, and
   `sse_lib` covers the client itself with its fake session.

### What disappears

Most of `core/api.py` (904 lines) in `ui_admin`, the envelope and the error
mapping of `api_client.py` in `ui_lite`, the hand-built payloads of
`routes/ui_api.py` and the dict-massaging half of `server.py`. What stays is
what only a UI knows: the templates, the i18n, the session, the naming of a
collection (`core/naming.py`, which the engine mirrors) and the mapping of a
model onto a card.

### Order of work

`ui_admin` on one branch, client call by client call, the smoke test green at
every step; `ui_lite` on another, with the async decision first.

## 2. Smaller items

- **A way from a collection card to its details.** The foot of a card links to
  `#collection-sharing` on the documents page; `#collection-details` (the card
  added with `update_collection`) has no link yet.
- **Editing what can only be chosen at creation.** The embedder, the reranker,
  the index type and the chunking of a collection are set once, in the
  new-collection form. The interesting half is the chunking: a collection whose
  documents are already indexed would have to say whether the new settings
  apply to the next upload only (which is what the engine could do) or force a
  re-index.
- **The sharing card is not documented.** `ui_admin/README.md` describes the
  documents page, the new form and the details card, but not
  `set_collection_sharing` / `organisation_users` (the endpoints exist since
  0.1.9 and the smoke test covers them).
- **Housekeeping.** `black --check` is not clean in either repository, and
  none of it is new: 9 files in the engine (`sse_models/denoising.py`,
  `sse_api/chat/api.py`, `engine/core/multi_collection.py`,
  `engine/controllers/search/query.py` and five test files) and 3 here
  (`ui_admin/core/answers.py`, `tests/browser_collection_settings.py` and two
  hunks of `tests/smoke_test.py`, both inside `check_collection_naming`).
  `pytest -q` of the engine answers 16 failed / 1098 passed on a clean `main`
  too — four of them in `src/sse_api/data/tests/test_knowledge_quality.py`
  (`NOT NULL constraint failed: data_document.added_by_id`) and the rest from
  the checkout (`_cffi_backend` missing under the system `cryptography`, a
  `pydantic` of `~/.local` shadowing the models of the engine, real config
  files sitting in `configs/`); `mypy --strict` (the `mypy.ini` of this
  repository) reports 426 errors in `core/` and `server.py` — 277 in
  `server.py`, 87 in `core/api.py` — and is clean for `core/naming.py` and
  `core/constants.py` only.
- **A version which is written down twice.** The engine keeps its release
  version in `.version` (0.1.10) and its client version in
  `sse_lib/src/sse_lib/__init__.py`, while the root `pyproject.toml` of the
  engine still declares `version = "0.1.0"` — a line which has not moved
  since the first release. Whichever of the three a deployment reads has to
  be the one which is right.
- **A note about the checkout.** The working tree may live on a CIFS mount
  which reports every file as `0664`; with `core.fileMode` left on, a commit
  made there drops the executable bit of the `run.sh` scripts. `git config
  core.fileMode false` in the checkout keeps the modes of `main` intact.
