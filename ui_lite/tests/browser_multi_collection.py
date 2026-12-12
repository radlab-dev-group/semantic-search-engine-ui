"""Optional Chromium tests: python -m pytest -q tests/browser_multi_collection.py."""

from __future__ import annotations

import socket
import threading
import time

import pytest
import uvicorn

from app.main import create_app
from tests.conftest import calls
from tests.mock_backend import server as mock
from tests.sse_transport import ASGIBridge

pw = pytest.importorskip("playwright.sync_api")
expect = pw.expect
AI, HR = "regulacje_ai", "polityki_hr"


@pytest.fixture
def front_url(settings, backend_log):
    app = create_app(settings, transport=ASGIBridge(mock.app, settings))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        host, port = sock.getsockname()
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while (
                not server.started
                and thread.is_alive()
                and time.monotonic() < deadline
            ):
                time.sleep(0.01)
            assert server.started, "Lite did not start"
            yield f"http://{host}:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=5)


@pytest.fixture(scope="module")
def browser():
    with (
        pw.sync_playwright() as playwright,
        playwright.chromium.launch() as chromium,
    ):
        yield chromium


@pytest.fixture
def page(browser):
    context = browser.new_context(viewport={"width": 1380, "height": 850})
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    yield page
    context.close()
    assert not errors


def login(page, url):
    page.goto(url + "/login")
    page.locator("input[name=username]").fill("anna")
    page.locator("input[name=password]").fill("demo")
    page.locator("button[type=submit]").click()
    expect(page.locator("#scope-picker")).to_be_visible()
    expect(page.locator(".send")).to_be_enabled()


def choose_both(page, mode="per_collection"):
    page.locator("#scope-picker").click()
    page.locator("#base-all").click()
    page.locator("#base-mode").select_option(mode)
    page.locator("#base-apply").click()


def ask(page, question):
    expect(page.locator(".send")).to_be_enabled()
    page.locator("#q").fill(question)
    with page.expect_response(lambda r: r.url.endswith("/ui-api/ask")) as reply:
        page.locator(".send").click()
    response = reply.value
    assert response.ok, response.text()
    expect(page.locator(".msg-assistant").last).to_be_visible()
    return response.json()


def test_picker_filters_and_remembers_selection(page, front_url):
    page.add_init_script(f"localStorage.setItem('rag-base', '{HR}')")
    login(page, front_url)
    expect(page.locator("#scope-picker b")).to_have_text("Polityki HR")
    page.locator("#scope-picker").click()
    picker = page.get_by_role("dialog", name="Wybierz kolekcje")
    expect(picker.locator(f"[data-base-check={HR}]")).to_be_checked()
    page.locator("#base-filter").press_sequentially("regulacje")
    expect(picker.get_by_role("checkbox")).to_have_count(1)
    expect(picker.locator(f"[data-base-check={AI}]")).not_to_be_checked()
    page.locator("#base-all").click()
    expect(picker.locator(f"[data-base-check={AI}]")).to_be_checked()
    page.locator("#base-filter").fill("no such collection")
    expect(picker.get_by_role("checkbox")).to_have_count(0)
    expect(page.locator("#base-all")).to_be_disabled()
    page.locator("#base-clear").click()
    expect(page.locator("#base-apply")).to_be_disabled()
    page.locator("#base-filter").fill("")
    page.locator("#base-all").click()
    page.locator("#base-mode").select_option("per_collection")
    page.locator("#base-apply").click()
    expect(page.locator("#scope-picker")).to_have_attribute(
        "title", "Polityki HR, Regulacje AI"
    )
    expect(page.locator(".doc-group")).to_have_count(2)
    page.reload()
    expect(page.locator("#scope-picker b")).to_have_text("Kolekcje: 2")
    page.goto(front_url + "/lang/en?next=/")
    expect(page.locator("#scope-picker b")).to_have_text("Collections: 2")
    page.locator("#scope-picker").click()
    expect(page.get_by_role("dialog", name="Choose collections")).to_be_visible()
    expect(page.locator("#base-mode")).to_have_value("per_collection")
    page.keyboard.press("Escape")
    expect(page.locator("#scope-picker")).to_be_focused()


def test_chat_scopes_history_and_exact_source_previews(page, front_url, backend_log):
    login(page, front_url)
    choose_both(page)
    expect(page.locator(".doc-group")).to_have_count(2)
    page.locator("#docfilter").fill("przewodnik")
    expect(page.locator(".doc-row")).to_have_count(2)
    page.locator("#docfilter").fill("")
    chat = ask(page, "Porównaj dokumenty w obu kolekcjach")
    chat_id = chat["chat_id"]
    new = calls(backend_log, "new_chat")[0]["json"]
    turn = calls(backend_log, "add_user_message")[0]["json"]
    assert new["collection_names"] == turn["collection_names"] == [AI, HR]
    assert (
        new["multi_collection_mode"]
        == turn["multi_collection_mode"]
        == "per_collection"
    )
    assert "collection_search_options" not in turn["search_options"]
    expect(
        page.locator(".source-collection").get_by_text("Polityki HR").first
    ).to_be_visible()
    hr = next(
        n
        for n, ref in chat["answer"]["citations"].items()
        if ref["collection_name"] == HR and ref["name"] == mock.PRZ
    )
    page.locator(f".fn[data-fn='{hr}']").click()
    expect(page.locator(".doc-meta")).to_contain_text("Polityki HR")
    expect(page.locator(".doc-meta")).to_contain_text("Strona 2 z 8")
    expect(page.locator("#hl")).to_have_text(mock.HR_GUIDE)
    page.locator("[data-act=more-pages]").click()
    expect(page.locator(".doc-page")).to_have_count(6)
    previews = [e["params"] for e in calls(backend_log, "document_content")]
    assert [
        (e["collection_name"], e["document_id"], e["from_page"]) for e in previews
    ] == [(HR, "221", "2"), (HR, "221", "5")]
    page.locator(".panel-head [data-act=back]").click()

    page.locator(f"[data-doc-select-group={AI}]").uncheck()
    hr_only = ask(page, "Tylko dokumenty HR")
    assert hr_only["chat_id"] == chat_id
    turn = calls(backend_log, "add_user_message")[-1]["json"]
    assert turn["collection_name"] == HR and "collection_names" not in turn
    assert "collection_search_options" not in turn["search_options"]
    assert {g["collection_name"] for g in hr_only["answer"]["groups"]} == {HR}

    # A separate authenticated session must reconstruct the same scope from
    # GET chats, not just from the cache in the session which submitted it.
    page.context.clear_cookies()
    login(page, front_url)
    page.locator(f"[data-chat='{chat_id}']").click()
    expect(page.locator(f"[data-doc-select-group={AI}]")).not_to_be_checked()
    expect(page.locator(f"[data-doc-select-group={HR}]")).to_be_checked()
    expect(page.locator(".msg-assistant")).to_have_count(2)
    page.locator(".msg-assistant").last.locator(".fn").first.click()
    expect(page.locator(".doc-meta")).to_contain_text("Polityki HR")
    page.locator(".panel-head [data-act=back]").click()
    page.locator("#selall").check()
    chat_all = ask(page, "Znowu wszystkie dokumenty")
    assert chat_all["chat_id"] == chat_id
    assert len(calls(backend_log, "new_chat")) == 1
    turn = calls(backend_log, "add_user_message")[-1]["json"]
    assert turn["collection_names"] == [AI, HR]
    assert turn["search_options"]["collection_search_options"] == {
        name: {"documents": []} for name in [AI, HR]
    }

    def change_scope():
        page.locator("#scope-picker").click()
        page.locator(f"[data-base-check={HR}]").uncheck()
        page.locator("#base-apply").click()
        expect(page.get_by_role("alertdialog")).to_be_visible()

    change_scope()
    page.locator("[data-d=cancel]").click()
    expect(page.locator(".msg-assistant")).to_have_count(3)
    expect(page.locator("#scope-picker b")).to_have_text("Kolekcje: 2")
    change_scope()
    page.locator("[data-d=ok]").click()
    expect(page.locator(".msg-assistant")).to_have_count(0)
    expect(page.locator("#scope-picker b")).to_have_text("Regulacje AI")
    assert len(calls(backend_log, "new_chat")) == 1  # starts on the next question
    expect(page.locator(f"[data-chat='{chat_id}']")).to_be_visible()
    page.locator(f"[data-chat='{chat_id}']").click()
    expect(page.locator("#scope-picker b")).to_have_text("Kolekcje: 2")
    expect(page.locator(".msg-assistant")).to_have_count(3)


def test_partial_load_failure_and_empty_selection_do_not_send(
    page, front_url, backend_log
):
    login(page, front_url)
    url = f"**/ui-api/documents?collection={HR}"
    page.route(
        url, lambda route: route.fulfill(status=503, json={"error": "unavailable"})
    )
    choose_both(page, mode="global_limit")
    expect(page.locator(".panel [data-act=retry-docs]")).to_be_visible()
    expect(page.locator(".send")).to_be_disabled()
    page.locator("#q").fill("Nie powinna wyjść bez listy dokumentów")
    page.locator("#q").press("Enter")
    assert not calls(backend_log, "add_user_message")
    page.unroute(url)
    page.locator(".panel [data-act=retry-docs]").click()
    expect(page.locator(".doc-group")).to_have_count(2)
    expect(page.locator(".send")).to_be_enabled()
    page.locator("#selall").uncheck()
    expect(page.locator(".send")).to_be_disabled()
    expect(page.locator(".composer-hint")).to_contain_text(
        "Zaznacz co najmniej jeden dokument"
    )
    page.locator("#q").press("Enter")
    assert not calls(backend_log, "add_user_message")
