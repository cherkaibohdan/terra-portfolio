// Browser check for signed-in cave pins. No dependencies: Node 24 plus a local Edge or Chrome driven over the DevTools protocol.
// Serves a built hosted site (default ../terra-dec-stable-site/dist/client) with this folder's hosted-workspace.js/css laid over it,
// and runs hosted/worker.mjs on in-memory SQLite. A cookie "as=<name>" stands in for the platform's signed-in identity headers.
//   node pins_browser_check.mjs [built-site-dir] [browser-executable] [--shots=<dir for screenshots>]
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {DatabaseSync} from "node:sqlite";
import {mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync, existsSync} from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import {fileURLToPath} from "node:url";
import worker from "./hosted/worker.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const flags = process.argv.slice(2).filter(arg => arg.startsWith("--shots="));
const args = process.argv.slice(2).filter(arg => !arg.startsWith("--shots="));
const site = path.resolve(args[0] || path.join(here, "../../../../terra-dec-stable-site/dist/client"));
const browser = args[1] || ["C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Google/Chrome/Application/chrome.exe"].find(existsSync);
const shots = flags[0]?.slice(8) || "";
assert.ok(existsSync(path.join(site, "index.html")), "Built site not found: " + site);
assert.ok(browser, "No browser found; pass its path as the second argument.");

const sql = new DatabaseSync(":memory:");
for (const file of ["0000_workspace.sql", "0001_pins.sql"]) sql.exec(readFileSync(path.join(here, "hosted", file), "utf8"));
const DB = {
  prepare(query) {
    const statement = sql.prepare(query);
    return {bind: (...args) => ({first: () => statement.get(...args), all: () => ({results: statement.all(...args)}),
      run: () => ({meta: {changes: statement.run(...args).changes}})})};
  },
  batch(ops) { sql.exec("BEGIN"); try { const out = ops.map(op => op.run()); sql.exec("COMMIT"); return out; } catch (e) { sql.exec("ROLLBACK"); throw e; } }
};
const env = {DB, BUCKET: {put() {}, delete() {}, get: () => null}};
const types = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".svg": "image/svg+xml"};

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, "http://localhost");
  const user = /(?:^|; )as=(\w+)/.exec(req.headers.cookie || "")?.[1];
  if (url.pathname.startsWith("/api/workspace")) {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const headers = new Headers();
    for (const [k, v] of Object.entries(req.headers)) if (!k.startsWith("oai-")) headers.set(k, String(v));
    if (user) { headers.set("oai-authenticated-user-id", user); headers.set("oai-authenticated-user-email", user + "@example.test"); }
    const init = {method: req.method, headers};
    if (!["GET", "HEAD"].includes(req.method)) init.body = Buffer.concat(chunks);
    const reply = await worker.fetch(new Request("http://" + req.headers.host + req.url, init), env);
    res.writeHead(reply.status, Object.fromEntries(reply.headers)).end(Buffer.from(await reply.arrayBuffer()));
    return;
  }
  const own = {"/hosted-workspace.js": "hosted-workspace.js", "/hosted-workspace.css": "hosted-workspace.css"}[url.pathname];
  const file = own ? path.join(here, own) : path.resolve(site, "." + (url.pathname === "/" ? "/index.html" : url.pathname));
  if (!own && !file.startsWith(site + path.sep)) { res.writeHead(404).end(); return; }
  let bytes;
  try { bytes = readFileSync(file); } catch { res.writeHead(404).end(); return; }
  res.writeHead(200, {"Content-Type": types[path.extname(file)] || "application/octet-stream"}).end(bytes);
});
await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
const origin = "http://127.0.0.1:" + server.address().port;

const profile = mkdtempSync(path.join(os.tmpdir(), "terra-pins-"));
const child = spawn(browser, ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--remote-debugging-port=0",
  "--user-data-dir=" + profile, "--window-size=1366,860", "about:blank"], {stdio: "ignore"});
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(check, what, timeout = 15000) {
  const end = Date.now() + timeout;
  for (;;) {
    try { const value = await check(); if (value) return value; } catch {}
    if (Date.now() > end) throw new Error("Timed out waiting for " + what);
    await sleep(60);
  }
}

let socket, nextId = 0;
const waiting = new Map(), problems = [];
const send = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++nextId;
  waiting.set(id, {resolve, reject});
  socket.send(JSON.stringify({id, method, params}));
});
async function evaluate(expression) {
  const {result, exceptionDetails} = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (exceptionDetails) throw new Error(exceptionDetails.exception?.description || exceptionDetails.text);
  return result.value;
}
const act = code => evaluate(`void (${code})`);
async function mouse(x, y) {
  for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", {type, x, y, button: "left", clickCount: 1});
}
const rect = selector => evaluate(`(() => { const r = document.querySelector(${JSON.stringify(selector)})?.getBoundingClientRect();
  return r && r.width ? {x: r.x + r.width / 2, y: r.y + r.height / 2, w: r.width, h: r.height} : null; })()`);
async function click(selector) {
  await until(() => rect(selector), "visible " + selector);
  await evaluate(`document.querySelector(${JSON.stringify(selector)}).scrollIntoView({block: "center"})`);
  const r = await rect(selector);
  await mouse(r.x, r.y);
}
const visible = selector => evaluate(`Boolean(document.querySelector(${JSON.stringify(selector)})?.getClientRects().length)`);
const text = selector => evaluate(`document.querySelector(${JSON.stringify(selector)})?.innerText ?? null`);
const count = selector => evaluate(`document.querySelectorAll(${JSON.stringify(selector)}).length`);
async function fill(selector, value) {
  await evaluate(`(() => { const e = document.querySelector(${JSON.stringify(selector)}); e.focus(); e.value = ${JSON.stringify(value)};
    e.dispatchEvent(new Event("input", {bubbles: true})); })()`);
}
async function shot(name) {
  if (!shots) return;
  mkdirSync(shots, {recursive: true});
  writeFileSync(path.join(shots, name + ".png"), Buffer.from((await send("Page.captureScreenshot", {format: "png"})).data, "base64"));
}
async function load(user, width = 1366, height = 860) {
  await send("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor: 1, mobile: width < 700});
  await send("Network.clearBrowserCookies");
  if (user) await send("Network.setCookie", {name: "as", value: user, url: origin});
  await send("Page.navigate", {url: origin + "/"});
  await until(() => evaluate(`Boolean(window.TerraApp && window.TerraWorkspace && document.querySelector("#workspace-add-cave"))`), "app");
  await until(() => evaluate(`!document.querySelector("#workspace-add-cave").hidden`), "session read");
  await evaluate(`window.confirm = () => true`);
}
const pinTitles = () => evaluate(`[...document.querySelectorAll(".cave-pin")].map(e => e.title).sort()`);
const settle = () => sleep(700);

try {
  for (let i = 0; i < 100 && !existsSync(path.join(profile, "DevToolsActivePort")); i++) await sleep(100);
  const [port] = readFileSync(path.join(profile, "DevToolsActivePort"), "utf8").split("\n");
  const pages = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  socket = new WebSocket(pages.find(p => p.type === "page").webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
  socket.onmessage = ({data}) => {
    const message = JSON.parse(data);
    if (message.id) { const {resolve, reject} = waiting.get(message.id); waiting.delete(message.id); message.error ? reject(new Error(message.error.message)) : resolve(message.result); }
    else if (message.method === "Runtime.exceptionThrown") problems.push(message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text);
  };
  for (const domain of ["Page", "Runtime", "Network"]) await send(domain + ".enable");
  // Map tiles and other third-party hosts are not part of this check.
  await send("Network.setBlockedURLs", {urls: ["*openstreetmap.org*", "*nationalmap.gov*", "*wikimedia.org*", "*wikipedia.org*"]});

  // Another account's pins, written straight to SQLite: one public in view, one private in view, one public far away.
  sql.exec(`INSERT INTO terra_workspaces(id,owner) VALUES('wx','x');
    INSERT INTO terra_pins VALUES('11111111-1111-4111-8111-111111111111','wx','Seeded public cave','from x',39.0,-96.0,'public','2026-01-01T00:00:00Z');
    INSERT INTO terra_pins VALUES('22222222-2222-4222-8222-222222222222','wx','Seeded private cave','secret',39.2,-96.2,'private','2026-01-01T00:00:00Z');
    INSERT INTO terra_pins VALUES('33333333-3333-4333-8333-333333333333','wx','Faraway public cave','',-33,151,'public','2026-01-01T00:00:00Z');`);

  console.log("signed out");
  await load(null);
  assert.equal(await text("#workspace-add-cave"), "Add cave");
  await until(async () => (await count(".cave-pin")) === 1, "public pin");
  assert.deepEqual(await pinTitles(), ["Seeded public cave (community pin)"]);
  await evaluate(`document.querySelector(".cave-pin").click()`);
  await until(() => visible(".cave-popup"), "popup");
  const popup = await text(".cave-popup");
  assert.match(popup, /Contributed by a Terra user · location not verified/);
  assert.ok(!/@example|\bx\b.*account|Make public|Remove/.test(popup), popup);
  assert.equal(await count(".cave-popup button"), 0);
  await shot("signed-out-popup");
  await click("#workspace-add-cave");
  await until(() => visible("#terra-pins #cave-sign-in"), "sign-in prompt");
  assert.equal(await visible("#cave-form"), false);
  assert.match(await evaluate(`document.querySelector("#cave-sign-in").href`), /signin-with-chatgpt/);
  await shot("signed-out-dialog");

  console.log("signed in: add by picking on the map, validation, default private");
  await load("a");
  await click("#workspace-add-cave");
  await until(() => visible("#cave-form"), "form");
  assert.equal(await evaluate(`document.querySelector("#cave-form").elements.visibility.value`), "private");
  await click("#cave-form button[type=submit]");
  assert.match(await text("#cave-status"), /Enter a name/);
  await fill("#cave-name", "Test Hollow");
  await click("#cave-form button[type=submit]");
  assert.match(await text("#cave-status"), /Choose a location/);
  await fill("#cave-notes", "Two entrances.\nSecond line <b>not html</b>");
  await click("#cave-pick");
  await until(() => visible(".cave-banner"), "pick banner");
  assert.equal(await visible("#terra-pins"), false);
  assert.equal(await evaluate(`document.querySelector("#cave-name").value`), "Test Hollow");
  await shot("picking");
  // Zoom buttons stay usable while picking and do not set a location.
  const zoomBefore = await evaluate(`window.TerraApp.map.getZoom()`);
  await click(".leaflet-control-zoom-in");
  await until(async () => (await evaluate(`window.TerraApp.map.getZoom()`)) > zoomBefore, "zoom in");
  assert.equal(await evaluate(`document.querySelector("#cave-lat").value`), "");
  const center = await rect("#map");
  const target = await evaluate(`(() => { const box = document.querySelector("#map").getBoundingClientRect(),
    p = window.TerraApp.map.containerPointToLatLng([${center.x - 120} - box.left, ${center.y - 60} - box.top]); return [p.lat, p.lng]; })()`);
  await mouse(center.x - 120, center.y - 60);
  await until(() => visible("#cave-form"), "dialog back after pick");
  const lat = Number(await evaluate(`document.querySelector("#cave-lat").value`)), lng = Number(await evaluate(`document.querySelector("#cave-lng").value`));
  assert.ok(Math.abs(lat - target[0]) < 0.01 && Math.abs(lng - target[1]) < 0.01, `picked ${lat},${lng}, clicked ${target}`);
  assert.equal(await evaluate(`document.querySelector("#cave-name").value`), "Test Hollow");
  await click("#cave-form button[type=submit]");
  await until(async () => (await count(".cave-pin-private")) === 1, "private pin on map");
  assert.equal(await visible("#terra-pins"), false);
  assert.match(await text(".leaflet-popup .cave-popup"), /Test Hollow[\s\S]*Private · only you can see this[\s\S]*Two entrances\.\nSecond line <b>not html<\/b>/);
  assert.equal(await count(".cave-popup b"), 0);
  await shot("saved-private");
  const stored = sql.prepare("SELECT visibility,name,notes,lat,lng FROM terra_pins WHERE name='Test Hollow'").get();
  assert.equal(stored.visibility, "private"); assert.ok(Math.abs(stored.lat - lat) < 1e-6 && Math.abs(stored.lng - lng) < 1e-6);

  console.log("reload: own private pin only for the owner");
  await load("a");
  await until(async () => (await count(".cave-pin-private")) === 1, "private pin after reload");
  await act(`window.TerraApp.map.setView([${lat}, ${lng}], 8)`);
  await settle();
  assert.deepEqual(await pinTitles(), ["Test Hollow (private pin)"]);
  await load("b");
  await settle();
  assert.equal(await count(".cave-pin-private"), 0);
  assert.ok(!(await pinTitles()).some(t => t.includes("Test Hollow") || t.includes("private cave")));
  await load(null);
  await settle();
  assert.ok(!(await pinTitles()).some(t => t.includes("Test Hollow") || t.includes("private cave")));
  assert.ok(!(await evaluate(`document.documentElement.outerHTML`)).includes("Test Hollow"));

  console.log("owner changes visibility and removes");
  await load("a");
  await until(async () => (await count(".cave-pin-private")) === 1, "own pin");
  await evaluate(`document.querySelector(".cave-pin-private").click()`);
  await until(() => visible(".cave-popup button"), "owner buttons");
  await click(".cave-popup button");
  await until(async () => (await count(".cave-pin-shared")) === 1, "pin became public");
  await load(null);
  await act(`window.TerraApp.map.setView([${lat}, ${lng}], 8)`);
  await until(async () => (await pinTitles()).includes("Test Hollow (community pin)"), "visible to a signed-out visitor once public");
  await evaluate(`[...document.querySelectorAll(".cave-pin")].find(e => e.title.startsWith("Test Hollow")).click()`);
  await until(() => visible(".cave-popup"), "popup");
  assert.match(await text(".cave-popup"), /Contributed by a Terra user/);
  assert.equal(await count(".cave-popup button"), 0);
  await load("a");
  await click("#workspace-add-cave");
  await until(() => visible("#cave-list li"), "pin list");
  assert.match(await text("#cave-list li"), /Test Hollow[\s\S]*Public/);
  await shot("dialog-list");
  await click("#cave-list li button[aria-label^='Make private']");
  await until(async () => (await text("#cave-list li")).includes("Private"), "back to private");
  assert.equal(sql.prepare("SELECT visibility FROM terra_pins WHERE name='Test Hollow'").get().visibility, "private");
  await load(null);
  await act(`window.TerraApp.map.setView([${lat}, ${lng}], 8)`);
  await settle();
  assert.ok(!(await pinTitles()).some(t => t.includes("Test Hollow")));
  await load("a");
  await click("#workspace-add-cave");
  await until(() => visible("#cave-list li"), "pin list");
  await click("#cave-list li button[aria-label^='Remove']");
  await until(async () => (await count("#cave-list li")) === 0, "removed from list");
  assert.equal(sql.prepare("SELECT COUNT(*) AS n FROM terra_pins WHERE name='Test Hollow'").get().n, 0);
  await evaluate(`document.querySelector("#cave-close").click()`);
  assert.equal(await count(".cave-pin-private,.cave-pin-shared"), 0);

  console.log("search and filters");
  await load("a");
  await act(`window.TerraApp.map.setView([39, -96], 8)`);
  await until(async () => (await count(".cave-pin-community")) === 1, "community pin");
  await fill("#search", "zzzz nothing");
  assert.equal(await count(".cave-pin"), 0);
  await fill("#search", "seeded");
  await until(async () => (await count(".cave-pin")) === 1, "search match");
  await fill("#search", "");
  await evaluate(`(() => { const s = document.querySelector("#type"); s.value = "Tunnel"; s.dispatchEvent(new Event("change", {bubbles: true})); })()`);
  assert.equal(await count(".cave-pin"), 0);
  await evaluate(`(() => { const s = document.querySelector("#type"); s.value = ""; s.dispatchEvent(new Event("change", {bubbles: true})); })()`);
  assert.equal(await count(".cave-pin"), 1);

  console.log("phone layout");
  await load("a", 390, 844);
  const header = await evaluate(`(() => { const h = document.querySelector("header"), c = document.querySelector(".workspace-controls");
    return {over: h.scrollWidth > h.clientWidth + 1, controls: [...c.children].filter(e => !e.hidden).map(e => e.textContent.trim()), right: Math.round(c.getBoundingClientRect().right), width: innerWidth}; })()`);
  assert.equal(header.over, false, JSON.stringify(header));
  assert.ok(header.controls.includes("Add cave") && header.right <= header.width, JSON.stringify(header));
  await shot("phone-header");
  await click("#workspace-add-cave");
  await until(() => visible("#cave-form"), "phone form");
  const box = await rect("#terra-pins");
  assert.ok(box.x - box.w / 2 >= 0 && box.x + box.w / 2 <= 390, "dialog fits the phone width");
  await shot("phone-dialog");

  assert.deepEqual(problems, []);
  console.log("OK: " + (await evaluate(`navigator.userAgent`)).match(/(Edg|Chrome)\/[\d.]+/)[0] + ", no page exceptions.");
} catch (error) {
  console.error(error);
  process.exitCode = 1;
  try { await shot("failure"); console.error("page problems:", problems); } catch {}
} finally {
  try { socket?.close(); } catch {}
  child.kill();
  server.close();
  await sleep(500);
  try { rmSync(profile, {recursive: true, force: true}); } catch {}
}
