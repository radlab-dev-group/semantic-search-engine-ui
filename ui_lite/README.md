# Employee RAG chat – frontend for `semantic-search-engine`

A minimalist web interface where an employee asks questions of one or more company knowledge collections
and gets an answer with footnotes pointing to the document page.
It uses the existing RadLab [`semantic-search-engine`](https://github.com/radlab-dev-group/semantic-search-engine)
API. Multi-collection chat requires an engine version supporting `collection_names` and `multi_collection_mode`
in `new_chat` and `add_user_message`, like the admin UI. No backend or database changes are needed on that version.
Older engines can still be used for single-collection chat.

Version 0.1.0 · role: employee (no collection management) · web on a computer only · PL/EN · light and dark mode.

## What it does

- Local login or a company account (Keycloak/OAuth through the backend).
- A searchable collection picker with checkboxes, "Select visible", and "Clear selection". The last applied selection is remembered in the browser.
- A Documents panel grouped by collection, with search and checkboxes for individual documents, groups and the entire list.
- Chat with follow-up questions; a waiting counter and "Stop".
- Answer format: Brief / Bullet points / Detailed / Table, with "Show as:".
- [n] footnotes linked to the engine's source pages, sources grouped by collection and document, and a coverage line. Older filename-style citations remain approximate.
- Document text preview from the footnote page, with the quoted fragment highlighted and the following pages.
- 👍/👎 rating with a comment, "Copy", "Copy with sources".
- Conversation history and resuming a conversation.
- Explicit messages: no sources in the documents, time exceeded, no access, expired session, service unavailable.

## Quick start

```bash
cp configs/ui-configuration.example.json configs/ui-configuration.json   # and fill it in
python3 -m venv .venv
.venv/bin/pip install ../semantic-search-engine/sse_lib   # the engine's REST client
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/uvicorn app.main:app --port 8000
.venv/bin/pytest -q
```

### With the mock backend (no RadLab needed)

```bash
.venv/bin/uvicorn tests.mock_backend.server:app --port 8271 &
SSE_API_HOST=http://localhost:8271 SESSION_SECRET=dev .venv/bin/uvicorn app.main:app --port 8000
```

Open http://localhost:8000 and log in with any username and the password `demo`.
A question containing "licence" shows an answer without sources.

### Optional browser tests

```bash
.venv/bin/pip install playwright
.venv/bin/python -m playwright install chromium
.venv/bin/python -m pytest -q tests/browser_multi_collection.py
```

The tests start Lite with the mock backend in-process; no running services are needed.

## Configuration

The file `configs/ui-configuration.json` (the path can be changed with `UI_CONFIG`). The format of the `api_hosts`
section is compatible with the current RadLab UI `ui-configuration.json`. Example: [configs/ui-configuration.example.json](configs/ui-configuration.example.json).

| Section / variable | What it sets |
|---|---|
| `api_hosts.semantic_search_engine.host` / `SSE_API_HOST` | the backend address |
| `…prefix` / `SSE_API_PREFIX` | the API prefix (`api` or `api/v1`) |
| `…ep` | endpoint names, in case a deployment renames them |
| `auth.mode` / `AUTH_MODE` | `local` (a form) or `sso` (SSO button only); `auth.sso_button` adds an SSO button in `local` mode |
| `SESSION_SECRET` | **required in production** – the session cookie signing key |
| `SESSION_HTTPS_ONLY` | `true` behind HTTPS |
| `defaults.options` | generation options sent with every `new_chat` and `add_user_message`; empty `generative_model` = the first from `GET generative_models` |
| `defaults.search_options` | search options (result count, hybrid, reranking, similarity threshold) |
| `defaults.document_preview_pages` | how many pages the document preview fetches at once |
| `citation_instruction` | the single-collection model instruction (by default, filenames for approximate footnotes). Multi-collection chat asks for numbered citations. |
| `formats[]` | answer formats: PL/EN labels, `system_prompt`, `max_new_tokens`; `default_format` |
| `features.chat_sections` | sections in the history – keep `false` until CR-16 and CR-05 |
| `timeouts` | GET 30 s, `add_user_message` 150 s |
| `ui.history_limit` | how many conversations to show before "Show more" |

**SSO.** The button calls `POST login_url` and redirects to Keycloak. The return address that must be set
in the Keycloak client/backend: `https://<frontend-address>/login/callback`. The frontend exchanges `code` and `state`
for a token through `POST login` and refreshes it through `POST refresh_token` after a 401 response.

## How it works

The browser only talks to the frontend server (`/ui-api/*`). The server calls the backend with the session token,
so the backend does not need CORS and the token does not reach the JavaScript code (an `HttpOnly`, signed cookie).

### The engine through `sse_lib`

The calls live in `core/api_client.py`, which composes **`sse_lib`** — the client of the engine's REST API that
lives next to the engine (`../semantic-search-engine/sse_lib`) and that `ui_admin` uses as well. The
`{status, body}` envelope, the two channels of a refusal, `lang`, the token and the payload of every endpoint are
the library's, and it answers with models (`Collection`, `DocumentRef`, `ChatReply`) instead of dictionaries.
What is left in the UI is what only it knows: which token and language a call needs, how long it may take, and
which message of a refusal the interface shows. `sse_lib` sends with `requests`, so every call runs in a worker
thread and one client is kept per token, language and timeout.

### Endpoint map

| UI element | Frontend route | Backend endpoint |
|---|---|---|
| Local login | `POST /login` | `POST login` (`username`, `password`) |
| SSO login | `GET /login/sso`, `GET /login/callback` | `POST login_url`, `POST login` (`code`, `state`, `session_state`), `POST refresh_token` |
| Knowledge bases | `GET /ui-api/collections` | `GET collections` |
| Documents | `GET /ui-api/documents` | `GET documents` (`collection_name`) |
| Question | `POST /ui-api/ask` | `POST new_chat` (first question only), `POST add_user_message` (every question) |
| Generative model | (from `ask`) | `GET generative_models` (once, if `generative_model` is empty in the configuration) |
| Footnotes and sources | (from `ask` and chat detail) | `citations`, or `last_state[0].rag_message_state.sse_response.detailed_results_json` for legacy answers |
| Document preview | `GET /ui-api/document` | `GET document_content` (source `collection_name`, `document_id` or name, `from_page`, `max_pages`) |
| Rating | `POST /ui-api/rate` | `POST rate_generative_answer` (`answer_response_id` = `sse_answer.id`, `rate_value` 0/1, `rate_value_max` 1) |
| History | `GET /ui-api/chats`, `GET /ui-api/chats/{id}` | `GET chats` |
| The "service unavailable" banner | `GET /ui-api/health` | `GET healthz` |
| Copy, copy with sources, theme, language | – | frontend only (`lang` is sent with every call) |

### Multi-collection scope

Use the collections button under the question field, select one or more collections, and click **Apply**.
With several collections, **Shared across collections** (`global_limit`) caps the combined results at `max_results`,
while **Separate for each collection** (`per_collection`) gives that limit to each collection.
Changing the set or mode of an active chat starts a new chat after confirmation, without changing its history.

Lite sends the complete `collection_names` and mode to `new_chat` and uses the same set on follow-ups unless a
collection has no checked documents for that question. The single-collection `collection` / `documents` request
remains supported. In multi-collection requests, `documents_by_collection` maps collection names to document
names. A missing entry adds no filter, `null` clears a previous checkbox filter (using configured defaults or the
engine's empty document filter), and `[]` skips that collection for the question without removing it from the saved chat.
Lite passes nonempty document filters as `search_options.collection_search_options` on the engine endpoints.

Lite restores the saved collections and mode from `GET chats`. Document selections come from the session cache
or the last query's state when the engine includes it in history.

### Citations

Numbered citations use the engine's original numbering and source pages, including where several chunks were
combined. Each source opens from its own collection, using the document ID when available; identical filenames
in different collections do not share a source group. When the answer cites filenames instead, Lite matches them
against `detailed_results_json` and uses the highest-scoring fragment of an unambiguous document. Those footnotes
have a dashed border and an approximate-page note.

## Structure

```
app/
  main.py               – the FastAPI application
  core/config.py        – configuration (JSON + environment variables)
  core/api_client.py    – the engine through `sse_lib`, awaited
  core/answers.py       – footnotes, source grouping, Markdown
  core/session_store.py – memory for sources and conversation metadata
  routes/               – login, pages, /ui-api
  templates/, static/   – HTML, CSS (RadLab tokens), JS, fonts
  locales/              – PL and EN texts
tests/                  – footnote, contract and optional Chromium tests; mock backend in tests/mock_backend
```
