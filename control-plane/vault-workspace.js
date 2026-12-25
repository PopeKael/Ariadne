window.ariadneWorkspaceRuntime.define("vault", function(scope) {
  const {document, window, fetch, setInterval, clearInterval, setTimeout, clearTimeout, navigator} = scope;
let vaultSessionId = null;
let vaultHeartbeat = null;
let vaultHeartbeatInFlight = false;
let vaultJobLastOutput = null;
let vaultJobLastOutputAt = 0;
let vaultActiveJobId = null;
let vaultActiveJobAction = null;
let vaultIngestionModel = null;
let vaultSessionTransition = 0;
let vaultLastJob = null;
const vaultTaskNames = {
  ingest:"Process Inbox", embedding_status:"Embedding Index", retrieval_evaluation:"Evaluate Retrieval",
  regression_tests:"Regression Tests", audit_failures:"Failure Audit", embedding_rebuild:"Rebuild Embeddings",
  embedding_calibrate:"Calibrate Embedding Profile", full_rebuild:"Full Vault Rebuild"
};
function openVaultTask(action) {
  window.history.replaceState(window.history.state, "", "#task/" + encodeURIComponent(action));
  showVaultView();
}
function showVaultView() {
  const hash = window.location.hash.slice(1);
  const action = hash.startsWith("task/") ? decodeURIComponent(hash.slice(5)) : null;
  const view = action ? "task" : hash === "review-queue" ? "review" :
    hash === "filing-assistant" ? "filing" : hash === "live-vault-evidence" ? "evidence" : "launcher";
  document.querySelectorAll("[data-vault-view]").forEach(panel => panel.hidden = panel.dataset.vaultView !== view);
  const banner = document.querySelector("#vault-operation-banner");
  if (banner) banner.hidden = view !== "task";
  if (action) {
    document.querySelector("#vault-task-heading").textContent = vaultTaskNames[action] || action;
    document.querySelector("#vault-task-description").textContent = "Current task status";
    const monitor = document.querySelector("#vault-job-monitor");
    if (monitor) monitor.hidden = vaultLastJob?.action !== action;
    if (vaultLastJob?.action === action) renderVaultJob(vaultLastJob);
    else {
      document.querySelector("#vault-task-progress-text").textContent = "Waiting for this task to start.";
      document.querySelector("#vault-task-counts").textContent = "";
      document.querySelector("#vault-task-progress").hidden = true;
    }
  }
}

function renderVaultPresentation(job) {
  const view = job.presentation;
  if (!view) return;
  const banner = document.querySelector("#vault-operation-banner");
  if (banner) {
    banner.dataset.tone = view.tone;
    document.querySelector("#vault-operation-title").textContent = view.title;
    document.querySelector("#vault-operation-detail").textContent = view.detail;
    const link = document.querySelector("#vault-operation-link");
    if (link) {
      const attention = job.state === "error" || job.state === "interrupted";
      link.href = attention ? "#vault-completion" : "#review-queue";
      link.textContent = attention ? "View outcome and recovery" : "Open Review Queue";
    }
  }
  document.querySelectorAll("[data-vault-action]").forEach(button => {
    const local = button.parentElement.querySelector(".vault-local-status");
    if (local) {
      const matches = button.dataset.vaultAction === job.action;
      local.hidden = !matches;
      if (matches) {
        local.dataset.tone = view.tone;
        local.textContent = view.title + " · " + view.detail.split("\n")[0];
      }
    }
  });
  window.dispatchEvent(new CustomEvent("ariadne:vault-operation", {detail: job}));
}

function isVaultWorkspaceLocation() {
  return true;
}

function setVaultGateLoading() {
  const root = document.querySelector("#vault-loading-gate");
  const card = root?.querySelector(".vault-gate-card");
  const title = document.querySelector("#vault-gate-title");
  const detail = document.querySelector("#vault-gate-detail");
  const retry = document.querySelector("#vault-gate-retry");
  card?.classList.remove("error");
  if (title) title.textContent = "Preparing ingestion runtime";
  if (detail) detail.textContent = "Navigation and saved evidence remain available while Rust Host checks the runtime.";
  if (retry) retry.hidden = true;
  if (root) root.hidden = false;
}

function setVaultGateError(message) {
  const card = document.querySelector("#vault-loading-gate .vault-gate-card");
  const title = document.querySelector("#vault-gate-title");
  const detail = document.querySelector("#vault-gate-detail");
  const retry = document.querySelector("#vault-gate-retry");
  card?.classList.add("error");
  if (title) title.textContent = "The Knowledge Vault model did not become ready.";
  if (detail) detail.textContent = message;
  if (retry) retry.hidden = false;
  const root = document.querySelector("#vault-loading-gate");
  if (root) root.hidden = false;
}

function setVaultGateReady() {
  const root = document.querySelector("#vault-loading-gate");
  if (root) root.hidden = true;
}

async function postJson(url, payload, keepalive = false) {
  const response = await fetch(url, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload),
    keepalive,
    cache: "no-store",
  });
  const value = await response.json();
  if (!response.ok || value.ok === false) {
    const error = new Error(value.message || `HTTP ${response.status}`);
    error.status = response.status;
    error.payload = value;
    throw error;
  }
  return value;
}

async function requestVaultSession(surface, transition) {
  let attempt = 0;
  while (true) {
    try {
      return await postJson("/api/session/start", {surface});
    } catch (error) {
      const transient = /already active in another tab|models are still active|models remain protected|GPU workload is still active|another Ariadne model is active|GPU preflight found Ollama model .* resident and in active use|Home model .* is still loading|could not clear resident/i.test(error.message || "");
      if (!transient || attempt >= 10 || transition !== vaultSessionTransition) throw error;
      const delaySeconds = Math.min(8, attempt + 1);
      vaultSessionLabel(`Waiting for the current Ariadne GPU handoff to finish; retrying in ${delaySeconds}s…`, "starting");
      await new Promise((resolve) => setTimeout(resolve, delaySeconds * 1000));
      attempt += 1;
    }
  }
}

function vaultSessionLabel(text, state = "") {
  const root = document.querySelector("#vault-session-state");
  if (!root) return;
  root.textContent = text;
  root.classList.remove("online", "starting", "offline");
  if (state) root.classList.add(state);
}

function updateSessionButtons() {
  const start = document.querySelector("#vault-start-session");
  const stop = document.querySelector("#vault-stop-session");
  if (start) start.disabled = Boolean(vaultSessionId);
  if (stop) stop.disabled = !vaultSessionId;
}

function setVaultControlsDisabled(disabled) {
  document.querySelectorAll("[data-vault-action]").forEach((button) => {
    button.disabled = disabled;
  });
  if (!vaultSessionId) {
    vaultActiveJobId = null;
    vaultActiveJobAction = null;
    const controls = document.querySelector("#vault-job-controls");
    if (controls) controls.hidden = true;
  }
}

function markVaultSessionLost(message = "Start an Ariadne session first.") {
  if (vaultHeartbeat) clearInterval(vaultHeartbeat);
  vaultHeartbeat = null;
  vaultSessionId = null;
  vaultIngestionModel = null;
  vaultSessionLabel("Session lost", "offline");
  const modelBadge = document.querySelector("#vault-query-model");
  if (modelBadge) modelBadge.textContent = "MODEL · SESSION LOST";
  const status = document.querySelector("#vault-query-status");
  if (status) {
    status.className = "vault-status error";
    status.textContent = message;
  }
  setVaultControlsDisabled(true);
  updateSessionButtons();
  if (isVaultWorkspaceLocation()) setVaultGateError(message);
}

function markVaultSessionUnavailable(message, gate = false) {
  if (vaultHeartbeat) clearInterval(vaultHeartbeat);
  vaultHeartbeat = null;
  vaultSessionId = null;
  vaultIngestionModel = null;
  const busy = /exclusive GPU workload lease|active GPU or model leases|already active in another tab|delegated to Dungeon/i.test(message || "");
  vaultSessionLabel(busy ? "WORKSPACE BUSY" : "Session unavailable", "offline");
  const modelBadge = document.querySelector("#vault-query-model");
  if (modelBadge) modelBadge.textContent = "MODEL · NOT READY";
  const status = document.querySelector("#vault-query-status");
  if (status) {
    status.className = "vault-status error";
    status.textContent = busy
      ? `The Knowledge Vault workspace is active. Return to the current workspace or finish it before starting another. ${message}`
      : message;
  }
  setVaultControlsDisabled(true);
  updateSessionButtons();
  if (gate) setVaultGateError(message);
}

function renderVaultJob(job) {
  vaultLastJob = job;
  if (job.job_id && vaultActiveJobId && job.job_id !== vaultActiveJobId) return;
  renderVaultPresentation(job);
  const monitor = document.querySelector("#vault-job-monitor");
  const title = document.querySelector("#vault-job-title");
  const state = document.querySelector("#vault-job-state");
  const output = document.querySelector("#vault-job-output");
  if (!monitor || !title || !state || !output) return;
  const progressText = document.querySelector("#vault-task-progress-text");
  const countsText = document.querySelector("#vault-task-counts");
  const bar = document.querySelector("#vault-task-progress");
  if (progressText) progressText.textContent = [job.stage || job.state, job.source,
    job.segment && job.segments ? `Segment ${job.segment} of ${job.segments}` : ""].filter(Boolean).join(" · ");
  const counts = job.outcome_counts || job.result?.outcome_counts || {};
  const total = job.total_records ?? job.result?.total_records;
  const processed = job.processed_records ?? job.result?.total_records;
  if (bar) {
    bar.hidden = !(total > 0 && processed != null);
    if (!bar.hidden) { bar.max = total; bar.value = processed; }
  }
  if (countsText) countsText.textContent = total != null && processed != null
    ? `${processed}/${total} sources · ${Object.entries(counts).map(([key, value]) => key.replaceAll("_", " ") + " " + value).join(" · ")}`
    : "";
  monitor.hidden = false;
  if (job.job_id) vaultActiveJobId = job.job_id;
  if (job.action) vaultActiveJobAction = job.action;
  const active = ["running", "paused", "pausing", "stopping", "releasing", "verifying", "starting"].includes(job.state);
  const navigation = document.querySelector("#vault-active-navigation");
  if (navigation) navigation.hidden = !active;
  const completion = document.querySelector("#vault-completion");
  const completed = job.action === "ingest" && job.state === "complete" && Boolean(job.result);
  const hasResults = completed || (Boolean(job.presentation) && ["complete", "error", "stopped", "interrupted", "cancelled"].includes(job.state));
  if (completion) completion.hidden = !hasResults;
  const recoveryButton = document.querySelector("#vault-recovery-resume");
  if (recoveryButton) recoveryButton.hidden = !(job.state === "error" && job.recovery?.can_resume);
  const resultsLink = document.querySelector("#vault-results-link");
  if (resultsLink) resultsLink.hidden = !hasResults;
  if (completed && job.job_id && window.ariadneLastVaultResult !== job.job_id) {
    window.ariadneLastVaultResult = job.job_id;
    window.dispatchEvent(new CustomEvent("ariadne:vault-results"));
  }
  if (completed && completion) {
    const r = job.result;
    const e = r.embedding_update || {};
    const release = job.resource_release || r.resource_release;
    const title = document.querySelector("#vault-completion-title");
    if (title) title.textContent = Number(r.unresolved_count || 0) > 0
      ? "Ingestion finished with unresolved records" : "Ingestion Complete";
    document.querySelector("#vault-completion-summary").textContent =
      `${r.total_records} processed · ${r.accepted} accepted · ${r.manual_review} manual review · ${r.failed ?? r.retryable_processing_failure} processing failures · ${r.rejected ?? r.rejected_content} rejected`;
    document.querySelector("#vault-completion-details").textContent = [
      `Embedding verification: ${e.model} · ${e.dimensions} dimensions · ${e.chunks} chunks · ${e.failure_count} failures`,
      release?.verified ? `Resources released: ${(release.models || [release.model]).join(", ")} · verified by Rust Host`
        : `Resource release: unconfirmed${job.residency_notice ? ` · ${job.residency_notice}` : ""}`,
      ...(r.stage_timings_seconds ? [`Stage timings (seconds): ${Object.entries(r.stage_timings_seconds).map(([name, seconds]) => `${name.replaceAll("_", " ")} ${seconds}`).join(" · ")}`] : []),
      ...(e.timings_seconds ? [`Index timings (seconds): ${Object.entries(e.timings_seconds).map(([name, seconds]) => `${name.replaceAll("_", " ")} ${seconds}`).join(" · ")}`] : []),
      "Manual review:", ...(r.manual_review_items || []).map(item => `${item.source} — ${item.reason || "Review required"}`),
      ...((r.manual_review_items || []).length ? [] : ["None"]),
      "Currently queued in Inbox:", ...(r.currently_queued || []).map(name => name),
      ...((r.currently_queued || []).length ? [] : ["None"])
    ].join("\n");
  } else if (hasResults && completion) {
    document.querySelector("#vault-completion-title").textContent = job.presentation.title;
    const recovery = job.recovery;
    const counts = recovery?.outcomes || {};
    document.querySelector("#vault-completion-summary").textContent = recovery
      ? `${recovery.processed} of ${recovery.total} sources checkpointed · ${counts.accepted || 0} accepted · ${counts.manual_review || 0} manual review. Publication is unverified.`
      : job.presentation.detail;
    document.querySelector("#vault-completion-details").textContent = recovery
      ? `${job.presentation.detail}\nResume saved work to retry. Accepted sources are retained.`
      : job.message || "No additional details.";
  }
  const controls = document.querySelector("#vault-job-controls");
  if (controls) {
    controls.hidden = !job.controllable || ["complete", "cancelled", "error"].includes(job.state);
    const paused = job.state === "paused";
    const stopped = ["stopped", "interrupted"].includes(job.state);
    controls.querySelector('[data-vault-control="pause"]').disabled = !["running"].includes(job.state);
    controls.querySelector('[data-vault-control="resume"]').disabled = !(paused || stopped || (job.state === "error" && job.recovery?.can_resume));
    controls.querySelector('[data-vault-control="stop"]').disabled = !["running", "paused", "pausing"].includes(job.state);
    const note = document.querySelector("#vault-job-control-note");
    note.textContent = job.state === "pausing" || job.state === "stopping"
      ? "Waiting for the current model call to save its segment…"
      : job.state === "error" && job.recovery?.can_resume ? "Resume retries from the saved checkpoint."
      : paused || stopped ? "Checkpoint saved. Resume keeps accepted work."
      : "Pause or Stop saves the current segment before taking effect.";
  }
  title.textContent = job.action
    ? `Knowledge Vault${job.model ? ` · ${job.model}` : ""} · ${job.action}`
    : "Knowledge Vault operation";
  if (job.state === "starting") {
    vaultJobLastOutput = null;
    vaultJobLastOutputAt = Date.now();
  }
  const progressLine = job.source && job.segments
    ? `${job.source}\nSegment ${job.segment || 0} of ${job.segments}` : "";
  const rawProgress = typeof job.output === "string" && job.output.trim()
    ? job.output : (job.message || "");
  const visibleProgress = [progressLine, rawProgress].filter(Boolean).join("\n\n");
  if (visibleProgress !== vaultJobLastOutput) {
    vaultJobLastOutput = visibleProgress;
    vaultJobLastOutputAt = Date.now();
  }
  const baseState = job.stage ? `${job.state || "running"} · ${job.stage}` : (job.state || "running");
  const quietSeconds = job.state === "running" && vaultJobLastOutputAt
    ? Math.floor((Date.now() - vaultJobLastOutputAt) / 1000)
    : 0;
  const quietAge = quietSeconds >= 60
    ? ` · no worker output for ${Math.floor(quietSeconds / 60)}m ${String(quietSeconds % 60).padStart(2, "0")}s`
    : quietSeconds >= 30 ? ` · no worker output for ${quietSeconds}s` : "";
  const gpuDetail = job.gpu_state?.detail ? ` · ${job.gpu_state.detail}` : "";
  state.textContent = completed ? "Complete" : `${baseState}${active ? gpuDetail : ""}${quietAge}`;
  state.title = quietAge ? "No new worker output has arrived; the operation may still be working." : "";
  state.classList.toggle("monitor-warning", ["status unavailable", "error", "interrupted"].includes(job.state));
  state.classList.toggle("monitor-reconnecting", job.stage === "monitor reconnecting");
  state.classList.toggle("monitor-stalled", quietSeconds >= 60 && !job.stage);
  output.hidden = hasResults && job.state !== "error";
  output.textContent = visibleProgress || "Waiting for worker output…";
  output.scrollTop = output.scrollHeight;
}

function renderVaultJobStatusError(action, error) {
  const message = error?.message || "Ariadne could not read the job status.";
  const output = document.querySelector("#vault-job-output");
  const previousOutput = output?.textContent?.trim();
  const detail = `Job status unavailable: ${message}. The operation may still be running; check its saved run report before starting it again.`;
  const banner = document.querySelector("#vault-operation-banner");
  if (banner) {
    banner.dataset.tone = "review";
    document.querySelector("#vault-operation-title").textContent = "Status unavailable";
    document.querySelector("#vault-operation-detail").textContent = "Reconnecting or check the saved report. The operation may still be running.";
  }
  renderVaultJob({
    action,
    state: "status unavailable",
    stage: "monitor error",
    message: detail,
    output: [previousOutput, detail].filter(Boolean).join("\n\n"),
  });
}

function activateVaultSession(session, surface) {
  if (vaultHeartbeat) clearInterval(vaultHeartbeat);
  vaultHeartbeat = null;
  vaultHeartbeatInFlight = false;
  vaultSessionId = session.session_id;
  vaultIngestionModel = session.gpu?.ingestion_model || null;
  const modelBadge = document.querySelector("#vault-query-model");
  const contextTokens = Number(session.gpu?.context_tokens || 0);
  if (modelBadge) modelBadge.textContent = vaultIngestionModel
    ? `MODEL · ${vaultIngestionModel} · ${contextTokens ? `${Math.round(contextTokens / 1024)}K CONTEXT` : "CONTEXT CONFIGURED"}` : "MODEL · UNAVAILABLE";
  const gpuDetail = session.gpu?.detail ? ` · ${session.gpu.detail}` : "";
  const homeModelDetail = session.home_model?.model
    ? ` · Home model ${session.home_model.state}: ${session.home_model.model}`
    : "";
  vaultSessionLabel(surface === "knowledge-vault" ? "Monitor connected" : `Session active${gpuDetail}${homeModelDetail}`, "online");
  const badge = document.querySelector("#vault-session-state");
  if (badge && session.home_model?.detail) badge.title = session.home_model.detail;
  setVaultControlsDisabled(false);
  updateSessionButtons();
  if (surface === "knowledge-vault") setVaultGateReady();
  const seconds = Math.max(3, Number(session.heartbeat_seconds || 5));
  let heartbeatFailures = 0;
  vaultHeartbeat = setInterval(async () => {
    if (!vaultSessionId || vaultHeartbeatInFlight) return;
    vaultHeartbeatInFlight = true;
    try {
      await postJson("/api/session/heartbeat", {session_id: vaultSessionId});
      if (heartbeatFailures && surface === "knowledge-vault") vaultSessionLabel("Monitor connected", "online");
      heartbeatFailures = 0;
    } catch (error) {
      heartbeatFailures += 1;
      if (error.status === 404 || heartbeatFailures >= 3) {
        if (surface === "knowledge-vault" && error.status !== 404) {
          vaultSessionLabel("Connection interrupted — reconnecting to the backend", "starting");
          return;
        }
        const lostId = vaultSessionId;
        markVaultSessionLost(error.status === 404
          ? "The session expired. Reopen Knowledge Vault to recover its saved job."
          : "The session connection failed repeatedly. Start it again to continue.");
        if (surface !== "knowledge-vault") postJson("/api/session/close", {session_id: lostId}).catch(() => {});
      }
    } finally {
      vaultHeartbeatInFlight = false;
    }
  }, seconds * 1000);
}

function monitorAttachedVaultJob(job) {
  if (!job) return;
  if (["starting", "running", "paused", "pausing", "stopping", "releasing", "verifying"].includes(job.state) &&
      !window.location.hash) openVaultTask(job.action);
  renderVaultJob(job);
  const status = document.querySelector("#vault-query-status");
  if (status) status.textContent = job.message || "Restored Knowledge Vault job.";
  if (["complete", "error", "cancelled", "stopped", "interrupted"].includes(job.state)) {
    // A saved checkpoint can be resumed, but must not be mistaken for a live worker.
    setVaultControlsDisabled(["stopped", "interrupted"].includes(job.state));
    return;
  }
  setVaultControlsDisabled(true);
  void waitForVaultJob(job.job_id, (update) => {
    if (status) status.textContent = update.message || "Working.";
    renderVaultJob(update);
  }, (attempt, retrySeconds) => {
    if (status) status.textContent = `Reconnecting to Ariadne's job monitor in ${retrySeconds}s (attempt ${attempt}).`;
  }).then((finished) => {
    if (status) status.textContent = finished.message || "The Vault job has ended.";
    setVaultControlsDisabled(!vaultSessionId || ["stopped", "interrupted"].includes(finished.state));
  }).catch((error) => renderVaultJobStatusError(job.action, error));
}

async function startVaultSession(surface = "home") {
  const transition = ++vaultSessionTransition;
  if (surface === "knowledge-vault") setVaultGateLoading();
  // A new browser window has no sessionStorage. Always ask the backend for
  // the existing Vault owner and its most recent job before preparing a model.
  vaultActiveJobId = null;
  vaultActiveJobAction = null;
  if (vaultHeartbeat) clearInterval(vaultHeartbeat);
  vaultHeartbeat = null;
  vaultHeartbeatInFlight = false;
  vaultSessionId = null;
  vaultSessionLabel(surface === "knowledge-vault"
    ? `Preparing Environment · Rust Host is checking workspace ownership and preparing the configured Vault model…`
    : "Starting Home session…", "starting");
  const modelBadge = document.querySelector("#vault-query-model");
  if (modelBadge && surface === "knowledge-vault") modelBadge.textContent = "MODEL · CONFIGURED CONTEXT · LOADING";
  setVaultControlsDisabled(true);
  updateSessionButtons();
  try {
    const session = await requestVaultSession(surface, transition);
    if (transition !== vaultSessionTransition) {
      if (surface !== "knowledge-vault") postJson("/api/session/close", {session_id: session.session_id}).catch(() => {});
      return;
    }
    activateVaultSession(session, surface);
    if (surface === "knowledge-vault") monitorAttachedVaultJob(session.job);
  } catch (error) {
    if (transition === vaultSessionTransition) {
      markVaultSessionUnavailable(`Knowledge Vault not ready · ${error.message}`, surface === "knowledge-vault");
    }
  }
}

function closeVaultSession() {
  vaultSessionTransition += 1;
  const sessionId = vaultSessionId;
  if (vaultHeartbeat) clearInterval(vaultHeartbeat);
  vaultHeartbeat = null;
  vaultSessionId = null;
  vaultIngestionModel = null;
  const modelBadge = document.querySelector("#vault-query-model");
  if (modelBadge) modelBadge.textContent = "MODEL · SESSION STOPPED";
  if (!sessionId) {
    updateSessionButtons();
    return;
  }
  const payload = JSON.stringify({session_id: sessionId});
  try {
    navigator.sendBeacon("/api/session/close", new Blob([payload], {type: "application/json"}));
  } catch (error) {
    fetch("/api/session/close", {method: "POST", headers: {"Content-Type": "application/json"}, body: payload, keepalive: true}).catch(() => {});
  }
  vaultSessionLabel("Session stopped", "offline");
  setVaultControlsDisabled(true);
  updateSessionButtons();
}

window.addEventListener("pagehide", () => {
  if (isVaultWorkspaceLocation()) {
    // Refreshes and tab closures detach the monitor, not the backend worker.
    // Any new Vault window can reattach through the backend session endpoint.
      return;
  }
  closeVaultSession();
}, {once: true});

async function waitForVaultJob(jobId, onUpdate, onReconnect) {
  let consecutiveFailures = 0;
  while (true) {
    let response;
    try {
      response = await fetch(`/api/vault/jobs/${encodeURIComponent(jobId)}?session_id=${encodeURIComponent(vaultSessionId)}`, {cache: "no-store"});
    } catch (error) {
      consecutiveFailures += 1;
      const retrySeconds = Math.min(15, Math.ceil(0.7 * (2 ** Math.min(consecutiveFailures - 1, 5))));
      onReconnect?.(consecutiveFailures, retrySeconds, error);
      await new Promise((resolve) => setTimeout(resolve, retrySeconds * 1000));
      continue;
    }
    let payload;
    try {
      payload = await response.json();
    } catch {
      throw new Error("Ariadne returned an unreadable job status.");
    }
    if (!response.ok) throw new Error(payload.message || "The vault job could not be read.");
    consecutiveFailures = 0;
    onUpdate(payload);
    if (["complete", "error", "cancelled", "stopped", "interrupted"].includes(payload.state)) return payload;
    await new Promise((resolve) => setTimeout(resolve, 700));
  }
}

async function runVaultAction(button) {
  if (!vaultSessionId) return;
  if (button.dataset.confirm && !window.confirm(button.dataset.confirm)) return;
  setVaultControlsDisabled(true);
  const status = document.querySelector("#vault-query-status");
  status.className = "vault-status";
  const action = button.dataset.vaultAction || button.dataset.pluginAction;
  openVaultTask(action);
  const preparingIngestion = action === "ingest";
  status.textContent = preparingIngestion
    ? `GPU preparation: checking for competing Ariadne work, clearing idle models, then loading ${vaultIngestionModel || "the configured ingestion model"}. The file batch has not started yet.`
    : `Starting ${button.closest(".vault-card").querySelector("h3").textContent}…`;
  renderVaultJob({action, state: "starting", stage: preparingIngestion ? "GPU preparing" : "starting", message: status.textContent,
    presentation: {title: "Preparing Knowledge Vault", detail: "Checking resources and starting the operation", tone: "active"},
    gpu_state: preparingIngestion ? {state: "preparing", model: vaultIngestionModel} : undefined});
  let jobStarted = false;
  try {
    const pluginId = button.dataset.pluginId;
    const pluginAction = button.dataset.pluginAction;
    const endpoint = pluginAction ? `/api/plugins/${encodeURIComponent(pluginId)}/run` : "/api/vault/run";
    const request = pluginAction
      ? {session_id: vaultSessionId, action: pluginAction, confirm: Boolean(button.dataset.confirm)}
      : {session_id: vaultSessionId, action: button.dataset.vaultAction};
    const started = await postJson(endpoint, request);
    jobStarted = true;
    vaultActiveJobId = started.job_id;
    const action = button.dataset.vaultAction || button.dataset.pluginAction;
    vaultActiveJobAction = action;
      const finished = await waitForVaultJob(
      started.job_id,
      (job) => { status.textContent = job.message || "Working…"; renderVaultJob(job); },
      (attempt, retrySeconds) => {
        const message = `Lost contact with Ariadne’s job monitor; retrying status in ${retrySeconds}s (attempt ${attempt}).`;
        status.textContent = message;
        const detail = document.querySelector("#vault-operation-detail");
        if (detail) detail.textContent = message + " Last known status is shown.";
        renderVaultJob({action, state: "running", stage: "monitor reconnecting", message});
      },
    );
    const detail = finished.output ? `${finished.message}\n${finished.output}` : finished.message;
    if (finished.state === "stopped") {
      status.className = "vault-status";
      status.textContent = "Stopped safely. Checkpoint saved; use Resume to continue.";
      return;
    }
    if (finished.state !== "complete") {
      status.className = "vault-status error";
      status.textContent = detail || "The vault operation failed.";
      return;
    }
    status.className = "vault-status success";
    status.textContent = detail;
  } catch (error) {
    status.className = "vault-status error";
    status.textContent = error.message;
    if (jobStarted) renderVaultJobStatusError(action, error);
    else renderVaultJob({action, state: "error", stage: "Preparation failed", message: error.message, output: error.message,
      presentation: {title: "Process could not start", detail: error.message, tone: "error"}});
  } finally {
    setVaultControlsDisabled(!vaultSessionId);
  }
}

async function controlVaultJob(button) {
  if (!vaultSessionId || !vaultActiveJobId) return;
  const status = document.querySelector("#vault-query-status");
  button.disabled = true;
  try {
    const previousId = vaultActiveJobId;
    const result = await postJson("/api/vault/control", {
      session_id: vaultSessionId, job_id: previousId, command: button.dataset.vaultControl,
    });
    status.textContent = result.message;
    if (result.job_id !== previousId) {
      vaultActiveJobId = result.job_id;
      setVaultControlsDisabled(true);
      const finished = await waitForVaultJob(result.job_id, (job) => {
        status.textContent = job.message || "Working…";
        renderVaultJob(job);
      });
    status.className = finished.state === "error" ? "vault-status error" : finished.state === "warning" ? "vault-status warning" : "vault-status";
      status.textContent = finished.message;
      setVaultControlsDisabled(!vaultSessionId);
    }
  } catch (error) {
    status.className = "vault-status error";
    status.textContent = error.message;
    button.disabled = false;
  }
}

function setupReviewQueue() {
  const el = id => document.getElementById(id);
  const storageKey = "ariadne-vault-review-operation";
  let selected = null, selectedTitle = "", selectedPending = false, busy = false, visible = true, reportLocked = Boolean(localStorage.getItem(storageKey));
  function releasePresentation() {
    const jobId = localStorage.getItem(storageKey);
    if (jobId) void fetch("/api/vault/review/release-presentation", {method:"POST", keepalive:true,
      headers:{"Content-Type":"application/json"}, body:JSON.stringify({job_id:jobId})}).catch(() => {});
  }
  const status = text => { el("review-status").textContent = text; };
  async function api(path, body) {
    const response = await fetch(path, body ? {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)} : {cache:"no-store"});
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.message || data.report?.error || "Review request failed.");
    return data;
  }
  function showReport(report) {
    if (!report) return;
    reportLocked = true;
    controls();
    el("review-detail").hidden = true;
    const panel = el("review-result");
    panel.hidden = false;
    el("review-result-continue").disabled = false;
    panel.dataset.tone = report.operation_status || "error";
    el("review-result-title").textContent = report.title || "Review operation";
    const action = ({retry:"Retry extraction", retain:"Retain and index source", archive:"Archive outside retrieval", defer:"Defer decision", discard:"Discard document"})[report.action] || report.action || "Review";
    const state = report.operation_status === "complete" ? "Completed" : report.operation_status === "warning" ? "Completed with a warning" : "Operation failed";
    el("review-result-summary").textContent = state + " · " + action;
    const fields = [
      ["Document", report.title], ["Original path", report.source_path], ["Document date", report.date],
      ["Review reason", report.review_reason], ["Original ingestion time", report.ingestion_at || "Historical ingestion timestamp unavailable"], ["Final source path", report.final_source_path],
      ["Extraction", report.final_extraction_status],
      ["Retrieval", report.retrieval?.verified ? (report.retrieval.catalogue_active ? "Verified · " + report.retrieval.indexed_chunks + "/" + report.retrieval.expected_chunks + " chunks in " + report.retrieval.index_model : "Verified outside active retrieval") : report.retrieval?.detail || "Not verified"],
      ...(report.action === "discard" ? [["Source preserved", report.source_preserved === true ? "Verified in Failed/Discarded" : "Not verified"],
        ["Catalogue entries removed", report.catalogue_entries_removed],
        ["Historical snapshots", "Unchanged"]] : [["Original preserved", report.original_preserved === true ? "Verified" : report.original_preserved === false ? "Could not verify" : "Not verified"]]),
      ["Review record", report.review_resolved ? "Resolved" : "Still outstanding"],
      ["Outstanding reviews", report.outstanding_review_count == null ? "Unavailable" : String(report.outstanding_review_count)],
      ["Next step", report.additional_action_required ? "Further action required" : "No further action required"],
      ["Error", report.error]
    ];
    const list = el("review-result-fields");
    list.replaceChildren();
    for (const [label, value] of fields) {
      if (value == null || value === "") continue;
      const term = document.createElement("dt"), detail = document.createElement("dd");
      term.textContent = label; detail.textContent = String(value);
      list.append(term, detail);
    }
    const operations = el("review-result-operations");
    operations.replaceChildren();
    for (const item of report.operations || []) {
      const li = document.createElement("li");
      const details = [item.detail, item.reason, item.attempt_count != null ? item.attempt_count + " recorded model attempt(s)" : null,
        item.indexed_chunks != null ? item.indexed_chunks + "/" + item.expected_chunks + " chunks" : null,
        item.index_model ? "model " + item.index_model : null].filter(Boolean);
      li.textContent = item.operation + ": " + item.status + (details.length ? " · " + details.join(" · ") : "");
      operations.append(li);
    }
    if (!report.operations?.length) {
      const li = document.createElement("li"); li.textContent = "No completed operations were reported."; operations.append(li);
    }
  }
  async function load() {
    try {
      const rows = (await api("/api/vault/review")).data;
      el("review-count").textContent = rows.length + " outstanding";
      el("review-nav").textContent = "Review Queue (" + rows.length + ")";
      el("review-list").replaceChildren();
      for (const row of rows) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "secondary-button";
        button.textContent = row.title;
        button.addEventListener("click", () => void inspect(row.key));
        el("review-list").append(button);
      }
      if (selected && !rows.some(r => r.key === selected) && !reportLocked) {
        selected = null; el("review-detail").hidden = true;
      }
      controls();
      if (!reportLocked) status(rows.length ? "Select a source to inspect its evidence and available actions." : "No outstanding reviews.");
      return rows;
    } catch (error) { status(error.message); el("review-count").textContent = "Unavailable"; }
  }
  async function inspect(key, advance = false) {
    if ((busy && !advance) || reportLocked) return;
    selected = null;
    controls();
    status("Loading source and ingestion evidence…");
    try {
      const row = (await api("/api/vault/review/detail?key=" + key)).data;
      selected = key;
      selectedTitle = row.title || row.path || "Selected document";
      selectedPending = Boolean(row.discard_pending);
      controls();
      el("review-detail-title").textContent = row.title;
      el("review-date").textContent = "Document date: " + (row.date || "Not recorded");
      el("review-processing").textContent = "Stage: " + (row.assessment?.layer || "Unknown") + " · Rule: " + (row.assessment?.rule || "Not recorded");
      el("review-explanation").textContent = row.explanation;
      const assessment = row.assessment;
      const primary = el("review-primary");
      primary.dataset.reviewAction = assessment?.recommended_action || "defer";
      primary.textContent = ({retain:"Retain and index source", quarantine:"Quarantine source", defer:"Defer for inspection"})[primary.dataset.reviewAction];
      el("review-recommendation").textContent = assessment ? [
        "Source: " + (assessment.source_note || "Source status unavailable."),
        "Confidence: " + (assessment.confidence || "Uncertain") + " · " + (assessment.recommendation_reason || ""),
        "Recommendation: " + (assessment.recommendation || "Inspect the source.")
      ].join("\n") : row.recommendation || "No recommendation was recorded.";
      el("review-source").textContent = row.source;
      el("review-evidence").textContent = JSON.stringify(row.evidence, null, 2);
      el("review-detail").hidden = false;
      el("review-list").hidden = true;
      el("review-refresh").hidden = true;
      el("review-reassess").hidden = true;
      el("review-history").parentElement.hidden = true;
      controls();
      status("Source and available evidence loaded.");
      el("review-detail").scrollIntoView({block:"nearest"});
    } catch (error) { status(error.message); }
  }
  function controls(disabled) {
    const locked = Boolean(disabled || busy || reportLocked);
    document.querySelectorAll("[data-review-action]").forEach(button => {
      button.disabled = locked || !selected || (selectedPending && button.dataset.reviewAction !== "discard");
      if (button.id === "review-primary") button.hidden = selectedPending;
      else button.hidden = Boolean(selected && button.dataset.reviewAction === el("review-primary").dataset.reviewAction);
    });
    document.querySelectorAll("#review-refresh, #review-reassess, #review-list button").forEach(button => button.disabled = locked);
  }
  async function follow(jobId) {
    let result;
    const started = Date.now();
    do {
      await new Promise(resolve => setTimeout(resolve, 1000));
      result = (await api("/api/vault/review/job?id=" + jobId)).data;
      if (result.state === "running") {
        const elapsed = result.started_at ? Math.max(0, Math.floor(Date.now() / 1000 - result.started_at)) : Math.max(0, Math.floor((Date.now() - started) / 1000));
        status("Processing “" + (result.title || selectedTitle || "Selected document") + "” · " + result.action + " · " + elapsed + " seconds elapsed" +
          (result.message ? "\n" + result.message : ""));
      }
    } while (result.state === "running");
    const report = result.report || {title:"Review operation", action:result.action, operation_status:"error", error:result.message, additional_action_required:true};
    if (report.operation_status === "complete" && report.review_resolved) {
      try {
        const acknowledged = await api("/api/vault/review/acknowledge", {job_id:jobId});
        if (!acknowledged.acknowledged_at) throw new Error("Review acknowledgement was not saved.");
      } catch (error) {
        showReport(report);
        status("Acknowledgement failed · " + error.message + " · Retry from the result panel.");
        return;
      }
      localStorage.removeItem(storageKey);
      selected = null;
      el("review-detail").hidden = true;
      el("review-list").hidden = false;
      el("review-refresh").hidden = false;
      el("review-reassess").hidden = false;
      el("review-history").parentElement.hidden = false;
      const rows = await load();
      if (rows?.length) await inspect(rows[0].key, true);
      status(report.title + " · verified and resolved. " + (rows?.length ? "Next document opened." : "Queue clear."));
      window.dispatchEvent(new CustomEvent("ariadne:review-refresh"));
      return;
    }
    showReport(report);
    await load();
    window.dispatchEvent(new CustomEvent("ariadne:review-refresh"));
  }
  async function resumeLastOperation() {
    try {
      const jobId = localStorage.getItem(storageKey);
      if (!jobId) return;
      const result = (await api("/api/vault/review/job?id=" + jobId)).data;
      if (result.acknowledged_at) {
        localStorage.removeItem(storageKey);
        reportLocked = false;
        status("Previous result was acknowledged. Review queue ready.");
        await load();
        return;
      }
      if (result.state === "running") {
        busy = true; controls(true); status(result.message || "A review operation is still running.");
        await follow(jobId);
        busy = false;
      } else {
        showReport(result.report || {title:"Review operation", action:result.action, operation_status:"error", error:result.message, additional_action_required:true});
      }
      await load();
    } catch (error) { status("Previous operation report unavailable · " + error.message); }
    finally { busy = false; controls(false); }
  }
  document.querySelectorAll("[data-review-action]").forEach(button => button.addEventListener("click", async () => {
    if (!selected || busy || reportLocked) return;
    const action = button.dataset.reviewAction;
    if (action === "archive" && !window.confirm("Archive this source outside active retrieval? The original will be preserved.")) return;
    if (action === "retain" && !window.confirm("Index the original source without AI enrichment? Incremental indexing may use the configured embedding service.")) return;
    if (action === "retry" && !window.confirm("Retry extraction for this source only? Successful extraction will be indexed.")) return;
    if (action === "discard" && !window.confirm("Move this document to Failed/Discarded and exclude it from retrieval and future ingestion? Historical snapshots will remain unchanged.")) return;
    busy = true; controls(true);
    status("Request accepted · “" + selectedTitle + "” · starting " + action.replaceAll("_"," ") + "…");
    try {
      const started = await api("/api/vault/review/resolve", {key:selected, action, title:selectedTitle, confirmed:action === "discard"});
      localStorage.setItem(storageKey, started.job_id);
      if (!visible) releasePresentation();
      await follow(started.job_id);
    } catch (error) { status("Operation failed · " + error.message); }
    finally { busy = false; controls(false); }
  }));
  el("review-result-continue").addEventListener("click", async buttonEvent => {
    if (busy) return;
    const button = buttonEvent.currentTarget;
    if (!button || button.disabled) return;
    button.disabled = true;
    const jobId = localStorage.getItem(storageKey);
    if (jobId) {
      status("Acknowledging result and returning Ariadne to ready…");
      try {
        const acknowledged = await api("/api/vault/review/acknowledge", {job_id:jobId});
        if (acknowledged.cleanup_recovered) {
          showReport(acknowledged.report);
          status("Local review history cleanup verified. Read the updated result before continuing.");
          return;
        }
        if (!acknowledged.acknowledged_at) throw new Error("The server did not confirm that the acknowledgement was saved.");
      } catch (error) {
        status("Acknowledgement failed · " + error.message);
        button.disabled = false;
        return;
      }
    }
    reportLocked = false;
    selected = null;
    selectedTitle = "";
    selectedPending = false;
    el("review-result").hidden = true;
    el("review-list").hidden = false;
    el("review-refresh").hidden = false;
    el("review-reassess").hidden = false;
    el("review-history").parentElement.hidden = false;
    localStorage.removeItem(storageKey);
    controls();
    status("Result retained in Disposition history. Select the next document when ready.");
    void load();
  });
  el("review-history").parentElement.addEventListener("toggle", async event => {
    if (!event.target.open) return;
    try {
      const history = (await api("/api/vault/review/history")).data;
      el("review-history").textContent = JSON.stringify(history.map(item => item.report || item), null, 2);
    } catch (error) { el("review-history").textContent = error.message; }
  });
  el("review-refresh").addEventListener("click", () => void load());
  el("review-reassess").addEventListener("click", async () => {
    if (busy || reportLocked || !window.confirm("Reassess outstanding revisions and retain readable sources or quarantine empty and corrupt captures?")) return;
    busy = true; controls(true);
    status("Reassessing outstanding revisions…");
    try {
      const started = await api("/api/vault/review/resolve", {action:"reassess", title:"Outstanding record reassessment"});
      localStorage.setItem(storageKey, started.job_id);
      await follow(started.job_id);
    } catch (error) { status("Reassessment needs attention · " + error.message); }
    finally { busy = false; controls(false); }
  });
  el("review-back").addEventListener("click", () => {
    selected = null;
    el("review-detail").hidden = true;
    el("review-list").hidden = false;
    el("review-refresh").hidden = false;
    el("review-reassess").hidden = false;
    el("review-history").parentElement.hidden = false;
    controls();
  });
  window.addEventListener("ariadne:vault-refresh", () => void load());
  void load();
  void resumeLastOperation();
  return {
    suspend() { visible = false; releasePresentation(); },
    resume() { visible = true; }
  };
}
function setupVaultPageControls() {
  document.querySelector("#vault-dismiss-completion")?.addEventListener("click", () => {
    window.location.hash = "knowledge-vault";
  });
  document.querySelector("#vault-operation-link")?.addEventListener("click", event => {
    if (event.currentTarget.getAttribute("href") === "#vault-completion") {
      event.preventDefault();
      document.querySelector("#vault-completion")?.scrollIntoView({block:"start"});
    }
  });
  document.querySelector("#vault-stop-session")?.addEventListener("click", () => {
    closeVaultSession();
    window.location.assign("/plugins");
  });
  document.querySelector("#vault-gate-retry")?.addEventListener("click", () => startVaultSession("knowledge-vault"));
}

function setupVaultControls() {
  document.querySelectorAll("[data-vault-action]").forEach((button) => {
    const local = document.createElement("p");
    local.className = "vault-local-status";
    local.hidden = true;
    button.parentElement.append(local);
    button.addEventListener("click", () => runVaultAction(button));
  });
  document.querySelectorAll("[data-vault-control]").forEach((button) => button.addEventListener("click", () => controlVaultJob(button)));
}
// Filing uses the same saved configuration, session ownership and job API as Setup did.
(function () {
  if (!document.querySelector("#filing-assistant")) return;
  let cleanupConfig = {enabled: false}, cleanupSessionId = null, cleanupHeartbeat = null;
  let cleanupRun = null, cleanupRunPollTimer = null;
  const dirty = false;
  const htmlEscape = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
  async function configurationJson(url, options) {
    const response = await fetch(url, {cache:"no-store", ...options});
    const data = await response.json();
    if (!response.ok || data.ok === false) throw new Error(data.message || data.detail || `HTTP ${response.status}`);
    return data;
  }
function cleanupRunActive() {
  return ["starting", "running"].includes(cleanupRun?.state);
}

function compactCleanupPath(value) {
  const path = String(value ?? "");
  const parts = path.split(/[\\/]+/).filter(Boolean);
  return parts.length > 3 ? `...\\${parts.slice(-2).join("\\")}` : path;
}

function cleanupReportRecordMarkup(record) {
  const status = String(record?.status || "skipped").toLowerCase();
  const label = ({planned: "PLAN", moved: "MOVED", duplicate: "DUPLICATE", failed: "FAILED", skipped: "SKIPPED"})[status] || status.toUpperCase();
  const file = String(record?.file || record?.name || "Unnamed file");
  const source = String(record?.source || "");
  const destination = String(record?.destination || "");
  const reason = status === "duplicate" ? "Existing destination file left untouched." : String(record?.reason || "");
  return `<article class="cleanup-report-record status-${htmlEscape(status)}"><div class="cleanup-report-main"><span class="cleanup-report-status">${label}</span><strong class="cleanup-report-file" title="${htmlEscape(file)}">${htmlEscape(file)}</strong></div><div class="cleanup-report-route"><span title="${htmlEscape(source)}">${htmlEscape(compactCleanupPath(source))}</span><span aria-hidden="true">→</span><span title="${htmlEscape(destination)}">${htmlEscape(compactCleanupPath(destination))}</span></div>${reason ? `<p class="cleanup-report-reason">${htmlEscape(reason)}</p>` : ""}</article>`;
}

function cleanupFinishedMessage(payload) {
  const summary = payload.summary || {};
  const count = key => Number(summary[key] || 0).toLocaleString();
  if (payload.action === "preview") {
    return `Preview finished: ${count("planned")} planned, ${count("skipped_collisions")} other collisions would be skipped, ${count("failed")} failed.`;
  }
  return `Run finished: ${count("moved")} moved, ${count("skipped_collisions")} other collisions skipped, ${count("failed")} failed, ${count("unmatched_left_alone")} unmatched left in place.`;
}

function renderCleanupRun(payload = cleanupRun || {}) {
  cleanupRun = payload;
  const state = payload.state || "idle";
  const badge = document.querySelector("#cleanup-run-state");
  const status = document.querySelector("#cleanup-run-status");
  const outputWrap = document.querySelector("#cleanup-run-output-wrap");
  const output = document.querySelector("#cleanup-run-output");
  const summaryRoot = document.querySelector("#cleanup-run-summary");
  const reportWrap = document.querySelector("#cleanup-filing-report-wrap");
  const reportRoot = document.querySelector("#cleanup-filing-report");
  const reportCount = document.querySelector("#cleanup-filing-report-count");
  const summary = payload.summary || {};
  const requiresReview = Number(summary.skipped_collisions || 0) > 0 || Number(summary.failed || 0) > 0 || (payload.action === "apply" && Number(summary.unmatched_left_alone || 0) > 0);
  if (badge) {
    badge.textContent = state === "idle" ? "Idle" : state === "complete" ? (requiresReview ? "Finished · review results" : "Finished") : state;
    badge.className = `active-vault-badge ${state === "complete" ? (requiresReview ? "attention" : "active") : ["error", "cancelled"].includes(state) ? "attention" : ""}`;
  }
  if (status) {
    const actionName = payload.action === "apply" ? "organisation" : "preview";
    status.textContent = state === "complete" ? cleanupFinishedMessage(payload) : payload.message || (state === "starting" ? `Starting ${actionName}…` : state === "running" ? `Running ${actionName}…` : state === "idle" ? "Ready to run using the saved configuration." : `The ${actionName} failed.`);
    status.className = `field-status ${["error", "cancelled"].includes(state) || (state === "complete" && requiresReview) ? "attention" : state === "complete" ? "ready" : ""}`;
  }
  if (output) output.textContent = payload.output || "";
  if (outputWrap) {
    outputWrap.hidden = !payload.output;
    outputWrap.open = state === "error" && Boolean(payload.output);
  }
  if (summaryRoot) {
    const summary = payload.summary || {};
    const labels = [["planned", "Planned"], ["moved", "Moved"], ["skipped_collisions", "Skipped collisions"], ["failed", "Failed"], ["unmatched_left_alone", "Unmatched left alone"], ["sources_checked", "Sources checked"]];
    summaryRoot.innerHTML = labels.filter(([key]) => summary[key] !== undefined).map(([key, label]) => `<div><dt>${label}</dt><dd>${Number(summary[key]).toLocaleString()}</dd></div>`).join("");
    summaryRoot.hidden = !summaryRoot.children.length;
  }
  if (reportRoot && reportWrap) {
    const records = Array.isArray(payload.results) ? payload.results.filter(record => record && typeof record === "object") : [];
    reportRoot.innerHTML = records.map(cleanupReportRecordMarkup).join("");
    reportWrap.hidden = records.length === 0;
    if (reportCount) reportCount.textContent = records.length ? `${records.length.toLocaleString()} file decision${records.length === 1 ? "" : "s"}` : "";
  }
  updateCleanupRunControls();
}

function updateCleanupRunControls() {
  const preview = document.querySelector("#cleanup-preview-run");
  const apply = document.querySelector("#cleanup-apply-run");
  if (!preview && !apply) return;
  const blocked = dirty || cleanupRunActive() || cleanupConfig.enabled === false;
  if (preview) preview.disabled = blocked;
  if (apply) apply.disabled = blocked;
  const status = document.querySelector("#cleanup-run-status");
  if (status && !cleanupRunActive()) status.textContent = dirty ? "Save configuration before running." : (cleanupRun?.state === "idle" || !cleanupRun ? "Ready to run using the saved configuration." : status.textContent);
}

async function ensureCleanupSession() {
  if (cleanupSessionId) return cleanupSessionId;
  const session = await configurationJson("/api/session/start", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({})});
  cleanupSessionId = session.session_id;
  const seconds = Math.max(3, Number(session.heartbeat_seconds || 5));
  cleanupHeartbeat = setInterval(async () => {
    if (!cleanupSessionId) return;
    try {
      await configurationJson("/api/session/heartbeat", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({session_id: cleanupSessionId})});
    } catch (error) {
      cleanupSessionId = null;
      if (cleanupHeartbeat) clearInterval(cleanupHeartbeat);
      cleanupHeartbeat = null;
      if (cleanupRunActive()) renderCleanupRun({...(cleanupRun || {}), state: "error", message: "The Ariadne session expired while the operation was running."});
    }
  }, seconds * 1000);
  return cleanupSessionId;
}

async function pollCleanupRun(jobId) {
  while (cleanupRunActive()) {
    const payload = await configurationJson(`/api/vault/jobs/${encodeURIComponent(jobId)}?session_id=${encodeURIComponent(cleanupSessionId)}`);
    renderCleanupRun(payload);
    if (!["starting", "running"].includes(payload.state)) {
      releaseCleanupSession();
      return payload;
    }
    await new Promise(resolve => { cleanupRunPollTimer = setTimeout(resolve, 700); });
  }
  return cleanupRun;
}

async function launchCleanupAction(action, confirmed = false) {
  if (dirty || cleanupRunActive() || cleanupConfig.enabled === false) return;
  renderCleanupRun({state: "starting", action, message: action === "preview" ? "Starting preview…" : "Starting organisation…"});
  try {
    const sessionId = await ensureCleanupSession();
    const started = await configurationJson("/api/plugins/cleanup/run", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({session_id: sessionId, action, trigger: "manual", confirm: confirmed})});
    renderCleanupRun({state: "running", action, job_id: started.job_id, message: action === "preview" ? "Previewing Cleanup organisation…" : "Organising Downloads…"});
    await pollCleanupRun(started.job_id);
  } catch (error) {
    renderCleanupRun({state: "error", action, message: error.message, output: error.payload?.output || ""});

  }
}

async function confirmCleanupApply() {
  if (dirty || cleanupRunActive()) return;

  if (cleanupConfig.confirmation_required !== false) {
    const approved = window.confirm("Run Filing Assistant? Apply will move matching files using the saved configuration. Existing destination files will be skipped; nothing will be overwritten.");
    if (!approved) return;
  }
  launchCleanupAction("apply", true);
}


  function releaseCleanupSession() {
    if (cleanupRunActive()) return;
    if (cleanupRunPollTimer) clearTimeout(cleanupRunPollTimer);
    if (cleanupHeartbeat) clearInterval(cleanupHeartbeat);
    if (!cleanupSessionId) return;
    try { navigator.sendBeacon("/api/session/close", new Blob([JSON.stringify({session_id: cleanupSessionId})], {type:"application/json"})); } catch (_) {}
    cleanupSessionId = null;
  }
  window.addEventListener("pagehide", releaseCleanupSession);
  document.querySelector("#cleanup-preview-run").addEventListener("click", () => launchCleanupAction("preview"));
  document.querySelector("#cleanup-apply-run").addEventListener("click", confirmCleanupApply);
  async function loadFilingConfig() {
    if (cleanupRunActive()) return;
    try {
      const data = await configurationJson("/api/plugins/cleanup");
      if (!data.plugin?.configuration?.valid) throw new Error(data.plugin?.configuration?.error || "Filing configuration unavailable.");
      cleanupConfig = data.plugin.configuration.config;
      renderCleanupRun({state:"idle", message: cleanupConfig.enabled === false ? "Filing Assistant is disabled in Setup." : "Ready to run using the saved configuration."});
      if (cleanupConfig.enabled === false) document.querySelector("#cleanup-run-status").textContent = "Filing Assistant is disabled in Setup.";
    } catch (error) {
      document.querySelector("#cleanup-run-status").textContent = error.message;
    }
  }
  const put = (id, value) => { document.getElementById(id).textContent = value ?? "—"; };
  function renderEvidence(snapshot) {
    const counts = snapshot?.vault_counts;
    if (!counts) return false;
    if (counts.snapshot_state && counts.snapshot_state !== "ready") {
      put("vault-evidence-status", "Refreshing index statistics · showing the last available evidence.");
      if (!counts.embedding_updated_at) return false;
    }
    put("vault-source-note", `${counts.root || snapshot.vault_root || "Unknown"} · ${counts.source || snapshot.vault_root_source || "configured"}`);
    put("vault-active-badge", counts.available ? "ACTIVE SOURCE" : "CHECK PATH");
    document.getElementById("vault-active-badge").className = "active-vault-badge " + (counts.available ? "active" : "attention");
    for (const [id, key] of [["catalogue-count","catalogue_records"],["embedding-documents","embedding_documents"],["embedding-chunks","embedding_chunks"]])
      put(id, counts[key] == null ? "Unavailable" : Number(counts[key]).toLocaleString());
    const time = counts.embedding_updated_at;
    const date = typeof time === "number" && time > 1000000000 ? new Date(time * 1000) : new Date(time);
    put("last-ingest", !time ? "Not recorded" : Number.isNaN(date.getTime()) ? String(time) : date.toLocaleString());
    if (!counts.snapshot_state || counts.snapshot_state === "ready")
      put("vault-evidence-status", `Runtime snapshot · ${new Date(snapshot.timestamp).toLocaleTimeString()}`);
    return true;
  }
  async function refreshEvidence() {
    const button = document.querySelector("#vault-evidence-refresh");
    const runtime = window.ariadneRuntime;
    if (!runtime) { put("vault-evidence-status", "Runtime status unavailable."); return; }
    renderEvidence(runtime.snapshot);
    button.disabled = true;
    try { renderEvidence(await runtime.refresh()); }
    catch (error) { put("vault-evidence-status", `Refresh failed · ${error.message}. Previous evidence retained.`); }
    finally { button.disabled = false; }
  }
  document.querySelector("#vault-evidence-refresh").addEventListener("click", refreshEvidence);
  window.addEventListener("ariadne:runtime", event => renderEvidence(event.detail));
  window.addEventListener("ariadne:vault-results", refreshEvidence);
  window.addEventListener("ariadne:vault-refresh", refreshEvidence);
  void loadFilingConfig();
  void refreshEvidence();
})();

  const reviewPresentation = setupReviewQueue();
  window.addEventListener("hashchange", showVaultView);
  showVaultView();
  setupVaultControls();
  setupVaultPageControls();
  void startVaultSession("knowledge-vault");
  return {
    keepAlive: () => true,
    resume() { reviewPresentation.resume(); window.dispatchEvent(new CustomEvent("ariadne:vault-refresh")); },
    suspend() { reviewPresentation.suspend(); }
  };
});
