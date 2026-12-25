const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(__dirname + "/vault-workspace.js", "utf8");
const filing = source.slice(source.indexOf("// Filing uses the same saved configuration"), source.indexOf("\n  const reviewPresentation = setupReviewQueue();"));
const nodes = new Map(), events = new Map(), requests = [], beacons = [];
function node(id) {
  if (!nodes.has(id)) nodes.set(id, {
    disabled: false, hidden: false, textContent: "", children: [],
    addEventListener(type, fn) { this[type] = fn; }
  });
  return nodes.get(id);
}
let finishPoll;
const response = data => ({ok: true, json: async () => data});
const context = vm.createContext({
  document: {querySelector: node, getElementById: node},
  window: {addEventListener: (type, fn) => events.set(type, fn), confirm: () => false},
  navigator: {sendBeacon: (...args) => beacons.push(args)}, Blob,
  setInterval: () => 1, clearInterval() {}, setTimeout, clearTimeout,
  fetch: async (url, options) => {
    requests.push([url, options]);
    if (url === "/api/plugins/cleanup") return response({plugin: {configuration: {valid: true, config: {enabled: true, confirmation_required: true}}}});
    if (url === "/api/vault/evidence") return response({vault: {active: true, counts: {catalogue_records: 12}}});
    if (url === "/api/session/start") return response({session_id: "owner"});
    if (url === "/api/plugins/cleanup/run") return response({job_id: "job"});
    if (url.startsWith("/api/vault/jobs/")) return new Promise(resolve => { finishPoll = () => resolve(response({
      state: "complete", action: "preview", summary: {planned: 1}, results: [{status: "planned", file: "test.md"}]
    })); });
    throw Error("Unexpected request " + url);
  }
});
const tick = () => new Promise(resolve => setImmediate(resolve));
(async () => {
  vm.runInContext(filing, context);
  await tick();
  assert.equal(node("#cleanup-preview-run").disabled, false);
  await node("#cleanup-apply-run").click();
  assert.equal(requests.some(([url]) => url === "/api/plugins/cleanup/run"), false, "cancelled confirmation must not apply");
  const preview = node("#cleanup-preview-run").click();
  await tick();
  assert.equal(node("#cleanup-preview-run").disabled, true);
  events.get("pagehide")();
  assert.equal(beacons.length, 0, "navigation must not cancel running work");
  finishPoll();
  await preview;
  assert.equal(node("#cleanup-run-state").textContent, "Finished");
  assert.equal(beacons.length, 1, "terminal session is released");
  assert.match(node("#cleanup-filing-report").innerHTML, /test.md/);
  console.log("Vault filing lifecycle and confirmation passed.");
})().catch(error => { console.error(error); process.exitCode = 1; });
