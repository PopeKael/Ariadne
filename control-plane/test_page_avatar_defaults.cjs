const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(__dirname + "/page-shell.js", "utf8");
const start = source.indexOf("  const pageAvatarDefaults =");
const end = source.indexOf("  function refreshRuntime()", start);
assert.ok(start >= 0 && end > start);

const calls = [], listeners = {};
const idle = () => ({operational_state: {conversation: {state: "idle"},
  jobs: {items: []}, gpu: {current_gpu_owner: "NONE", transition_state: "IDLE"}}});
let snapshot = idle(), pending = null;
const context = vm.createContext({routes: [["Home", "/home", ["/", "/home"]], ["Vault", "/vault", ["/vault"]]],
  document: {addEventListener(type, handler) { listeners[type] = handler; }},
  window: {ariadneRuntime: {refresh: () => pending || Promise.resolve(snapshot)}},
  location: {pathname: "/home"}, fetch: async (url, options) => { calls.push({url, options}); }});
vm.runInContext(source.slice(start, end), context);

(async () => {
  const enter = context.window.ariadnePageAvatar.enter;
  await enter("/home");
  assert.equal(JSON.parse(calls[0].options.body).state, "idle");
  context.location.pathname = "/vault";
  await enter("/vault");
  assert.equal(calls.length, 2);
  snapshot = idle(); snapshot.operational_state.conversation.state = "thinking";
  await enter("/vault");
  snapshot = idle(); snapshot.operational_state.jobs.items.push({state: "running"});
  await enter("/vault");
  snapshot = idle(); snapshot.operational_state.gpu.current_gpu_owner = "VAULT";
  await enter("/vault");
  await enter("/vault", true);
  assert.equal(calls.length, 2, "active work and explicit launches retain their activity pose");
  let resolve;
  pending = new Promise(r => { resolve = r; });
  const entry = enter("/vault");
  listeners.keydown();
  resolve(idle()); await entry;
  assert.equal(calls.length, 2, "interaction supersedes a delayed default pose");
  console.log("Page avatar defaults and activity guards passed.");
})().catch(error => { console.error(error); process.exitCode = 1; });
