"use strict";

const $ = (id) => document.getElementById(id);
const view = { book: null, archive: false, noteId: null, found: null, state: { notebooks: [], notes: [] } };
const MESSAGES = {
  NOTE_CREATED: "Note created", NOTE_SAVED: "Saved", NOTE_PINNED: "Pinned", NOTE_UNPINNED: "Unpinned",
  NOTE_ARCHIVED_OK: "Moved to the archive", NOTE_RESTORED: "Restored", NOTE_DELETED: "Deleted",
  PIN_LIMIT_REACHED: "A notebook can have 3 pinned notes", TITLE_TOO_LONG: "The title is too long (80 characters)",
  BODY_TOO_LONG: "The note is too long (5000 characters)", TOO_MANY_TAGS: "A note can have 5 tags",
  EMPTY_NOTE: "Write a title or some text first", STALE_REVISION: "This note was changed somewhere else. Open it again.",
};

function toast(text) {
  $("toast").textContent = text;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => ($("toast").textContent = ""), 4000);
}

function element(tag, className, text) {
  const el = document.createElement(tag);
  el.className = className;
  el.textContent = text;
  return el;
}

const current = () => view.state.notes.find((n) => n.note_id === view.noteId);

function shown() {
  return view.state.notes.filter((n) => {
    if (view.found) return view.found.includes(n.note_id);
    return view.archive ? n.is_archived === 1 : n.is_archived === 0 && n.notebook_id === view.book;
  });
}

function render() {
  $("book-list").replaceChildren(
    ...view.state.notebooks.map((b) => {
      const button = element("button", "book" + (!view.archive && !view.found && b.notebook_id === view.book ? " active" : ""), "");
      button.type = "button";
      button.append(element("span", "", b.name), element("span", "count", b.note_count));
      button.onclick = () => open({ book: b.notebook_id, archive: false });
      return button;
    })
  );
  $("archive-count").textContent = view.state.notes.filter((n) => n.is_archived === 1).length;
  $("archive-view").classList.toggle("active", view.archive && !view.found);

  const notes = shown();
  const book = view.state.notebooks.find((b) => b.notebook_id === view.book);
  $("list-title").textContent = view.found
    ? `${notes.length} found`
    : view.archive ? "Archived notes" : `${book.note_count} notes · ${book.word_total} words`;
  $("note-list").replaceChildren(
    ...notes.map((n) => {
      const item = document.createElement("li");
      const button = element("button", "note" + (n.note_id === view.noteId ? " active" : ""), "");
      button.type = "button";
      button.append(element("strong", "", (n.is_pinned ? "📌 " : "") + n.title), element("small", "", n.preview || "No text"));
      button.onclick = () => { view.noteId = n.note_id; render(); };
      item.append(button);
      return item;
    })
  );

  const note = current();
  $("editor").hidden = !note;
  $("empty").hidden = Boolean(note);
  if (!note) return;
  const archived = note.is_archived === 1;
  $("title").value = note.title;
  $("body").value = note.body;
  $("title").readOnly = $("body").readOnly = archived;
  $("tags").textContent = note.tags ? note.tags.split(",").map((t) => `#${t}`).join("  ") : "";
  $("stats").textContent = `${note.word_count} words · ${note.reading_minutes} min · version ${note.revision}`;
  $("pin").textContent = note.is_pinned ? "Unpin" : "Pin";
  $("archive").textContent = archived ? "Restore" : "Archive";
  $("pin").hidden = $("save").hidden = archived;
  $("delete").hidden = !archived;
}

function open(where) {
  Object.assign(view, where, { noteId: null, found: null });
  $("search").value = "";
  render();
}

async function act(action, fields = {}) {
  const response = await fetch("/api/action", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action, note_id: view.noteId || undefined, ...fields }),
  });
  const data = await response.json();
  if (!response.ok) return toast(data.error);
  view.state = data.state;
  toast(MESSAGES[data.outcome.reason_code] || data.outcome.reason_code);
  return data.outcome;
}

$("new-note").onclick = async () => {
  if (view.archive || view.found) open({ archive: false });
  view.noteId = null;
  const outcome = await act("CREATE_NOTE", { notebook_id: view.book, title: "Untitled" });
  if (outcome) view.noteId = outcome.note_id;
  render();
  $("title").select();
};
$("save").onclick = async () => {
  const outcome = await act("EDIT_NOTE", { title: $("title").value, body: $("body").value, base_revision: current().revision });
  if (outcome && outcome.status === "APPLIED") render();
};
$("pin").onclick = async () => { await act(current().is_pinned ? "UNPIN_NOTE" : "PIN_NOTE"); render(); };
$("archive").onclick = async () => {
  await act(current().is_archived ? "RESTORE_NOTE" : "ARCHIVE_NOTE");
  view.noteId = null;
  render();
};
$("delete").onclick = async () => { await act("DELETE_NOTE"); view.noteId = null; render(); };
$("archive-view").onclick = () => open({ archive: true });
$("search").oninput = async () => {
  const question = $("search").value;
  const found = question.trim() ? (await (await fetch(`/api/search?q=${encodeURIComponent(question)}`)).json()).note_ids : null;
  if ($("search").value !== question) return;
  view.found = found;
  render();
};

fetch("/api/state").then((r) => r.json()).then((state) => {
  view.state = state;
  view.book = state.notebooks[0].notebook_id;
  render();
});
