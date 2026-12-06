"""Contract tests: every frontend route calls the right backend endpoint with the right fields."""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import calls
from tests.mock_backend import server as mock
from tests.sse_transport import ASGIBridge, OfflineTransport

REQUIRED = {
    "generative_model",
    "percentage_rank_mass",
    "use_doc_names_in_response",
    "use_rag_supervisor",
    "user_msg_is_rag_question",
}


def test_app_requires_login(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    login = client.get("/login")
    assert (
        login.status_code == 200
        and "/static/img/logo.png" in login.text
        and "/static/img/logo-inverted.png" in login.text
    )
    assert client.get("/ui-api/collections").status_code == 401


def test_login_wrong_password(client, backend_log):
    r = client.post("/login", data={"username": "anna", "password": "zle"})
    assert (
        r.status_code == 401 and "notice-error" in r.text
    )  # locale-independent: the login error is rendered
    assert calls(backend_log, "login")[0]["json"]["username"] == "anna"


def test_login_and_app_page(logged):
    login_page = logged.get("/login", follow_redirects=False)
    assert login_page.status_code == 303
    r = logged.get("/")
    assert (
        r.status_code == 200
        and 'id="app-data"' in r.text
        and "/static/js/app.js" in r.text
        and "/static/img/small-ico.png" in r.text
        and "/static/img/apple-touch.png" in r.text
    )
    for asset in (
        "/static/img/logo.png",
        "/static/img/logo-inverted.png",
        "/static/img/mark.png",
        "/static/img/small-ico.png",
        "/static/img/apple-touch.png",
    ):
        assert logged.get(asset).status_code == 200


def test_collections_use_token_and_lang(logged, backend_log):
    r = logged.get("/ui-api/collections")
    c = r.json()["collections"][0]
    assert c == {
        "name": "regulacje_ai",
        "display_name": "Regulacje AI",
        "description": "Ustawy, przewodniki i raporty o AI w administracji",
        "document_count": 6,
        "active_document_count": 6,
    }
    e = calls(backend_log, "collections")[0]
    assert e["auth"] == "Token mock-token" and e["params"]["lang"] == "pl"


def test_documents_list(logged, backend_log):
    docs = logged.get(
        "/ui-api/documents", params={"collection": "regulacje_ai"}
    ).json()["documents"]
    assert docs[0] == {
        "name": "Akt w sprawie sztucznej inteligencji.pdf",
        "stem": "Akt w sprawie sztucznej inteligencji",
        "filetype": "PDF",
    }
    assert (
        calls(backend_log, "documents")[0]["params"]["collection_name"]
        == "regulacje_ai"
    )


def test_documents_list_keeps_duplicate_names(logged, monkeypatch):
    monkeypatch.setitem(
        mock.DOCUMENTS,
        "duplikaty",
        [
            {"id": 10, "name": "overview.md", "relative_path": "/part1/overview.md"},
            {"id": 11, "name": "overview.md", "relative_path": "/part2/overview.md"},
            {"id": 12, "name": "overview.md", "category": "orange"},
        ],
    )
    docs = logged.get(
        "/ui-api/documents", params={"collection": "duplikaty"}
    ).json()["documents"]
    assert len(docs) == 3
    assert [d["name"] for d in docs] == ["overview.md", "overview.md", "overview.md"]
    assert [d.get("id") for d in docs] == [12, 10, 11]
    assert docs[1]["relative_path"] == "/part1/overview.md"
    assert docs[2]["relative_path"] == "/part2/overview.md"
    assert docs[0]["category"] == "orange"


def test_first_question_creates_chat_and_sends_required_options(logged, backend_log):
    r = logged.post(
        "/ui-api/ask",
        json={
            "question": "What obligations?",
            "collection": "regulacje_ai",
            "format": "table",
        },
    )
    assert r.status_code == 200
    data = r.json()
    new = calls(backend_log, "new_chat")[0]["json"]
    add = calls(backend_log, "add_user_message")[0]["json"]
    # the scope of a chat goes as a list of names, even when it is one
    assert new["collection_names"] == ["regulacje_ai"]
    assert REQUIRED <= set(new["options"])
    assert (
        add["chat_id"] == data["chat_id"]
        and add["user_message"] == "What obligations?"
    )
    assert (
        REQUIRED <= set(add["options"])
        and add["options"]["generative_model"] == "mock/bielik-11b"
    )
    assert add["options"]["max_new_tokens"] == 900
    assert (
        "markdown table" in add["system_prompt"].lower()
        and "square brackets" in add["system_prompt"]
    )
    assert "documents" not in add["search_options"]
    a = data["answer"]
    assert not a["no_sources"] and a["answer_id"] and a["format"] == "table"
    assert "<table>" in a["html"] and 'class="fn approx"' in a["html"]
    assert {g["name"] for g in a["groups"]} >= {
        "Przewodnik po AI dla administracji publicznej.pdf"
    }  # mock backend data


def test_follow_up_reuses_chat(logged, backend_log):
    first = logged.post(
        "/ui-api/ask", json={"question": "Question 1", "collection": "regulacje_ai"}
    ).json()
    logged.post(
        "/ui-api/ask",
        json={
            "question": "Question 2",
            "collection": "regulacje_ai",
            "chat_id": first["chat_id"],
        },
    )
    assert len(calls(backend_log, "new_chat")) == 1
    assert [
        c["json"]["chat_id"] for c in calls(backend_log, "add_user_message")
    ] == [first["chat_id"]] * 2


def test_selected_documents_limit_search(logged, backend_log):
    doc = "Zasady informowania o wykorzystaniu systemów AI.pdf"  # mock backend document name
    a = logged.post(
        "/ui-api/ask",
        json={"question": "Q", "collection": "regulacje_ai", "documents": [doc]},
    ).json()["answer"]
    assert calls(backend_log, "add_user_message")[0]["json"]["search_options"][
        "documents"
    ] == [doc]
    assert [g["name"] for g in a["groups"]] == [doc] and a["scope_count"] == 1


def test_empty_selection_is_rejected_without_backend_call(logged, backend_log):
    r = logged.post(
        "/ui-api/ask",
        json={"question": "Q", "collection": "regulacje_ai", "documents": []},
    )
    assert r.status_code == 400 and not calls(backend_log, "add_user_message")


def test_no_sources_answer(logged):
    a = logged.post(
        "/ui-api/ask",
        json={
            "question": "How much does a licence cost?",
            "collection": "regulacje_ai",
        },
    ).json()["answer"]
    assert a["no_sources"] and a["groups"] == [] and a["answer_id"] is None


def test_history_and_resume_keep_sources_in_session(logged):
    chat = logged.post(
        "/ui-api/ask",
        json={"question": "What AI Act obligations?", "collection": "regulacje_ai"},
    ).json()
    chats = logged.get("/ui-api/chats").json()["chats"]
    assert (
        chats[0]["chat_id"] == chat["chat_id"]
        and chats[0]["title"] == "What AI Act obligations?"
        and chats[0]["collection"] == "regulacje_ai"
    )
    detail = logged.get(f"/ui-api/chats/{chat['chat_id']}").json()
    assert detail["collection"] == "regulacje_ai"
    assert detail["messages"][1]["answer"]["groups"]


def test_resume_after_new_session_has_no_sources_with_legacy_backend(
    settings, backend_log, monkeypatch
):
    # A legacy engine returns just the message history; neither process has
    # the previous frontend session's cached answers.
    monkeypatch.setattr(mock, "LEGACY_HISTORY", True)
    with TestClient(
        create_app(settings, transport=ASGIBridge(mock.app, settings))
    ) as c1:
        c1.post("/login", data={"username": "a", "password": "demo"})
        chat_id = c1.post(
            "/ui-api/ask",
            json={"question": "What obligations?", "collection": "regulacje_ai"},
        ).json()["chat_id"]
    with TestClient(
        create_app(settings, transport=ASGIBridge(mock.app, settings))
    ) as c2:
        c2.post("/login", data={"username": "a", "password": "demo"})
        detail = c2.get(f"/ui-api/chats/{chat_id}").json()
        r = c2.post(
            "/ui-api/ask", json={"question": "Follow-up", "chat_id": chat_id}
        )
        assert r.status_code == 200
    assert detail["collection"] is None and detail["messages"][1]["legacy"] is True
    sent = calls(backend_log, "add_user_message")[-1]["json"]
    assert "collection_name" not in sent and "collection_names" not in sent


def test_rate_sends_answer_id_and_scale(logged, backend_log):
    a = logged.post(
        "/ui-api/ask", json={"question": "Q", "collection": "regulacje_ai"}
    ).json()["answer"]
    r = logged.post(
        "/ui-api/rate",
        json={"answer_id": a["answer_id"], "value": 0, "comment": "Wrong page"},
    )
    assert r.status_code == 200
    sent = calls(backend_log, "rate_generative_answer")[0]["json"]
    assert (
        sent["answer_response_id"],
        sent["rate_value"],
        sent["rate_value_max"],
        sent["rate_comment"],
    ) == (a["answer_id"], 0, 1, "Wrong page")


def test_document_preview_params_and_paging(logged, backend_log):
    name = "Raport – Analiza związku Aktu w sprawie AI z prawem krajowym.pdf"  # mock backend document name
    d = logged.get(
        "/ui-api/document",
        params={"collection": "regulacje_ai", "name": name, "from_page": 14},
    ).json()
    p = calls(backend_log, "document_content")[0]["params"]
    assert (
        p["document_name"] == name
        and p["from_page"] == "14"
        and p["max_pages"] == "3"
    )
    assert (
        [x["page"] for x in d["pages"]] == [14, 15, 16]
        and d["next_page"] == 17
        and d["total_pages"] == 92
    )


def test_missing_document_maps_to_backend_error(logged):
    r = logged.get(
        "/ui-api/document", params={"collection": "regulacje_ai", "name": "Brak.pdf"}
    )
    assert r.status_code == 502 and r.json()["message"] == "Document not found"


def test_backend_down_gives_503(settings):
    app = create_app(settings, transport=OfflineTransport(settings.api_host))
    with TestClient(app) as c:
        r = c.post("/login", data={"username": "a", "password": "demo"})
        assert r.status_code == 503 and "notice-error" in r.text
        assert c.get("/ui-api/health").status_code == 503


def test_a_login_leaves_no_client_in_the_cache(settings):
    # A login builds a client of its own and closes it after the call, so the
    # cache of the interface must not keep it: the next anonymous call would
    # then be given a session which was already closed.  The probe is a call
    # of its own, on a client the interface keeps.
    app = create_app(settings, transport=ASGIBridge(mock.app, settings))
    with TestClient(app) as c:
        api = app.state.api
        assert api._clients == {}
        r = c.post(
            "/login",
            data={"username": "anna", "password": "demo"},
            follow_redirects=False,
        )
        assert r.status_code == 303 and api._clients == {}
        assert c.get("/ui-api/health").status_code == 200
        assert len(api._clients) == 1


def test_language_switch_changes_lang_param(logged, backend_log):
    logged.get("/lang/en", follow_redirects=False)
    logged.get("/ui-api/collections")
    assert calls(backend_log, "collections")[-1]["params"]["lang"] == "en"


AI, HR = "regulacje_ai", "polityki_hr"


def test_multi_collection_chat_and_followup_pass_full_scope_and_mode(
    logged, backend_log
):
    scope = {
        "collection_names": [f" {AI} ", HR, AI],
        "multi_collection_mode": "per_collection",
        "documents_by_collection": {AI: [mock.PRZ, mock.PRZ], HR: [mock.PRZ]},
    }
    response = logged.post(
        "/ui-api/ask", json={"question": "Compare the guides", **scope}
    )
    assert response.status_code == 200, response.text
    chat = response.json()
    for endpoint in ("new_chat", "add_user_message"):
        event = calls(backend_log, endpoint)[0]
        payload = event["json"]
        assert event["auth"] == "Token mock-token"
        assert payload["collection_names"] == [AI, HR]
        assert payload["multi_collection_mode"] == "per_collection"
        assert payload["search_options"]["collection_search_options"] == {
            AI: {"documents": [mock.PRZ]},
            HR: {"documents": [mock.PRZ]},
        }
        assert "documents" not in payload["search_options"]
        assert not payload["options"]["use_doc_names_in_response"]
        assert payload["options"]["system_prompt_with_enumerated_documents"]
    assert (
        "numbered sources"
        in calls(backend_log, "add_user_message")[0]["json"]["system_prompt"]
    )
    answer = chat["answer"]
    assert answer["scope_count"] == 2 and answer["cited"] and not answer["approx"]
    assert {(g["name"], g["collection_name"]) for g in answer["groups"]} == {
        (mock.PRZ, AI),
        (mock.PRZ, HR),
    }
    listed = logged.get("/ui-api/chats").json()["chats"][0]
    assert (
        listed["collection_names"] == [AI, HR]
        and listed["multi_collection_mode"] == "per_collection"
    )

    # A follow-up with all boxes checked must clear the stored filter on
    # each collection, not only on the shared/flat options.
    response = logged.post(
        "/ui-api/ask",
        json={
            **scope,
            "question": "All documents now",
            "chat_id": chat["chat_id"],
            "documents_by_collection": {AI: None, HR: None},
        },
    )
    assert response.status_code == 200, response.text
    assert len(calls(backend_log, "new_chat")) == 1
    payload = calls(backend_log, "add_user_message")[-1]["json"]
    assert payload["chat_id"] == chat["chat_id"]
    assert (
        payload["collection_names"] == [AI, HR]
        and payload["multi_collection_mode"] == "per_collection"
    )
    assert payload["search_options"]["collection_search_options"] == {
        name: {"documents": []} for name in [AI, HR]
    }
    assert mock.RAD in {g["name"] for g in response.json()["answer"]["groups"]}


def test_empty_document_group_is_skipped_and_history_restores_original_scope(
    logged, backend_log
):
    documents = {AI: [], HR: [mock.PRZ]}
    response = logged.post(
        "/ui-api/ask",
        json={
            "question": "HR guide only",
            "collection_names": [AI, HR],
            "documents_by_collection": documents,
            "multi_collection_mode": "per_collection",
        },
    )
    assert response.status_code == 200, response.text
    chat = response.json()
    assert calls(backend_log, "new_chat")[0]["json"]["collection_names"] == [AI, HR]
    add = calls(backend_log, "add_user_message")[0]["json"]
    # the group of `AI` was skipped for this question, so the turn runs in HR
    assert add["collection_names"] == [HR]
    assert add["search_options"]["collection_search_options"] == {
        HR: {"documents": [mock.PRZ]}
    }
    source = chat["answer"]["citations"]["1"]
    assert (
        source["collection_name"],
        source["name"],
        source["document_id"],
        source["page"],
    ) == (HR, mock.PRZ, 221, 2)
    detail = logged.get(f"/ui-api/chats/{chat['chat_id']}").json()
    assert detail["collection_names"] == [AI, HR]
    assert detail["multi_collection_mode"] == "per_collection"
    assert detail["documents_by_collection"] == documents


def test_fresh_frontend_session_recovers_multi_scope_sources_and_filters(
    settings, logged, backend_log
):
    # The last turn searched just the secondary collection. This reply's
    # raw citation isn't tagged as multi; history must use the query scope.
    docs = {AI: [], HR: [mock.PRZ]}
    chat = logged.post(
        "/ui-api/ask",
        json={
            "question": "Question",
            "collection_names": [AI, HR],
            "multi_collection_mode": "per_collection",
            "documents_by_collection": docs,
        },
    ).json()
    with TestClient(
        create_app(settings, transport=ASGIBridge(mock.app, settings))
    ) as fresh:
        fresh.post("/login", data={"username": "anna", "password": "demo"})
        detail = fresh.get(f"/ui-api/chats/{chat['chat_id']}").json()
        assert detail["collection_names"] == [AI, HR]
        assert detail["multi_collection_mode"] == "per_collection"
        assert detail["documents_by_collection"] == docs
        assert (
            detail["messages"][1]["answer"]["citations"]
            == chat["answer"]["citations"]
        )
        r = fresh.post(
            "/ui-api/ask",
            json={
                "question": "Follow-up",
                "chat_id": chat["chat_id"],
                "collection_names": detail["collection_names"],
                "multi_collection_mode": detail["multi_collection_mode"],
                "documents_by_collection": detail["documents_by_collection"],
            },
        )
        assert r.status_code == 200 and not r.json()["answer"]["no_sources"]
    assert len(calls(backend_log, "new_chat")) == 1
    assert calls(backend_log, "add_user_message")[-1]["json"][
        "collection_names"
    ] == [HR]


@pytest.mark.parametrize(
    ("scope", "error"),
    [
        ({"collection_names": [], "collection": AI}, "no_collection"),
        ({"collection_names": [" "]}, "no_collection"),
        (
            {
                "collection_names": [AI, HR],
                "documents_by_collection": {AI: [], HR: []},
            },
            "no_documents",
        ),
        (
            {
                "collection_names": [AI, HR],
                "documents_by_collection": {"other": [mock.PRZ]},
            },
            "invalid_document_scope",
        ),
        (
            {"collection_names": [AI, HR], "documents": [mock.PRZ]},
            "invalid_document_scope",
        ),
    ],
)
def test_rejects_empty_and_mismatched_multi_scope_before_backend_call(
    logged, backend_log, scope, error
):
    r = logged.post("/ui-api/ask", json={"question": "Q", **scope})
    assert r.status_code == 400 and r.json()["error"] == error
    assert not calls(backend_log, "new_chat") and not calls(
        backend_log, "add_user_message"
    )


def test_single_document_filter_can_be_cleared_in_follow_up(logged, backend_log):
    chat = logged.post(
        "/ui-api/ask",
        json={"question": "Q", "collection_names": [AI], "documents": [mock.PRZ]},
    ).json()
    r = logged.post(
        "/ui-api/ask",
        json={
            "question": "Q2",
            "collection": AI,
            "chat_id": chat["chat_id"],
            "documents": None,
        },
    )
    assert r.status_code == 200
    payload = calls(backend_log, "add_user_message")[-1]["json"]
    assert payload["collection_names"] == [AI]
    assert payload["search_options"]["documents"] == []
    assert mock.RAD in {g["name"] for g in r.json()["answer"]["groups"]}


def test_configured_filters_are_preserved_with_no_checkbox_filter(
    settings, logged, backend_log
):
    settings.search_options.update(
        collection_search_options={
            AI: {"documents": [mock.PRZ]},
            HR: {"documents": []},
        },
        documents=[mock.RAD],
    )
    r = logged.post(
        "/ui-api/ask", json={"question": "Q", "collection_names": [AI, HR]}
    )
    assert r.status_code == 200
    sent = calls(backend_log, "add_user_message")[-1]["json"]["search_options"]
    assert sent == settings.search_options and "multi_collection_mode" not in sent
    # Explicit select-all restores frontend defaults, including an explicitly
    # empty per-collection setting overriding the flat one.
    r = logged.post(
        "/ui-api/ask",
        json={
            "question": "Q2",
            "chat_id": r.json()["chat_id"],
            "collection_names": [AI, HR],
            "documents_by_collection": {AI: None, HR: None},
        },
    )
    assert r.status_code == 200
    assert (
        calls(backend_log, "add_user_message")[-1]["json"]["search_options"]
        == settings.search_options
    )


def test_skipping_one_group_keeps_default_filter_of_untouched_group(
    settings, logged, backend_log
):
    settings.search_options["collection_search_options"] = {
        HR: {"documents": [mock.PRZ]}
    }
    r = logged.post(
        "/ui-api/ask",
        json={
            "question": "Q",
            "collection_names": [AI, HR],
            "documents_by_collection": {AI: []},
        },
    )
    assert r.status_code == 200
    sent = calls(backend_log, "add_user_message")[0]["json"]
    assert sent["collection_names"] == [HR]
    assert sent["search_options"]["collection_search_options"] == {
        HR: {"documents": [mock.PRZ]}
    }
    assert {g["name"] for g in r.json()["answer"]["groups"]} == {mock.PRZ}
