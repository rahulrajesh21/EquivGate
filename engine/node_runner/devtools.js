"use strict";
// Starts a headless browser and talks to it over the Chrome DevTools Protocol (no npm packages).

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

function launch(browser, profile, extra = []) {
  const args = [
    "--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run",
    "--no-default-browser-check", "--disable-extensions", "--disable-gpu", "--window-size=1280,900", ...extra, "about:blank",
  ];
  const child = spawn(browser, args, { stdio: ["ignore", "ignore", "pipe"] });
  // After about a minute Chrome starts its updater, which keeps this pipe open long after the browser is gone. No
  // switch prevents that, and waiting for it would lose a finished result.
  child.stderr.unref();
  return new Promise((resolve, reject) => {
    let err = "";
    const timer = setTimeout(() => {
      child.kill("SIGKILL");
      reject(new Error(`browser did not start: ${err.slice(-400)}`));
    }, 20000);
    child.stderr.on("data", (chunk) => {
      err += chunk.toString();
      const m = err.match(/DevTools listening on (ws:\/\/\S+)/);
      if (m) {
        clearTimeout(timer);
        resolve({ child, ws: m[1] });
      }
    });
    child.on("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`browser exited (${code}): ${err.slice(-400)}`));
    });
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

// The promise's result, or an error when it takes longer than that.
function within(promise, ms) {
  let timer;
  const late = new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(`no answer within ${ms} ms`)), ms); });
  return Promise.race([promise, late]).finally(() => clearTimeout(timer));
}

const newProfile = () => fs.mkdtempSync(path.join(os.tmpdir(), "equivgate-smoke-"));

async function close(child, profile) {
  if (child) {
    const gone = new Promise((resolve) => child.once("exit", resolve));
    if (child.exitCode === null && child.signalCode === null && child.kill("SIGKILL")) await Promise.race([gone, sleep(3000)]);
  }
  // The browser's helper processes can still write here for a moment. A leftover folder says nothing about the app.
  try {
    fs.rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
  } catch {}
}

// After `ms`, ends the browser and this program, with `said` as its output. A caller that gave up on this program could
// not end the browser with it. Returns the timer.
function endAfter(ms, profile, browser, said) {
  return setTimeout(async () => {
    await close(browser(), profile);
    process.stdout.write(JSON.stringify(said), () => process.exit());
  }, ms);
}

module.exports = { Cdp, close, endAfter, launch, newProfile, readStdin, sleep, within };
