"""
The technical name of a collection, in the shape Milvus accepts.

``collection_name`` of the engine is the name of the collection in Milvus as
well, and a Milvus collection name is an identifier, not a sentence: ASCII
letters, digits and underscores, opening with a letter or an underscore, at
most 255 characters (``MILVUS_COLLECTION_NAME_MAX_LENGTH``). The engine cleans
what it is given (``sse_api/data/core/naming.py``, 0.1.9); this module is the
same rule on the UI side, with one addition: the name of a collection is
unique in the whole engine while a collection belongs to one creator, so the
UI prefixes it with the login of the user - ``jan.kowalski`` -> ``jan_kowalski``.

``app.js`` mirrors the cleaning (``initCollectionNamePreview``) so that the
form can show the name which will be stored while the person types it; the
server stays the one which decides.
"""

from __future__ import annotations

import re
import unicodedata

#: Longest collection name Milvus accepts.
MILVUS_COLLECTION_NAME_MAX_LENGTH = 255

#: Characters which carry no decomposition of their own (``NFKD`` leaves the
#: ogonek, the stroke and the ligatures alone) folded to plain Latin letters.
#: The same table as the one of the engine, so both sides name a collection
#: the same way.
FOLDED_LETTERS = {
    "ą": "a",
    "ć": "c",
    "ę": "e",
    "ė": "e",
    "š": "s",
    "ž": "z",
    "ż": "z",
    "ź": "z",
    "ł": "l",
    "ń": "n",
    "ó": "o",
    "ś": "s",
    "ð": "d",
    "þ": "th",
    "ø": "o",
    "æ": "ae",
    "œ": "oe",
    "ß": "ss",
}

#: Every run of characters which are not part of an identifier becomes one
#: underscore (``[^a-z0-9_]+`` over the folded, lowercased text).
SEPARATORS = re.compile(r"[^a-z0-9_]+")

#: Two underscores in a row are one: "a__b" and "a - b" name the same place.
REPEATED_SEPARATORS = re.compile(r"__+")


def fold_letters(text: str) -> str:
    """Lowercase ``text``, undoing the accents and the letters without one.

    The decomposition comes first and once more after the lowercasing: a
    letter such as ``Ł`` has no decomposition of its own, and lowering it
    produces the ``ł`` the table of :data:`FOLDED_LETTERS` knows.
    """
    decomposed = unicodedata.normalize("NFKD", text).lower()
    unaccented = "".join(
        char
        for char in unicodedata.normalize("NFKD", decomposed)
        if not unicodedata.combining(char)
    )
    return "".join(FOLDED_LETTERS.get(char, char) for char in unaccented)


def clean_collection_name(
    value: object, max_length: int = MILVUS_COLLECTION_NAME_MAX_LENGTH
) -> str:
    """``value`` as a collection name Milvus accepts.

    Returns lowercase letters, digits and single underscores, opening with a
    letter or an underscore and without a trailing underscore, or ``""`` when
    nothing of ``value`` survives the cleaning.
    """
    limit = min(max(int(max_length or 0), 1), MILVUS_COLLECTION_NAME_MAX_LENGTH)
    name = REPEATED_SEPARATORS.sub(
        "_", SEPARATORS.sub("_", fold_letters(str(value or "")))
    )
    name = name.strip("_")[:limit].strip("_")
    if name[:1].isdigit():
        # An identifier cannot open with a digit
        name = f"_{name}"[:limit].rstrip("_")
    return name


def is_clean_collection_name(value: object) -> bool:
    """Whether ``value`` is already a name :func:`clean_collection_name`
    would answer with unchanged - i.e. nothing had to be rewritten."""
    if not isinstance(value, str):
        return False
    text = value.strip()
    return bool(text) and clean_collection_name(text) == text


def collection_full_name(username: str, code_name: str) -> str:
    """The name a collection is created under: ``<username>_<code name>``.

    Both halves are cleaned on their own - a login may carry a dot or an
    accent, a code name a space or a bracket - and the length is spent on the
    code name first, so a long login never eats the part which says what the
    collection is about.
    """
    prefix = clean_collection_name(username)
    name = clean_collection_name(code_name)
    if not prefix:
        return name
    if not name:
        return prefix
    # The prefix already opens the identifier, so the leading underscore a
    # code name of digits needed on its own is redundant here
    name = name.lstrip("_")
    room = MILVUS_COLLECTION_NAME_MAX_LENGTH - len(prefix) - 1
    if room <= 0:
        return prefix[:MILVUS_COLLECTION_NAME_MAX_LENGTH].strip("_")
    if len(name) > room:
        name = name[:room].rstrip("_")
    return f"{prefix}_{name}"
