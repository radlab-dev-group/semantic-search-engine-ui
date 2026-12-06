"""
HTTP client for the RadLab Semantic Search Engine REST API.

The backend API contract:

- login:              POST {host}/api/login              form: username, password
- new_collection:     POST {host}/api/new_collection     form: collection params
- collections:        GET  {host}/api/collections
- generative_models:  GET  {host}/api/generative_models
- embedders:          GET  {host}/api/embedders     (models + models_info)
- rerankers:          GET  {host}/api/rerankers     (models + models_info)
- filter_options:     GET  {host}/api/filter_options (incl. chunking_defaults)
- categories:         GET  {host}/api/categories?collection_name=...
- documents:          GET  {host}/api/documents?collection_name=...
- document_content:   GET  {host}/api/document_content
                          ?collection_name=...&document_name=...
- indexing_status:    GET  {host}/api/indexing_status?collection_name=...|job_id=...
- search_with_options:POST {host}/api/search_with_options
- generative_answer:  POST {host}/api/generative_answer
- rate_generative_answer: POST {host}/api/rate_generative_answer
- upload_and_index_files: POST {host}/api/upload_and_index_files (multipart)
- search_history:     GET  {host}/api/search_history?collection_name=...
- get_search_history: GET  {host}/api/get_search_history?query_response_id=...

Auth is a Django token: header ``Authorization: Token <token>``.
"""

import abc
import json

import requests
from starlette.datastructures import UploadFile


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


class BaseApiInterface(abc.ABC):
    def __init__(self, api_host: str, login_ep: str):
        self._api_host = api_host.rstrip("/")
        self.login_ep = login_ep.lstrip("/")

    def login(self, username: str, password: str) -> str | None:
        api_url = f"{self._api_host}/{self.login_ep}"
        context = {"username": username, "password": password}
        response = requests.post(api_url, data=context, timeout=30)
        if "token" in response.json():
            return response.json()["token"]
        return None

    @staticmethod
    def header(token: str) -> dict:
        return {"Authorization": "Token {}".format(token)} if token else {}

    @staticmethod
    def general_call_get(token, api_call_url, api_function, params=None, data=None):
        auth = BaseApiInterface.header(token=token)
        user_api_call_url = "{}/{}".format(api_call_url, api_function)
        response = requests.get(
            user_api_call_url, headers=auth, params=params, data=data, timeout=120
        )
        return response.json()

    @staticmethod
    def general_call_post(
        token: str | None,
        api_call_url: str,
        api_function: str,
        params: dict | None = None,
        data: dict | None = None,
        files=None,
        json_data: dict | None = None,
    ):
        auth = {"Content-Type": "application/json; charset=utf-8"}
        if token is not None and len(token.strip()):
            auth = BaseApiInterface.header(token=token)

        user_api_call_url = "{}/{}".format(api_call_url, api_function)
        response = requests.post(
            user_api_call_url,
            headers=auth,
            params=params,
            files=files,
            data=data,
            json=json_data,
            timeout=1800,
        )
        return response.json()


class SemanticSearchEngineAPI(BaseApiInterface):
    class EngineEP:
        def __init__(self, api_config: ApiConfiguration):
            self.login = api_config.semantic_search_engine_endpoints["login"]
            self.new_collection = api_config.semantic_search_engine_endpoints[
                "new_collection"
            ]
            # Newer endpoint: an older configuration file does not list it
            self.update_collection = api_config.semantic_search_engine_endpoints.get(
                "update_collection", "api/update_collection"
            )
            self.list_collections = api_config.semantic_search_engine_endpoints[
                "collections"
            ]
            self.generative_models = api_config.semantic_search_engine_endpoints[
                "generative_models"
            ]
            self.embedders = api_config.semantic_search_engine_endpoints["embedders"]
            self.rerankers = api_config.semantic_search_engine_endpoints["rerankers"]
            self.list_categories_from_collection = (
                api_config.semantic_search_engine_endpoints["categories"]
            )
            self.list_documents_from_collection = (
                api_config.semantic_search_engine_endpoints["documents"]
            )
            self.document_content = api_config.semantic_search_engine_endpoints.get(
                "document_content", "api/document_content"
            )
            self.search_with_options = api_config.semantic_search_engine_endpoints[
                "search_with_options"
            ]
            self.generative_answer = api_config.semantic_search_engine_endpoints[
                "generative_answer"
            ]
            self.rate_generative_answer = (
                api_config.semantic_search_engine_endpoints["rate_generative_answer"]
            )
            self.upload_and_index_files = (
                api_config.semantic_search_engine_endpoints["upload_and_index_files"]
            )
            # Newer endpoints: older configuration files do not list them
            self.search_history = api_config.semantic_search_engine_endpoints.get(
                "search_history", "api/search_history"
            )
            self.get_search_history = (
                api_config.semantic_search_engine_endpoints.get(
                    "get_search_history", "api/get_search_history"
                )
            )
            self.delete_search_history = (
                api_config.semantic_search_engine_endpoints.get(
                    "delete_search_history", "api/delete_search_history"
                )
            )
            self.delete_collection = api_config.semantic_search_engine_endpoints.get(
                "delete_collection", "api/delete_collection"
            )
            self.delete_documents = api_config.semantic_search_engine_endpoints.get(
                "delete_documents", "api/delete_documents"
            )
            self.delete_texts = api_config.semantic_search_engine_endpoints.get(
                "delete_texts", "api/delete_texts"
            )
            self.add_and_index_texts = (
                api_config.semantic_search_engine_endpoints.get(
                    "add_and_index_texts", "api/add_and_index_texts"
                )
            )
            self.indexing_status = api_config.semantic_search_engine_endpoints.get(
                "indexing_status", "api/indexing_status"
            )
            self.set_documents_use_in_search = (
                api_config.semantic_search_engine_endpoints.get(
                    "set_documents_use_in_search", "api/set_documents_use_in_search"
                )
            )
            self.filter_options = api_config.semantic_search_engine_endpoints.get(
                "filter_options", "api/filter_options"
            )
            self.new_chat = api_config.semantic_search_engine_endpoints.get(
                "new_chat", "api/new_chat"
            )
            self.add_user_message = api_config.semantic_search_engine_endpoints.get(
                "add_user_message", "api/add_user_message"
            )
            self.chats = api_config.semantic_search_engine_endpoints.get(
                "chats", "api/chats"
            )
            self.delete_chat = api_config.semantic_search_engine_endpoints.get(
                "delete_chat", "api/delete_chat"
            )
            self.set_collection_options = (
                api_config.semantic_search_engine_endpoints.get(
                    "set_collection_options", "api/set_collection_options"
                )
            )
            self.organisation_users = (
                api_config.semantic_search_engine_endpoints.get(
                    "organisation_users", "api/organisation_users"
                )
            )
            self.set_collection_sharing = (
                api_config.semantic_search_engine_endpoints.get(
                    "set_collection_sharing", "api/set_collection_sharing"
                )
            )

    def __init__(self, config_path: str = "configs/ui-configuration.json"):
        self._api_config = ApiConfiguration(config_path=config_path)
        self._engine_ep = self.EngineEP(api_config=self._api_config)
        self._api_host = self._api_config.semantic_search_engine_host

        super().__init__(api_host=self._api_host, login_ep=self._engine_ep.login)

    def new_collection(
        self, token: str, collection_params: dict, lang: str | None = None
    ):
        """Create a collection.

        ``collection_params`` may carry the optional ``chunking`` (a dict with
        ``max_tokens_in_chunk`` / ``number_of_overlap_tokens``) and
        ``strict_chunking``; the engine accepts them as a JSON string and a
        boolean string respectively in the form payload. ``lang`` selects the
        language of the error messages of the engine.
        """
        data = dict(collection_params)
        if isinstance(data.get("chunking"), dict):
            data["chunking"] = json.dumps(data["chunking"])
        if isinstance(data.get("strict_chunking"), bool):
            data["strict_chunking"] = "true" if data["strict_chunking"] else "false"
        if lang:
            data["lang"] = lang
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.new_collection,
            params=None,
            data=data,
        )
        return response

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
        technical name). Only the owner may edit them; the technical
        ``collection_name`` names the collection in Milvus as well and never
        changes. ``lang`` selects the language of the error messages.
        """
        payload: dict = {"collection_name": collection_name}
        if display_name is not None:
            payload["collection_display_name"] = display_name
        if description is not None:
            payload["collection_description"] = description
        if lang:
            payload["lang"] = lang
        return self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.update_collection,
            params=None,
            json_data=payload,
        )

    def upload_files(
        self,
        token: str,
        files_to_upload: list,
        collection_name: str,
        indexing_options: dict,
        lang: str | None = None,
        *,
        file_metadata_file: UploadFile | None = None,
    ) -> dict | None:
        """Forward documents and the optional JSON file as separate parts."""
        upl_files = self._prepare_files_to_upload(files_to_upload)
        if not upl_files:
            return None
        if file_metadata_file is not None:
            upl_files.append(
                (
                    "file_metadata_file",
                    (
                        file_metadata_file.filename,
                        file_metadata_file.file,
                        "application/json",
                    ),
                )
            )
        data = {
            "collection_name": collection_name,
            "indexing_options": json.dumps(indexing_options),
        }
        if lang:
            data["lang"] = lang
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.upload_and_index_files,
            params=None,
            data=data,
            files=upl_files,
        )
        return response

    def list_user_collections(self, token: str):
        response = self.general_call_get(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.list_collections,
            params=None,
            data=None,
        )
        return response

    def list_generative_models(self, token: str):
        response = self.general_call_get(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.generative_models,
            params=None,
            data=None,
        )
        return response

    @staticmethod
    def _models(response, with_info: bool):
        """``models`` of an embedders / rerankers answer, or the whole
        ``{"models", "models_info"}`` body when ``with_info`` is set.

        ``models_info`` (name, max_model_length, vector_size, device) is
        emitted by newer engines only, so it defaults to an empty list.
        """
        if "body" in response and "models" in response["body"]:
            if not with_info:
                return response["body"]["models"]
            info = response["body"].get("models_info")
            return {
                "models": response["body"]["models"],
                "models_info": info if isinstance(info, list) else [],
            }
        return response

    def embedders(self, token: str, with_info: bool = False):
        response = self.general_call_get(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.embedders,
            params=None,
            data=None,
        )
        return self._models(response, with_info)

    def rerankers(self, token: str, with_info: bool = False):
        response = self.general_call_get(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.rerankers,
            params=None,
            data=None,
        )
        return self._models(response, with_info)

    def filter_options(self, token: str):
        """Filtering options of the organisation; ``body.chunking_defaults``
        holds the chunking the engine uses when a collection declares none."""
        response = self.general_call_get(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.filter_options,
            params=None,
            data=None,
        )
        return response

    def list_categories_from_collection(self, token: str, collection_name: str):
        response = self.general_call_get(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.list_categories_from_collection,
            params={"collection_name": collection_name},
            data=None,
        )
        return response

    def list_documents_from_collection(
        self, token: str, collection_name: str, with_disabled: bool = False
    ):
        """Documents used in the search; ``with_disabled`` adds the documents
        excluded from it (each one with its ``use_in_search`` flag)."""
        params = {"collection_name": collection_name}
        if with_disabled:
            params["with_disabled"] = "true"
        response = self.general_call_get(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.list_documents_from_collection,
            params=params,
            data=None,
        )
        return response

    def document_content(self, token: str, collection_name: str, document_name: str):
        """Whole text of one document of a collection (the preview of a row of
        the documents tab).

        ``GET api/document_content``; an engine without the endpoint answers
        with an error, which the preview page shows instead of the text.
        """
        response = self.general_call_get(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.document_content,
            params={
                "collection_name": collection_name,
                "document_name": document_name,
            },
            data=None,
        )
        return response

    def search_answer_with_options(
        self,
        token: str,
        collection_name: str | list[str],
        question: str,
        options: dict,
        multi_collection_mode: str = "global_limit",
    ):
        options = dict(options)
        options["convert_to_display"] = True
        options.pop("multi_collection_mode", None)

        if isinstance(collection_name, (list, tuple)):
            coll_list = [
                str(name).strip() for name in collection_name if str(name).strip()
            ]
            coll_list = list(dict.fromkeys(coll_list))
            primary_name = coll_list[0] if coll_list else ""
        else:
            coll_list = []
            primary_name = str(collection_name or "")

        data = {
            "collection_name": primary_name,
            "query_str": question,
            "ignore_question_lang_detect": True,
        }
        mode = (
            multi_collection_mode
            if multi_collection_mode in ("per_collection", "global_limit")
            else "global_limit"
        )
        # The engine reads the mode from options (and accepts the top-level
        # field for older deployments); the list is JSON-encoded because the
        # request is form-encoded.  Sending the mode also for one collection
        # keeps the payload of the UI client stable.
        options["multi_collection_mode"] = mode
        if len(coll_list) > 1:
            data["collection_names"] = json.dumps(coll_list)
            data["multi_collection_mode"] = mode
        data["options"] = json.dumps(options)
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.search_with_options,
            params=None,
            data=data,
        )
        return response

    def generative_answer_from_results(
        self, token: str, query_response_id: int, query_prompt: str, query_options
    ):
        data = {
            "query_response_id": query_response_id,
            "query_instruction": query_prompt,
            "query_options": json.dumps(query_options),
        }
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.generative_answer,
            params=None,
            data=data,
        )
        return response

    def set_rating_for_generative_answer(
        self,
        token: str,
        answer_response_id: int,
        rate_value: int,
        rate_value_max: int,
        rate_comment: str | None,
    ):
        data = {
            "answer_response_id": answer_response_id,
            "rate_value": rate_value,
            "rate_value_max": rate_value_max,
        }
        if rate_comment is not None and len(rate_comment.strip()) > 0:
            data["rate_comment"] = rate_comment

        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.rate_generative_answer,
            params=None,
            data=data,
        )
        return response

    def search_history(self, token: str, collection_name: str):
        """Searches of the user in the collection, newest first."""
        response = self.general_call_get(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.search_history,
            params={"collection_name": collection_name},
            data=None,
        )
        return response

    def get_search_history(self, token: str, query_response_id: int):
        """One search of the user: query, results and generated answers."""
        response = self.general_call_get(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.get_search_history,
            params={"query_response_id": int(query_response_id)},
            data=None,
        )
        return response

    def delete_search_history(self, token: str, query_response_id: int):
        """Delete one historical search and its saved answers."""
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.delete_search_history,
            params=None,
            json_data={"query_response_id": int(query_response_id)},
        )
        return response

    def delete_collection(self, token: str, collection_name: str):
        """Delete collection and its documents, texts and vectors."""
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.delete_collection,
            params=None,
            json_data={"collection_name": collection_name},
        )
        return response

    def delete_documents(
        self,
        token: str,
        collection_name: str,
        document_names: list[str] | None = None,
        document_ids: list[int] | None = None,
    ):
        """Delete documents from collection by names or IDs."""
        payload: dict = {"collection_name": collection_name}
        if document_names:
            payload["documents[]"] = list(document_names)
        if document_ids:
            payload["document_ids[]"] = [int(i) for i in document_ids]
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.delete_documents,
            params=None,
            json_data=payload,
        )
        return response

    def set_collection_options(
        self,
        token: str,
        collection_name: str,
        search_options: dict | None = None,
        generation_options: dict | None = None,
    ):
        """Save the search / RAG settings of a collection.

        The engine changes exactly the keys it gets; a key sent as ``None``
        (``null``) is removed, so the collection falls back to the default
        for it.  Only the owner of the collection may change it.
        """
        payload: dict = {"collection_name": collection_name}
        if search_options:
            payload["search_options"] = dict(search_options)
        if generation_options:
            payload["generation_options"] = dict(generation_options)
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.set_collection_options,
            params=None,
            json_data=payload,
        )
        return response

    def set_documents_use_in_search(
        self,
        token: str,
        collection_name: str,
        document_names: list[str],
        use_in_search: bool,
    ):
        """Enable / disable documents in the search (nothing is removed)."""
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.set_documents_use_in_search,
            params=None,
            json_data={
                "collection_name": collection_name,
                "documents[]": list(document_names),
                "use_in_search": bool(use_in_search),
            },
        )
        return response

    def delete_texts(self, token: str, collection_name: str, chunk_ids: list[int]):
        """Delete text chunks from collection by their chunk IDs."""
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.delete_texts,
            params=None,
            json_data={
                "collection_name": collection_name,
                "chunk_ids[]": [int(cid) for cid in chunk_ids],
            },
        )
        return response

    def add_and_index_texts(
        self,
        token: str,
        collection_name: str,
        texts: list[dict],
        indexing_options: dict,
        lang: str | None = None,
    ):
        """Add and index text document(s) directly into collection."""
        payload: dict = {
            "collection_name": collection_name,
            "texts[]": texts,
            "indexing_options": indexing_options,
        }
        if lang:
            payload["lang"] = lang
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.add_and_index_texts,
            params=None,
            json_data=payload,
        )
        return response

    def indexing_status(
        self,
        token: str,
        collection_name: str | None = None,
        job_id: int | None = None,
    ):
        """Progress of the indexing: one job by ``job_id`` or the newest job
        of a ``collection_name`` (counters, documents with statuses and the
        collection still waiting for indexing)."""
        params: dict = {}
        if job_id is not None:
            params["job_id"] = int(job_id)
        if collection_name:
            params["collection_name"] = collection_name
        response = self.general_call_get(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.indexing_status,
            params=params,
            data=None,
        )
        return response

    def new_chat(
        self,
        token: str,
        collection_name: str,
        collection_names: list[str] | None = None,
        multi_collection_mode: str | None = None,
        options: dict | None = None,
        search_options: dict | None = None,
        lang: str | None = None,
    ):
        """Start a new chat session."""
        names = clean_name_list(collection_names, collection_name)
        payload: dict = {"collection_name": names[0] if names else collection_name}
        if len(names) > 1:
            payload["collection_names"] = names
            if multi_collection_mode in ("per_collection", "global_limit"):
                payload["multi_collection_mode"] = multi_collection_mode
        if options is not None:
            payload["options"] = options
        if search_options is not None:
            payload["search_options"] = search_options
        if lang:
            payload["lang"] = lang
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.new_chat,
            params=None,
            json_data=payload,
        )
        return response

    def add_user_message(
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
        """Send a user message in a chat and get assistant response."""
        names = clean_name_list(collection_names, collection_name or "")
        primary = names[0] if names else collection_name
        payload: dict = {
            "chat_id": int(chat_id),
            "user_message": user_message,
        }
        if len(names) > 1:
            payload["collection_names"] = names
            if multi_collection_mode in ("per_collection", "global_limit"):
                payload["multi_collection_mode"] = multi_collection_mode
        if options is not None:
            payload["options"] = options
        if search_options is not None:
            payload["search_options"] = search_options
        if system_prompt is not None:
            payload["system_prompt"] = system_prompt
        if primary:
            payload["collection_name"] = primary
        if lang:
            payload["lang"] = lang
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.add_user_message,
            params=None,
            json_data=payload,
        )
        return response

    def list_chats(self, token: str, lang: str | None = None):
        """Fetch list of user chats from backend."""
        params = {"lang": lang} if lang else None
        response = self.general_call_get(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.chats,
            params=params,
            data=None,
        )
        return response

    def delete_chat(self, token: str, chat_id: int, lang: str | None = None):
        """Delete a chat session."""
        payload = {"chat_id": int(chat_id)}
        if lang:
            payload["lang"] = lang
        response = self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.delete_chat,
            params=None,
            json_data=payload,
        )
        return response

    def list_organisation_users(self, token: str, lang: str | None = None):
        """List active users of the caller's organisation."""
        params = {"lang": lang} if lang else None
        return self.general_call_get(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.organisation_users,
            params=params,
            data=None,
        )

    def set_collection_sharing(
        self,
        token: str,
        collection_name: str,
        scope: str,
        permission: str | None = None,
        usernames: list[str] | None = None,
        lang: str | None = None,
    ):
        """Update sharing scope and permission of a collection."""
        payload: dict = {
            "collection_name": collection_name,
            "scope": scope,
        }
        if permission:
            payload["permission"] = permission
        if usernames is not None:
            payload["usernames[]"] = [
                str(u).strip() for u in usernames if str(u).strip()
            ]
        if lang:
            payload["lang"] = lang
        return self.general_call_post(
            token=token,
            api_call_url=self._api_host,
            api_function=self._engine_ep.set_collection_sharing,
            params=None,
            json_data=payload,
        )

    @staticmethod
    def _prepare_files_to_upload(files_to_upload: list) -> list:
        upl_files = []
        for f_upl in files_to_upload:
            upl_files.append(("files[]", (f_upl.filename, f_upl.file)))
        return upl_files
