const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(__dirname + "/page-shell.js", "utf8");
const handler = source.slice(source.indexOf("  function handleNavigationClick("), source.indexOf("  // Global links are handled"));
const routeText = source.slice(source.indexOf("  const routes = {"), source.indexOf("  const factories ="));
class Link {
  constructor(path) { this.href = "https://ariadne.test" + path; }
  closest() { return this; }
  hasAttribute() { return false; }
}
let cancelled = 0, paused = 0, pending = [];
const current = {key: "/knowledge-vault", scope: {writing: true, pauseReads() { paused++; }}};
const context = vm.createContext({
  Element: Link, URL, current, index: 0,
  location: {origin: "https://ariadne.test", href: "https://ariadne.test/knowledge-vault", pathname: "/knowledge-vault"},
  bar: {contains: () => true},
  cancelNavigation() { cancelled++; },
  navigate(url) { pending.push(url.pathname); return new Promise(() => {}); }
});
vm.runInContext(routeText + handler + "\nglobalThis.click = handleNavigationClick; globalThis.routesList = routes;", context);
const paths = ["/home", "/chat", "/create", "/knowledge-vault", "/plugins", "/workshop", "/model-lab", "/system-details", "/about", "/configuration"];
for (const path of paths) {
  const event = {target: new Link(path), button: 0, defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }};
  const before = pending.length;
  context.click(event);
  assert.equal(event.stopped, true, path + " must bypass workspace handlers");
  if (path !== current.key && context.routesList[path]) {
    assert.equal(event.defaultPrevented, true);
    assert.equal(pending.length, before + 1, path + " must start without waiting");
  } else if (path !== current.key) {
    assert.equal(event.defaultPrevented, false, path + " must use immediate browser navigation");
  }
}
assert.equal(cancelled, paths.length);
assert.equal(paused, paths.length - 1);
// Pages outside the progressive set still use the browser's immediate navigation.
context.current = null;
for (const path of paths) {
  const event = {target: new Link(path), button: 0, defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }};
  context.click(event);
  assert.equal(event.stopped, true);
  assert.equal(event.defaultPrevented, false, path + " must navigate natively");
}
console.log("All global destinations supersede stalled workspace requests.");
