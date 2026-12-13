"use strict";

const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const { DatabaseSync } = require("node:sqlite");
const { executeNotionAction } = require("./engine/entrypoint");

const ROOT_DIR = path.resolve(__dirname, "..", "..", "..");
const DEFAULT_DB = path.join(ROOT_DIR, "data", "notion_master.db");
const WEB_DIR = path.join(__dirname, "web");
const PORT = Number(process.env.NOTION_PORT || 4100);
const DB_PATH = path.resolve(process.env.NOTION_DB_PATH || DEFAULT_DB);

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
};

function json(res, status, data) {
  res.writeHead(status, { "Content-Type": "application/json; charset=utf-8" });
  res.end(JSON.stringify(data));
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    let raw = "";
    req.on("data", (chunk) => {
      raw += chunk;
      if (raw.length > 1024 * 1024) reject(new Error("Payload too large"));
    });
    req.on("end", () => {
      try {
        resolve(raw ? JSON.parse(raw) : {});
      } catch (err) {
        reject(err);
      }
    });
    req.on("error", reject);
  });
}

function loadSnapshot(dbPath) {
  const db = new DatabaseSync(dbPath);
  try {
    const workspaces = db.prepare("SELECT * FROM workspaces ORDER BY workspace_id").all();
    const pages = db
      .prepare(
        "SELECT p.*, m.icon, m.cover, m.is_favorite, m.owner_email, m.status_label " +
          "FROM pages p LEFT JOIN page_ui_meta m ON p.page_id = m.page_id ORDER BY p.page_id"
      )
      .all();
    const blocks = db
      .prepare("SELECT * FROM page_blocks ORDER BY page_id, sort_order, block_id")
      .all();
    const permissions = db
      .prepare("SELECT * FROM page_permissions ORDER BY page_id, permission_id")
      .all();
    const events = db
      .prepare("SELECT * FROM activity_ledger ORDER BY rowid DESC LIMIT 30")
      .all();
    return { workspaces, pages, blocks, permissions, events };
  } finally {
    db.close();
  }
}

function createServer(dbPath = DB_PATH) {
  return http.createServer(async (req, res) => {
    const url = new URL(req.url, `http://${req.headers.host || "127.0.0.1"}`);
    const pathname = url.pathname;

    try {
      if (req.method === "GET" && pathname === "/api/workspace") {
        return json(res, 200, loadSnapshot(dbPath));
      }

      if (req.method === "POST" && pathname === "/api/action") {
        const body = await readBody(req);
        const eventId = body.event_id || `WEB-${Date.now()}`;
        const retentionDays = Number(body.trash_retention_days || 15);
        const outcome = executeNotionAction(
          {
            event_id: eventId,
            page_id: body.page_id,
            action: body.action,
            actor_role: body.actor_role || "OWNER",
            principal: body.principal || "owner@acme.io",
            block_delta: body.block_delta,
            content_bytes: body.content_bytes,
            target_principal: body.target_principal,
            target_role: body.target_role,
            is_guest: body.is_guest,
            public_access: body.public_access,
            lock_page: body.lock_page,
          },
          dbPath,
          { trash_retention_days: retentionDays }
        );

        if (outcome.status === "APPLIED") {
          const db = new DatabaseSync(dbPath);
          try {
            if (body.action === "CREATE_BLOCK" && body.block) {
              const b = body.block;
              db.prepare(
                "INSERT INTO page_blocks (block_id, page_id, sort_order, kind, content, checked, props_json) " +
                  "VALUES (?, ?, ?, ?, ?, ?, ?)"
              ).run(
                b.block_id || `BLK-${Date.now()}`,
                body.page_id,
                Number(b.sort_order || 999),
                String(b.kind || "paragraph"),
                String(b.content || ""),
                Number(b.checked ? 1 : 0),
                JSON.stringify(b.props || {})
              );
            } else if (body.action === "UPDATE_PAGE") {
              if (typeof body.title === "string") {
                db.prepare("UPDATE pages SET title = ? WHERE page_id = ?").run(body.title, body.page_id);
              }
              if (body.ui_meta) {
                const m = body.ui_meta;
                db.prepare(
                  "UPDATE page_ui_meta SET icon = COALESCE(?, icon), cover = COALESCE(?, cover), " +
                    "is_favorite = COALESCE(?, is_favorite) WHERE page_id = ?"
                ).run(m.icon ?? null, m.cover ?? null, m.is_favorite ?? null, body.page_id);
              }
              if (body.update_block) {
                const u = body.update_block;
                db.prepare(
                  "UPDATE page_blocks SET kind = COALESCE(?, kind), content = COALESCE(?, content), " +
                    "checked = COALESCE(?, checked), props_json = COALESCE(?, props_json) WHERE block_id = ?"
                ).run(
                  u.kind ?? null,
                  u.content ?? null,
                  u.checked === undefined ? null : Number(u.checked ? 1 : 0),
                  u.props ? JSON.stringify(u.props) : null,
                  u.block_id
                );
              }
            }
          } finally {
            db.close();
          }
        }
        return json(res, 200, { outcome, snapshot: loadSnapshot(dbPath) });
      }

      if (req.method === "POST" && pathname === "/api/pages/create") {
        const body = await readBody(req);
        const db = new DatabaseSync(dbPath);
        const pageId = `PG-${Date.now().toString().slice(-5)}`;
        try {
          db.prepare(
            "INSERT INTO pages (page_id, workspace_id, parent_page_id, title, is_trashed, days_in_trash, " +
              "is_locked, public_access, block_count, revision) VALUES (?, ?, ?, ?, 0, 0, 0, 0, 1, 1)"
          ).run(pageId, body.workspace_id || "WS-101", body.parent_page_id || "", body.title || "Untitled");
          db.prepare(
            "INSERT INTO page_ui_meta (page_id, icon, cover, is_favorite, owner_email, status_label) " +
              "VALUES (?, ?, ?, 0, ?, ?)"
          ).run(pageId, body.icon || "📄", body.cover || "gradient-amber", body.owner_email || "owner@acme.io", "Draft");
          db.prepare(
            "INSERT INTO page_blocks (block_id, page_id, sort_order, kind, content, checked, props_json) " +
              "VALUES (?, ?, 1, 'paragraph', '', 0, '{}')"
          ).run(`BLK-${Date.now()}`, pageId);
        } finally {
          db.close();
        }
        return json(res, 200, { page_id: pageId, snapshot: loadSnapshot(dbPath) });
      }

      if (req.method === "GET") {
        const rel = pathname === "/" ? "index.html" : pathname.replace(/^\/+/, "");
        const target = path.resolve(WEB_DIR, rel);
        if (!target.startsWith(WEB_DIR + path.sep) || !fs.existsSync(target) || fs.statSync(target).isDirectory()) {
          res.writeHead(404);
          return res.end("Not found");
        }
        const ext = path.extname(target);
        res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
        return fs.createReadStream(target).pipe(res);
      }

      res.writeHead(405);
      res.end("Method not allowed");
    } catch (err) {
      json(res, 500, { error: err.message || String(err) });
    }
  });
}

if (require.main === module) {
  const server = createServer(DB_PATH);
  server.listen(PORT, "127.0.0.1", () => {
    console.log(`Legacy Notion Web App running at http://127.0.0.1:${PORT} (DB: ${DB_PATH})`);
  });
}

module.exports = { createServer, loadSnapshot };
