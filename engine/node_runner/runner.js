"use strict";

const fs = require("node:fs");
const path = require("node:path");
const inspector = require("node:inspector");
const { pathToFileURL } = require("node:url");

function offsetToLine(starts, offset) {
  let lo = 0;
  let hi = starts.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (starts[mid] <= offset) {
      lo = mid;
    } else {
      hi = mid - 1;
    }
  }
  return lo + 1;
}

function isExecutableLine(lineText) {
  const trimmed = lineText.trim();
  if (!trimmed) return false;
  if (trimmed.startsWith("//") || trimmed.startsWith("/*") || trimmed.startsWith("*")) return false;
  if (trimmed === "{" || trimmed === "}" || trimmed === "};" || trimmed === ");") return false;
  if (trimmed === "} else {" || trimmed === "else {") return false;
  return true;
}

function extractCoverage(result, urlToLabel, multiFile) {
  const total = [];
  const covered = [];
  const seen = new Set();

  for (const script of result) {
    const label = urlToLabel.get(script.url);
    if (!label || seen.has(label)) continue;
    seen.add(label);

    const src = fs.readFileSync(new URL(script.url), "utf8");
    const lines = src.split("\n");
    const starts = [0];
    for (let i = 0; i < lines.length - 1; i++) {
      starts.push(starts[i] + lines[i].length + 1);
    }

    const counts = new Map();
    for (const fn of script.functions) {
      if (!fn.functionName) continue;
      for (const range of fn.ranges) {
        let startLine = offsetToLine(starts, range.startOffset);
        const endLine = offsetToLine(starts, Math.max(range.startOffset, range.endOffset - 1));
        if (range.count === 0 && range.startOffset > starts[startLine - 1]) {
          const prefix = src.slice(starts[startLine - 1], range.startOffset).trim();
          if (prefix && prefix !== "}") {
            startLine += 1;
          }
        }
        for (let ln = startLine; ln <= Math.min(endLine, lines.length); ln++) {
          if (isExecutableLine(lines[ln - 1])) {
            counts.set(ln, range.count);
          }
        }
      }
    }

    for (const [ln, count] of counts.entries()) {
      const id = multiFile ? `${label}:${ln}` : ln;
      total.push(id);
      if (count > 0) {
        covered.push(id);
      }
    }
  }
  return { total, covered };
}


// --- call recording (module checks) ----------------------------------------------------------------
// Every exported function of every legacy module is wrapped where it is exported, so each call one
// module makes into another (and the runner's call into the entry point) is recorded with its arguments,
// result or exception, and the enclosing recorded call. Values use the module checks' tagged JSON (see
// module_check/polyglot.py); a database handle is {"__state__": ...} and the database path {"__state_path__": ...}.
// "undefined" names the arguments, and the properties of them, that were there without a value ("1", "0.discount").
// "database" is set on every call during which a database was used, also through a connection that it was not given.

function makeRecorder(codeDir, dbPath, snapshotDir) {
  const calls = [];
  const constants = {};
  const stack = [];
  const wrapped = new Set();
  let cases = 0;

  function encode(value, depth = 0) {
    if (depth > 24) return { __opaque__: "nested too deeply" };
    if (value === null || value === undefined) return null;
    if (typeof value === "boolean") return value;
    if (typeof value === "number") {
      if (Number.isInteger(value) && Number.isSafeInteger(value)) return value;
      return { __float__: Number.isFinite(value) ? String(value) : String(value).toLowerCase() };
    }
    if (typeof value === "bigint") return Number(value);
    if (typeof value === "string") return value === dbPath ? { __state_path__: "db_path" } : value;
    if (Array.isArray(value)) return value.map((v) => encode(v, depth + 1));
    if (value instanceof Map) {
      return { __dict__: [...value.entries()].map(([k, v]) => [String(k), encode(v, depth + 1)]).sort(byKey) };
    }
    if (typeof value === "object") {
      const proto = Object.getPrototypeOf(value);
      if (proto === Object.prototype || proto === null) {
        return { __dict__: Object.keys(value).map((k) => [k, encode(value[k], depth + 1)]).sort(byKey) };
      }
      const name = (value.constructor && value.constructor.name) || "Object";
      if (name === "DatabaseSync" || name === "Database") return { __state__: name };
      return { __opaque__: name };
    }
    return { __opaque__: typeof value };
  }

  function byKey(a, b) {
    return a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0;
  }

  function snapshot(name) {
    const target = path.join(snapshotDir, name);
    if (fs.existsSync(dbPath)) fs.copyFileSync(dbPath, target);
    return target;
  }

  function wrap(fn, file, name) {
    return function recorded(...args) {
      const parent = stack.length ? stack[stack.length - 1] : null;
      const encodedArgs = args.map((a) => encode(a));
      const call = {
        id: calls.length,
        parent: parent ? parent.id : null,
        case: parent ? parent.case : cases++,
        file,
        caller: parent ? parent.file : null,
        function: name,
        args: encodedArgs,
      };
      const missing = withoutValue(args);
      if (missing.length) call.undefined = missing;
      if (encodedArgs.some((a) => a && typeof a === "object" && ("__state__" in a || "__state_path__" in a))) {
        call.state = { before: snapshot(`${call.id}-before.db`) };
      }
      calls.push(call);
      stack.push(call);
      try {
        const result = fn.apply(this, args);
        call.outcome = { result: encode(result) };
        return result;
      } catch (err) {
        call.outcome = { raised: (err && err.constructor && err.constructor.name) || "Error" };
        throw err;
      } finally {
        stack.pop();
        if (call.state) call.state.after = snapshot(`${call.id}-after.db`);
      }
    };
  }

  function instrument(absPath, exportsObj) {
    if (wrapped.has(absPath) || !exportsObj || typeof exportsObj !== "object") return;
    wrapped.add(absPath);
    const file = path.relative(codeDir, absPath).split(path.sep).join("/");
    constants[file] = {};
    for (const key of Object.keys(exportsObj)) {
      const value = exportsObj[key];
      if (typeof value === "function") {
        exportsObj[key] = wrap(value, file, key);
      } else {
        constants[file][key] = encode(value);
      }
    }
  }

  function usedDatabase() {
    for (const call of stack) call.database = true;
  }

  return { calls, constants, instrument, usedDatabase };
}

function withoutValue(args) {
  const found = [];
  args.forEach((arg, i) => {
    if (arg === undefined) found.push(String(i));
    else if (arg !== null && typeof arg === "object" && !Array.isArray(arg)) {
      for (const key of Object.keys(arg)) if (arg[key] === undefined) found.push(`${i}.${key}`);
    }
  });
  return found;
}

const DATABASE_MODULES = new Set(["node:sqlite", "sqlite", "better-sqlite3"]);
const DATABASE_METHODS = ["prepare", "exec", "pragma", "run", "get", "all", "iterate"];

function watchDatabase(exported, used, seen) {
  const watch = (proto) => {
    if (!proto || proto === Object.prototype || seen.has(proto)) return;
    seen.add(proto);
    for (const name of DATABASE_METHODS) {
      const original = Object.prototype.hasOwnProperty.call(proto, name) ? proto[name] : null;
      if (typeof original !== "function") continue;
      proto[name] = function watched(...args) {
        used();
        const result = original.apply(this, args);
        if (name === "prepare" && result) watch(Object.getPrototypeOf(result));
        return result;
      };
    }
  };
  for (const cls of [exported, exported.DatabaseSync, exported.StatementSync]) {
    if (typeof cls === "function") watch(cls.prototype);
  }
}

function installRecorder(recorder, codeDir, { databases = false } = {}) {
  const watched = new Set();
  const Module = require("node:module");
  const original = Module.prototype.require;
  Module.prototype.require = function patchedRequire(id) {
    const exported = original.apply(this, arguments);
    if (databases && DATABASE_MODULES.has(id)) watchDatabase(exported, recorder.usedDatabase, watched);
    let resolved = null;
    try {
      resolved = Module._resolveFilename(id, this);
    } catch (_) {
      resolved = null;
    }
    if (resolved && path.isAbsolute(resolved) && resolved.startsWith(codeDir + path.sep)) {
      recorder.instrument(resolved, exported);
    }
    return exported;
  };
}

async function main() {
  const [, , inputPath, outputPath, coveragePath] = process.argv;
  if (!inputPath || !outputPath) {
    console.error("Usage: node runner.js <input_json_path> <output_json_path> [coverage_json_path]");
    process.exit(2);
  }

  const payload = JSON.parse(fs.readFileSync(inputPath, "utf8"));
  const codeDir = path.resolve(payload.code_dir);
  const entryPath = path.resolve(codeDir, payload.module);
  if (!entryPath.startsWith(codeDir + path.sep) && entryPath !== codeDir) {
    throw new Error(`Legacy module escapes code_dir: ${payload.module}`);
  }
  const fnName = String(payload.function);
  const dbPath = String(payload.db_path);
  const params = Object.freeze({ ...(payload.params || {}) });
  const cases = Array.isArray(payload.cases) ? payload.cases : [];
  const trace = Boolean(payload.trace_coverage && coveragePath);
  const sources = Array.isArray(payload.sources) ? payload.sources : [];
  const recordPath = payload.record_calls_path ? String(payload.record_calls_path) : null;
  let recorder = null;
  if (recordPath) {
    const snapshotDir = String(payload.snapshot_dir);
    fs.mkdirSync(snapshotDir, { recursive: true });
    recorder = makeRecorder(fs.realpathSync(codeDir), dbPath, snapshotDir);
    installRecorder(recorder, fs.realpathSync(codeDir), { databases: true });
  }

  let session = null;
  const post = (method, arg = {}) =>
    new Promise((resolve, reject) => {
      session.post(method, arg, (err, res) => (err ? reject(err) : resolve(res)));
    });

  if (trace) {
    session = new inspector.Session();
    session.connect();
    await post("Profiler.enable");
    await post("Profiler.startPreciseCoverage", { callCount: true, detailed: true });
  }

  const urlToLabel = new Map();
  for (const rel of sources) {
    const abs = path.resolve(codeDir, rel);
    if (abs.startsWith(codeDir + path.sep) && fs.existsSync(abs)) {
      urlToLabel.set(pathToFileURL(fs.realpathSync(abs)).href, rel.replaceAll("\\", "/"));
      if (trace && abs !== entryPath) {
        require(abs);
      }
    }
  }
  const entryMod = require(entryPath);
  if (recorder) {
    for (const rel of sources) {
      const abs = path.resolve(codeDir, rel);
      if (abs.startsWith(codeDir + path.sep) && fs.existsSync(abs) && rel.endsWith(".js")) {
        recorder.instrument(fs.realpathSync(abs), require(abs));
      }
    }
    recorder.instrument(fs.realpathSync(entryPath), entryMod);
  }
  const fn = entryMod && entryMod[fnName];
  if (typeof fn !== "function") {
    throw new Error(`Missing exported function '${fnName}' in ${payload.module}`);
  }

  const results = [];
  for (const item of cases) {
    results.push(fn(item, dbPath, params));
  }
  fs.writeFileSync(outputPath, JSON.stringify(results), "utf8");
  if (recorder) {
    fs.writeFileSync(recordPath, JSON.stringify({ calls: recorder.calls, constants: recorder.constants }), "utf8");
  }

  if (trace) {
    const { result } = await post("Profiler.takePreciseCoverage");
    await post("Profiler.stopPreciseCoverage");
    session.disconnect();
    const cov = extractCoverage(result, urlToLabel, sources.length > 1);
    fs.writeFileSync(coveragePath, JSON.stringify(cov), "utf8");
  }
}

if (require.main === module) {
  require("./offline.js")(); // http_recorder.js uses this file too, and asks the old server itself
  main().catch((err) => {
    console.error(err && err.stack ? err.stack : String(err));
    process.exit(1);
  });
}

module.exports = { makeRecorder, installRecorder };
