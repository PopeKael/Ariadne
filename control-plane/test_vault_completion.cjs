const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(__dirname + "/vault-workspace.js", "utf8");
const body = source.slice(source.indexOf("function renderVaultJob(job)"), source.indexOf("function renderVaultJobStatusError("));
const nodes = new Map();
function node(key) {
  if (!nodes.has(key)) nodes.set(key, {
    hidden: false, textContent: "", classList: {toggle() {}},
    querySelector: () => ({disabled: false})
  });
  return nodes.get(key);
}
const context = vm.createContext({
  document: {querySelector: node}, Date,
  renderVaultPresentation() {},
  vaultRenderedJobId: null,
  vaultActiveJobId: null, vaultActiveJobAction: null,
  vaultJobLastOutput: null, vaultJobLastOutputAt: 0
});
vm.runInContext(body, context);
context.renderVaultJob({action: "ingest", state: "running", controllable: true});
assert.equal(node("#vault-active-navigation").hidden, false);
assert.equal(node("#vault-completion").hidden, true);
context.renderVaultJob({action: "ingest", state: "complete", controllable: false,
  result: {total_records: 32, accepted: 31, manual_review: 1, retryable_processing_failure: 0,
    rejected_content: 0, manual_review_items: [{source: "Inbox/example.md", reason: "summary_too_short"}],
    currently_queued: ["next.md"], embedding_update: {model: "nomic-embed-text", dimensions: 768, chunks: 2, failure_count: 0}}});
assert.equal(node("#vault-active-navigation").hidden, true);
assert.equal(node("#vault-job-controls").hidden, true);
assert.equal(node("#vault-completion").hidden, false);
assert.match(node("#vault-completion-summary").textContent, /32 processed/);
assert.match(node("#vault-completion-details").textContent, /next.md/);
assert.match(node("#vault-completion-details").textContent, /summary_too_short/);
assert.match(node("#vault-completion-details").textContent, /Resource release: unconfirmed/);
context.renderVaultJob({action: "ingest", state: "complete", resource_release: {verified: true, model: "nomic-embed-text"},
  result: {total_records: 1, accepted: 1, embedding_update: {timings_seconds: {embedding: 0.25}}}});
assert.match(node("#vault-completion-details").textContent, /Resources released: nomic-embed-text/);
assert.match(node("#vault-completion-details").textContent, /embedding 0.25/);
context.renderVaultJob({action: "ingest", state: "error", controllable: true,
  presentation: {title: "Knowledge Vault needs attention", detail: "The embedding update was not published."},
  recovery: {can_resume: true, processed: 12, total: 12, outcomes: {accepted: 11, manual_review: 1}},
  output: "Long diagnostic traceback"});
assert.equal(node("#vault-recovery-resume").hidden, false);
assert.equal(node("#vault-job-controls").hidden, true);
assert.match(node("#vault-completion-summary").textContent, /11 accepted/);
assert.doesNotMatch(node("#vault-completion-details").textContent, /Long diagnostic traceback/);
const html = fs.readFileSync(__dirname + "/knowledge-vault.html", "utf8");
assert.match(html, /<details class="vault-log">/);
assert.match(html, /id="vault-operation-banner"/);
assert.match(html, /id="cleanup-run-status"[^]*?href="#vault-page-top">Back to top/);
console.log("Vault completion controls and summary passed.");
