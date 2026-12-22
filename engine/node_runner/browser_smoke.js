#!/usr/bin/env node
"use strict";
/**
 * Headless browser smoke check of a running web app, over the Chrome DevTools Protocol (no npm packages).
 *
 * Input (JSON on stdin): { browser, url, steps, timeout_ms }
 *   steps: [{ wait_for: css, text?: substring }, { click: css }, { type: text }, { press: "Enter" },
 *           { capture: css, as?: name }]   // capture: the element's visible text, compared between systems
 * Output (JSON on stdout): { ok, steps: [{index, step, ok, ms, error?}], captures: {name: text},
 *                            console_errors: [...], failed_requests: [...], title }
 */

const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

function readStdin() {
  return new Promise((resolve) => {
    let data = "";
    process.stdin.on("data", (c) => (data += c));
    process.stdin.on("end", () => resolve(data));
  });
}

function launch(browser, profile) {
  const args = [
    "--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run",
    "--no-default-browser-check", "--disable-extensions", "--disable-gpu", "--window-size=1280,900", "about:blank",
  ];
  const child = spawn(browser, args, { stdio: ["ignore", "ignore", "pipe"] });
  return new Promise((resolve, reject) => {
    let err = "";
    const timer = setTimeout(() => reject(new Error(`browser did not start: ${err.slice(-400)}`)), 20000);
    child.stderr.on("data", (chunk) => {
      err += chunk.toString();
      const m = err.match(/DevTools listening on (ws:\/\/\S+)/);
      if (m) {
        clearTimeout(timer);
        resolve({ child, ws: m[1] });
      }
    });
    child.on("exit", (code) => reject(new Error(`browser exited (${code}): ${err.slice(-400)}`)));
  });
}

class Cdp {
  constructor(url) {
    this.socket = new WebSocket(url);
    this.nextId = 1;
    this.pending = new Map();
    this.listeners = [];
    this.socket.onmessage = (event) => {
      const msg = JSON.parse(typeof event.data === "string" ? event.data : event.data.toString());
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message));
        else resolve(msg.result);
      } else if (msg.method) {
        for (const fn of this.listeners) fn(msg);
      }
    };
  }
  open() {
    return new Promise((resolve, reject) => {
      this.socket.onopen = resolve;
      this.socket.onerror = () => reject(new Error("cannot connect to the browser"));
    });
  }
  send(method, params = {}, sessionId) {
    const id = this.nextId++;
    this.socket.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
    return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function main() {
  const { browser, url, steps, timeout_ms: stepTimeout = 8000 } = JSON.parse(await readStdin());
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "equivgate-smoke-"));
  const result = { ok: false, steps: [], captures: {}, console_errors: [], failed_requests: [], title: null };
  let child;
  try {
    const started = await launch(browser, profile);
    child = started.child;
    const cdp = new Cdp(started.ws);
    await cdp.open();
    const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
    const send = (method, params) => cdp.send(method, params, sessionId);
    const origin = new URL(url).origin;
    let loaded = false;
    cdp.listeners.push((msg) => {
      if (msg.sessionId !== sessionId) return;
      const p = msg.params || {};
      if (msg.method === "Page.loadEventFired") loaded = true;
      if (msg.method === "Runtime.exceptionThrown") {
        const d = p.exceptionDetails || {};
        result.console_errors.push(((d.exception && d.exception.description) || d.text || "exception").slice(0, 300));
      }
      if (msg.method === "Runtime.consoleAPICalled" && p.type === "error") {
        result.console_errors.push((p.args || []).map((a) => a.value ?? a.description ?? "").join(" ").slice(0, 300));
      }
      if (msg.method === "Network.responseReceived" && p.response && p.response.status >= 400
          && p.response.url.startsWith(origin) && !p.response.url.endsWith("/favicon.ico")) {
        result.failed_requests.push(`${p.response.status} ${p.response.url.slice(origin.length)}`);
      }
      if (msg.method === "Network.loadingFailed" && !p.canceled) {
        result.failed_requests.push(`failed ${p.errorText}`);
      }
    });
    await Promise.all([send("Page.enable"), send("Runtime.enable"), send("Network.enable")]);
    await send("Page.navigate", { url });
    for (let waited = 0; !loaded && waited < stepTimeout; waited += 50) await sleep(50);
    if (!loaded) throw new Error(`page did not load within ${stepTimeout} ms`);

    const evaluate = async (expression) => {
      const r = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.text || "evaluation failed");
      return r.result.value;
    };
    const textOf = (sel) => `(() => { const el = document.querySelector(${JSON.stringify(sel)});
      return el ? (el.innerText || el.textContent || "").trim() : null; })()`;

    for (const [index, step] of steps.entries()) {
      const t0 = Date.now();
      const entry = { index, step, ok: false };
      result.steps.push(entry);
      try {
        if (step.wait_for) {
          const want = step.text || "";
          const timeout = step.timeout_ms || stepTimeout;
          let seen = null;
          for (;;) {
            seen = await evaluate(`(() => { const els = [...document.querySelectorAll(${JSON.stringify(step.wait_for)})]
              .filter((el) => (el.checkVisibility ? el.checkVisibility({ visibilityProperty: true }) : el.getClientRects().length > 0));
              const hit = els.find((el) => (el.innerText || el.textContent || "").includes(${JSON.stringify(want)}));
              return hit ? (hit.innerText || hit.textContent || "").trim() : (els.length ? "" : null); })()`);
            if (seen !== null && (want === "" || seen.includes(want))) break;
            if (Date.now() - t0 > timeout) {
              throw new Error(seen === null ? `no visible ${step.wait_for} after ${timeout} ms`
                : `${step.wait_for} never showed "${want}" within ${timeout} ms`);
            }
            await sleep(100);
          }
        } else if (step.click) {
          const box = await evaluate(`(() => { const el = document.querySelector(${JSON.stringify(step.click)});
            if (!el) return null; el.scrollIntoView({ block: "center" }); const r = el.getBoundingClientRect();
            return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()`);
          if (!box) throw new Error(`nothing matches ${step.click}`);
          for (const type of ["mousePressed", "mouseReleased"]) {
            await send("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
          }
        } else if (step.type !== undefined) {
          await send("Input.insertText", { text: String(step.type) });
        } else if (step.press) {
          const key = String(step.press);
          const code = key === "Enter" ? 13 : key === "Tab" ? 9 : key === "Escape" ? 27 : 0;
          for (const type of ["keyDown", "keyUp"]) {
            await send("Input.dispatchKeyEvent", { type, key, windowsVirtualKeyCode: code, ...(key === "Enter" && type === "keyDown" ? { text: "\r" } : {}) });
          }
        } else if (step.capture) {
          const text = await evaluate(textOf(step.capture));
          if (text === null) throw new Error(`nothing matches ${step.capture}`);
          result.captures[step.as || step.capture] = text;
        } else {
          throw new Error(`unknown step ${JSON.stringify(step)}`);
        }
        if (step.pause_ms) await sleep(step.pause_ms);
        entry.ok = true;
      } catch (err) {
        entry.error = err.message;
      }
      entry.ms = Date.now() - t0;
      if (!entry.ok) break;
    }
    await sleep(300); // late console errors and requests from the last step
    result.title = await evaluate("document.title").catch(() => null);
    result.ok = result.steps.length === steps.length && result.steps.every((s) => s.ok)
      && result.console_errors.length === 0 && result.failed_requests.length === 0;
  } catch (err) {
    result.error = err.message;
  } finally {
    if (child) {
      const gone = new Promise((resolve) => child.once("exit", resolve));
      if (child.exitCode === null && child.signalCode === null && child.kill("SIGKILL")) await Promise.race([gone, sleep(3000)]);
    }
    // The browser's helper processes can still write here for a moment. A leftover folder says nothing about the app.
    try {
      fs.rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
    } catch {}
  }
  process.stdout.write(JSON.stringify(result));
}

main().catch((err) => {
  process.stdout.write(JSON.stringify({ ok: false, error: err.message, steps: [] }));
});
