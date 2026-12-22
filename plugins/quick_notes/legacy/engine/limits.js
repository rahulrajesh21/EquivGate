"use strict";

const MAX_TITLE = 80;
const MAX_BODY = 5000;
const MAX_TAGS = 5;
const MAX_PINNED = 3;

// Lengths are JavaScript string lengths, so most emojis count as two.
function checkText(title, body, tags) {
  if (title.trim() === "" && body.trim() === "") return "EMPTY_NOTE";
  if (title.length > MAX_TITLE) return "TITLE_TOO_LONG";
  if (body.length > MAX_BODY) return "BODY_TOO_LONG";
  if (tags.length > MAX_TAGS) return "TOO_MANY_TAGS";
  return null;
}

function checkPin(notebook, note) {
  if (Number(note.is_pinned) === 1) return "ALREADY_PINNED";
  if (Number(notebook.pinned_count) >= MAX_PINNED) return "PIN_LIMIT_REACHED";
  return null;
}

module.exports = { checkText, checkPin };
