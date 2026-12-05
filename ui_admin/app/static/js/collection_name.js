/* The name a new collection gets in Milvus.
   The code name of the form is not the name the collection is stored under:
   the engine names its Milvus collection with it, and a Milvus collection
   name is an identifier. These are the same rules as core/naming.py of the
   UI and sse_api/data/core/naming.py of the engine — the server has the last
   word, initCollectionNamePreview in app.js only shows what will be stored
   while the name is typed. Loaded before app.js; no DOM of its own, which is
   what lets tests/smoke_test.py run it in node and compare it with Python. */

const MILVUS_NAME_MAX_LENGTH = 255;

// Letters without a decomposition of their own (NFKD leaves the ogonek, the
// stroke and the ligatures alone), folded to plain Latin letters.
const FOLDED_LETTERS = {
  ą: "a",
  ć: "c",
  ę: "e",
  ė: "e",
  š: "s",
  ž: "z",
  ż: "z",
  ź: "z",
  ł: "l",
  ń: "n",
  ó: "o",
  ś: "s",
  ð: "d",
  þ: "th",
  ø: "o",
  æ: "ae",
  œ: "oe",
  ß: "ss",
};

function foldLetters(text) {
  return String(text)
    .normalize("NFKD")
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[\p{M}]/gu, "")
    .split("")
    .map((char) => FOLDED_LETTERS[char] || char)
    .join("");
}

function cleanCollectionName(value, maxLength = MILVUS_NAME_MAX_LENGTH) {
  const limit = Math.min(
    Math.max(parseInt(maxLength, 10) || 0, 1),
    MILVUS_NAME_MAX_LENGTH
  );
  const cleaned = foldLetters(value == null ? "" : value)
    .replace(/[^a-z0-9_]+/g, "_")
    .replace(/__+/g, "_")
    .replace(/^_+/, "")
    .slice(0, limit)
    .replace(/_+$/, "");
  // An identifier cannot open with a digit
  if (!/^[0-9]/.test(cleaned)) return cleaned;
  return `_${cleaned}`.slice(0, limit).replace(/_+$/, "");
}

function collectionFullName(username, codeName) {
  const prefix = cleanCollectionName(username);
  const name = cleanCollectionName(codeName);
  if (!prefix) return name;
  if (!name) return prefix;
  // The prefix already opens the identifier, so the leading underscore a code
  // name of digits needed on its own is redundant here
  const part = name.replace(/^_+/, "");
  // The length is spent on the code name first: a long login must not eat the
  // part which says what the collection is about
  const room = MILVUS_NAME_MAX_LENGTH - prefix.length - 1;
  if (room <= 0) {
    return prefix.slice(0, MILVUS_NAME_MAX_LENGTH).replace(/_+$/, "");
  }
  const shortened =
    part.length > room ? part.slice(0, room).replace(/_+$/, "") : part;
  return `${prefix}_${shortened}`;
}
