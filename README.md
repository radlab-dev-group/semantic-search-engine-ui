# Semantic Search Engine UI

This repository provides a modern web interface for the
**[semantic‑search‑engine](https://github.com/radlab-dev-group/semantic-search-engine)**,
built with **FastAPI** and **Jinja2** templates.

It provides data preparation, collection and document management, semantic vector search,
hybrid search, generative question answering (RAG) with user rating, and search history.

## Getting Started

### Installation and Launch

```bash
cd ui_admin
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
bash run.sh                     # launches on http://localhost:8123
```

Alternatively, you can launch the application directly with Uvicorn:

```bash
cd ui_admin
uvicorn server:app --host 0.0.0.0 --port 8123
```

### Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `UI_HOST` | `0.0.0.0` | Uvicorn host / listen address |
| `UI_PORT` | `8123` | Uvicorn port (`ui_lite` uses `8124`) |
| `UI_CONFIG_PATH` | `configs/ui-configuration.json` | Path to API backend configuration file |
| `UI_SECRET_KEY` | `change-me-in-production` | Secret key used to sign session cookies |
| `UI_MAX_UPLOAD_SIZE_MB` | `6000` | Maximum size per uploaded file (in MB) |
| `UI_MAX_UPLOAD_FILES` | `500` | Maximum number of files per upload, excluding the metadata file in admin UI |
| `UI_MAX_METADATA_FILE_BYTES` | `10485760` | Maximum size of the optional metadata JSON file (admin UI only; the engine also enforces its own limit) |
| `UI_DEFAULT_LANGUAGE` | `en` | Fallback interface language (`en` or `pl`) |

### Backend Configuration

Backend endpoint URLs and hosts are configured in `configs/ui-configuration.json` (or the path set via `UI_CONFIG_PATH`).
Endpoints added later (`api/indexing_status`, `api/search_history`, …) fall back
to their default path when the configuration file does not list them, so an old
file keeps working.

## Key Features

- **Knowledge Base Management**:
  - Create, view, and delete collections. The code name of the form is not the name the collection is stored under: the engine names its Milvus collection with it and a Milvus collection name is an identifier, so `core/naming.py` composes `<username>_<code name>` and cleans both halves (lower case, `ą` -> `a`, `ł` -> `l`, a run of unknown characters becomes one underscore, no leading digit, 255 characters at most, the length going to the descriptive half first); the form previews the name while it is typed (`app/static/js/collection_name.js`, the same rule, compared against Python by the smoke test) and the summary of a new collection says when the name had to be cleaned. A new collection may declare its chunking (`max_tokens_in_chunk`, `number_of_overlap_tokens`, prefilled with the engine `chunking_defaults`) and `strict_chunking`; the chunk size is capped by `max_model_length` of the chosen embedder (`models_info`). Collection cards show the counters of the engine (`document_count` and `active_document_count`, in a line of their own under the date: “128 documents · 120 active”, nothing when an older engine sends neither) and the declared chunking with a `strict` badge, and a search box above them filters the cards by name (display and technical name, client side) with a `{n} of {total}` counter and a "nothing found" note. Six cards are shown at a time (`COLLECTIONS_PER_PAGE` in `app.js`) and arrows under the list step through the rest — the pager appears only when there is more than one page, counts the filtered cards, steps through them without moving the scroll position, and every card stays in the HTML so the list is complete without JavaScript. A collection whose newest indexing job is still running carries a moving “Indexing…” bar under the card (`GET api/indexing_status`); `app.js` (`initCollectionIndexing`) asks for the jobs every `INDEXING_POLL_INTERVAL_MS`, pauses while the tab is hidden and reloads the list once, only when an answer differs from the one the cards were rendered with. The details of the job stay on the documents page.
  - Manage documents, toggle document visibility in search, and inspect/delete text chunks.
  - **The details of a collection**: the *Name and description* card at the top of the
    documents sidebar edits the display name and the description (`POST
    api/update_collection`, the owner only), while the technical name stands next to
    them read-only — it names the collection in Milvus as well, so renaming it would
    mean recreating every vector. The form sends only the texts it carried (an empty
    description clears it, a display name may not be empty), the ceilings of the engine
    (200 and 4000 characters, `MAX_COLLECTION_*_LENGTH`) are checked before the call as
    well as in the fields, and `app.js` (`initCollectionDetails`) saves the form as
    JSON, so the documents stay where they are; without JavaScript the same route
    answers with the whole page.
  - Upload multiple file formats (`.pdf`, `.docx`, `.txt`, `.html`, `.md`, `.zip`) or paste raw text, split with the settings of the collection or with custom chunking; the engine errors `CHUNKING_TOO_LONG` (`000005_DATA`) and `CHUNKING_MISMATCH` (`000006_DATA`) are shown inline on the form. The file form has a checkbox **Delete the file from the disk once indexed** (on by default), the `delete_files_after_indexing` option of the engine: the file of an uploaded document disappears from the disk of the engine once its embeddings are stored, while a document which fails indexing keeps the file a retry needs. The form of the pasted texts has no such switch — those texts were never files on that disk.
  - The admin file form can attach one UTF-8 JSON metadata file in `file_metadata_file` when the engine supports it. The engine requires exactly one entry per non-ZIP file and does not index the JSON file itself.
  - **Indexing progress** (`GET api/indexing_status`): a panel shows how many documents are indexed, which one the worker is embedding, how many are still waiting and which ones failed; document rows carry a status badge. Indexing runs inside the request or in a Celery + RabbitMQ queue on the engine side (`ENV_USE_CELERY=1`) — the panel looks the same, it just moves on its own.
- **Semantic & Hybrid Search**:
  - Vector similarity search with cosine similarity scoring.
  - Hybrid search (RRF) combining vector search and full-text keyword retrieval.
  - Result reranking with dedicated reranker models.
  - Generative QA: asynchronous answer generation based on retrieved passages, with multi-star rating and user feedback.
  - **Settings saved on a collection**: the *Save in collection* button of the parameters
    panel stores the panel as the settings of the chosen collection (`POST
    api/set_collection_options` of the engine): number of results, hybrid search, reranking,
    the similarity cutoff, the answer model with its sampling parameters and - for one
    collection - its category and document filters. Choosing another collection loads its
    saved settings (the defaults for what it did not save); several collections show their
    merge, in which the larger value wins (the smaller similarity cutoff), while every
    collection keeps its own filters. A bar above the panel tells whose settings are shown and
    whether they were changed since; saving in several collections asks for a confirmation,
    and only the owner of a collection can change its settings. An engine without collection
    settings keeps the previous panel.
  - **Category and document filters** in Search and Chat list options from all selected
    collections. Identical names are listed once and match across the selected collections;
    these filters do not overwrite the collections' saved filters when saving in bulk.
  - Search history per collection with pre-filled filters and parameters; every entry
    shows when the search was made (`created_on` of the engine, `YYYY-MM-DD HH:MM`;
    an engine without the field shows no date).
- **Modern UI & UX**:
  - Lightweight, responsive design without external CDN dependencies (works fully offline).
  - Dark / Light / Auto theme support.
  - Bilingual interface (Polish and English) with runtime locale switching (`EN | PL`).
  - OpenAPI documentation available at `/docs` and health check at `/healthz`.

## Testing

Smoke tests run against a local mock backend (`tests/mock_sse_backend.py`) and validate all views, authentication, search flows, and localization:

```bash
cd ui_admin
.venv/bin/pip install httpx
.venv/bin/python tests/smoke_test.py
```

For more details on application architecture, endpoints, and components, see [`ui_admin/README.md`](ui_admin/README.md).

What is worth doing next in the repository — the clients of the engine going
through `sse_lib` of the engine first — is listed in [`ROADMAP.md`](ROADMAP.md).
