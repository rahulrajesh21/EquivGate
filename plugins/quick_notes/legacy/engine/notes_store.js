"use strict";

const { DatabaseSync } = require("node:sqlite");

function openStore(dbPath) {
  return new DatabaseSync(dbPath);
}

function getNotebook(db, notebookId) {
  return db.prepare("SELECT * FROM notebooks WHERE notebook_id = ?").get(notebookId);
}

function getNote(db, noteId) {
  return db.prepare("SELECT * FROM notes WHERE note_id = ?").get(noteId);
}

function insertNote(db, note) {
  db.prepare(
    "INSERT INTO notes (note_id, notebook_id, title, body, preview, tags, word_count, reading_minutes, is_pinned, is_archived, revision, changed_seq) " +
      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 1, ?)"
  ).run(note.note_id, note.notebook_id, note.title, note.body, note.preview, note.tags, note.word_count, note.reading_minutes, note.changed_seq);
}

function saveNote(db, note) {
  db.prepare(
    "UPDATE notes SET title = ?, body = ?, preview = ?, tags = ?, word_count = ?, reading_minutes = ?, is_pinned = ?, " +
      "is_archived = ?, revision = ?, changed_seq = ? WHERE note_id = ?"
  ).run(note.title, note.body, note.preview, note.tags, note.word_count, note.reading_minutes, note.is_pinned,
    note.is_archived, note.revision, note.changed_seq, note.note_id);
}

function removeNote(db, noteId) {
  db.prepare("DELETE FROM notes WHERE note_id = ?").run(noteId);
}

// Archived notes stay in the notebook but are not counted. Every change moves the notebook's counter by one.
function refreshNotebook(db, notebookId, changeSeq) {
  const sums = db
    .prepare("SELECT COUNT(*) AS n, COALESCE(SUM(is_pinned), 0) AS p, COALESCE(SUM(word_count), 0) AS w FROM notes WHERE notebook_id = ? AND is_archived = 0")
    .get(notebookId);
  db.prepare("UPDATE notebooks SET note_count = ?, pinned_count = ?, word_total = ?, change_seq = ? WHERE notebook_id = ?")
    .run(sums.n, sums.p, sums.w, changeSeq, notebookId);
}

function recordActivity(db, event, outcome) {
  db.prepare(
    "INSERT INTO note_activity (event_id, note_id, action, status, reason_code, revision) VALUES (?, ?, ?, ?, ?, ?)"
  ).run(outcome.event_id, outcome.note_id, String(event.action), outcome.status, outcome.reason_code, outcome.revision);
}

module.exports = { openStore, getNotebook, getNote, insertNote, saveNote, removeNote, refreshNotebook, recordActivity };
