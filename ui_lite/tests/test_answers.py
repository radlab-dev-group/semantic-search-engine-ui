from app.core.answers import Fragment, build_answer, extract_results

A = "Annual report 2025.pdf"
B = "Security policy.docx"


def frags():
    return [
        Fragment(B, 3, "Passwords change every 90 days.", "", "", 0.9),
        Fragment(A, 12, "Revenue grew by 8%.", "", "", 0.8),
        Fragment(A, 14, "Costs fell.", "", "", 0.5),
    ]


def test_footnotes_numbered_in_order_of_first_citation():
    out = build_answer(f"Revenue grew [{A}]. Passwords change often [{B}].", frags())
    assert [g["name"] for g in out["groups"]] == [A, B]
    assert 'data-fn="1"' in out["html"] and 'data-fn="2"' in out["html"]
    assert out["plain"] == "Revenue grew[1]. Passwords change often[2]."
    assert out["cited"] is True


def test_footnote_page_is_best_scored_fragment_and_pages_listed():
    out = build_answer(f"Result [{A}].", frags())
    a = out["groups"][0]
    assert (
        a["page"] == 12
        and a["pages"] == [12, 14]
        and a["quote"] == "Revenue grew by 8%."
    )


def test_name_without_extension_and_case_matches():
    out = build_answer("Result [annual report 2025].", frags())
    assert 'data-fn="1"' in out["html"]


def test_unmatched_brackets_are_kept_and_uncited_documents_listed():
    out = build_answer("See [section 3] and [unknown file.pdf].", frags())
    assert "[section 3]" in out["plain"] and "[unknown file.pdf]" in out["plain"]
    assert out["cited"] is False
    assert [g["name"] for g in out["groups"]] == [B, A]  # relevance order


def test_several_names_in_one_bracket():
    out = build_answer(f"Both documents [{A}; {B}].", frags())
    assert out["plain"].endswith("[1][2].")


def test_raw_html_from_model_is_escaped_and_tables_render():
    out = build_answer(
        f"<script>alert(1)</script>\n\n| a | b |\n|---|---|\n| x | y [{A}] |",
        frags(),
    )
    assert "<script>" not in out["html"] and "&lt;script&gt;" in out["html"]
    assert "<table>" in out["html"] and 'class="fn approx"' in out["html"]


def test_extract_results_accepts_dict_of_index_and_reads_answer_id():
    body = {
        "last_state": [
            {
                "rag_message_state": {
                    "sse_response": {
                        "detailed_results_json": {
                            "0": {
                                "document_name": A,
                                "page_number": 2,
                                "text_str": "x",
                                "score_normalized": 0.5,
                            }
                        }
                    },
                    "sse_answer": {"id": 77},
                }
            }
        ]
    }
    fragments, answer_id, ran = extract_results(body)
    assert len(fragments) == 1 and fragments[0].page == 2 and answer_id == 77 and ran


def test_extract_results_without_rag_state():
    assert extract_results({"last_state": None}) == ([], None, False)


def test_numbered_sources_keep_engine_numbers_and_distinguish_collections():
    citations = [
        {
            "n": 8,
            "document_name": f"[Beta] {A}",
            "original_document_name": A,
            "document_id": 20,
            "collection_name": "beta",
            "page_number": 2,
            "text_str": "Beta passage.",
        },
        {
            "n": 4,
            "document_name": f"[Alpha] {A}",
            "original_document_name": A,
            "document_id": 10,
            "collection_name": "alpha",
            "page_number": 12,
            "text_str": "Alpha passage.",
        },
        {
            "n": 5,
            "document_name": f"[Alpha] {A}",
            "original_document_name": A,
            "document_id": 10,
            "collection_name": "alpha",
            "page_number": 14,
            "text_str": "Next passage.",
        },
    ]
    text = "Two collections [8][4]. Another page [5]. No match [17]."
    out = build_answer(text, frags(), citations)
    assert out["plain"] == text
    assert out["cited"] and not out["approx"]
    assert 'class="fn" data-fn="8"' in out["html"]
    assert "[17]" in out["html"] and 'data-fn="17"' not in out["html"]
    assert [
        (g["name"], g["collection_name"], g["numbers"]) for g in out["groups"]
    ] == [(A, "alpha", [4, 5]), (A, "beta", [8])]
    assert out["citations"]["5"]["page"] == 14
    assert out["citations"]["5"]["quote"] == "Next passage."
    assert out["citations"]["8"]["document_id"] == 20


def test_numbered_buttons_only_in_markdown_prose():
    citations = [
        {
            "n": 1,
            "document_name": 'Report "Q".pdf',
            "collection_display_name": '<Test "Collection">',
        }
    ]
    out = build_answer(
        '`[1]` [See "[1]"](https://example.org) \\[1] <span>\n\n'
        "| claim | source |\n|---|---|\n| Text | [1] |",
        [],
        citations,
    )
    assert out["html"].count('data-fn="1"') == 1
    assert "<code>[1]</code>" in out["html"] and "<table>" in out["html"]
    assert (
        "<span>" not in out["html"]
        and "&lt;Test &quot;Collection&quot;&gt;" in out["html"]
    )


def test_unqualified_duplicate_legacy_name_is_not_linked_to_an_arbitrary_collection():
    rows = [
        Fragment(A, 1, "Alpha", "", "", 0.5, collection_name="alpha"),
        Fragment(A, 2, "Beta", "", "", 0.8, collection_name="beta"),
    ]
    out = build_answer(f"Result [{A}].", rows)
    assert not out["cited"] and out["documents_used"] == 2
