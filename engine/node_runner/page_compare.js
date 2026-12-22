#!/usr/bin/env node
"use strict";
/**
 * Uses an old and a new web page side by side in one headless browser and compares what each shows after every step.
 *
 * A step finds its target on the OLD page only; the same mouse and key events then go to the same spot of both.
 * So the new page may be built in any way, as long as it looks and works the same.
 *
 * Input (JSON on stdin): { browser, old, new, steps | random: { seed, steps, words }, generated_ids, settle_ms, timeout_ms, limit_ms }
 *   steps: { click: css, text?: part of its text } | { type: text } | { press: key } | { clear: true } | { scroll: css, by: px }
 *   random: instead of given steps, random clicks and typing drawn from the seed
 * Output (JSON on stdout): { planned, ran, difference: null | { step, what, old, new }, error? }
 *   Opening the page counts as a step. The session ends at the first difference: what follows would only repeat it.
 */

const { Cdp, close, endAfter, launch, newProfile, readStdin, sleep, within } = require("./devtools");

const KEYS = { Enter: 13, Tab: 9, Escape: 27, Backspace: 8, Delete: 46, ArrowUp: 38, ArrowDown: 40, ArrowLeft: 37, ArrowRight: 39 };
const UNSEEN = 1; // of 255 levels of a colour: the browser rounds the edge of a rounded corner either way
const ANSWERS_MS = 4000; // a page that says nothing for so long is frozen
const RESTS_MS = 2000; // a page that is still loading after so long may never stop: it asks the server again and again
const SELECT_ALL = process.platform === "darwin" ? 4 : 2; // the Command or the Control key
const STILL = "*, *::before, *::after { animation: none !important; transition: none !important; caret-color: transparent !important; scroll-behavior: auto !important; }";

// What a person can see or use, as lines of text. Runs in the page.
function readScreen() {
  const lines = [];
  const visible = (el) => el.checkVisibility({ visibilityProperty: true, opacityProperty: true });
  const walk = (node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      const text = node.textContent.replace(/\s+/g, " ").trim();
      if (text && visible(node.parentElement)) lines.push(text);
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE || ["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE"].includes(node.tagName)) return;
    if (["INPUT", "TEXTAREA", "SELECT"].includes(node.tagName) && visible(node)) {
      const name = node.getAttribute("aria-label") || node.placeholder || node.name || node.type;
      const box = ["checkbox", "radio"].includes(node.type);
      lines.push(`[${name}] ${box ? (node.checked ? "ticked" : "not ticked") : JSON.stringify(node.value)}`
        + `${node.disabled ? " (off)" : ""}${node.readOnly ? " (read only)" : ""}`);
      return;
    }
    if (node.tagName === "BUTTON" && node.disabled && visible(node)) lines.push(`(off) ${node.innerText.trim()}`);
    for (const child of (node.shadowRoot || node).childNodes) walk(child);
  };
  walk(document.body);
  return { lines, title: document.title, address: location.pathname + location.search + location.hash };
}

// The middle of the visible element a step means, or why it cannot be used. Runs in the old page.
function findTarget(css, text) {
  const seen = [...document.querySelectorAll(css)].filter((el) => el.checkVisibility({ visibilityProperty: true })
    && (!text || (el.innerText || el.value || "").includes(text)));
  if (!seen.length) return { error: `the old page shows no ${css}${text ? ` with "${text}"` : ""}` };
  const r = seen[0].getBoundingClientRect();
  const x = Math.round(r.left + r.width / 2), y = Math.round(r.top + r.height / 2);
  const top = document.elementFromPoint(x, y);
  if (!top || !(seen[0].contains(top) || top.contains(seen[0]))) return { error: `${css} is outside the window or covered` };
  return { x, y };
}

// Everything on the old page that can be clicked now. Runs in the old page.
function findTargets() {
  const found = [];
  for (const el of document.querySelectorAll("button, input, textarea, select, a[href], [role=button], [onclick]")) {
    if (el.disabled || !el.checkVisibility({ visibilityProperty: true })) continue;
    const r = el.getBoundingClientRect();
    const x = Math.round(r.left + r.width / 2), y = Math.round(r.top + r.height / 2);
    const top = document.elementFromPoint(x, y);
    if (top && el.contains(top)) found.push({ x, y, types: el.matches("textarea, input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit])") });
  }
  return found;
}

function randomFrom(seed) { // mulberry32
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// JSON with its keys in one order; any other text as it is.
function sorted(text = "") {
  const order = (v) => (Array.isArray(v) ? v.map(order)
    : v && typeof v === "object" ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, order(v[k])])) : v);
  try { return JSON.stringify(order(JSON.parse(text))); } catch { return text; }
}

class Page {
  constructor(cdp, url, ids) {
    Object.assign(this, { cdp, url, ids, origin: new URL(url).origin, open: new Set(), changed: Date.now(), problems: [], dialogs: [], sent: [] });
  }

  async start() {
    const { browserContextId } = await this.cdp.send("Target.createBrowserContext"); // cookies are not per port
    this.context = browserContextId;
    const { targetId } = await this.cdp.send("Target.createTarget",
      { url: "about:blank", browserContextId, newWindow: true, width: 1280, height: 900 });
    this.session = (await this.cdp.send("Target.attachToTarget", { targetId, flatten: true })).sessionId;
    this.cdp.listeners.push((message) => message.sessionId === this.session && this.heard(message.method, message.params || {}));
    await Promise.all(["Page.enable", "Runtime.enable", "Network.enable"].map((m) => this.send(m)));
    await this.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
    await this.send("Emulation.setFocusEmulationEnabled", { enabled: true });
    await this.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: "light" }] });
    await this.send("Page.addScriptToEvaluateOnNewDocument", { source: `addEventListener("DOMContentLoaded", () => {
      const s = document.createElement("style"); s.textContent = ${JSON.stringify(STILL)}; document.head.append(s); });` });
    await this.send("Page.navigate", { url: this.url });
  }

  send(method, params) {
    return this.cdp.send(method, params, this.session);
  }

  heard(method, p) {
    if (method === "Network.requestWillBeSent") {
      this.open.add(p.requestId);
      (this.asked ??= new Map()).set(p.requestId, p.request.url);
      if (!["GET", "HEAD", "OPTIONS"].includes(p.request.method)) this.sent.push(this.mask(`${p.request.method} ${p.request.url} ${sorted(p.request.postData)}`));
    } else if (method === "Network.loadingFinished") {
      this.open.delete(p.requestId);
    } else if (method === "Network.loadingFailed") {
      this.open.delete(p.requestId);
      if (!p.canceled) this.problems.push(`request failed: ${this.mask((this.asked?.get(p.requestId) || "").split("?")[0])}`);
    } else if (method === "Network.responseReceived" && p.response.status >= 400 && !p.response.url.endsWith("/favicon.ico")) {
      this.problems.push(`${p.response.status} for ${this.mask(p.response.url.split("?")[0])}`);
    } else if (method === "Runtime.exceptionThrown") {
      const d = p.exceptionDetails || {};
      this.problems.push(`script error: ${this.mask((d.exception?.description || d.text || "").split("\n")[0]).slice(0, 200)}`);
    } else if (method === "Page.javascriptDialogOpening") {
      this.dialogs.push(`${p.type}: ${this.mask(p.message)}`);
      this.send("Page.handleJavaScriptDialog", { accept: true }).catch(() => {});
    } else {
      return;
    }
    this.changed = Date.now();
  }

  // Ids the server made up differ on the two sides by nature.
  mask(text) {
    return this.ids.reduce((t, id) => t.replace(new RegExp(id, "g"), "<generated id>"), String(text).replaceAll(this.origin, ""));
  }

  async run(fn, ...args) {
    const r = await this.send("Runtime.evaluate",
      { expression: `(${fn})(...${JSON.stringify(args)})`, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
    return r.result.value;
  }

  async look() {
    const screen = await this.run(readScreen);
    const { data } = await this.send("Page.captureScreenshot", { format: "png" });
    return { ...screen, lines: screen.lines.map((l) => this.mask(l)), title: this.mask(screen.title), address: this.mask(screen.address),
      problems: [...this.problems], dialogs: [...this.dialogs], sent: [...this.sent], picture: data };
  }

  // The screen once nothing is loading and it has stopped changing. After `patience` the page is taken as it is then:
  // `restless`, or `frozen` when it does not even say what it shows.
  async settled(quiet, patience) {
    const until = Date.now() + patience;
    let last = null, silent = 0;
    for (;;) {
      const quietNow = this.open.size === 0 && Date.now() - this.changed >= quiet;
      const late = Date.now() > until;
      if (quietNow || late) {
        const asked = Date.now();
        const now = await within(this.look(), ANSWERS_MS).catch(() => null); // the page can be between two addresses
        silent = now || Date.now() - asked < ANSWERS_MS ? 0 : silent + 1;
        if (silent === 2) return { frozen: true, dialogs: [...this.dialogs] };
        if (quietNow && now && last && JSON.stringify(now) === JSON.stringify(last) && this.open.size === 0) return now;
        if (late && (now || last)) return { ...(now || last), restless: true };
        last = now;
      }
      await sleep(quiet / 3);
    }
  }

  async act(event) {
    if (event.x !== undefined && event.scroll === undefined) {
      await this.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: event.x, y: event.y });
      for (const type of ["mousePressed", "mouseReleased"]) {
        await this.send("Input.dispatchMouseEvent", { type, x: event.x, y: event.y, button: "left", clickCount: 1 });
      }
    } else if (event.scroll !== undefined) {
      await this.send("Input.dispatchMouseEvent", { type: "mouseWheel", x: event.x, y: event.y, deltaX: 0, deltaY: event.scroll });
    } else if (event.type !== undefined) {
      await this.send("Input.insertText", { text: event.type });
    } else if (event.clear) {
      await this.send("Input.dispatchKeyEvent", { type: "keyDown", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: SELECT_ALL, commands: ["selectAll"] });
      await this.send("Input.dispatchKeyEvent", { type: "keyUp", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: SELECT_ALL });
      await this.act({ press: "Backspace" });
    } else {
      const code = KEYS[event.press];
      const text = event.press === "Enter" ? { text: "\r" } : {};
      await this.send("Input.dispatchKeyEvent", { type: "keyDown", key: event.press, code: event.press, windowsVirtualKeyCode: code, ...text });
      await this.send("Input.dispatchKeyEvent", { type: "keyUp", key: event.press, code: event.press, windowsVirtualKeyCode: code });
    }
  }
}

function difference(a, b) {
  const extra = (list, other) => list.filter((x) => !other.includes(x));
  for (const [key, what] of [["dialogs", "message box"], ["problems", "problem in the page"], ["sent", "what the page sends"]]) {
    if (b.frozen && key !== "dialogs") return { what: "the page", old: "it works", new: "it does not respond any more" };
    if (JSON.stringify(a[key]) !== JSON.stringify(b[key])) {
      const said = (list) => list.join("; ") || "none";
      return { what, old: said(extra(a[key], b[key])), new: said(extra(b[key], a[key])) };
    }
  }
  if (a.address !== b.address) return { what: "address", old: a.address, new: b.address };
  if (a.title !== b.title) return { what: "window title", old: a.title, new: b.title };
  if (JSON.stringify(a.lines) !== JSON.stringify(b.lines)) {
    let i = 0;
    while (a.lines[i] === b.lines[i]) i += 1;
    return { what: "text on the page", old: a.lines[i] ?? "nothing more", new: b.lines[i] ?? "nothing more" };
  }
  return a.picture === b.picture ? null : { what: "look of the page", pictures: [a.picture, b.picture] };
}

// Where two pictures differ. Runs in a page.
async function comparePictures(one, two, UNSEEN) {
  const pixels = async (data) => {
    const image = await createImageBitmap(await (await fetch(`data:image/png;base64,${data}`)).blob());
    const canvas = new OffscreenCanvas(image.width, image.height).getContext("2d");
    canvas.drawImage(image, 0, 0);
    return canvas.getImageData(0, 0, image.width, image.height);
  };
  const [a, b] = [await pixels(one), await pixels(two)];
  if (a.width !== b.width || a.height !== b.height) return { count: -1 };
  const at = { count: 0, left: a.width, top: a.height, right: 0, bottom: 0, all: a.width * a.height };
  for (let i = 0; i < a.data.length; i += 4) {
    if ([0, 1, 2].every((channel) => Math.abs(a.data[i + channel] - b.data[i + channel]) <= UNSEEN)) continue;
    const x = (i / 4) % a.width, y = Math.floor(i / 4 / a.width);
    at.count += 1;
    at.left = Math.min(at.left, x); at.right = Math.max(at.right, x);
    at.top = Math.min(at.top, y); at.bottom = Math.max(at.bottom, y);
  }
  return at;
}

async function session(cdp, input, steps, choose) {
  const result = { planned: steps + 1, ran: 0, difference: null };
  const tabs = [new Page(cdp, input.old, input.generated_ids), new Page(cdp, input.new, input.generated_ids)];
  try {
    await Promise.all(tabs.map((page) => page.start()));
    for (let step = 0; step <= steps; step += 1) {
      let event = null;
      if (step > 0) {
        event = await choose(step - 1, tabs[0]);
        if (event === null) { result.planned = result.ran; break; } // nothing left to click on the old page
        // A frozen page takes no click. That is seen when its screen is read.
        await Promise.all(tabs.map((page) => within(page.act(event.send), ANSWERS_MS).catch(() => {})));
      }
      let found, screens;
      for (const again of [0, 1, 2, 3]) { // a message can be going away on one side and be gone on the other
        if (again) await sleep(250);
        screens = await Promise.all(tabs.map((page) => page.settled(input.settle_ms, again ? input.timeout_ms : RESTS_MS)));
        if (screens[0].frozen) throw new Error("the old page does not respond any more");
        found = difference(...screens);
        if (!found || screens[1].frozen || (again && screens.some((screen) => screen.restless))) break; // it had all its time
      }
      if (found?.pictures) {
        const at = await tabs[0].run(comparePictures, ...found.pictures, UNSEEN).catch(() => null);
        if (at && at.count === 0) found = null;
        else {
          const where = at && at.count > 0 ? `${at.count} of ${at.all} pixels differ, between ${at.left},${at.top} and ${at.right},${at.bottom}` : "the pictures differ";
          found = { what: found.what, old: "the same text", new: where };
        }
      }
      if (found) {
        result.difference = { step: event ? event.name : "open the page", ...found };
        break;
      }
      result.ran += 1;
    }
  } finally {
    await Promise.all(tabs.map((page) => page.context && within(cdp.send("Target.disposeBrowserContext", { browserContextId: page.context }), 500).catch(() => {})));
  }
  return result;
}

function givenSteps(steps) {
  return async (index, old) => {
    const step = steps[index];
    if (step.click || step.scroll) {
      const at = await old.run(findTarget, step.click || step.scroll, step.text || "");
      if (at.error) throw new Error(`step ${index + 1}: ${at.error}`);
      return { name: JSON.stringify(step), send: step.scroll ? { ...at, scroll: step.by } : at };
    }
    if (step.type === undefined && !step.clear && !(step.press in KEYS)) throw new Error(`unknown step ${JSON.stringify(step)}`);
    return { name: JSON.stringify(step), send: step };
  };
}

function randomSteps({ seed, words }) {
  const random = randomFrom(seed);
  const pick = (list) => list[Math.floor(random() * list.length)];
  let typing = false;
  return async (_, old) => {
    if (typing && random() < 0.7) {
      if (random() < 0.15) return { name: "random clear", send: { clear: true } };
      return { name: "random typing", send: { type: pick(words) + pick(["", " ", " "]) } };
    }
    const targets = await old.run(findTargets);
    if (!targets.length) return null;
    const target = pick(targets);
    typing = target.types;
    return { name: "random click", send: { x: target.x, y: target.y } };
  };
}

async function main() {
  const input = JSON.parse(await readStdin());
  const out = {};
  const profile = newProfile();
  let child;
  const limit = endAfter(input.limit_ms, profile, () => child, { error: `it took longer than ${input.limit_ms / 1000} seconds` });
  try {
    // Only the two apps can be reached: everything else goes to a proxy that does not exist.
    const allowed = [input.old, input.new].map((url) => new URL(url).host).join(";");
    const started = await launch(input.browser, profile, ["--proxy-server=http://127.0.0.1:9", `--proxy-bypass-list=<-loopback>;${allowed}`,
      "--webrtc-ip-handling-policy=disable_non_proxied_udp", "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
      "--disable-backgrounding-occluded-windows", "--disable-partial-raster", "--hide-scrollbars", "--force-color-profile=srgb"]);
    child = started.child;
    const cdp = new Cdp(started.ws);
    await cdp.open();
    Object.assign(out, input.random ? await session(cdp, input, input.random.steps, randomSteps(input.random))
      : await session(cdp, input, input.steps.length, givenSteps(input.steps)));
  } catch (err) {
    out.error = err.message;
  } finally {
    clearTimeout(limit);
    await close(child, profile);
  }
  process.stdout.write(JSON.stringify(out));
}

main().catch((err) => process.stdout.write(JSON.stringify({ error: err.message })));
