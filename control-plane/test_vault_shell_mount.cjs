const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(__dirname + "/vault-workspace.js", "utf8");
let factory;
const requests = [];
const node = {
  hidden: false, textContent: "", dataset: {}, classList: {add() {}, remove() {}, toggle() {}},
  querySelector() { return this; }, addEventListener() {}
};
node.parentElement = node;
const window = {
  location: {hash: ""}, addEventListener() {}, dispatchEvent() {}, confirm: () => false
};
const context = vm.createContext({
  window: {ariadneWorkspaceRuntime: {define(name, fn) { assert.equal(name, "vault"); factory = fn; }}},
  localStorage: {getItem: () => null, setItem() {}, removeItem() {}},
  CustomEvent: class {}, Blob, setTimeout, clearTimeout, setInterval, clearInterval,
  Date, URL, console
});
vm.runInContext(source, context);
const document = {querySelector: () => node, querySelectorAll: () => [], getElementById: () => node};
const scope = {
  document, window, navigator: {}, setTimeout, clearTimeout, setInterval, clearInterval,
  fetch(url) { requests.push(url); return new Promise(() => {}); }
};
const lifecycle = factory(scope);
assert.equal(lifecycle.keepAlive(), true);
assert.equal(typeof lifecycle.resume, "function");
assert.ok(requests.includes("/api/session/start"));
assert.ok(requests.includes("/api/plugins/cleanup"));
assert.equal(requests.includes("/api/vault/evidence"), false);
console.log("Vault mounts immediately without a separate evidence request.");
