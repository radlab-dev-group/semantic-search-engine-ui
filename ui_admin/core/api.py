"""
The Semantic Search Engine as the admin UI sees it.

The engine answers with a ``{status, body}`` envelope, reports a refusal twice
(an HTTP status and ``{"status": false, "errors": [...]}``), reads the language
of its messages from ``lang`` and its caller from a Django token - and every
one of those forty-odd endpoints has its own payload.  All of that is the
contract of ``sse_lib``, the client which lives next to the engine
(``../semantic-search-engine/sse_lib``), so every method below is one call of
it: an endpoint the engine gains is written here once and not in every UI
which talks to it.

What is left is what only this UI knows:

- where the engine is and where each of its endpoints is - the ``ep`` section
  of ``configs/ui-configuration.json``, which a deployment may point
  somewhere else, so the paths are read from there instead of being taken from
  the constants of ``sse_lib`` (:class:`ConfiguredTransport`),
- which client a token and a language need: ``sse_lib`` sends the language of
  its client with every call, so a request in Polish and a request in English
  cannot share one client, and each client owns a ``requests`` session,
- and the shape of the calls the routes make - the params of a collection as
  the new-collection form collected them, the files of an upload, the options
  of a search.

A refused call raises an ``sse_lib.exceptions.SSEError`` (``SSEAPIError`` for
an answer of the engine carrying its ``errors[]``, ``SSETransportError`` when
the engine could not be reached); ``server.call_engine`` turns that into the
errors a page shows.
"""

import json
import threading
from typing import Any, Sequence

from sse_lib import DEFAULT_INDEX_TYPE, MULTI_COLLECTION_MODES, SSEClient, endpoints
from sse_lib.exceptions import SSEError
from sse_lib.transport import Transport

# The two kinds of call of the UI: reading an answer, and waiting for the
# engine to index an upload or to answer a question.  The routes gave the
# second kind 30 minutes and the first two, and an upload of a large archive
# really does take that long.
READ_TIMEOUT = 120.0
WRITE_TIMEOUT = 1800.0

# The language of a call when the route does not name one (core/i18n.py).
DEFAULT_LANGUAGE = "pl"


def clean_name_list(names, fallback: str | None = None) -> list[str]:
    """Unique, non-empty collection names, keeping the caller's order."""
    if names is None:
        names = [fallback] if fallback else []
    elif isinstance(names, str):
        names = [names]
    cleaned = [str(name).strip() for name in names if str(name or "").strip()]
    if not cleaned and fallback:
        cleaned = [str(fallback).strip()]
    return list(dict.fromkeys(cleaned))


class ApiConfiguration:
    API_EP_FIELD = "ep"
    API_HOST_FIELD = "host"
    API_HOSTS_FIELD = "api_hosts"
    API_CONV_SEARCH_FIELD = "conversational_search"
    API_SEM_SEARCH_ENGINE_FIELD = "semantic_search_engine"

    def __init__(self, config_path: str | None = None) -> None:
        self._api_config_dict = {}

        self._cs_endpoints = {}
        self._sse_endpoints = {}
        self._cs_host = None
        self._sse_host = None

        self.config_path = config_path
        if config_path is not None:
            self.load()

    @property
    def conversational_search_host(self) -> str:
        return self._cs_host

    @property
    def semantic_search_engine_host(self) -> str:
        return self._sse_host

    @property
    def semantic_search_engine_endpoints(self) -> dict:
        return self._sse_endpoints

    @property
    def conversational_search_endpoints(self) -> dict:
        return self._cs_endpoints

    def load(self, config_path: str | None = None) -> None:
        if config_path is not None:
            self.config_path = config_path

        with open(self.config_path, "rt") as json_in:
            self._api_config_dict = json.load(json_in)

        self._process_config_file()

    def _process_config_file(self) -> None:
        self._cs_endpoints.clear()
        self._sse_endpoints.clear()

        api_hosts = self._api_config_dict[self.API_HOSTS_FIELD]

        api_cs = api_hosts[self.API_CONV_SEARCH_FIELD]
        api_sse = api_hosts[self.API_SEM_SEARCH_ENGINE_FIELD]

        self._cs_host = api_cs[self.API_HOST_FIELD]
        self._cs_endpoints = api_cs[self.API_EP_FIELD]
        self._sse_host = api_sse[self.API_HOST_FIELD]
        self._sse_endpoints = api_sse[self.API_EP_FIELD]


def endpoint_paths(configured: dict) -> dict:
    """The path of every endpoint of ``sse_lib`` as the configuration points it.

    ``sse_lib`` builds a URL from the name of an endpoint under the prefix of
    its client; the ``ep`` section of ``configs/ui-configuration.json`` gives
    the whole path (``api/collections``) and may name an endpoint somewhere
    else, so every name is answered from the configuration and the endpoints
    it does not list fall back to ``<prefix>/<name>`` - which is what every
    shipped configuration says anyway.
    """
    paths: dict[str, str] = {}
    for name in sorted(endpoints.ALL_ENDPOINTS):
        path = str(configured.get(name) or "").strip().strip("/")
        paths[name] = path or f"{endpoints.DEFAULT_API_PREFIX}/{name}"
    return paths


class ConfiguredTransport(Transport):
    """Sends a request to the path the UI configuration gives an endpoint."""

    def __init__(self, api_host: str, paths: dict, **kwargs: Any) -> None:
        # The configuration names the whole path of an endpoint (``api/
        # collections``), the prefix included, so the transport is built
        # without a prefix of its own and ``url_for`` reads the paths below
        super().__init__(api_host, api_prefix="", **kwargs)
        self._paths = dict(paths)

    def url_for(self, endpoint: str) -> str:
        path = self._paths.get(str(endpoint or "").strip("/"))
        if not path:
            return super().url_for(endpoint)
        return f"{self.base_url}/{path.strip('/')}"


class EngineApi:
    """The engine of the UI, one method per call of ``sse_lib``.

    Every method takes the ``token`` of the caller and, where the messages of
    the engine are worth a language, ``lang``; both pick the client (see
    :meth:`_client`), and a call which raises ``SSEAPIError`` carries the
    ``errors[]`` of the engine in ``error.errors``.
    """

    def __init__(self, config_path: str = "configs/ui-configuration.json") -> None:
        self._config = ApiConfiguration(config_path=config_path)
        self._endpoints = self._config.semantic_search_engine_endpoints
        self._host = self._config.semantic_search_engine_host
        self._paths = endpoint_paths(self._endpoints)
        self._clients: dict[tuple[str, str, bool], SSEClient] = {}
        self._lock = threading.Lock()

    # --- the client of a token and a language -------------------------------
    @property
    def host(self) -> str:
        """Where the engine is, as the configuration says."""
        return self._host

    def _client(
        self,
        token: str | None,
        language: str | None = None,
        *,
        slow: bool = False,
    ) -> SSEClient:
        """The client which speaks ``language`` and holds ``token``.

        ``sse_lib`` sends the language of its client with every call, so a
        request in Polish and a request in English cannot share one; a token
        and a language are few, so the clients are kept and each of them owns
        its own ``requests`` session.  ``slow`` is the second kind of call:
        indexing an upload or generating an answer runs for minutes, reading
        a list does not.
        """
        lang = str(language or DEFAULT_LANGUAGE).strip().lower() or DEFAULT_LANGUAGE
        key = (str(token or ""), lang, slow)
        with self._lock:
            client = self._clients.get(key)
            if client is None:
                client = SSEClient(
                    self._host,
                    token=token or None,
                    language=lang,
                    transport=ConfiguredTransport(
                        self._host,
                        self._paths,
                        timeout=WRITE_TIMEOUT if slow else READ_TIMEOUT,
                    ),
                )
                self._clients[key] = client
            return client

    # --- authentication ------------------------------------------------------
    def login(
        self, username: str, password: str, lang: str | None = None
    ) -> str | None:
        """The Django token of a user, ``None`` when the engine gives none.

        ``POST login`` answers outside the envelope, and ``sse_lib`` raises
        when the answer carries no token - which is what a wrong password is.
        """
        try:
            return self._client(None, lang).login(
                username=username, password=password
            )
        except SSEError:
            return None

    # --- collections ---------------------------------------------------------
    def list_collections(self, token: str, lang: str | None = None) -> list:
        """The collections the caller sees: its own first, then the shared."""
        return self._client(token, lang).list_collections()

    def create_collection(
        self, token: str, collection_params: dict, lang: str | None = None
    ):
        """Create a collection from what the new-collection form collected.

        ``collection_params`` carries the keys of the form
        (``collection_name``, ``collection_display_name``,
        ``collection_description``, ``model_embedder``, ``model_reranker``,
        ``embedder_index_type``, ``strict_chunking`` and, when the person
        edited the prefilled defaults, ``chunking``).  The engine cleans
        ``collection_name`` into an identifier Milvus accepts and answers with
        the name it stored, which is the one the returned collection carries.
        """
        params = collection_params or {}
        name = str(params.get("collection_name") or "").strip()
        display_name = str(params.get("collection_display_name") or "").strip()
        return self._client(token, lang, slow=True).create_collection(
            name,
            display_name=display_name,
            # The engine rejects an empty description; the form fills it with
            # the display name, and this is the last resort for an API call.
            description=str(params.get("collection_description") or "").strip()
            or display_name
            or name,
            embedder=str(params.get("model_embedder") or "").strip(),
            reranker=str(params.get("model_reranker") or "").strip(),
            index_type=str(params.get("embedder_index_type") or "").strip()
            or DEFAULT_INDEX_TYPE,
            chunking=params.get("chunking"),
            strict_chunking=params.get("strict_chunking"),
        )

    def update_collection(
        self,
        token: str,
        collection_name: str,
        display_name: str | None = None,
        description: str | None = None,
        lang: str | None = None,
    ):
        """Edit what a person reads on a collection (``POST update_collection``).

        The engine changes exactly the texts it is given, so a value sent as
        ``None`` is left alone and an empty description clears it (an empty
        display name is refused - a collection without one is read under its
        technical name).  Only the owner may edit them; the technical
        ``collection_name`` names the collection in Milvus as well and never
        changes.  The answer re-reads the collection, so it carries the texts
        which are stored.
        """
        return self._client(token, lang).update_collection(
            collection_name,
            display_name=display_name,
            description=description,
        )

    def set_collection_options(
        self,
        token: str,
        collection_name: str,
        search_options: dict | None = None,
        generation_options: dict | None = None,
        lang: str | None = None,
    ):
        """Save the search / RAG settings of a collection.

        The engine changes exactly the keys it gets; a key left out keeps its
        value and ``null`` removes it, so the collection falls back to the
        default for it.  Only the owner may change them.
        """
        return self._client(token, lang).set_collection_options(
            collection_name,
            search_options=search_options,
            generation_options=generation_options,
        )

    def delete_collection(self, token: str, collection_name: str, lang=None) -> dict:
        """Delete a collection with its documents, texts and vectors."""
        return self._client(token, lang).delete_collection(collection_name)

    def list_organisation_users(self, token: str, lang: str | None = None) -> list:
        """The colleagues of the caller's organisation, the caller left out."""
        return self._client(token, lang).list_organisation_users()

    def set_collection_sharing(
        self,
        token: str,
        collection_name: str,
        scope: str,
        permission: str | None = None,
        usernames: list[str] | None = None,
        lang: str | None = None,
    ):
        """Who in the organisation sees the collection and what they may do."""
        return self._client(token, lang).set_collection_sharing(
            collection_name,
            scope,
            permission=permission,
            usernames=usernames,
        )

    # --- documents and indexing ---------------------------------------------
    def upload_files(
        self,
        token: str,
        files_to_upload: Sequence[Any],
        collection_name: str,
        indexing_options: dict,
        lang: str | None = None,
        *,
        file_metadata_file: Any = None,
    ):
        """Upload documents and, optionally, their metadata JSON file.

        ``files_to_upload`` are the parts of the upload form; a Starlette
        ``UploadFile`` is handed over as its ``(name, file)`` pair, because
        ``requests`` reads a file object and not the wrapper around it.  The
        engine alone validates the metadata mapping against the names it
        parsed, so the file is forwarded as it came.
        """
        files = [
            (
                (upload.filename, upload.file)
                if hasattr(upload, "file") and hasattr(upload, "filename")
                else upload
            )
            for upload in files_to_upload or []
        ]
        if not files:
            return None
        metadata = None
        if file_metadata_file is not None:
            metadata = (
                file_metadata_file.filename,
                file_metadata_file.file.read(),
            )
        return self._client(token, lang, slow=True).upload_files(
            collection_name,
            files,
            indexing_options=indexing_options,
            file_metadata_file=metadata,
        )

    def index_documents(
        self,
        token: str,
        collection_name: str,
        texts: Sequence[dict],
        indexing_options: dict,
        lang: str | None = None,
    ):
        """Index pasted texts, one entry of ``texts[]`` per document."""
        return self._client(token, lang, slow=True).index_documents(
            collection_name,
            texts,
            indexing_options=indexing_options,
        )

    def indexing_status(
        self,
        token: str,
        collection_name: str = "",
        job_id: int | None = None,
        lang: str | None = None,
    ):
        """The newest job of a collection, or exactly one job by its id."""
        return self._client(token, lang).indexing_status(
            collection_name or None, job_id=job_id
        )

    def list_categories(
        self, token: str, collection_name: str, lang: str | None = None
    ) -> list[str]:
        """Distinct categories of a collection."""
        return self._client(token, lang).list_categories(collection_name)

    def list_documents(
        self, token: str, collection_name: str, lang: str | None = None
    ) -> list:
        """Documents of a collection with their id and ``use_in_search``.

        The ``with_disabled`` view of ``GET documents``, which is the one the
        documents page and the filters of the search need: it lists the
        documents excluded from the search too, and it carries the identifiers
        which ``delete_documents`` and ``set_documents_use_in_search`` take.
        """
        return self._client(token, lang).list_document_details(collection_name)

    def document_content(
        self, token: str, collection_name: str, document_name: str, lang=None
    ):
        """Whole text of one document, page by page (the preview of a row)."""
        return self._client(token, lang).document_content(
            collection_name, document_name
        )

    def delete_documents(
        self,
        token: str,
        collection_name: str,
        document_names: list[str] | None = None,
        document_ids: list[int] | None = None,
        lang: str | None = None,
    ) -> dict:
        """Delete documents of a collection by name or by id."""
        return self._client(token, lang).delete_documents(
            collection_name,
            documents=document_names,
            document_ids=document_ids,
        )

    def delete_texts(
        self, token: str, collection_name: str, chunk_ids: list[int], lang=None
    ) -> dict:
        """Delete text chunks of a collection by their ids."""
        return self._client(token, lang).delete_texts(collection_name, chunk_ids)

    def set_documents_use_in_search(
        self,
        token: str,
        collection_name: str,
        document_names: list[str],
        use_in_search: bool,
        lang: str | None = None,
    ) -> dict:
        """Include or exclude documents in the search (nothing is removed)."""
        return self._client(token, lang).set_documents_use_in_search(
            collection_name,
            documents=document_names,
            use_in_search=use_in_search,
        )

    # --- search, generation and history -------------------------------------
    def list_filter_options(self, token: str, lang: str | None = None) -> dict:
        """The filter names of the organisation and its chunking defaults."""
        return self._client(token, lang).list_filter_options()

    def list_generative_models(self, token: str, lang: str | None = None) -> dict:
        """The generative models of the engine and the hosts serving them."""
        return self._client(token, lang).list_generative_models()

    def embedders(
        self, token: str, lang: str | None = None, *, with_info: bool = False
    ):
        """The embedders of the engine: their names, or names and their info.

        ``models_info`` (``max_model_length``, ``vector_size``, device) is
        emitted by newer engines only, so it answers with an empty list when
        the engine sends none; both halves come from one answer, which is why
        the second one reads the endpoint instead of calling ``sse_lib`` twice.
        """
        client = self._client(token, lang)
        if not with_info:
            return client.list_embedders()
        body = client.get(endpoints.EMBEDDERS)
        info = body.get("models_info") if isinstance(body, dict) else None
        return {
            "models": (body.get("models") if isinstance(body, dict) else None) or [],
            "models_info": info if isinstance(info, list) else [],
        }

    def rerankers(
        self, token: str, lang: str | None = None, *, with_info: bool = False
    ):
        """The rerankers of the engine, as :meth:`embedders` for them."""
        client = self._client(token, lang)
        if not with_info:
            return client.list_rerankers()
        body = client.get(endpoints.RERANKERS)
        info = body.get("models_info") if isinstance(body, dict) else None
        return {
            "models": (body.get("models") if isinstance(body, dict) else None) or [],
            "models_info": info if isinstance(info, list) else [],
        }

    def search(
        self,
        token: str,
        collection_name: str | Sequence[str],
        question: str,
        options: dict,
        multi_collection_mode: str = "global_limit",
        lang: str | None = None,
    ):
        """A hybrid search in one collection or in a selection of them.

        The options of the form go as they are - a name ``SearchOptions`` does
        not declare is sent as it is, so a switch the engine gained keeps
        working - and ``convert_to_display`` asks for the display names of the
        documents in the hits.  A selection of several collections is sent as
        ``collection_names`` with the mode, one collection keeps the shape of
        a single ``collection_name``.
        """
        names = clean_name_list(collection_name)
        mode = (
            multi_collection_mode
            if multi_collection_mode in MULTI_COLLECTION_MODES
            else None
        )
        search_options = dict(options or {})
        search_options["convert_to_display"] = True
        search_options.pop("multi_collection_mode", None)
        if len(names) > 1:
            return self._client(token, lang, slow=True).search(
                names,
                question,
                search_options,
                multi_collection_mode=mode,
                ignore_question_lang_detect=True,
            )
        return self._client(token, lang, slow=True).search(
            names[0] if names else "",
            question,
            search_options,
            ignore_question_lang_detect=True,
        )

    def generate_answer(
        self,
        token: str,
        query_response_id: int,
        query_prompt: str,
        query_options: dict,
        lang: str | None = None,
    ):
        """The RAG answer of a search which is already stored."""
        return self._client(token, lang, slow=True).generate_answer(
            query_response_id,
            query_options,
            query_instruction=query_prompt,
        )

    def rate_answer(
        self,
        token: str,
        answer_response_id: int,
        rate_value: int,
        rate_value_max: int,
        rate_comment: str | None,
        lang: str | None = None,
    ) -> None:
        """Star one generated answer."""
        comment = (rate_comment or "").strip()
        self._client(token, lang).rate_answer(
            answer_response_id,
            rate_value,
            rate_value_max,
            comment or None,
        )

    def list_search_history(
        self, token: str, collection_name: str, lang: str | None = None
    ) -> list:
        """Searches of the user in a collection, newest first."""
        return self._client(token, lang).list_search_history(collection_name)

    def get_search_history(self, token: str, query_response_id: int, lang=None):
        """One search of the user: query, results and generated answers."""
        return self._client(token, lang).get_search_history(query_response_id)

    def delete_search_history(
        self, token: str, query_response_id: int, lang: str | None = None
    ) -> dict:
        """Delete one historical search and the answers stored with it."""
        return self._client(token, lang).delete_search_history(
            query_response_ids=[int(query_response_id)]
        )

    # --- chat ----------------------------------------------------------------
    def new_chat(
        self,
        token: str,
        collection_name: str | None = None,
        collection_names: list[str] | None = None,
        multi_collection_mode: str | None = None,
        options: dict | None = None,
        search_options: dict | None = None,
        lang: str | None = None,
    ):
        """Open a chat session for a collection or for a selection of them."""
        names = clean_name_list(collection_names, collection_name)
        return self._client(token, lang).new_chat(
            names,
            multi_collection_mode=multi_collection_mode,
            options=options,
            search_options=search_options,
        )

    def send_chat_message(
        self,
        token: str,
        chat_id: int,
        user_message: str,
        options: dict | None = None,
        search_options: dict | None = None,
        system_prompt: str | None = None,
        collection_name: str | None = None,
        collection_names: list[str] | None = None,
        multi_collection_mode: str | None = None,
        lang: str | None = None,
    ):
        """A user message in a chat, with the answer of the assistant."""
        names = clean_name_list(collection_names, collection_name)
        return self._client(token, lang, slow=True).send_chat_message(
            chat_id,
            user_message,
            options=options,
            search_options=search_options,
            collection=names or None,
            multi_collection_mode=multi_collection_mode,
            system_prompt=system_prompt,
        )

    def list_chats(self, token: str, lang: str | None = None) -> list:
        """The chats of the user, with their messages."""
        return self._client(token, lang).list_chats()

    def delete_chat(self, token: str, chat_id: int, lang: str | None = None) -> dict:
        """Delete one chat of the user."""
        return self._client(token, lang).delete_chat(chat_id=chat_id)
