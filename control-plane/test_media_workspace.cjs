const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function setup() {
  const calls = [], elements = new Map();
  const document = {querySelector(selector) {
    if (!elements.has(selector)) elements.set(selector, {hidden: false, disabled: false,
      textContent: "", addEventListener() {}});
    return elements.get(selector);
  }};
  const window = {setInterval: () => 1, clearInterval() {}, addEventListener() {}};
  const fetch = async (url, options) => {
    calls.push([url, JSON.parse(options.body)]);
    return {ok: true, json: async () => ({ok: true})};
  };
  vm.runInNewContext(fs.readFileSync(__dirname + "/media-workspace.js", "utf8"),
    {window, crypto: {randomUUID: () => "a".repeat(32)}});
  const media = window.ariadneMediaWorkspace.create({document, window, fetch}, "renderer", async () => {});
  return {media, calls, document};
}
const flush = () => new Promise(resolve => setImmediate(resolve));

test("launch registers the workspace before requesting admission and closes on leave", async () => {
  const {media, calls} = setup();
  media.resume({launch: true});
  await flush();
  assert.equal(calls[0][1].action, "open");
  assert.equal(calls[1][0], "/api/wan2gp/start");
  media.suspend();
  await flush();
  assert.equal(calls[2][1].action, "close");
  assert.equal(calls[0][1].session_id, calls[2][1].session_id);
});

test("preparation and ready states expose the appropriate controls", () => {
  const {media, document} = setup();
  media.render({state: "starting", detail: "Waiting for health"});
  assert.equal(document.querySelector("#media-tools").hidden, true);
  assert.equal(document.querySelector("#media-stop").disabled, false);
  media.render({state: "online", lifecycle_state: "BUSY"});
  assert.equal(document.querySelector("#media-tools").hidden, false);
  assert.equal(document.querySelector("#media-stop").disabled, true);
});
