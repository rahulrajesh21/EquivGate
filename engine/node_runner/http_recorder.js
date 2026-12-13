"use strict";

// Records a legacy Node.js web server: each scripted HTTP request is sent to the server's
// createServer(dbPath), and the response (status, content type, body) and a copy of the database
// after it are kept. Every call the server makes into the legacy engine (and every call between
// engine files) is recorded too, with the same recorder the module swarm uses (see runner.js).
//
// Usage: node http_recorder.js <payload_json_path>
// payload: { server, code_dir, db_path, requests, snapshot_dir, out }
// A request is { method, path, body?, raw_body? }; a string "$<n>.<field>" anywhere in its body or
// path is replaced by that field of request n's JSON response (for ids the server generates).

const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const { makeRecorder, installRecorder } = require("./runner");

function substitute(value, responses) {
  if (typeof value === "string") {
    return value.replace(/\$(\d+)\.(\w+)/g, (whole, n, field) => {
      const body = responses[Number(n)] && responses[Number(n)].json;
      return body && body[field] !== undefined ? String(body[field]) : whole;
    });
  }
  if (Array.isArray(value)) return value.map((v) => substitute(v, responses));
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, substitute(v, responses)]));
  }
  return value;
}

function send(port, method, reqPath, body) {
  return new Promise((resolve, reject) => {
    const req = http.request(
      { host: "127.0.0.1", port, method, path: reqPath, headers: body ? { "Content-Type": "application/json" } : {} },
      (res) => {
        const chunks = [];
        res.on("data", (c) => chunks.push(c));
        res.on("end", () => resolve({ status: res.statusCode, contentType: res.headers["content-type"] || "", body: Buffer.concat(chunks) }));
      }
    );
    req.on("error", reject);
    if (body !== undefined && body !== null) req.write(body);
    req.end();
  });
}

async function main() {
  const payload = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  const dbPath = path.resolve(payload.db_path);
  const codeDir = fs.realpathSync(payload.code_dir);
  fs.mkdirSync(payload.snapshot_dir, { recursive: true });
  const recorder = makeRecorder(codeDir, dbPath, payload.snapshot_dir);
  installRecorder(recorder, codeDir);
  const { createServer } = require(path.resolve(payload.server));
  const server = createServer(dbPath);
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const port = server.address().port;
  const responses = [];
  try {
    for (let i = 0; i < payload.requests.length; i += 1) {
      const spec = payload.requests[i];
      const reqPath = substitute(spec.path, responses);
      const body = spec.raw_body !== undefined ? spec.raw_body
        : spec.body !== undefined ? JSON.stringify(substitute(spec.body, responses)) : null;
      const callsBefore = recorder.calls.length;
      const res = await send(port, spec.method, reqPath, body);
      let json = null;
      if (res.contentType.startsWith("application/json")) {
        try { json = JSON.parse(res.body.toString("utf8")); } catch (_) { json = null; }
      }
      const rowsPath = path.join(payload.snapshot_dir, `request-${i}.db`);
      fs.copyFileSync(dbPath, rowsPath);
      responses.push({
        index: i, method: spec.method, path: reqPath, sent_body: body, status: res.status,
        content_type: res.contentType, body_b64: res.body.toString("base64"), json,
        rows_path: rowsPath, calls: [callsBefore, recorder.calls.length],
      });
    }
  } finally {
    server.close();
  }
  fs.writeFileSync(payload.out, JSON.stringify({ responses, calls: recorder.calls, constants: recorder.constants }), "utf8");
}

main().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
