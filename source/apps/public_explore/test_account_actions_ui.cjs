"use strict";

const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const vm = require("node:vm");
const source = readFileSync(join(__dirname, "static/account_actions.js"), "utf8");

class Element {
  constructor(tag, text = "", cls = "") {
    Object.assign(this, {tagName: tag, textContent: text, className: cls, children: [], value: "", events: {}, hidden: false, open: false});
  }
  append(...values) { this.children.push(...values); }
  insertBefore(value) { this.children.push(value); }
  setAttribute(key, value) { this[key] = value; }
  addEventListener(name, action) { this.events[name] = action; }
  reportValidity() { return true; }
  reset() { for (const child of walk(this)) if (child.tagName === "input") child.value = ""; }
  focus() {}
  select() {}
}
function walk(node) { return [node, ...(node.children || []).filter(child => typeof child === "object").flatMap(walk)]; }
function setup(current = null) {
  let user = current;
  let handler = async () => ({code: "fixture-recovery-code"});
  const elements = {"account-dialog": new Element("dialog"), auth: new Element("dialog"), logout: new Element("button")};
  const events = {};
  const window = {addEventListener: (key, action) => { events[key] = action; }, dispatchEvent() {}};
  const snapshot = () => ({user, recovery_code_available: true, recovery_code_configured: false});
  window.TerraApp = {user: () => user, session: snapshot,
    el: (tag, text, cls) => new Element(tag, text, cls), api: (...args) => handler(...args)};
  vm.runInNewContext(source, {window, document: {getElementById: id => elements[id]}, CustomEvent: class {}});
  return {window, elements, setUser(value) { user = value; window.TerraAccount.sync(snapshot()); },
    setHandler(value) { handler = value; }};
}

test("late account-module loading retains anonymous recovery availability from the completed session", () => {
  const f = setup();
  const recovery = walk(f.elements.auth).find(node => node.className.includes("account-code-reset"));
  assert.equal(recovery.hidden, false);
  f.window.TerraAccount.authMode("register");
  assert.equal(recovery.hidden, true);
  f.window.TerraAccount.authMode("login");
  assert.equal(recovery.hidden, false);
});

test("a recovery code returned after closing Account cannot reappear on the page", async () => {
  const f = setup({id: "owner"});
  const account = f.elements["account-dialog"];
  account.open = true;
  const form = walk(account).find(node => node.tagName === "form");
  let resolve;
  f.setHandler(() => new Promise(done => { resolve = done; }));
  const pending = form.onsubmit({preventDefault() {}});
  account.open = false;
  account.events.close();
  resolve({code: "late-private-recovery-code"});
  await pending;
  const code = walk(account).find(node => node.tagName === "textarea");
  assert.equal(code.value, "");
  const box = walk(account).find(node => node.className === "recovery-code-result");
  assert.equal(box.hidden, true);
});

test("switching account clears a displayed recovery code and password fields", async () => {
  const f = setup({id: "owner"});
  const account = f.elements["account-dialog"];
  account.open = true;
  const form = walk(account).find(node => node.tagName === "form");
  await form.onsubmit({preventDefault() {}});
  const code = walk(account).find(node => node.tagName === "textarea");
  assert.equal(code.value, "fixture-recovery-code");
  f.setUser({id: "other-account"});
  assert.equal(code.value, "");
  assert(walk(account).filter(node => node.tagName === "input").every(node => node.value === ""));
});
