const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync(__dirname + "/vault-workspace.js", "utf8");
const start = source.indexOf("function setupReviewQueue()");
const end = source.indexOf("function setupVaultPageControls()", start);
assert.ok(start >= 0 && end > start, "review queue setup function must be present");
const setup = source.slice(start, end);

function harness({acknowledgedJob = null, ackFailOnce = false} = {}) {
  const keys = ["1".repeat(64), "2".repeat(64)];
  const rows = [
    {key: keys[0], title: "First disposable source"},
    {key: keys[1], title: "Second disposable source"}
  ];
  const actions = ["retain", "retry", "archive", "defer", "discard", "quarantine"].map(action => element("button", {reviewAction: action}));
  actions[0].id = "review-primary";
  const refresh = element("button");
  const storage = new Map(acknowledgedJob ? [["ariadne-vault-review-operation", acknowledgedJob]] : []);
  const jobs = new Map();
  const calls = [];
  let jobNumber = acknowledgedJob ? 1 : 0;
  let ackFailed = false;
  const nodes = new Map();
  const byId = id => {
    if (!nodes.has(id)) nodes.set(id, element("div"));
    return nodes.get(id);
  };
  const document = {
    getElementById: byId,
    createElement: tag => element(tag),
    querySelectorAll(selector) {
      if (selector === "[data-review-action]") return actions;
      if (selector === "#review-refresh, #review-list button") return [refresh, ...byId("review-list").children];
      return [];
    }
  };
  nodes.set("review-primary", actions[0]);
  byId("review-detail").scrollIntoView = () => {};
  byId("review-result").hidden = true;
  byId("review-history").parentElement = element("details");
  const localStorage = {
    getItem(key) { return storage.get(key) ?? null; },
    setItem(key, value) { storage.set(key, String(value)); },
    removeItem(key) { storage.delete(key); }
  };
  async function fetch(path, options = {}) {
    calls.push({path, options});
    const body = options.body ? JSON.parse(options.body) : null;
    if (path === "/api/vault/review") return response({ok: true, data: rows});
    if (path.startsWith("/api/vault/review/detail")) {
      const key = new URL("http://local" + path).searchParams.get("key");
      const row = rows.find(item => item.key === key);
      return response({ok: Boolean(row), data: {...row, path: "Inbox/disposable.md", date: "2026-12-24",
        ingestion_at: null, processing_status: "manual_review", explanation: "Fixture reason",
        recommendation: "Inspect the fixture", assessment: {recommended_action:"retain", layer:"validation", rule:"fixture"}, source: "Disposable source", evidence: {}}});
    }
    if (path === "/api/vault/review/resolve") {
      jobNumber += 1;
      const jobId = String(jobNumber).repeat(32);
      const row = rows.find(item => item.key === body.key);
      const report = {title: row.title, action: body.action, operation_status: "complete",
        review_resolved: true, outstanding_review_count: 1, additional_action_required: false,
        operations: [{operation: body.action, status: "verified"}]};
      jobs.set(jobId, {job_id: jobId, state: "complete", report, message: "Action complete."});
      rows.splice(rows.indexOf(row), 1);
      return response({ok: true, job_id: jobId});
    }
    if (path.startsWith("/api/vault/review/job")) {
      const id = new URL("http://local" + path).searchParams.get("id");
      return response({ok: true, data: jobs.get(id) || {
        job_id: id, state: "complete", acknowledged_at: 123,
        report: {title: "Already acknowledged", action: "retain", operation_status: "complete"}
      }});
    }
    if (path === "/api/vault/review/acknowledge") {
      if (ackFailOnce && !ackFailed) {
        ackFailed = true;
        return response({ok: false, message: "Temporary acknowledgement failure."}, false);
      }
      const job = jobs.get(body.job_id) || {job_id: body.job_id, state: "complete"};
      job.acknowledged_at = 123;
      jobs.set(body.job_id, job);
      return response({ok: true, job_id: body.job_id, acknowledged_at: 123});
    }
    if (path === "/api/vault/review/release-presentation") return response({ok: true});
    throw new Error("Unexpected fixture request " + path);
  }
  let allowConfirm = true;
  const confirmations = [];
  const window = {confirm: message => { confirmations.push(message); return allowConfirm; }, dispatchEvent() {}, addEventListener() {}};
  const context = vm.createContext({document, window, fetch, localStorage, CustomEvent: class {},
    setTimeout: callback => { queueMicrotask(callback); return 1; }});
  vm.runInContext(setup + "\nglobalThis.reviewLifecycle = setupReviewQueue();", context);
  return {actions, byId, calls, fetch, localStorage, refresh, rows, jobs, keys, confirmations,
    lifecycle: context.reviewLifecycle,
    setConfirm(value) { allowConfirm = value; }};
}

function element(tag, dataset = {}) {
  return {tag, dataset, children: [], handlers: {}, hidden: false, disabled: false,
    textContent: "", className: "", classList: {add() {}, remove() {}},
    addEventListener(name, handler) { this.handlers[name] = handler; },
    replaceChildren(...children) { this.children = children; },
    append(...children) { this.children.push(...children); },
    scrollIntoView() {}}
}

function response(value, ok = true) {
  return {ok, json: async () => value};
}

const tick = () => new Promise(resolve => setImmediate(resolve));

(async () => {
  const app = harness();
  await tick();
  assert.ok(app.actions.every(button => button.disabled), "actions start disabled");
  await app.byId("review-list").children[0].handlers.click();
  await tick();
  assert.equal(app.byId("review-primary").textContent, "Retain and index source");
  assert.equal(app.byId("review-detail").hidden, false);
  await app.byId("review-primary").handlers.click();
  await tick();
  assert.equal(app.localStorage.getItem("ariadne-vault-review-operation"), null);
  assert.equal(app.byId("review-detail-title").textContent, "Second disposable source", "next document opens after verified acknowledgement");
  assert.equal(app.byId("review-count").textContent, "1 outstanding");
  assert.equal(app.calls.filter(call => call.path === "/api/vault/review/acknowledge").length, 1);
  await app.actions.find(button => button.dataset.reviewAction === "archive").handlers.click();
  await tick();
  assert.equal(app.byId("review-count").textContent, "0 outstanding");
  assert.equal(app.jobs.size, 2);
  const ackRetry = harness({ackFailOnce: true});
  await tick();
  await ackRetry.byId("review-list").children[0].handlers.click();
  await tick();
  await ackRetry.byId("review-primary").handlers.click();
  await tick();
  assert.ok(ackRetry.localStorage.getItem("ariadne-vault-review-operation"), "failed acknowledgement retains durable job reference");
  assert.match(ackRetry.byId("review-status").textContent, /Temporary acknowledgement failure/);
  const retryButton = ackRetry.byId("review-result-continue");
  assert.equal(retryButton.disabled, false);
  await retryButton.handlers.click({currentTarget: retryButton});
  assert.equal(ackRetry.localStorage.getItem("ariadne-vault-review-operation"), null);
  const discard = harness();
  await tick();
  await discard.byId("review-list").children[0].handlers.click();
  await tick();
  const button = discard.actions.find(item => item.dataset.reviewAction === "discard");
  discard.setConfirm(false);
  await button.handlers.click();
  assert.equal(discard.calls.filter(call => call.path === "/api/vault/review/resolve").length, 0);
  discard.setConfirm(true);
  await button.handlers.click();
  const submission = discard.calls.find(call => call.path === "/api/vault/review/resolve");
  assert.equal(JSON.parse(submission.options.body).confirmed, true);
  assert.match(discard.confirmations[0], /Failed\/Discarded/);
  const refreshed = harness({acknowledgedJob: "3".repeat(32)});
  await tick();
  assert.equal(refreshed.localStorage.getItem("ariadne-vault-review-operation"), null);
  console.log("Review recommendation, verified advance, acknowledgement failure, discard confirmation and refresh passed.");
})().catch(error => { console.error(error); process.exitCode = 1; });
