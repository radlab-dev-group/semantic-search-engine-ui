"""
Saved settings of a collection and the parameters panel of the UI.

The engine keeps a search profile and a RAG profile on every collection
(``POST api/set_collection_options``; ``GET api/collections`` returns what
was saved in ``metadata_json`` under ``default_search_options`` and
``default_generation_options``).  This module maps those profiles onto the
fields of the parameters panel (``app/templates/partials/search_params.html``)
and back:

* :func:`settings_data` - the panel of every collection, embedded in the
  search and chat pages; ``app.js`` loads it into the panel when another
  collection is chosen;
* :func:`expected_fields` - what the panel shows for a selection: the
  settings of the collection (the defaults for what it did not save), or -
  for several collections - their merge, in which the larger (more
  permissive) value wins, as in the engine;
* :func:`profile_from_form` - the panel as the payload of
  ``set_collection_options``, checked against the ranges of the engine.

Panel values use the shape of the panel snapshot of ``app.js``: a checkbox
is a boolean, a multiple select a list of strings, any other field a string.
"""

from __future__ import annotations

import math

from core import constants

SEARCH = "search"
GENERATION = "generation"

#: Keys of the two profiles inside ``metadata_json`` of a collection.
PROFILE_METADATA_KEYS = {
    SEARCH: "default_search_options",
    GENERATION: "default_generation_options",
}

#: Panel field -> (profile, key of the engine).
PROFILE_KEYS = {
    "results_count": (SEARCH, "max_results"),
    "hybrid_search": (SEARCH, "hybrid_search"),
    "rerank_results": (SEARCH, "rerank_results"),
    "return_with_factored_fields": (SEARCH, "return_with_factored_fields"),
    "min_similarity": (SEARCH, "min_similarity"),
    "categories": (SEARCH, "categories"),
    "documents": (SEARCH, "documents"),
    "qa_gen_model": (GENERATION, "generative_model"),
    "perc_rank_to_gen_qa": (GENERATION, "percentage_rank_mass"),
    "temperature": (GENERATION, "temperature"),
    "top_p": (GENERATION, "top_p"),
    "top_k": (GENERATION, "top_k"),
    "typical_p": (GENERATION, "typical_p"),
    "repetition_penalty": (GENERATION, "repetition_penalty"),
    "max_new_tokens": (GENERATION, "max_new_tokens"),
    "use_doc_names_in_response": (GENERATION, "use_doc_names_in_response"),
    "translate_output": (GENERATION, "translate_answer"),
    "lang_options": (GENERATION, "answer_language"),
}

#: The checkbox which pins ``max_new_tokens``: on when the collection saved
#: a value, off when the model decides.
MAX_TOKENS_SWITCH = "set_max_new_tokens"

#: Every panel field which belongs to the settings of a collection.  The
#: other fields (generative / extractive answer on or off, the supervisors,
#: the aggregation of several collections) are switches of the UI and stay
#: as they are when another collection is chosen.
FIELDS = (*PROFILE_KEYS, MAX_TOKENS_SWITCH)

#: Filters bound to the documents of one collection.  They are saved and
#: loaded only for one collection at a time: in a search over several
#: collections every collection keeps the filters saved in it.
SCOPED_FIELDS = ("categories", "documents")

BOOL_FIELDS = frozenset(
    {
        "hybrid_search",
        "rerank_results",
        "return_with_factored_fields",
        "use_doc_names_in_response",
        "translate_output",
        MAX_TOKENS_SWITCH,
    }
)
LIST_FIELDS = frozenset(SCOPED_FIELDS)
TEXT_FIELDS = frozenset({"qa_gen_model", "lang_options"})
INT_FIELDS = frozenset(
    {"results_count", "perc_rank_to_gen_qa", "top_k", "max_new_tokens"}
)
FLOAT_FIELDS = frozenset(
    {"min_similarity", "temperature", "top_p", "typical_p", "repetition_penalty"}
)

#: Ranges of the panel controls (search_params.html).  A saved value outside
#: them is shown at the nearest end, as a browser does with a slider, so the
#: form never carries a value it would refuse to submit.
PANEL_RANGES = {
    "results_count": (1, constants.MAX_RESULTS_LIMIT),
    "min_similarity": (0.0, 1.0),
    "perc_rank_to_gen_qa": (1, 100),
    "temperature": (0.0, 2.0),
    "top_p": (0.0, 1.0),
    "top_k": (0, 500),
    "typical_p": (0.0, 2.0),
    "repetition_penalty": (0.0, 2.0),
    "max_new_tokens": (10, constants.MAX_MAX_NEW_TOKENS),
}

#: What the engine accepts in a profile (``core/validation.py`` of the
#: engine): ``(low, high, low_inclusive)``, ``None`` = unbounded.  The engine
#: answers a value outside with a bare ``INVALID_PARAMS``, so the panel is
#: checked here first and the message can name the field.
ENGINE_RANGES = {
    "results_count": (1, None, True),
    "min_similarity": (0.0, 1.0, True),
    "perc_rank_to_gen_qa": (0, 100, True),
    "temperature": (0.0, 2.0, True),
    "top_p": (0.0, 1.0, False),
    "top_k": (0, None, True),
    "typical_p": (0.0, 1.0, False),
    "repetition_penalty": (0.1, 10.0, True),
    "max_new_tokens": (1, None, True),
}

#: The panel of several collections, merged with the rules of the engine
#: (``engine/core/multi_collection.py``): the larger limit, the smaller
#: similarity cutoff and a switch which adds candidates when any collection
#: turns it on.  The other fields come from the first collection, whose RAG
#: profile also answers about the selection.
MERGE_RULES = {
    "results_count": "max",
    "min_similarity": "min",
    "hybrid_search": "or",
    "rerank_results": "or",
    "return_with_factored_fields": "or",
}


def _number(value) -> float | None:
    """A finite number from a number or a form string, else ``None``."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _bool(value) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "on", "yes"):
            return True
        if lowered in ("0", "false", "off", "no", ""):
            return False
    return None


def format_number(field: str, number: float) -> str:
    """The value of a number field as the panel shows it (``0.5``, ``15``)."""
    if field in INT_FIELDS:
        return str(int(round(number)))
    return f"{number:.4f}".rstrip("0").rstrip(".") or "0"


def default_fields(generative_models=None) -> dict:
    """The panel with nothing saved: the defaults of the UI."""
    models = [str(model) for model in generative_models or [] if str(model).strip()]
    return {
        "results_count": str(constants.DEFAULT_MAX_RESULTS),
        "hybrid_search": True,
        "rerank_results": False,
        "return_with_factored_fields": False,
        "min_similarity": str(constants.DEFAULT_MIN_SIMILARITY),
        "categories": [],
        "documents": [],
        "qa_gen_model": models[0] if models else "",
        "perc_rank_to_gen_qa": str(constants.DEFAULT_PERC_RANK_TO_GEN_QA),
        "temperature": str(constants.DEFAULT_TEMPERATURE),
        "top_p": str(constants.DEFAULT_TOP_P),
        "top_k": str(constants.DEFAULT_TOP_K),
        "typical_p": str(constants.DEFAULT_TYPICAL_P),
        "repetition_penalty": str(constants.DEFAULT_REPETITION_PENALTY),
        "max_new_tokens": str(constants.DEFAULT_MAX_NEW_TOKENS),
        MAX_TOKENS_SWITCH: False,
        "use_doc_names_in_response": False,
        "translate_output": False,
        "lang_options": constants.ANSWER_LANGUAGES[0],
    }


def saved_profiles(metadata) -> tuple[dict, dict]:
    """The search and the RAG profile saved in ``metadata_json``.

    ``None`` values are not settings (the engine drops them as well).
    """
    profiles = []
    for section in (SEARCH, GENERATION):
        profile = (
            metadata.get(PROFILE_METADATA_KEYS[section])
            if isinstance(metadata, dict)
            else None
        )
        profiles.append(
            {key: value for key, value in profile.items() if value is not None}
            if isinstance(profile, dict)
            else {}
        )
    return profiles[0], profiles[1]


def has_saved_settings(search_profile: dict, generation_profile: dict) -> bool:
    """Whether the collection saved anything the panel shows."""
    saved = {SEARCH: search_profile or {}, GENERATION: generation_profile or {}}
    return any(key in saved[section] for section, key in PROFILE_KEYS.values())


def _panel_value(field: str, value):
    """A saved value as the value of a panel field, ``None`` when unusable."""
    if value is None:
        return None
    if field in BOOL_FIELDS:
        return _bool(value)
    if field in LIST_FIELDS:
        if not isinstance(value, (list, tuple)):
            return None
        return [
            str(item) for item in value if item is not None and str(item).strip()
        ]
    if field in TEXT_FIELDS:
        text = str(value).strip()
        return text or None
    number = _number(value)
    if number is None:
        return None
    low, high = PANEL_RANGES.get(field, (None, None))
    if low is not None:
        number = max(low, number)
    if high is not None:
        number = min(high, number)
    return format_number(field, number)


def fields_from_profiles(
    search_profile: dict, generation_profile: dict, defaults: dict
) -> dict:
    """The panel of one collection: what it saved, the defaults for the rest."""
    fields = {
        key: list(value) if isinstance(value, list) else value
        for key, value in defaults.items()
    }
    saved = {SEARCH: search_profile or {}, GENERATION: generation_profile or {}}
    for field, (section, key) in PROFILE_KEYS.items():
        value = _panel_value(field, saved[section].get(key))
        if value is not None:
            fields[field] = value
    fields[MAX_TOKENS_SWITCH] = (
        _panel_value("max_new_tokens", saved[GENERATION].get("max_new_tokens"))
        is not None
    )
    return fields


def settings_data(rows, generative_models=None) -> dict | None:
    """Panel values of every collection, embedded in the page for ``app.js``.

    ``None`` when the engine keeps no settings on its collections (an engine
    before ``set_collection_options``): the panel then works as before.
    """
    rows = [row for row in rows or [] if isinstance(row, dict) and row.get("name")]
    if not any(row.get("profiles_supported") for row in rows):
        return None
    defaults = default_fields(generative_models)
    collections = {}
    for row in rows:
        search = row.get("search_profile") or {}
        generation = row.get("generation_profile") or {}
        collections[row["name"]] = {
            "label": row.get("display_name") or row["name"],
            "is_owner": bool(row.get("is_owner", True)),
            "saved": has_saved_settings(search, generation),
            "fields": fields_from_profiles(search, generation, defaults),
        }
    return {
        "fields": list(FIELDS),
        "scoped": list(SCOPED_FIELDS),
        "numeric": sorted(INT_FIELDS | FLOAT_FIELDS),
        "merge": dict(MERGE_RULES),
        "defaults": defaults,
        "collections": collections,
    }


def expected_fields(data: dict | None, names) -> dict:
    """What the panel shows for the selected collections.

    One collection: its own settings.  Several: the larger value of a limit,
    the smaller similarity cutoff, a switch turned on by any collection, the
    rest from the first collection; the filters of one collection are not
    part of a merge (every collection keeps its own).
    """
    data = data or {}
    collections = data.get("collections") or {}
    # In the order of the list of collections, like the checkboxes of the
    # panel: the first checked collection is the primary one in app.js too
    chosen = set(names or [])
    known = [entry for name, entry in collections.items() if name in chosen]
    if not known:
        source = data.get("defaults") or {}
    else:
        source = known[0].get("fields") or {}
    fields = {
        key: list(value) if isinstance(value, list) else value
        for key, value in source.items()
    }
    if len(known) < 2:
        return fields
    for field, rule in MERGE_RULES.items():
        values = [(entry.get("fields") or {}).get(field) for entry in known]
        if rule == "or":
            fields[field] = any(bool(value) for value in values)
            continue
        numbers = [number for number in map(_number, values) if number is not None]
        if numbers:
            fields[field] = format_number(
                field, max(numbers) if rule == "max" else min(numbers)
            )
    for field in SCOPED_FIELDS:
        fields[field] = []
    return fields


def form_values(fields: dict) -> dict[str, list[str]]:
    """Panel values as submitted form values (``SearchParams`` of server.py).

    A checkbox which is off is left out, as a browser leaves it out.
    """
    values: dict[str, list[str]] = {}
    for name, value in (fields or {}).items():
        if isinstance(value, bool):
            if value:
                values[name] = ["on"]
        elif isinstance(value, list):
            if value:
                values[name] = [str(item) for item in value]
        elif value is not None and str(value) != "":
            values[name] = [str(value)]
    return values


def engine_range(field: str) -> str:
    """The range the engine accepts, e.g. ``(0, 1]`` or ``[1, ∞)``."""
    low, high, low_inclusive = ENGINE_RANGES[field]
    start = "[" if low_inclusive else "("
    low_text = format_number(field, low) if low is not None else "-∞"
    high_text = format_number(field, high) if high is not None else "∞"
    end = "]" if high is not None else ")"
    return f"{start}{low_text}, {high_text}{end}"


def _form_has(form, name: str) -> bool:
    try:
        return name in form
    except TypeError:
        return False


def _form_list(form, name: str) -> list[str]:
    getlist = getattr(form, "getlist", None)
    raw = getlist(name) if callable(getlist) else (form.get(name) or [])
    if isinstance(raw, str):
        raw = [raw]
    return [str(item).strip() for item in raw if str(item).strip()]


def profile_from_form(
    form, include_scope: bool, saved_generation: dict | None = None
) -> tuple[dict, dict, list[dict]]:
    """The panel as ``(search_options, generation_options, problems)``.

    ``include_scope`` adds the category and document filters (one collection
    only).  ``max_new_tokens`` is sent when the panel pins it; when it does
    not, a value the collection saved before (``saved_generation``) is
    removed with ``null`` - and nothing is sent when there is nothing to
    remove, which also keeps an older engine away from a ``null``.
    ``problems`` lists the fields outside the ranges of the engine
    (``{"field", "value", "range"}``); nothing should be saved then.
    """
    problems: list[dict] = []

    def number(field: str, default):
        raw = form.get(field)
        if raw is None or str(raw).strip() == "":
            raw = default
        value = _number(raw)
        low, high, low_inclusive = ENGINE_RANGES[field]
        valid = value is not None
        if valid and field in INT_FIELDS and not float(value).is_integer():
            valid = False
        if valid and low is not None:
            valid = value >= low if low_inclusive else value > low
        if valid and high is not None:
            valid = value <= high
        if not valid:
            problems.append(
                {"field": field, "value": str(raw), "range": engine_range(field)}
            )
            return None
        return int(value) if field in INT_FIELDS else float(value)

    search = {
        "max_results": number("results_count", constants.DEFAULT_MAX_RESULTS),
        "hybrid_search": _form_has(form, "hybrid_search"),
        "rerank_results": _form_has(form, "rerank_results"),
        "return_with_factored_fields": _form_has(
            form, "return_with_factored_fields"
        ),
        "min_similarity": number("min_similarity", constants.DEFAULT_MIN_SIMILARITY),
    }
    if include_scope:
        search["categories"] = _form_list(form, "categories")
        search["documents"] = _form_list(form, "documents")

    generation = {
        "percentage_rank_mass": number(
            "perc_rank_to_gen_qa", constants.DEFAULT_PERC_RANK_TO_GEN_QA
        ),
        "temperature": number("temperature", constants.DEFAULT_TEMPERATURE),
        "top_p": number("top_p", constants.DEFAULT_TOP_P),
        "top_k": number("top_k", constants.DEFAULT_TOP_K),
        "typical_p": number("typical_p", constants.DEFAULT_TYPICAL_P),
        "repetition_penalty": number(
            "repetition_penalty", constants.DEFAULT_REPETITION_PENALTY
        ),
        "use_doc_names_in_response": _form_has(form, "use_doc_names_in_response"),
        "translate_answer": _form_has(form, "translate_output"),
    }
    if _form_has(form, MAX_TOKENS_SWITCH):
        generation["max_new_tokens"] = number(
            "max_new_tokens", constants.DEFAULT_MAX_NEW_TOKENS
        )
    elif (saved_generation or {}).get("max_new_tokens") is not None:
        generation["max_new_tokens"] = None
    model = str(form.get("qa_gen_model") or "").strip()
    if model:
        generation["generative_model"] = model
    language = str(form.get("lang_options") or "").strip()
    if language:
        generation["answer_language"] = language
    return search, generation, problems
