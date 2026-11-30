"""
Browser test of the settings saved on a collection (app.js, initCollectionSettings).

The smoke test checks the server side; this one drives the parameters panel in
a real (headless) Chromium against the mocked SSE backend: switching the
collection loads its saved settings, a change is reported as unsaved, the
button saves the panel (in several collections after a confirmation), the
address and the reload keep the selection, and a refusal of the engine is shown.
It also checks the category and document pickers in Search and Chat.

It is optional - Playwright is not a dependency of the UI:

    .venv/bin/pip install playwright httpx
    .venv/bin/python -m playwright install chromium
    .venv/bin/python tests/browser_collection_settings.py

Without Playwright it says so and exits with 0.
"""

import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

UI_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(UI_DIR))
os.chdir(UI_DIR)

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover - optional dependency
    print("Playwright is not installed: the browser test is skipped.")
    sys.exit(0)

from tests import mock_sse_backend as mock  # noqa: E402

backend = mock.start_mock_backend()
host = f"http://127.0.0.1:{backend.server_address[1]}"
config = {
    "api_hosts": {
        "conversational_search": {
            "host": host,
            "ep": {"conversation_with_model": "api/c"},
        },
        "semantic_search_engine": {
            "host": host,
            "ep": {
                key: f"api/{key}"
                for key in (
                    "login new_collection collections generative_models embedders "
                    "rerankers categories documents search_with_options "
                    "generative_answer rate_generative_answer upload_and_index_files"
                ).split()
            },
        },
    }
}
config_file = Path(tempfile.gettempdir()) / "e2e-ui-configuration.json"
config_file.write_text(json.dumps(config), encoding="utf-8")
os.environ["UI_CONFIG_PATH"] = str(config_file)

import uvicorn  # noqa: E402
import server  # noqa: E402

sock = socket.socket()
sock.bind(("127.0.0.1", 0))
port = sock.getsockname()[1]
sock.close()
ui = uvicorn.Server(
    uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="warning")
)
threading.Thread(target=ui.run, daemon=True).start()
for _ in range(100):
    if ui.started:
        break
    time.sleep(0.05)
BASE = f"http://127.0.0.1:{port}"

FAILURES = []
JS_ERRORS = []


def check(name, condition, extra=""):
    print(
        f"[{'PASS' if condition else 'FAIL'}] {name}{'' if condition else ' -> ' + str(extra)}"
    )
    if not condition:
        FAILURES.append(name)


def panel(page):
    return page.evaluate("""() => {
          const p = document.querySelector('[data-params]');
          const v = (n) => { const f = p.querySelector(`[name="${n}"]`); if (!f) return null;
            if (f.type === 'checkbox') return f.checked;
            if (f.multiple) return Array.from(f.selectedOptions, o => o.value);
            return f.value; };
          return {
            results_count: v('results_count'), hybrid_search: v('hybrid_search'),
            rerank_results: v('rerank_results'), min_similarity: v('min_similarity'),
            qa_gen_model: v('qa_gen_model'), temperature: v('temperature'),
            set_max_new_tokens: v('set_max_new_tokens'), max_new_tokens: v('max_new_tokens'),
            categories: v('categories'), primary: p.querySelector('[name=collection_name]').value,
            checked: Array.from(document.querySelectorAll("[data-coll-list] input[name='collection_names']:checked"), c => c.value),
            status: document.querySelector('[data-settings-status]').textContent,
            bar: document.querySelector('[data-settings-bar]').className,
            barHidden: document.querySelector('[data-settings-bar]').hidden,
            button: document.querySelector('[data-settings-save-label]').textContent,
            buttonDisabled: document.querySelector('[data-settings-save]').disabled,
            maxRowHidden: document.getElementById('max_new_tokens_row').classList.contains('hidden'),
            tempOutput: document.querySelector('input[name=temperature]').closest('.field-slider').querySelector('output').textContent,
            catsDisabled: document.querySelector('select[name=categories]').disabled,
            scope: Array.from(document.querySelectorAll('[data-multi-coll-scope] li'), li => li.textContent),
            scopeHidden: document.querySelector('[data-multi-coll-scope]').hidden,
          };
        }""")


def toggle(page, name):
    page.locator(f"[data-coll-list] label[data-coll-name='{name}']").click()


def settle(page, ms=400):
    page.wait_for_timeout(ms)


def wait_for_filters(page, document="a.pdf"):
    page.locator(f'select[name="documents"] option[value="{document}"]').wait_for(
        state="attached"
    )
    page.locator("[data-filter-collections]:not([aria-busy])").wait_for(
        state="attached"
    )


def options(page, name):
    return page.locator(f'select[name="{name}"] option').evaluate_all(
        "opts => opts.map(option => option.value)"
    )


def pick_filter(page, name, value):
    page.locator('[data-group="filters"]').evaluate("group => group.open = true")
    page.locator(f'select[name="{name}"] + .picker [data-value="{value}"]').click()


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page()
    page.on("pageerror", lambda error: JS_ERRORS.append(str(error)))
    # A refused saving answers 502 on purpose: the network log of the browser
    # is not an error of app.js
    page.on(
        "console",
        lambda msg: (
            JS_ERRORS.append(msg.text)
            if msg.type == "error" and "Failed to load resource" not in msg.text
            else None
        ),
    )

    page.goto(f"{BASE}/login")
    page.fill("input[name=username]", "user")
    page.fill("input[name=password]", "pass")
    page.click("button[type=submit]")
    page.wait_for_url("**/search**")

    # 1. A collection without saved settings: the defaults
    page.goto(f"{BASE}/search?collection_name=user_col")
    settle(page)
    state = panel(page)
    check("the bar is shown with JavaScript", state["barHidden"] is False, state)
    check(
        "a collection without saved settings shows the defaults",
        state["results_count"] == "8"
        and state["hybrid_search"] is True
        and state["rerank_results"] is False
        and "no saved settings" in state["status"]
        and state["button"] == "Save in collection",
        state,
    )

    # 2. Switching to a collection with saved settings loads them
    toggle(page, "user_col")
    toggle(page, "user_manuals")
    settle(page, 800)
    state = panel(page)
    check(
        "switching the collection loads its saved settings",
        state["checked"] == ["user_manuals"]
        and state["primary"] == "user_manuals"
        and state["results_count"] == "15"
        and state["hybrid_search"] is False
        and state["rerank_results"] is True
        and state["min_similarity"] == "0.35"
        and state["qa_gen_model"] == "qwen-7b"
        and state["temperature"] == "0.2"
        and state["tempOutput"] == "0.2"
        and state["set_max_new_tokens"] is True
        and state["maxRowHidden"] is False
        and state["max_new_tokens"] == "512",
        state,
    )
    check(
        "its saved category is selected once the options arrive",
        state["categories"] == ["b"],
        state,
    )
    check(
        "the bar tells the settings are the saved ones",
        "Settings saved in “Instrukcje”" in state["status"]
        and "is-saved" in state["bar"]
        and "is-dirty" not in state["bar"],
        state,
    )

    # 3. A change makes the panel differ from the saved settings
    page.fill("input[name=results_count]", "20")
    page.dispatch_event("input[name=results_count]", "input")
    settle(page, 200)
    state = panel(page)
    check(
        "a changed value is reported as unsaved",
        "Unsaved changes." in state["status"] and "is-dirty" in state["bar"],
        state,
    )

    # 4. Saving
    page.click("[data-settings-save]")
    page.wait_for_function(
        "() => document.querySelector('[data-settings-status]').textContent.includes('Settings saved in')"
        " && !document.querySelector('[data-settings-bar]').classList.contains('is-busy')"
    )
    state = panel(page)
    manuals = next(c for c in mock.COLLECTIONS if c["name"] == "user_manuals")
    saved_search = manuals["metadata_json"]["default_search_options"]
    check(
        "the save button stores the panel in the collection",
        saved_search["max_results"] == 20
        and saved_search["categories"] == ["b"]
        and saved_search["hybrid_search"] is False
        and manuals["metadata_json"]["default_generation_options"]["max_new_tokens"]
        == 512
        and "is-dirty" not in state["bar"],
        f"{state} {manuals['metadata_json']}",
    )

    # 5. Back and forth: every collection loads its own settings
    toggle(page, "user_manuals")
    toggle(page, "user_col")
    settle(page, 800)
    state = panel(page)
    check(
        "the other collection brings its own (default) settings back",
        state["results_count"] == "8"
        and state["hybrid_search"] is True
        and state["rerank_results"] is False
        and state["categories"] == []
        and state["set_max_new_tokens"] is False
        and state["maxRowHidden"] is True,
        state,
    )
    toggle(page, "user_col")
    toggle(page, "user_manuals")
    settle(page, 800)
    state = panel(page)
    check(
        "switching back loads the freshly saved settings",
        state["results_count"] == "20" and state["categories"] == ["b"],
        state,
    )

    # 6. Several collections: merged settings, filters per collection
    toggle(page, "user_col")
    settle(page, 800)
    state = panel(page)
    check(
        "two collections show the merged settings",
        sorted(state["checked"]) == ["user_col", "user_manuals"]
        and state["results_count"] == "20"
        and state["min_similarity"] == "0.35"
        and state["hybrid_search"] is True
        and state["rerank_results"] is True
        and state["catsDisabled"] is False
        and "merged" in state["status"]
        and state["button"] == "Save in 2 collections",
        state,
    )
    check(
        "the filters each collection keeps are listed",
        state["scopeHidden"] is False
        and state["scope"] == ["Instrukcje: 1 category"],
        state,
    )

    check(
        "Search pickers show categories and documents from both collections",
        options(page, "categories") == ["a", "b", "c", "manuals"]
        and options(page, "documents") == ["a.pdf", "b.pdf", "manual.pdf"],
    )
    toggle(page, "user_manuals")
    wait_for_filters(page)
    check(
        "removing a secondary collection removes its filter options",
        panel(page)["primary"] == "user_col"
        and options(page, "categories") == ["a", "b", "c"]
        and options(page, "documents") == ["a.pdf", "b.pdf"],
    )
    # Add the secondary collection using the bulk action on the filtered list.
    page.fill("[data-coll-filter]", "Instrukcje")
    page.click("[data-coll-select-all]")
    page.fill("[data-coll-filter]", "")
    wait_for_filters(page, "manual.pdf")
    pick_filter(page, "categories", "manuals")
    pick_filter(page, "documents", "manual.pdf")
    check(
        "adding a secondary collection without changing the primary makes its filters selectable",
        panel(page)["primary"] == "user_col"
        and panel(page)["categories"] == ["manuals"],
    )

    # 7. Saving in two collections asks first
    page.click("[data-settings-save]")
    page.wait_for_selector("#confirm-dialog[open]")
    dialog_text = page.locator("#confirm-dialog").inner_text()
    check(
        "saving in several collections opens the confirmation dialog",
        "replace the saved settings of 2 collections" in dialog_text
        and "Moje dokumenty, Instrukcje" in dialog_text,
        dialog_text,
    )
    page.click("#confirm-dialog [data-confirm-ok]")
    page.wait_for_function(
        "() => document.querySelector('[data-settings-status]').textContent.includes('Settings saved in 2 collections')"
    )
    user_col = next(c for c in mock.COLLECTIONS if c["name"] == "user_col")
    check(
        "both collections got the settings, their filters stayed",
        user_col["metadata_json"]["default_search_options"]["max_results"] == 20
        and "categories" not in user_col["metadata_json"]["default_search_options"]
        and "documents" not in user_col["metadata_json"]["default_search_options"]
        and manuals["metadata_json"]["default_search_options"]["categories"]
        == saved_search["categories"]
        and manuals["metadata_json"]["default_search_options"]["documents"]
        == saved_search["documents"],
        (user_col["metadata_json"], manuals["metadata_json"]),
    )

    # 8. The remembered panel comes back after a reload (same selection)
    page.reload()
    settle(page, 800)
    state = panel(page)
    check(
        "picking another selection drops the collection from the address",
        "collection_name" not in page.url,
        page.url,
    )
    check(
        "a reload keeps the selection and its panel",
        sorted(state["checked"]) == ["user_col", "user_manuals"]
        and state["results_count"] == "20"
        and state["categories"] == ["manuals"]
        and page.locator('select[name="documents"] option:checked').get_attribute(
            "value"
        )
        == "manual.pdf",
        state,
    )

    # 9. A collection card link wins over the remembered selection
    page.goto(f"{BASE}/search?collection_name=user_notes")
    settle(page, 800)
    state = panel(page)
    check(
        "a collection named in the address is the whole selection",
        state["checked"] == ["user_notes"]
        and state["primary"] == "user_notes"
        and state["results_count"] == "8",
        state,
    )

    # 10. The chat page has the same bar
    page.goto(f"{BASE}/chat?collection_name=user_manuals")
    settle(page, 800)
    state = panel(page)
    check(
        "the chat panel loads and saves the settings too",
        state["barHidden"] is False
        and state["results_count"] == "20"
        and "Settings saved in “Instrukcje”" in state["status"],
        state,
    )

    # No form has been submitted for this selection. The server remembers
    # user_col + user_manuals; the browser must fetch options for the actual
    # user_col + user_strict selection even though the primary is unchanged.
    page.goto(f"{BASE}/chat?collection_name=user_col")
    toggle(page, "user_strict")
    wait_for_filters(page, "strict.pdf")
    pick_filter(page, "categories", "strict")
    pick_filter(page, "documents", "strict.pdf")
    page.reload()
    wait_for_filters(page, "strict.pdf")
    check(
        "Chat reload restores secondary collection filters from browser storage",
        panel(page)["checked"] == ["user_col", "user_strict"]
        and panel(page)["categories"] == ["strict"]
        and options(page, "categories") == ["a", "b", "c", "strict"]
        and options(page, "documents") == ["a.pdf", "b.pdf", "strict.pdf"],
    )
    page.fill("[data-chat-input]", "Pytanie o wybrane dokumenty")
    with page.expect_response(
        lambda response: response.url.endswith("/chat/ask")
    ) as ask:
        page.click("[data-chat-send]")
    sent = next(
        req["body"]
        for req in reversed(mock.REQUEST_LOG)
        if req["path"].endswith("/add_user_message")
    )
    check(
        "Chat submits the chosen options from the secondary collection",
        ask.value.json().get("status") is True
        and sent.get("search_options", {}).get("categories") == ["strict"]
        and sent.get("search_options", {}).get("documents") == ["strict.pdf"],
        sent,
    )

    # Simulate an old request that resolves late, even after being aborted.
    page.evaluate(
        """() => {
      const fetchOptions = window.fetch;
      window.fetch = (url, options) => {
        if (url.startsWith('/api/options?') && url.includes('user_manuals')) {
          return new Promise(resolve => {
            window.releaseOldOptions = () => resolve(new Response(JSON.stringify({
              status: true, body: {categories: ['manuals'], documents: ['manual.pdf']}
            })));
          });
        }
        return fetchOptions(url, options);
      };
    }"""
    )
    toggle(page, "user_manuals")
    page.wait_for_function("() => typeof window.releaseOldOptions === 'function'")
    toggle(page, "user_manuals")
    wait_for_filters(page, "strict.pdf")
    page.evaluate("() => window.releaseOldOptions()")
    settle(page, 100)
    check(
        "a stale response after a secondary collection change is ignored",
        options(page, "categories") == ["a", "b", "c", "strict"]
        and options(page, "documents") == ["a.pdf", "b.pdf", "strict.pdf"],
    )
    page.click("[data-coll-clear]")
    check(
        "clearing the collection selection empties both filter pickers",
        not options(page, "categories") and not options(page, "documents"),
    )

    # 11. A refused saving shows the error of the engine
    page.goto(f"{BASE}/search?collection_name=user_live")
    settle(page, 800)
    page.click("[data-settings-save]")
    page.wait_for_function(
        "() => document.querySelector('[data-settings-bar]').classList.contains('is-error')"
    )
    state = panel(page)
    check(
        "an engine refusal is shown in the bar",
        "Only the owner of the collection can change its settings."
        in state["status"],
        state,
    )
    browser.close()

check("no JavaScript errors", not JS_ERRORS, JS_ERRORS)
print()
print(
    f"{len(FAILURES)} failing: {FAILURES}"
    if FAILURES
    else "All browser checks passed."
)
ui.should_exit = True
sys.exit(1 if FAILURES else 0)
