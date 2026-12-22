"use strict";

const { findTags } = require("./text_stats");
const { describe } = require("./note_fields");
const { checkText, checkPin } = require("./limits");
const store = require("./notes_store");

const VALID_ACTIONS = new Set(["CREATE_NOTE", "EDIT_NOTE", "PIN_NOTE", "UNPIN_NOTE", "ARCHIVE_NOTE", "RESTORE_NOTE", "DELETE_NOTE"]);

// One action on one note. Refused actions change nothing except the activity list.
function executeNoteAction(event, dbPath) {
  const action = String(event.action);
  const noteId = String(event.note_id);
  const db = store.openStore(dbPath);

  const finish = (status, reason, note) => {
    const outcome = {
      event_id: String(event.event_id),
      note_id: noteId,
      status,
      reason_code: reason,
      revision: note ? Number(note.revision) : 0,
      word_count: note ? Number(note.word_count) : 0,
      reading_minutes: note ? note.reading_minutes : "0.0",
      preview: note ? note.preview : "",
      tags: note ? note.tags : "",
    };
    store.recordActivity(db, event, outcome);
    return outcome;
  };

  try {
    const note = store.getNote(db, noteId);
    if (!VALID_ACTIONS.has(action)) return finish("REJECTED", "INVALID_ACTION", note);

    if (action === "CREATE_NOTE") {
      if (note) return finish("REJECTED", "NOTE_EXISTS", note);
      const notebook = store.getNotebook(db, String(event.notebook_id));
      if (!notebook) return finish("REJECTED", "NOTEBOOK_NOT_FOUND", null);
      const title = String(event.title || "");
      const body = String(event.body || "");
      const problem = checkText(title, body, findTags(body));
      if (problem) return finish("REJECTED", problem, null);
      const seq = Number(notebook.change_seq) + 1;
      const created = { note_id: noteId, notebook_id: notebook.notebook_id, ...describe(title.trim() || "Untitled", body), revision: 1, changed_seq: seq };
      store.insertNote(db, created);
      store.refreshNotebook(db, notebook.notebook_id, seq);
      return finish("APPLIED", "NOTE_CREATED", created);
    }

    if (!note) return finish("REJECTED", "NOTE_NOT_FOUND", null);
    const notebook = store.getNotebook(db, note.notebook_id);
    const seq = Number(notebook.change_seq) + 1;
    const archived = Number(note.is_archived) === 1;
    const apply = (changes, reason) => {
      const next = { ...note, ...changes, revision: Number(note.revision) + 1, changed_seq: seq };
      store.saveNote(db, next);
      store.refreshNotebook(db, notebook.notebook_id, seq);
      return finish("APPLIED", reason, next);
    };

    if (action === "RESTORE_NOTE") {
      return archived ? apply({ is_archived: 0 }, "NOTE_RESTORED") : finish("REJECTED", "NOT_ARCHIVED", note);
    }
    if (action === "DELETE_NOTE") {
      if (!archived) return finish("REJECTED", "NOT_ARCHIVED", note);
      store.removeNote(db, noteId);
      store.refreshNotebook(db, notebook.notebook_id, seq);
      return finish("APPLIED", "NOTE_DELETED", note);
    }
    if (archived) return finish("REJECTED", "NOTE_ARCHIVED", note);

    if (action === "ARCHIVE_NOTE") return apply({ is_archived: 1, is_pinned: 0 }, "NOTE_ARCHIVED_OK");
    if (action === "UNPIN_NOTE") {
      return Number(note.is_pinned) === 1 ? apply({ is_pinned: 0 }, "NOTE_UNPINNED") : finish("REJECTED", "NOT_PINNED", note);
    }
    if (action === "PIN_NOTE") {
      const problem = checkPin(notebook, note);
      return problem ? finish("REJECTED", problem, note) : apply({ is_pinned: 1 }, "NOTE_PINNED");
    }

    // EDIT_NOTE: a missing title or body stays as it is.
    if (event.base_revision !== undefined && Number(event.base_revision) !== Number(note.revision)) {
      return finish("REJECTED", "STALE_REVISION", note);
    }
    const title = event.title === undefined ? note.title : String(event.title);
    const body = event.body === undefined ? note.body : String(event.body);
    const problem = checkText(title, body, findTags(body));
    if (problem) return finish("REJECTED", problem, note);
    return apply(describe(title.trim() || "Untitled", body), "NOTE_SAVED");
  } finally {
    db.close();
  }
}

module.exports = { executeNoteAction };
