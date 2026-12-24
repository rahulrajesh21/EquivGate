"use strict";
// Starts an old web server whose file exports createServer(dbPath): node old_server.js <file> <database> <port> [now]
// `now` (milliseconds) is what its clock always says. It ends with the process that started it: its stdin closes then.

process.stdin.resume().on("end", () => process.exit());
const follow = process.env.EQUIVGATE_FOLLOW; // a file for the lists of what ran, see below
const lines = process.env.EQUIVGATE_FOLLOW_LINES; // which lines ran in all, instead of which functions ran since the last time
delete process.env.EQUIVGATE_FOLLOW;
delete process.env.EQUIVGATE_FOLLOW_LINES;
const [file, database, port, now] = process.argv.slice(2);
process.argv.splice(2); // the app's own options are not ours
require("./offline.js")(port);

// Node took this name away in version 14. Old apps still call it, and would only show how old they are.
const os = require("os");
os.tmpDir ??= os.tmpdir;

if (now) {
  const Real = Date;
  const at = Number(now);
  globalThis.Date = new Proxy(Real, {
    construct: (target, args, as) => Reflect.construct(target, args.length ? args : [at], as),
    apply: () => new Real(at).toString(),
    get: (target, key) => (key === "now" ? () => at : Reflect.get(target, key)),
  });
  Real.prototype.constructor = globalThis.Date;
}

// Each line on stdin asks which functions of the app ran since the line before. The answer is a line in the file `follow`:
// [[file, name, [positions of the functions it called]], ...]. The engine itself counts what ran, so the app's code stays
// as it is. Who called whom is read from the text of the functions that ran, because an old app often goes on in a callback.
// For `lines` the answer is { path: [[start, end, whether it ran], ...] }, once: js_functions.js makes functions and lines of it.
if (follow) {
  const fs = require("fs"), path = require("path"), url = require("url");
  const session = new (require("inspector").Session)();
  session.connect();
  const post = (method, params) => {
    let got;
    session.post(method, params, (error, result) => (got = result));
    return got;
  };
  post("Profiler.enable");
  post("Profiler.startPreciseCoverage", { callCount: !lines, detailed: Boolean(lines) });
  const root = path.dirname(fs.realpathSync(file)) + path.sep, texts = {};
  const taken = () => post("Profiler.takePreciseCoverage").result
    .map((script) => ({ ...script, at: script.url.startsWith("file:") ? url.fileURLToPath(script.url) : script.url }))
    .filter(({ at }) => at.startsWith(root) && !at.includes(`${path.sep}node_modules${path.sep}`));
  const ranges = () => Object.fromEntries(taken().map(({ at, functions }) => [
    at, functions.flatMap((f) => f.ranges.map((r) => [r.startOffset, r.endOffset, r.count > 0]))]));
  const ran = () => {
    const found = [];
    for (const script of taken()) {
      const { at } = script;
      const text = (texts[at] ??= fs.readFileSync(at, "utf8"));
      const parts = script.functions.map((f) => ({ name: f.functionName.split(".").pop(), ...f.ranges[0] }))
        .filter((f) => f.count && (f.name || f.startOffset > 0)).sort((a, b) => a.startOffset - b.startOffset || b.endOffset - a.endOffset);
      let end = 0; // of the last function that is not inside another
      for (const part of parts) {
        const inside = part.startOffset < end;
        if (!inside) end = part.endOffset;
        if (!part.name && inside) continue; // a callback belongs to the function around it
        const body = text.slice(part.startOffset, part.endOffset);
        found.push({ file: path.relative(root, at), name: part.name || `line ${text.slice(0, part.startOffset).split("\n").length}`,
          named: Boolean(part.name), asks: new Set([...body.matchAll(/([\w$]+)\s*\(/g)].map((m) => m[1])) });
      }
    }
    const byName = new Map();
    found.forEach((f, at) => f.named && byName.set(f.name, [...(byName.get(f.name) || []), at]));
    return found.map((f, own) => {
      const calls = [];
      for (const name of f.asks) {
        const all = (byName.get(name) || []).filter((at) => at !== own);
        const near = all.filter((at) => found[at].file === f.file);
        calls.push(...(near.length ? near : all.length === 1 ? all : [])); // which one of several is not clear
      }
      return [f.file, f.name, calls];
    });
  };
  process.stdin.on("data", (asked) => {
    for (const line of String(asked)) if (line === "\n") fs.appendFileSync(follow, JSON.stringify(lines ? ranges() : ran()) + "\n");
  });
}

require(file).createServer(database).listen(Number(port), "127.0.0.1");
