"""Turn the engine's numbered citations (or legacy filenames) into source links."""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from markdown_it import MarkdownIt

_md = MarkdownIt(
    "commonmark", {"html": False, "linkify": False, "typographer": False}
).enable("table")

CITATION_RE = re.compile(r"\[((?:\[[^\[\]\n]{1,120}\]\s*)?[^\[\]\n]{3,240})\](?!\()")
NUMBER_RE = re.compile(r"\[(\d{1,9})\](?!\()")


def _footnote_rule(state, silent):
    # Resolve citations in Markdown prose, not in code, links or attributes.
    if silent or state.linkLevel or state.src[state.pos] != "[":
        return False
    resolve = state.env.get("resolve_footnotes")
    if resolve is None:
        return False
    match = state.env["citation_re"].match(state.src, state.pos, state.posMax)
    if match is None or not (numbers := resolve(match[1])):
        return False
    state.push("footnote", "", 0).meta["numbers"] = numbers
    state.env["has_footnotes"] = True
    state.pos = match.end()
    return True


def _render_footnote(_renderer, tokens, idx, _options, env):
    buttons = []
    for n in tokens[idx].meta["numbers"]:
        f = env["citation_refs"][n]
        name = stem(f.name)
        if f.collection_display_name or f.collection_name:
            name = f"{f.collection_display_name or f.collection_name} · {name}"
        label = html.escape(f"{n}: {name}" + (f", s. {f.page}" if f.page else ""))
        cls = "fn approx" if env.get("approx") else "fn"
        buttons.append(
            f'<button type="button" class="{cls}" data-fn="{n}" aria-label="{label}">{n}</button>'
        )
    return "".join(buttons)


_md.inline.ruler.after("image", "footnote", _footnote_rule)
_md.add_render_rule("footnote", _render_footnote)


@dataclass
class Fragment:
    document_name: str
    page: int | None
    text: str
    left: str
    right: str
    score: float
    collection_name: str | None = None
    collection_display_name: str | None = None
    original_document_name: str | None = None
    document_id: int | None = None

    @property
    def name(self) -> str:
        return self.original_document_name or self.document_name

    @property
    def key(self) -> tuple[str | None, int | None, str]:
        return (self.collection_name, self.document_id, self.name)

    def preview(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "collection_name": self.collection_name,
            "collection_display_name": self.collection_display_name,
            "document_id": self.document_id,
            "page": self.page,
            "quote": self.text,
        }


@dataclass
class SourceGroup:
    n: int
    fragments: list[Fragment] = field(default_factory=list)
    numbers: list[int] = field(default_factory=list)

    @property
    def best(self) -> Fragment:
        return self.fragments[0]

    def as_dict(self) -> dict[str, Any]:
        return {
            **self.best.preview(),
            "n": self.n,
            "numbers": self.numbers or [self.n],
            "stem": stem(self.best.name),
            "filetype": filetype(self.best.name),
            "pages": sorted({f.page for f in self.fragments if f.page is not None}),
            "fragments": [
                {"page": f.page, "text": f.text, "left": f.left, "right": f.right}
                for f in self.fragments
            ],
        }


def stem(name: str) -> str:
    return re.sub(r"\.[A-Za-z0-9]{1,5}$", "", name)


def filetype(name: str) -> str:
    m = re.search(r"\.([A-Za-z0-9]{1,5})$", name)
    return m.group(1).upper() if m else ""


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = stem(text.strip().strip("\"„”'«»").strip())
    return re.sub(r"[\s_\-–—]+", " ", text).strip()


def _rag_state(body: dict[str, Any]) -> dict:
    states = body.get("last_state") or []
    state = states[0] if isinstance(states, list) and states else None
    return (state.get("rag_message_state") or {}) if isinstance(state, dict) else {}


def _fragment(item, default_collection: str | None = None) -> Fragment | None:
    if not isinstance(item, dict) or not (
        name := item.get("document_name") or item.get("original_document_name")
    ):
        return None
    score = item.get("score_normalized")
    if score is None:
        score = item.get("score") or 0
    return Fragment(
        document_name=str(name),
        page=item.get("page_number") or item.get("page"),
        text=str(item.get("text_str") or item.get("text") or ""),
        left=str(item.get("left_context") or ""),
        right=str(item.get("right_context") or ""),
        score=float(score or 0),
        collection_name=item.get("collection_name") or default_collection,
        collection_display_name=item.get("collection_display_name"),
        original_document_name=item.get("original_document_name"),
        document_id=item.get("document_id"),
    )


def extract_results(
    add_message_body: dict[str, Any], default_collection: str | None = None
) -> tuple[list[Fragment], int | None, bool]:
    """Fragments, `sse_answer.id` (for rating) and whether RAG ran at all."""
    rag = _rag_state(add_message_body)
    if not rag:
        return [], None, False
    detailed = (rag.get("sse_response") or {}).get("detailed_results_json") or {}
    items = detailed.values() if isinstance(detailed, dict) else detailed
    fragments = [
        f for item in items if (f := _fragment(item, default_collection)) is not None
    ]
    answer = rag.get("sse_answer") or {}
    answer_id = answer.get("id") if isinstance(answer, dict) else None
    return fragments, answer_id, True


def _match(candidate: str, documents: list[Fragment]) -> Fragment | None:
    c = _norm(candidate)
    if len(c) < 3:
        return None
    labels = [(f, {_norm(f.document_name), _norm(f.name)}) for f in documents]
    exact = [f for f, names in labels if c in names]
    if exact:
        # An unqualified name shared by two sources must not pick an arbitrary
        # collection. The exact numbered citations have no such ambiguity.
        return exact[0] if len(exact) == 1 else None
    if len(c) >= 8:
        fuzzy = [f for f, names in labels if any(c in n or n in c for n in names)]
        return fuzzy[0] if len(fuzzy) == 1 else None
    return None


def _answer(rendered, plain, groups, refs, *, cited, approx=False) -> dict[str, Any]:
    return {
        "html": rendered,
        "plain": plain,
        "groups": [g.as_dict() for g in groups],
        "citations": {str(n): f.preview() for n, f in refs.items()},
        "documents_used": len(groups),
        "fragments": sum(len(g.fragments) for g in groups),
        "cited": cited,
        "approx": cited and approx,
    }


def _numbered_answer(text: str, refs: dict[int, Fragment]) -> dict[str, Any]:
    groups: dict[tuple, SourceGroup] = {}
    for n, f in sorted(refs.items()):
        group = groups.setdefault(f.key, SourceGroup(n))
        group.numbers.append(n)
        group.fragments.append(f)
    env = {
        "citation_re": NUMBER_RE,
        "resolve_footnotes": lambda value: (
            [int(value)] if int(value) in refs else []
        ),
        "citation_refs": refs,
    }
    return _answer(
        _md.render(text, env),
        text,
        groups.values(),
        refs,
        cited=env.get("has_footnotes", False),
    )


def _legacy_answer(text: str, fragments: list[Fragment]) -> dict[str, Any]:
    # Older answers cite filenames. Use the best-scoring fragment from the
    # named document as an approximate preview.
    by_doc: dict[tuple, list[Fragment]] = {}
    for f in sorted(fragments, key=lambda x: x.score, reverse=True):
        by_doc.setdefault(f.key, []).append(f)
    documents = [rows[0] for rows in by_doc.values()]
    numbered: dict[tuple, SourceGroup] = {}
    refs: dict[int, Fragment] = {}
    matches: dict[str, list[int]] = {}

    def number_for(f: Fragment) -> int:
        if f.key not in numbered:
            n = len(numbered) + 1
            numbered[f.key] = SourceGroup(n, by_doc[f.key])
            refs[n] = f
        return numbered[f.key].n

    def resolve(candidate: str) -> list[int]:
        if candidate not in matches:
            found = [
                _match(part, documents)
                for part in candidate.split(";")
                if part.strip()
            ]
            matches[candidate] = sorted(
                {number_for(f) for f in found if f is not None}
            )
        return matches[candidate]

    env = {
        "citation_re": CITATION_RE,
        "resolve_footnotes": resolve,
        "citation_refs": refs,
        "approx": True,
    }
    rendered = _md.render(text, env)
    for f in documents:
        number_for(f)
    plain = re.sub(
        r"[ \t]?" + CITATION_RE.pattern,
        lambda m: "".join(f"[{n}]" for n in matches.get(m[1], [])) or m[0],
        text,
    ).strip()
    return _answer(
        rendered,
        plain,
        numbered.values(),
        refs,
        cited=env.get("has_footnotes", False),
        approx=True,
    )


def build_answer(
    text: str,
    fragments: list[Fragment],
    citations: list | None = None,
    *,
    default_collection: str | None = None,
) -> dict[str, Any]:
    """Respect the engine's source numbers; fall back to legacy filename matching."""
    refs: dict[int, Fragment] = {}
    if isinstance(citations, list):
        for item in citations:
            f = _fragment(item, default_collection)
            if f is not None and type(n := item.get("n")) is int and n > 0:
                refs.setdefault(n, f)
    exact = _numbered_answer(text, refs) if refs else None
    if exact and exact["cited"]:
        return exact
    legacy = _legacy_answer(text, fragments)
    return legacy if legacy["cited"] or exact is None else exact


def rag_query_options(body: dict[str, Any]) -> dict[str, Any]:
    query = _rag_state(body).get("sse_query") or {}
    return query.get("query_options") or {}


def build_rag_answer(
    text: str, body: dict[str, Any], default_collection: str | None = None
) -> dict[str, Any]:
    rag = _rag_state(body)
    query_names = rag_query_options(body).get("collection_names")
    if isinstance(query_names, list) and query_names:
        default_collection = query_names[0] if len(query_names) == 1 else None
    fragments, answer_id, _ = extract_results(body, default_collection)
    metadata = (rag.get("sse_answer") or {}).get("generative_qa_result_json") or {}
    answer = build_answer(
        text,
        fragments,
        body.get("citations") or rag.get("citations") or metadata.get("citations"),
        default_collection=default_collection,
    )
    return {**answer, "answer_id": answer_id, "no_sources": not answer["groups"]}


def render_plain(text: str) -> str:
    """An answer without sources or a message from history: plain Markdown, no footnotes."""
    return _md.render(text or "")
