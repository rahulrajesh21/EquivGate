"use strict";
/*
 * Lists the functions of JavaScript files, and which of their lines ran.
 *
 * Input (JSON on stdin): { files: [path, ...], ran: [{ by, scripts: { path: [[start, end, ran], ...] } }, ...] }
 *   `scripts` has the block ranges that Node's own profiler gave (old_server.js); an inner range counts, not the one around it.
 * Output (JSON on stdout): { path: [{ name, line, lines: [line, ...], ran: { by: [line, ...] } }, ...] }, without files that
 *   are not JavaScript.
 *
 * node --expose-internals js_functions.js: the parser is the one inside Node, so nothing has to be installed.
 */
const fs = require("fs");
const { parse } = require("internal/deps/acorn/acorn/dist/acorn");

const VERBS = new Set(["get", "post", "put", "patch", "delete", "all", "use", "head", "options"]);

const nameOf = (node) => !node ? "" : node.type === "Identifier" || node.type === "PrivateIdentifier" ? node.name
  : node.type === "Literal" ? String(node.value) : node.type === "MemberExpression" && !node.computed ? nameOf(node.property) : "";

function read(text) {
  let tree;
  for (const sourceType of ["script", "module"]) {
    try {
      tree = parse(text, { ecmaVersion: "latest", sourceType, allowReturnOutsideFunction: true, allowHashBang: true, locations: true });
      break;
    } catch {}
  }
  if (!tree) return null;
  const found = [];
  // `own` is the listed function around the node; `name` is what its parent calls it; `within` is the class around it.
  const walk = (node, own, name, within) => {
    if (!node || typeof node.type !== "string") return;
    if (/^(Function|ArrowFunction)/.test(node.type)) {
      const called = nameOf(node.id) || name;
      // a callback belongs to the function around it; one without a function around it is listed too
      if (called || !own) {
        own = { name: called || "unnamed function", line: node.loc.start.line, at: [] };
        found.push(own);
      }
      if (node.body.type !== "BlockStatement") own.at.push([node.body.loc.start.line, node.body.start]);
      for (const part of node.params) walk(part, own, "", "");
      walk(node.body, own, "", "");
      return;
    }
    if (own && /(Statement|Declaration)$/.test(node.type) && !["BlockStatement", "EmptyStatement", "FunctionDeclaration"].includes(node.type))
      own.at.push([node.loc.start.line, node.start]);
    if (node.type === "CallExpression" || node.type === "NewExpression") {
      const direct = /^(Function|ArrowFunction)/.test(node.callee.type); // (function () { ... })() only wraps what is in it
      if (direct) {
        for (const part of node.callee.params) walk(part, own, "", "");
        walk(node.callee.body, own, "", "");
      } else walk(node.callee, own, "", "");
      const verb = nameOf(node.callee), to = node.arguments[0];
      const route = VERBS.has(verb) && to?.type === "Literal" && String(to.value).startsWith("/") ? `${verb.toUpperCase()} ${to.value}` : "";
      for (const part of node.arguments) walk(part, own, route, "");
      return;
    }
    for (const [key, value] of Object.entries(node)) {
      if (key === "loc") continue;
      let given = "";
      if (node.type === "VariableDeclarator" && key === "init") given = nameOf(node.id);
      else if (node.type === "AssignmentExpression" && key === "right") given = nameOf(node.left) === "exports" ? "exports" : nameOf(node.left);
      else if (["Property", "MethodDefinition", "PropertyDefinition"].includes(node.type) && key === "value")
        given = (within ? `${within}.` : "") + nameOf(node.key);
      const inside = node.type === "ClassBody" ? within : node.type.startsWith("Class") ? nameOf(node.id) || name : "";
      for (const part of Array.isArray(value) ? value : [value]) walk(part, own, given, inside);
    }
  };
  walk(tree, null, "", "");
  return found;
}

const asked = JSON.parse(fs.readFileSync(0, "utf8")), out = {};
for (const file of asked.files) {
  let found = null;
  try {
    found = read(fs.readFileSync(file, "utf8"));
  } catch {}
  if (!found) continue;
  const marks = asked.ran.map(({ by, scripts }) => [by, scripts[file]]).filter(([, ranges]) => ranges);
  out[file] = found.filter((f) => f.at.length).map((f) => {
    const ran = {};
    for (const [by, ranges] of marks) {
      const lines = f.at.filter(([, at]) => {
        let best = null; // the smallest range around it; the later one of two alike is the inner one
        for (const range of ranges) if (range[0] <= at && at < range[1] && (!best || range[1] - range[0] <= best[1] - best[0])) best = range;
        return best && best[2];
      }).map(([line]) => line);
      if (lines.length) ran[by] = [...new Set([...(ran[by] || []), ...lines])];
    }
    return { name: f.name, line: f.line, lines: [...new Set(f.at.map(([line]) => line))], ran };
  });
}
process.stdout.write(JSON.stringify(out));
