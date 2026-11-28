"""Turns the `add_user_message` response into a display answer.

Approximate footnotes: the model receives an instruction to put the document name in
square brackets after a sentence (`citation_instruction` in the configuration). Here we match those
names against `detailed_results_json`, number the documents in order of first citation, and use the
highest-scoring page of a fragment from that document as the footnote page.
"""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from core.markdown import render_markdown
from markdown_it import MarkdownIt

_md = MarkdownIt(
    "commonmark", {"html": False, "linkify": False, "typographer": False}
).enable("table")

# A citation is either a plain document name ([doc.pdf]), a list of names
# ([a.pdf; b.pdf]), or a collection-annotated name ([[Kolekcja: HR] doc.pdf]).
# The inner group also accepts several annotated names separated by ";" so a
# sentence supported by two collections is still one footnote group.
CITATION_RE = re.compile(
    r"\s?\[((?:\[[^\[\]\n]{1,120}\][^\[\]\n]{0,240}|[^\[\]\n]{1,240}){1,8})\]"
)
PLACEHOLDER = "⁣FN{}⁣"
PLACEHOLDER_RE = re.compile(r"⁣FN(\d+)(?::(\d+))?⁣")


@dataclass
class Fragment:
    document_name: str
    page: int | None
    text: str
    left: str
    right: str
    score: float
    citation_number: int | None = None
    chunk: int | None = None
    result_id: int | None = None
    collection_name: str | None = None
    collection_display_name: str | None = None
    original_document_name: str | None = None


@dataclass
class SourceGroup:
    n: int
    name: str
    fragments: list[Fragment] = field(default_factory=list)
    collection_name: str | None = None
    collection_display_name: str | None = None

    @property
    def best(self) -> Fragment:
        return self.fragments[0]

    @property
    def pages(self) -> list[int]:
        return sorted({f.page for f in self.fragments if f.page is not None})

    def as_dict(self) -> dict[str, Any]:
        coll_name = self.collection_name or (
            self.best.collection_name if self.fragments else None
        )
        coll_disp = self.collection_display_name or (
            self.best.collection_display_name if self.fragments else None
        )
        if not coll_disp and self.name.startswith("[") and "]" in self.name:
            coll_disp = self.name[1 : self.name.index("]")].strip()
        display_name = self.name
        if self.name.startswith("[") and "] " in self.name:
            display_name = self.name[self.name.index("] ") + 2 :]

        return {
            "n": self.n,
            "name": self.name,
            "display_name": display_name,
            "original_document_name": (
                self.best.original_document_name
                if self.fragments
                else None
            ) or display_name,
            "collection_name": coll_name,
            "collection_display_name": coll_disp,
            "stem": stem(display_name),
            "filetype": filetype(display_name),
            "pages": self.pages,
            "page": self.best.page,
            "quote": self.best.text,
            "fragments_count": len(self.fragments),
            "fragments": [
                {
                    "index": idx,
                    "page": f.page,
                    "chunk": f.chunk,
                    "result_id": f.result_id,
                    "text": f.text,
                    "left": f.left,
                    "right": f.right,
                    "score": f.score,
                    "citation_number": f.citation_number,
                    "collection_name": f.collection_name,
                    "collection_display_name": f.collection_display_name,
                    "original_document_name": f.original_document_name,
                }
                for idx, f in enumerate(self.fragments)
            ],
        }


def stem(name: str) -> str:
    return re.sub(r"\.[A-Za-z0-9]{1,5}$", "", name)


def filetype(name: str) -> str:
    m = re.search(r"\.([A-Za-z0-9]{1,5})$", name)
    return m.group(1).upper() if m else ""


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(
        r"\[\s*(?:kolekcja|collection\s*:)?\s*[^\]]+\]", "", text, flags=re.I
    )
    text = re.sub(r"^(?:kolekcja|collection)\s*:\s*", "", text, flags=re.I)
    text = stem(text.strip().strip("\"„”'«»[]").strip())
    return re.sub(r"[\s_\-–—]+", " ", text).strip()


def extract_state_results(state: Any) -> tuple[list[Fragment], int | None, bool]:
    """Extract fragments, `sse_answer.id` (for rating), and whether RAG ran from a `MessageState` dict."""
    if isinstance(state, list):
        state = state[0] if state else {}
    if not isinstance(state, dict):
        return [], None, False
    rag = state.get("rag_message_state") or None
    if not isinstance(rag, dict) or not rag:
        return [], None, False
    response = rag.get("sse_response") or {}
    detailed = (
        response.get("detailed_results_json")
        or response.get("detailed_results")
        or {}
    )
    # The backend stores a dict {index: result}; after JSON the keys are strings. We also support a list.
    items = (
        list(detailed.values())
        if isinstance(detailed, dict)
        else list(detailed or [])
    )
    citations = (
        rag.get("citations") if isinstance(rag.get("citations"), list) else []
    )
    citation_by_text: dict[tuple[str, str], int] = {}
    for c in citations:
        if (
            isinstance(c, dict)
            and c.get("document_name")
            and isinstance(c.get("n"), int)
        ):
            citation_by_text[
                (str(c["document_name"]), str(c.get("text_str") or ""))
            ] = c["n"]
    if not items and citations:
        items = list(citations)
    fragments = []
    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict) or not item.get("document_name"):
            continue
        doc_name = str(item["document_name"])
        text_val = str(item.get("text_str") or item.get("text") or "")
        score = item.get("score_normalized")
        if score is None:
            score = item.get("score") or 0
        cit_n = (
            item.get("n")
            if isinstance(item.get("n"), int)
            else citation_by_text.get((doc_name, text_val), idx)
        )
        raw_chunk = (
            item.get("text_number")
            if item.get("text_number") is not None
            else item.get("chunk_number")
        )
        try:
            chunk_num = int(raw_chunk) if raw_chunk is not None else None
        except (TypeError, ValueError):
            chunk_num = None
        raw_rid = item.get("result_id")
        try:
            rid = int(raw_rid) if raw_rid is not None else None
        except (TypeError, ValueError):
            rid = None
        fragments.append(
            Fragment(
                document_name=doc_name,
                page=item.get("page_number") or item.get("page"),
                text=text_val,
                left=str(item.get("left_context") or ""),
                right=str(item.get("right_context") or ""),
                score=float(score or 0),
                citation_number=cit_n,
                chunk=chunk_num,
                result_id=rid,
                collection_name=item.get("collection_name"),
                collection_display_name=item.get("collection_display_name"),
                original_document_name=item.get("original_document_name"),
            )
        )
    answer = rag.get("sse_answer") or {}
    answer_id = answer.get("id") if isinstance(answer, dict) else None
    return fragments, answer_id, True


def extract_results(
    add_message_body: dict[str, Any],
) -> tuple[list[Fragment], int | None, bool]:
    """Fragments, `sse_answer.id` (for rating) and whether RAG ran at all."""
    states = (
        add_message_body.get("last_state")
        if isinstance(add_message_body, dict)
        else None
    )
    return extract_state_results(states)


def _match(candidate: str, names: list[str]) -> str | None:
    cand_raw = candidate.strip().strip("[]").strip()
    for name in names:
        if name.strip().strip("[]").strip().lower() == cand_raw.lower():
            return name
    c = _norm(candidate)
    if len(c) < 3:
        return None
    for name in names:
        if _norm(name) == c:
            return name
    for name in names:
        n = _norm(name)
        if len(c) >= 8 and (c in n or n in c):
            return name
    return None


def build_answer(text: str, fragments: list[Fragment]) -> dict[str, Any]:
    """Answer text + fragments -> HTML with footnotes, source groups, text for the clipboard."""
    by_doc: dict[str, list[Fragment]] = {}
    for f in sorted(fragments, key=lambda x: x.score, reverse=True):
        by_doc.setdefault(f.document_name, []).append(f)
    names = list(by_doc)

    order: list[str] = []

    def number_for(name: str) -> int:
        if name not in order:
            order.append(name)
        return order.index(name) + 1

    def resolve_part(part: str) -> tuple[str, int | None] | None:
        matched = _match(part, names)
        if matched:
            return matched, None
        # A collection-qualified citation such as
        # "[[Kolekcja: HR] regulamin.pdf]" can be resolved by its collection
        # alone when the model shortened or paraphrased the file name.
        coll_marker = re.match(
            r"^\[?\s*\[?\s*(?:kolekcja|collection)\s*[:\-]?\s*([^\]]+)\]",
            part,
            flags=re.I,
        )
        if coll_marker:
            wanted = coll_marker.group(1).strip().lower()
            for name in names:
                fragment = by_doc[name][0] if by_doc[name] else None
                coll_name = str(fragment.collection_name or "").lower() if fragment else ""
                coll_disp = (
                    str(fragment.collection_display_name or "").lower()
                    if fragment
                    else ""
                )
                if wanted in (coll_name, coll_disp):
                    return name, None
        stripped = part.strip()
        if stripped.isdigit():
            num = int(stripped)
            for f in fragments:
                if f.citation_number == num and f.document_name in by_doc:
                    doc_frags = by_doc[f.document_name]
                    frag_idx = doc_frags.index(f) if f in doc_frags else 0
                    return f.document_name, frag_idx
            idx = num - 1
            if 0 <= idx < len(names):
                return names[idx], None
        return None

    def replace(m: re.Match[str]) -> str:
        raw_content = m.group(1) or ""
        parts = [p for p in re.split(r";|\]\s*\[", raw_content) if p.strip()]
        found = [resolve_part(p) for p in parts]
        valid = [r for r in found if r is not None]
        if not valid:
            return m.group(0)
        seen: dict[int, int | None] = {}
        for doc_name, frag_idx in valid:
            n = number_for(doc_name)
            if n not in seen or (seen[n] is None and frag_idx is not None):
                seen[n] = frag_idx
        tokens = []
        for n in sorted(seen):
            f_idx = seen[n]
            tokens.append(
                f"⁣FN{n}:{f_idx}⁣" if f_idx is not None else PLACEHOLDER.format(n)
            )
        return "".join(tokens)

    cited = CITATION_RE.sub(replace, text or "")
    for name in names:
        number_for(name)
    groups = [
        SourceGroup(
            n=order.index(name) + 1,
            name=name,
            fragments=by_doc[name],
            collection_name=by_doc[name][0].collection_name if by_doc[name] else None,
            collection_display_name=by_doc[name][0].collection_display_name if by_doc[name] else None,
        )
        for name in order
    ]
    group_by_n = {g.n: g for g in groups}

    rendered = render_markdown(cited)

    def to_button(m: re.Match[str]) -> str:
        n = int(m.group(1))
        frag_str = m.group(2)
        frag_idx = int(frag_str) if frag_str is not None else None
        g = group_by_n.get(n)
        if g:
            frag = (
                g.fragments[frag_idx]
                if (frag_idx is not None and 0 <= frag_idx < len(g.fragments))
                else g.best
            )
            page_info = f", s. {frag.page}" if frag.page else ""
            chunk_info = (
                f" (fragment {frag_idx + 1}/{len(g.fragments)})"
                if (len(g.fragments) > 1 and frag_idx is not None)
                else (
                    f" ({len(g.fragments)} fragm.)" if len(g.fragments) > 1 else ""
                )
            )
            doc_label = stem(g.as_dict().get("display_name", g.name))
            if g.collection_display_name:
                doc_label = f"[{g.collection_display_name}] {doc_label}"
            label = html.escape(f"{g.n}: {doc_label}{page_info}{chunk_info}")
        else:
            label = str(n)
        frag_attr = f' data-fn-frag="{frag_idx}"' if frag_idx is not None else ""
        return f'<button type="button" class="fn-badge" data-fn="{n}"{frag_attr} aria-label="Przypis {label}" title="{label}">{n}</button>'

    html_out = PLACEHOLDER_RE.sub(to_button, rendered)
    plain = PLACEHOLDER_RE.sub(lambda m: f"[{m.group(1)}]", cited).strip()
    return {
        "html": html_out,
        "plain": plain,
        "groups": [g.as_dict() for g in groups],
        "documents_used": len(groups),
        "fragments": len(fragments),
        "cited": bool(PLACEHOLDER_RE.search(cited)),
    }


def render_plain(text: str) -> str:
    """An answer without sources or a message from history: plain Markdown, no footnotes."""
    return render_markdown(text or "")


# The search answer has an explicit numbered source list from the engine.  The
# model may nevertheless return either compact numbers ([1]) or the older
# collection-qualified names ([[Kolekcja: HR] regulamin.pdf]).  Both are turned
# into anchors pointing at the corresponding source entry.
ANSWER_CITATION_RE = re.compile(
    r"\s?\[((?:\[[^\[\]\n]{1,120}\][^\[\]\n]{0,240}|[^\[\]\n]{1,240}){1,8})\](?!\()"
)
_CITE_PLACEHOLDER = "⁣CITE{}⁣"
_CITE_PLACEHOLDER_RE = re.compile(r"⁣CITE(\d+)⁣")
_COLLECTION_MARKER_RE = re.compile(
    r"^\s*\[?\s*\[?\s*(?:kolekcja|collection)\s*[:\-]?\s*([^\]]+)\]",
    flags=re.I,
)


def _citation_rows(citations: list | None) -> list[dict[str, Any]]:
    """Normalise engine citations into display rows with stable numbers."""
    rows: list[dict[str, Any]] = []
    used: set[int] = set()
    for idx, item in enumerate(citations or [], start=1):
        if not isinstance(item, dict):
            continue
        try:
            number = int(item.get("n", idx))
        except (TypeError, ValueError):
            number = idx
        while number in used:
            number += 1
        used.add(number)
        rows.append(
            {
                "n": number,
                "document_name": str(item.get("document_name") or ""),
                "original_document_name": str(
                    item.get("original_document_name") or ""
                ),
                "collection_name": str(item.get("collection_name") or ""),
                "collection_display_name": str(
                    item.get("collection_display_name") or ""
                ),
                "page_number": item.get("page_number") or item.get("page"),
                "text_str": str(item.get("text_str") or item.get("text") or ""),
            }
        )
    return rows


def _row_collection_values(row: dict) -> list[str]:
    values = [
        row["collection_name"],
        row["collection_display_name"],
        f"Kolekcja: {row['collection_display_name']}",
        f"Collection: {row['collection_display_name']}",
    ]
    return [value.lower() for value in values if value]


def _collection_matches(row: dict, label: str, *, exact: bool) -> bool:
    wanted = label.strip().lower()
    if not wanted:
        return False
    values = _row_collection_values(row)
    if wanted in values or wanted.removeprefix("kolekcja:").strip() in values:
        return True
    if exact:
        return False
    return any(
        len(value) >= 4 and (wanted in value or value in wanted)
        for value in values
    )


def _row_document_names(row: dict) -> list[str]:
    return [row["original_document_name"], row["document_name"]]


def _resolve_answer_citation(part: str, rows: list[dict]) -> list[int]:
    """Map one bracketed citation part to engine source numbers."""
    text = str(part or "").strip()
    if not text:
        return []

    if text.isdigit():
        number = int(text)
        return [number] if any(row["n"] == number for row in rows) else []

    collection_label = ""
    document_part = text
    marker = _COLLECTION_MARKER_RE.match(text)
    if marker:
        collection_label = marker.group(1).strip()
        document_part = text[marker.end() :].strip().strip("[]").strip()
    else:
        plain_marker = re.match(
            r"^(?:kolekcja|collection)\s*[:\-]?\s*(.+)$", text, flags=re.I
        )
        if plain_marker:
            collection_label = plain_marker.group(1).strip().rstrip("]").strip()
            document_part = ""

    candidates = rows
    if collection_label:
        exact = [
            row
            for row in rows
            if _collection_matches(row, collection_label, exact=True)
        ]
        candidates = exact or [
            row
            for row in rows
            if _collection_matches(row, collection_label, exact=False)
        ]

    doc_norm = _norm(document_part) if document_part else ""
    search_rows = candidates or rows
    if doc_norm:
        for row in search_rows:
            if any(
                name and _norm(name) == doc_norm
                for name in _row_document_names(row)
            ):
                return [row["n"]]
        if len(doc_norm) >= 4:
            for row in search_rows:
                for name in _row_document_names(row):
                    name_norm = _norm(name) if name else ""
                    if name_norm and (
                        doc_norm in name_norm or name_norm in doc_norm
                    ):
                        return [row["n"]]

    # A collection-only citation, or a slightly paraphrased file name, still
    # points at the first source of that collection.
    if candidates:
        return [candidates[0]["n"]]
    return []


def build_cited_answer(answer: str, citations: list | None) -> dict[str, Any]:
    """Render a generative search answer with clickable numbered references.

    Returns ``html`` (safe Markdown + footnote anchors), ``plain`` (text for
    clipboard) and normalised ``sources`` for the source list.  Old answers
    with full collection/document citations and new answers with ``[1]`` are
    both supported.
    """
    rows = _citation_rows(citations)
    source = str(answer or "")

    def replace(m: re.Match[str]) -> str:
        raw = m.group(1) or ""
        parts = [p for p in re.split(r";|\]\s*\[", raw) if p.strip()]
        numbers: list[int] = []
        for part in parts:
            for number in _resolve_answer_citation(part, rows):
                if number not in numbers:
                    numbers.append(number)
        if not numbers:
            return m.group(0)
        return "".join(_CITE_PLACEHOLDER.format(number) for number in numbers)

    cited = ANSWER_CITATION_RE.sub(replace, source) if rows else source
    rendered = render_markdown(cited)

    def to_anchor(m: re.Match[str]) -> str:
        number = int(m.group(1))
        label = html.escape(f"Przejdź do źródła [{number}]")
        return (
            f'<a class="fn-badge answer-fn-badge" href="#citation-{number}" '
            f'data-fn="{number}" aria-label="{label}" title="{label}">'
            f"[{number}]</a>"
        )

    return {
        "html": _CITE_PLACEHOLDER_RE.sub(to_anchor, rendered),
        "plain": _CITE_PLACEHOLDER_RE.sub(
            lambda m: f"[{m.group(1)}]", cited
        ).strip(),
        "sources": rows,
    }
