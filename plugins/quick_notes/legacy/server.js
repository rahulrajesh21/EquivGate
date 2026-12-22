"use strict";

const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const { DatabaseSync } = require("node:sqlite");
const { executeNoteAction } = require("./engine/entrypoint");

const WEB_DIR = path.join(__dirname, "web");
const PORT = Number(process.env.NOTES_PORT || 4200);
const DB_PATH = path.resolve(process.env.NOTES_DB_PATH || path.join(__dirname, "..", "data", "quick_notes.db"));
const MIME = { ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "application/javascript; charset=utf-8" };

function json(res, status, data) {
  res.writeHead(status, { "Content-Type": "application/json; charset=utf-8" });
  res.end(JSON.stringify(data));
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const parts = [];
    req.on("data", (part) => parts.push(part));
    req.on("end", () => {
      try {
        const raw = Buffer.concat(parts).toString("utf8");
        resolve(raw ? JSON.parse(raw) : {});
      } catch (err) {
        reject(err);
      }
    });
    req.on("error", reject);
  });
}

function loadState(dbPath) {
  const db = new DatabaseSync(dbPath);
  try {
    return {
      notebooks: db.prepare("SELECT * FROM notebooks ORDER BY notebook_id").all(),
      notes: db.prepare("SELECT * FROM notes ORDER BY is_pinned DESC, changed_seq DESC, note_id").all(),
    };
  } finally {
    db.close();
  }
}

// Notes that hold every word of the question, in the title, the text or a tag. Archived notes are left out.
function search(dbPath, question) {
  const words = question.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  return loadState(dbPath)
    .notes.filter((n) => Number(n.is_archived) === 0)
    .filter((n) => words.every((w) => `${n.title}\n${n.body}\n${n.tags}`.toLowerCase().includes(w)))
    .map((n) => n.note_id);
}

function createServer(dbPath = DB_PATH) {
  return http.createServer(async (req, res) => {
    const url = new URL(req.url, "http://127.0.0.1");
    try {
      if (req.method === "GET" && url.pathname === "/api/state") return json(res, 200, loadState(dbPath));
      if (req.method === "GET" && url.pathname === "/api/search") {
        return json(res, 200, { note_ids: search(dbPath, url.searchParams.get("q") || "") });
      }
      if (req.method === "POST" && url.pathname === "/api/action") {
        const body = await readBody(req).catch(() => null);
        if (body === null || typeof body !== "object" || !body.action) return json(res, 400, { error: "action is required" });
        const now = Date.now();
        const event = { ...body, event_id: body.event_id || `WEB-${now}`, note_id: body.note_id || `NT-${now}` };
        return json(res, 200, { outcome: executeNoteAction(event, dbPath), state: loadState(dbPath) });
      }
      if (req.method === "GET") {
        const target = path.resolve(WEB_DIR, url.pathname === "/" ? "index.html" : url.pathname.replace(/^\/+/, ""));
        if (target.startsWith(WEB_DIR + path.sep) && fs.existsSync(target) && fs.statSync(target).isFile()) {
          res.writeHead(200, { "Content-Type": MIME[path.extname(target)] || "application/octet-stream" });
          return res.end(fs.readFileSync(target));
        }
      }
      return json(res, 404, { error: "Not found" });
    } catch (err) {
      return json(res, 500, { error: err.message });
    }
  });
}

if (require.main === module) {
  createServer().listen(PORT, "127.0.0.1", () => console.log(`Quick Notes at http://127.0.0.1:${PORT} (data: ${DB_PATH})`));
}

module.exports = { createServer };
