const purpose = {
  C: "Windows and applications",
  D: "Durable data and repositories",
  E: "Video editing",
  F: "AI models and Linux workspace",
  G: "Linux scratch drive plus small games",
};

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
}

function renderDrives(drives) {
  const root = document.querySelector("#drives");
  root.innerHTML = drives.map((d) => {
    const used = d.used_percent ?? 0;
    return `<div class="drive"><div class="drive-line"><div><span class="drive-name">${esc(d.letter)}:</span><span class="drive-purpose">${esc(purpose[d.letter] || "Storage")}</span></div><span class="drive-size">${d.free_gb ?? "—"} GB free · ${used}% used</span></div><div class="bar"><span style="width:${Math.min(100, used)}%"></span></div></div>`;
  }).join("");
}

const RESOURCE_PREFS_KEY = "ariadne.resource-layout.v1";
let resourcePreferences = loadResourcePreferences();

function loadResourcePreferences() {
  const fallback = {orders: {wsl: []}, labels: {wsl: {}}};
  try {
    const saved = JSON.parse(localStorage.getItem(RESOURCE_PREFS_KEY) || "null");
    return {
      orders: {...fallback.orders, ...(saved?.orders || {})},
      labels: {...fallback.labels, ...(saved?.labels || {})},
    };
  } catch (error) {
    return fallback;
  }
}

function saveResourcePreferences() {
  try {
    localStorage.setItem(RESOURCE_PREFS_KEY, JSON.stringify(resourcePreferences));
  } catch (error) {
    // Browser storage is optional; live telemetry must continue if it is unavailable.
  }
}

function resourceKey(kind, item) {
  return String(item.name || "resource");
}

function resourceLabel(kind, item) {
  const key = resourceKey(kind, item);
  return resourcePreferences.labels[kind]?.[key] || item.name || key;
}

function orderedResources(kind, items) {
  const order = resourcePreferences.orders[kind] || [];
  const rank = new Map(order.map((key, index) => [key, index]));
  return items.map((item, index) => ({item, index, key: resourceKey(kind, item)})).sort((a, b) => {
    const aRank = rank.has(a.key) ? rank.get(a.key) : order.length + a.index;
    const bRank = rank.has(b.key) ? rank.get(b.key) : order.length + b.index;
    return aRank - bRank;
  }).map((entry) => entry.item);
}

function saveResourceOrder(kind, root) {
  resourcePreferences.orders[kind] = [...root.querySelectorAll("[data-resource-key]")].map((card) => card.dataset.resourceKey);
  saveResourcePreferences();
}

function bindResourceInteractions(kind, root, items) {
  root.querySelectorAll(".resource-card").forEach((card) => {
    card.addEventListener("dragstart", (event) => {
      root.dataset.dragging = "true";
      card.classList.add("dragging");
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", card.dataset.resourceKey);
    });
    card.addEventListener("dragend", () => {
      card.classList.remove("dragging");
      root.dataset.dragging = "false";
      saveResourceOrder(kind, root);
    });
    card.addEventListener("dragover", (event) => {
      event.preventDefault();
      const dragging = root.querySelector(".resource-card.dragging");
      if (!dragging || dragging === card) return;
      const before = event.clientY < card.getBoundingClientRect().top + card.offsetHeight / 2;
      root.insertBefore(dragging, before ? card : card.nextSibling);
    });
    card.querySelector("[data-resource-rename]")?.addEventListener("click", () => {
      const key = card.dataset.resourceKey;
      const item = items.find((entry) => resourceKey(kind, entry) === key);
      if (!item) return;
      const current = resourceLabel(kind, item);
      const next = window.prompt("Dashboard name", current);
      if (next === null) return;
      const label = next.trim();
      resourcePreferences.labels[kind] ||= {};
      if (label) resourcePreferences.labels[kind][key] = label;
      else delete resourcePreferences.labels[kind][key];
      saveResourcePreferences();
      renderResourceCards(kind, items, root);
    });
    card.querySelector("[data-resource-action]")?.addEventListener("click", async (event) => {
      event.stopPropagation();
      const button = event.currentTarget;
      const action = button.dataset.resourceAction;
      const name = button.dataset.resourceName;
      button.disabled = true;
      button.textContent = action === "start" ? "Starting..." : "Stopping...";
      try {
        await postJson(`/api/wsl/${action}`, {name});
        await refresh();
      } catch (error) {
        button.disabled = false;
        button.textContent = action === "start" ? "Start" : "Stop";
        window.alert(error.message);
      }
    });
  });
}

function renderResourceCards(kind, items, root) {
  if (root.dataset.dragging === "true") return;
  const ordered = orderedResources(kind, items);
  const icon = "◉";
  root.innerHTML = ordered.map((item) => {
    const key = resourceKey(kind, item);
    const meta = item.detail || `WSL ${item.version || ""}`;
    const state = String(item.state || item.status || "").toLowerCase();
    const action = kind === "wsl" ? (state === "running" ? "stop" : state === "stopped" ? "start" : "") : "";
    const actionLabel = state === "starting" ? "Starting..." : action === "stop" ? "Stop" : "Start";
    const actionMarkup = kind === "wsl"
      ? (action ? `<button type="button" class="resource-action" data-resource-action="${action}" data-resource-name="${esc(item.name)}"${state === "starting" ? " disabled" : ""}>${actionLabel}</button>` : "")
      : "";
    return `<article class="resource-card" draggable="true" data-resource-key="${esc(key)}"><span class="resource-drag" title="Drag to sort" aria-hidden="true">⋮⋮</span><span class="state-icon">${icon}</span><span class="state-copy"><span class="state-name">${esc(resourceLabel(kind, item))}</span><span class="state-meta">${esc(meta)}</span></span>${actionMarkup}<button type="button" class="resource-rename" data-resource-rename="${esc(key)}">Rename</button><span class="state-pill">${esc(item.state || item.status || "Unknown")}</span></article>`;
  }).join("");
  bindResourceInteractions(kind, root, items);
}

function renderWsl(distributions) {
  const root = document.querySelector("#wsl-list");
  if (!distributions.length) {
    root.innerHTML = `<div class="state-empty">No WSL distributions reported.</div>`;
    return;
  }
  renderResourceCards("wsl", distributions, root);
}

function renderNativeServices(services) {
  const root = document.querySelector("#native-runtime-list");
  if (!services.length) {
    root.innerHTML = `<div class="state-empty">No Ariadne local services reported.</div>`;
    return;
  }
  root.innerHTML = services.map((service) => {
    const state = String(service.state || "Error");
    const normalized = state.toLowerCase();
    const action = service.action || (state === "Running" ? "stop" : "start");
    const actionLabel = state === "Starting" || state === "Stopping" ? `${state}...` : service.action_label || (action === "start" ? "Start" : "Stop");
    const optional = service.optional ? " · optional" : "";
    return `<article class="resource-card" data-local-service="${esc(service.id)}"><span class="state-icon">◉</span><span class="state-copy"><span class="state-name">${esc(service.label)}</span><span class="state-meta">${esc(service.detail || "")}${optional}</span></span><button type="button" class="resource-action" data-local-service-action="${action}" data-local-service-id="${esc(service.id)}"${normalized === "starting" || normalized === "stopping" ? " disabled" : ""}>${actionLabel}</button><span class="state-pill ${normalized}">${esc(state)}</span></article>`;
  }).join("");
  root.querySelectorAll("[data-local-service-action]").forEach((button) => button.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const actionName = button.dataset.localServiceAction;
    const serviceId = button.dataset.localServiceId;
    button.disabled = true;
    button.textContent = actionName === "start" ? "Starting..." : "Stopping...";
    try {
      await postJson("/api/local-services/action", {service: serviceId, action: actionName});
      await refresh();
    } catch (error) {
      window.alert(error.message);
      await refresh();
    }
  }));
}

function setupResourceControls() {
  document.querySelectorAll("[data-reset-resources]").forEach((button) => button.addEventListener("click", () => {
    const kind = button.dataset.resetResources;
    resourcePreferences.orders[kind] = [];
    resourcePreferences.labels[kind] = {};
    saveResourcePreferences();
    refresh();
  }));
}

function renderGauge(prefix, metric, fallbackName = "") {
  const gauge = document.querySelector(`#${prefix}-gauge`);
  const used = document.querySelector(`#${prefix}-used`);
  const bar = document.querySelector(`#${prefix}-bar`);
  const free = document.querySelector(`#${prefix}-free`);
  const percent = document.querySelector(`#${prefix}-percent`);
  const label = gauge.querySelector(".label");

  gauge.classList.remove("nominal", "warning", "critical", "unavailable");
  if (!metric || !metric.available) {
    gauge.classList.add("unavailable");
    used.textContent = "Unavailable";
    bar.style.width = "0%";
    free.textContent = metric?.detail || fallbackName || "Telemetry unavailable";
    percent.textContent = "—";
    return;
  }

  gauge.classList.add(metric.state || "nominal");
  if (prefix === "gpu" && metric.name) label.title = metric.name;
  used.textContent = `${metric.used_gb} / ${metric.total_gb} GB used`;
  free.textContent = `${metric.free_gb} GB free`;
  percent.textContent = `${metric.used_percent}%`;
  bar.style.width = `${Math.min(100, Math.max(0, metric.used_percent))}%`;
}
function renderModelMemory(memory) {
  const detail = document.querySelector("#gpu-model-memory");
  if (!detail) return;
  if (!memory?.available) {
    detail.textContent = "Model VRAM: unavailable";
    detail.title = memory?.detail || "Ollama residency unavailable";
    return;
  }
  const loaded = Array.isArray(memory.loaded) ? memory.loaded : [];
  detail.textContent = `Model VRAM: ${memory.loaded_vram_gb ?? "—"} GB`;
  detail.title = loaded.length ? loaded.map(item => `${item.name} · ${(Number(item.size_vram || 0) / 1024**3).toFixed(1)} GB`).join("\n") + "\nOllama-reported model allocation; total VRAM above includes runtime and other applications." : "No Ollama models resident.";
}
function renderHostCapabilities(services) {
  for (const [name, service] of Object.entries(services || {})) {
    const root = document.getElementById(name + "-status");
    if (!root) continue;
    root.classList.remove("online", "starting", "offline", "degraded", "critical", "unknown");
    const state = service?.state || (service?.available ? "online" : "offline");
    root.classList.add(state);
    const label = state === "online" ? "Online" : state === "starting" ? "Starting" : state === "unknown" ? "Unknown" : "Offline";
    root.textContent = label;
    root.title = service?.detail || "";
  }
}
function renderPluginSummary(registry) {
  const root = document.querySelector("#plugin-summary");
  if (!root) return;
  const plugins = Array.isArray(registry?.plugins) ? registry.plugins : [];
  if (!plugins.length) {
    root.innerHTML = `<div class="state-empty">No optional capabilities installed.</div>`;
    return;
  }
  root.innerHTML = plugins.slice(0, 5).map((plugin) => {
    const state = plugin.status === "healthy" && plugin.enabled !== false ? "Healthy" : plugin.status === "invalid" ? "Unavailable" : "Disabled";
    const capabilities = (plugin.capabilities || []).slice(0, 2).join(" · ") || "No capability identifiers";
    const href = plugin.plugin_id === "cleanup" ? "/configuration?plugin=cleanup&focus=workflow" : "/plugins";
    return `<a class="plugin-summary-row" href="${href}"><span class="plugin-summary-icon">◇</span><span class="state-copy"><span class="state-name">${esc(plugin.name || plugin.plugin_id || "Unavailable plugin")}</span><span class="state-meta">${esc(capabilities)} · v${esc(plugin.version || "—")}</span></span><span class="state-pill ${state.toLowerCase()}">${esc(state)}</span></a>`;
  }).join("");
  if (plugins.length > 5) root.insertAdjacentHTML("beforeend", `<a class="plugin-summary-more" href="/plugins">+ ${plugins.length - 5} more in Plugins</a>`);
}
function render(data) {
  const online = data.service === "online";
  const rustHost = data.rust_host || {};
  const hostOnline = rustHost.state === "online";
  const serviceState = online && hostOnline ? "Online" : online ? "Core online · Rust host unavailable" : "Unavailable";
  const servicePill = document.querySelector("#service-pill");
  document.querySelector("#service-state").textContent = serviceState;
  if (servicePill) {
    servicePill.textContent = online && hostOnline ? "Online" : online ? "Host offline" : "Offline";
    servicePill.classList.toggle("online", online && hostOnline);
    servicePill.classList.toggle("warning", online && !hostOnline);
  }
  const serviceDetail = document.querySelector("#service-detail");
  if (serviceDetail) serviceDetail.textContent = rustHost.detail || "Ariadne Rust host · localhost";
  const deployment = data.deployment || {};
  const dungeonButton = document.querySelector("#launch-dungeon");
  const dungeonStatus = document.querySelector("#dungeon-status");
  const gpuOwner = data.gpu_owner || {};
  if (dungeonButton && dungeonStatus && gpuOwner.current_gpu_owner === "DUNGEON") {
    dungeonButton.disabled = true;
    dungeonStatus.className = "launch-status local";
    dungeonStatus.textContent = "Running";
    dungeonStatus.title = gpuOwner.detail || "Ariadne is currently running Dungeon.";
    if (dungeonButton.dataset.launchUrl && dungeonButton.dataset.redirected !== "true") {
      dungeonButton.dataset.redirected = "true";
      window.location.assign(dungeonButton.dataset.launchUrl);
    }
  } else if (dungeonButton && dungeonStatus && !dungeonButton.disabled) {
    dungeonStatus.className = "launch-status local";
    dungeonStatus.textContent = "Ready";
    dungeonStatus.title = "";
  } else if (dungeonButton && dungeonStatus && gpuOwner.current_gpu_owner !== "DUNGEON" &&
             gpuOwner.transition_state === "IDLE" && gpuOwner.delegation_state === "ARIADNE_ACTIVE") {
    dungeonButton.disabled = false;
    dungeonButton.dataset.launchUrl = "";
    dungeonButton.dataset.redirected = "false";
    dungeonStatus.className = "launch-status local";
    dungeonStatus.textContent = "Ready";
    dungeonStatus.title = gpuOwner.detail || "Ariadne is active.";
  }
  document.querySelector("#profile").textContent = deployment.display || data.profile || "RUN · HERA";
  const profileDetail = document.querySelector(".top-profile .small");
  if (profileDetail) profileDetail.textContent = data.profile_detail || "RUN · HERA · production news";
  syncProfileSelection(deployment.mode || data.profile || "RUN");
  const transition = document.querySelector("#profile-transition-status");
  if (transition) {
    const transitionState = deployment.transition_state || "ready";
    const transitionDetail = deployment.transition_detail || "";
    transition.textContent = transitionState === "ready"
      ? (deployment.display || "RUN · HERA")
      : transitionState === "starting"
        ? transitionDetail.toUpperCase() || "SWITCHING PROFILE"
        : `${transitionState.toUpperCase()}: ${transitionDetail || "PROFILE SWITCH NEEDS ATTENTION"}`;
    transition.title = deployment.transition_detail || "";
    transition.classList.toggle("starting", transitionState === "starting");
    transition.classList.toggle("error", transitionState === "error");
    transition.classList.toggle("ready", transitionState === "ready");
  }
  const heroCopy = document.querySelector("#hero-copy");
  if (heroCopy) {
    const transitionState = deployment.transition_state || "ready";
    heroCopy.textContent = transitionState === "starting"
      ? `${deployment.transition_detail || "Profile transition in progress."} Current profile remains ${deployment.display || data.profile || "RUN · HERA"} until verification completes.`
      : transitionState === "error"
        ? `${deployment.transition_detail || "Profile transition failed."} Current profile remains ${deployment.display || data.profile || "RUN · HERA"}.`
        : hostOnline
          ? "Ariadne is ready. The current profile and local host state are verified."
          : "Ariadne Core is online, but the Rust host is not accepting avatar events.";
  }
  renderInteractiveAI(data.interactive_ai || {});
  renderGauge("memory", data.memory);
  renderGauge("gpu", data.gpu, "GPU not detected");
  renderModelMemory(data.model_memory);
  renderHostCapabilities(data.host_capabilities);
  renderPluginSummary(data.plugins);
  const distributions = data.wsl || [];
  const wslState = String(distributions[0]?.state || "").toLowerCase();
  document.querySelector("#wsl-pill").textContent = wslState === "checking" ? "Checking" : wslState === "unavailable" ? "Unavailable" : distributions.length ? "Detected" : "Quiet";
  renderWsl(distributions);
  const nativeRuntime = data.native_runtime || {};
  const nativeReady = String(nativeRuntime.state || "unknown").toLowerCase() === "ready";
  document.querySelector("#native-runtime-metric").textContent = nativeReady ? "Operational" : "Checking";
  document.querySelector("#native-runtime-pill").textContent = nativeReady ? "Native" : "Checking";
  renderNativeServices(data.local_services || []);
  renderDrives(data.drives || []);
  document.querySelector("#last-update").textContent = data.telemetry_stale ? "Telemetry is stale · refreshing…" : `Updated ${new Date(data.timestamp).toLocaleTimeString()}`;
}

let vaultSessionId = null;
let vaultHeartbeat = null;
let vaultHeartbeatInFlight = false;
let vaultJobLastOutput = null;
let vaultJobLastOutputAt = 0;
let vaultActiveJobId = null;
let vaultActiveJobAction = null;
let vaultIngestionModel = null;
let vaultSessionTransition = 0;

function isVaultWorkspaceLocation() {
  return window.location.pathname === "/knowledge-vault";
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
  document.documentElement.classList.add("vault-gate-pending");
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
  document.documentElement.classList.add("vault-gate-pending");
}

function setVaultGateReady() {
  document.documentElement.classList.remove("vault-gate-pending");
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
  const monitor = document.querySelector("#vault-job-monitor");
  const title = document.querySelector("#vault-job-title");
  const state = document.querySelector("#vault-job-state");
  const output = document.querySelector("#vault-job-output");
  if (!monitor || !title || !state || !output) return;
  monitor.hidden = false;
  if (job.job_id) vaultActiveJobId = job.job_id;
  if (job.action) vaultActiveJobAction = job.action;
  const active = ["running", "paused", "pausing", "stopping", "releasing", "starting"].includes(job.state);
  const navigation = document.querySelector("#vault-active-navigation");
  if (navigation) navigation.hidden = !active;
  const completion = document.querySelector("#vault-completion");
  const completed = job.action === "ingest" && job.state === "complete" && Boolean(job.result);
  if (completion) completion.hidden = !completed;
  const resultsLink = document.querySelector("#vault-results-link");
  if (resultsLink) resultsLink.hidden = !completed;
  if (completed && job.job_id && window.ariadneLastVaultResult !== job.job_id) {
    window.ariadneLastVaultResult = job.job_id;
    window.dispatchEvent(new CustomEvent("ariadne:vault-results"));
  }
  if (completed && completion) {
    const r = job.result;
    const e = r.embedding_update || {};
    document.querySelector("#vault-completion-summary").textContent =
      `${r.total_records} processed · ${r.accepted} accepted · ${r.manual_review} manual review · ${r.retryable_processing_failure} processing failures · ${r.rejected_content} rejected`;
    document.querySelector("#vault-completion-details").textContent = [
      `Embedding verification: ${e.model} · ${e.dimensions} dimensions · ${e.chunks} chunks · ${e.failure_count} failures`,
      "Manual review:", ...(r.manual_review_items || []).map(item => `${item.source} — ${item.reason || "Review required"}`),
      ...((r.manual_review_items || []).length ? [] : ["None"]),
      "Currently queued in Inbox:", ...(r.currently_queued || []).map(name => name),
      ...((r.currently_queued || []).length ? [] : ["None"])
    ].join("\n");
  }
  const controls = document.querySelector("#vault-job-controls");
  if (controls) {
    controls.hidden = !job.controllable || ["complete", "error", "cancelled"].includes(job.state);
    const paused = job.state === "paused";
    const stopped = ["stopped", "interrupted"].includes(job.state);
    controls.querySelector('[data-vault-control="pause"]').disabled = !["running"].includes(job.state);
    controls.querySelector('[data-vault-control="resume"]').disabled = !(paused || stopped);
    controls.querySelector('[data-vault-control="stop"]').disabled = !["running", "paused", "pausing"].includes(job.state);
    const note = document.querySelector("#vault-job-control-note");
    note.textContent = job.state === "pausing" || job.state === "stopping"
      ? "Waiting for the current model call to save its segment…"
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
  output.hidden = completed;
  output.textContent = visibleProgress || "Waiting for worker output…";
  output.scrollTop = output.scrollHeight;
}

function renderVaultJobStatusError(action, error) {
  const message = error?.message || "Ariadne could not read the job status.";
  const output = document.querySelector("#vault-job-output");
  const previousOutput = output?.textContent?.trim();
  const detail = `Job status unavailable: ${message}. The operation may still be running; check its saved run report before starting it again.`;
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
  const preparingIngestion = action === "ingest";
  status.textContent = preparingIngestion
    ? `GPU preparation: checking for competing Ariadne work, clearing idle models, then loading ${vaultIngestionModel || "the configured ingestion model"}. The file batch has not started yet.`
    : `Starting ${button.closest(".vault-card").querySelector("h3").textContent}…`;
  renderVaultJob({action, state: "starting", stage: preparingIngestion ? "GPU preparing" : "starting", message: status.textContent,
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
    else renderVaultJob({action, state: "error", stage: "GPU preparation failed", message: error.message, output: error.message});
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
      status.className = finished.state === "error" ? "vault-status error" : "vault-status";
      status.textContent = finished.message;
      setVaultControlsDisabled(!vaultSessionId);
    }
  } catch (error) {
    status.className = "vault-status error";
    status.textContent = error.message;
    button.disabled = false;
  }
}

function renderInteractiveAI(runtime) {
  const setState = (selector, value) => {
    const root = document.querySelector(selector);
    if (!root) return;
    const state = value?.state || "offline";
    const lifecycle = value?.lifecycle_state;
    root.textContent = lifecycle === "READY" ? "Ready" : lifecycle === "BUSY" ? "Busy" : lifecycle === "STOPPING" ? "Stopping" : lifecycle === "ERROR" || state === "error" ? "Error" : state === "online" ? "Online" : state === "starting" ? "Starting" : state === "standby" ? "Standby" : "Offline";
    root.classList.toggle("online", state === "online" && lifecycle !== "BUSY");
    root.classList.toggle("starting", state === "starting");
    root.classList.toggle("error", state === "error");
  };
  setState("#ubuntu-profile-state", runtime.ubuntu);
  setState("#wan2gp-profile-state", runtime.wan2gp);
  const detail = document.querySelector("#wan2gp-profile-detail");
  if (detail && runtime.wan2gp?.detail) detail.textContent = runtime.wan2gp.detail;
  const ownership = document.querySelector("#gpu-ownership");
  if (ownership) {
    const gpu = runtime.gpu || {};
    ownership.textContent = `GPU ownership: ${gpu.current_gpu_owner || "NONE"}${gpu.transition_state && gpu.transition_state !== "IDLE" ? ` · ${gpu.transition_state}` : ""}`;
  }
  const progress = document.querySelector("#wan2gp-progress");
  if (progress) progress.textContent = runtime.gpu?.transition_state !== "IDLE" ? runtime.gpu?.detail || "Transitioning GPU workload…" : runtime.wan2gp?.detail || "";
  const processor = document.querySelector("#wan2gp-launch-button");
  const openProcessor = document.querySelector("#wan2gp-open-button");
  if (processor) {
    const state = runtime.wan2gp?.state || "offline";
    const stopping = runtime.wan2gp?.lifecycle_state === "STOPPING" || runtime.gpu?.transition_state === "STOPPING_RENDERER";
    processor.textContent = stopping ? "Stopping..." : state === "online" ? "Stop video processor" : state === "starting" ? "Starting..." : "Start video processor";
    processor.disabled = state === "starting" || stopping;
    processor.dataset.action = state === "online" ? "stop" : "start";
  }
  if (openProcessor) {
    const online = runtime.wan2gp?.state === "online";
    if (runtime.wan2gp?.url) openProcessor.href = runtime.wan2gp.url;
    openProcessor.hidden = !online;
    openProcessor.setAttribute("aria-disabled", String(!online));
    openProcessor.tabIndex = online ? 0 : -1;
  }  const button = document.querySelector("#ubuntu-session-button");
  if (button) button.textContent = runtime.ubuntu?.state === "online" ? "Stop Ubuntu session" : "Start Ubuntu session";
}

async function waitForWan2GP() {
  for (let attempt = 0; attempt < 195; attempt += 1) {
    const response = await fetch("/api/status", {cache: "no-store"});
    const status = await response.json();
    const runtime = status.interactive_ai || {};
    renderInteractiveAI(runtime);
    if (runtime.wan2gp?.state === "online") return runtime.wan2gp;
    if (runtime.wan2gp?.state === "error") throw new Error(runtime.wan2gp.detail || "Linux video renderer stopped during startup.");
    await new Promise((resolve) => window.setTimeout(resolve, 1000));
  }
  throw new Error("Linux video renderer did not become ready before the Ariadne startup deadline. Check the lifecycle status and runtime log.");
}

async function launchWan2GP(action) {
  const button = document.querySelector("#wan2gp-launch-button");
  let rendererWindow = null;
  if (action === "start") {
    rendererWindow = window.open("about:blank", "_blank");
    if (rendererWindow) {
      const landing = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Ariadne · Image-to-Video</title>",
        "<style>*{box-sizing:border-box}html,body{margin:0;min-height:100%;font-family:system-ui,Segoe UI,sans-serif;color:#edf2f2}body{min-height:100vh;background:linear-gradient(135deg,rgba(4,12,24,.96),rgba(9,25,39,.86)),url(https://ariadne.dia.net.au/ariadne-network-backdrop.png) center/cover fixed;display:grid;place-items:center;padding:28px}.frame{width:min(860px,100%);background:rgba(9,20,35,.86);border:1px solid rgba(113,157,204,.42);border-radius:22px;box-shadow:0 24px 80px #0008;overflow:hidden}.top{display:flex;align-items:center;gap:16px;padding:24px 28px;border-bottom:1px solid rgba(113,157,204,.24)}.mark{width:44px;height:44px;display:grid;place-items:center;border:2px solid #63d6db;border-radius:12px;color:#63d6db;font-size:25px}.eyebrow{color:#63d6db;letter-spacing:.16em;font-size:11px;font-weight:800}.top h1{margin:5px 0 0;font-size:27px}.pill{margin-left:auto;padding:7px 11px;border-radius:99px;background:#1d564f;color:#9ae3aa;font-size:11px;font-weight:800;letter-spacing:.08em}.hero{display:flex;align-items:center;gap:28px;padding:48px 52px}.orb{width:92px;height:92px;flex:none;border:2px solid #29485f;border-top-color:#d8a86e;border-right-color:#63d6db;border-radius:50%;animation:spin 1.4s linear infinite;position:relative}.orb:after{content:'';position:absolute;inset:17px;border-radius:50%;background:radial-gradient(circle,#63d6db,#19344a 70%,transparent 71%);opacity:.8}.hero h2{margin:0 0 10px;font-size:25px}.hero p{margin:0;color:#afc3d3;line-height:1.6;max-width:580px}.progress{height:8px;margin-top:24px;border-radius:99px;background:#142636;overflow:hidden}.progress span{display:block;width:42%;height:100%;border-radius:inherit;background:linear-gradient(90deg,#d8a86e,#63d6db,#d8a86e);background-size:220% 100%;animation:load 2s ease-in-out infinite}.hint{display:block;margin-top:12px;color:#829bad;font-size:12px}.foot{padding:16px 28px;border-top:1px solid rgba(113,157,204,.24);color:#829bad;font-size:12px}@keyframes spin{to{transform:rotate(360deg)}}@keyframes load{0%{transform:translateX(-110%);background-position:0 0}100%{transform:translateX(250%);background-position:220% 0}}@media(max-width:620px){.hero{padding:35px 25px;flex-direction:column;align-items:flex-start}.top{padding:20px}.pill{display:none}}</style></head>",
        "<body><main class='frame'><header class='top'><span class='mark'>◇</span><div><div class='eyebrow'>ARIADNE · INTERACTIVE AI</div><h1>Image-to-Video</h1></div><span class='pill'>STARTING</span></header><section class='hero'><div class='orb'></div><div><h2>Preparing the Linux GPU workspace</h2><p>The video processor is starting and preparing the Ubuntu environment. The first clip may take longer while Wan2.2 loads into memory.</p><div class='progress'><span></span></div><small class='hint'>Waiting for the renderer to become ready…</small></div></section><footer class='foot'>Ariadne · Local processing · No data leaves this computer</footer></main></body></html>"
      ].join("");
      rendererWindow.document.open();
      rendererWindow.document.write(landing);
      rendererWindow.document.close();
    }
  }
  if (button) { button.disabled = true; button.textContent = action === "stop" ? "Stopping..." : "Starting..."; }
  try {
    const endpoint = action === "stop" ? "/api/wan2gp/stop" : "/api/wan2gp/start";
    await postJson(endpoint, {});
    if (action === "start") {
      const renderer = await waitForWan2GP();
      const rendererUrl = "https://ariadne.dia.net.au/workspaces/video/";
      if (rendererWindow && !rendererWindow.closed) {
        rendererWindow.location.href = rendererUrl;
      } else {
        window.location.href = rendererUrl;
      }
    }
    await refresh();
  } catch (error) {
    if (rendererWindow && !rendererWindow.closed) rendererWindow.close();
    if (button) { button.disabled = false; button.textContent = "Retry video processor"; }
    const progress = document.querySelector("#wan2gp-progress");
    if (progress) progress.textContent = error.message || "The renderer transition needs attention.";
    await refresh();
  }
}
async function activateProfile(profile) {
  const status = document.querySelector("#profile-transition-status");
  document.querySelectorAll(".profile-option").forEach((button) => { button.disabled = true; });
  if (status) status.textContent = profile === "DEV" ? "SWITCHING TO DEV · LOCAL · STARTING" : "SWITCHING TO RUN · HERA · VERIFYING";
  try {
    const result = await postJson("/api/profile", {profile});
    setProfileMode(result.mode || profile);
    renderInteractiveAI(result.interactive_ai || {});
    if (status) status.textContent = result.message || (result.mode === "DEV" ? "DEV · LOCAL" : "RUN · HERA");
    await refresh();
  } catch (error) {
    if (status) status.textContent = error.message || "The Ariadne profile transition needs attention.";
    await refresh();
  } finally {
    document.querySelectorAll(".profile-option").forEach((button) => { button.disabled = false; });
  }
}

async function activateGamingProfile(button) {
  document.querySelectorAll(".profile-option").forEach((item) => { item.disabled = true; });
  const status = document.querySelector("#profile-transition-status");
  if (status) status.textContent = "SHUTTING DOWN FOR GAMING";
  try {
    // The tray Exit action uses this same supervisor endpoint. Do not add a
    // browser-specific cleanup path here.
    await postJson("/api/system/shutdown", {});
    button.querySelector(".planned, .selected")?.replaceChildren(document.createTextNode("Requested"));
    if (status) status.textContent = "SHUTDOWN REQUESTED · RUN · HERA NEXT START";
  } catch (error) {
    document.querySelectorAll(".profile-option").forEach((item) => { item.disabled = false; });
    if (status) status.textContent = error.message || "The Ariadne shutdown needs attention.";
  }
}

function syncProfileSelection(profile) {
  const deploymentMode = profile === "DEV" || profile === "Interactive AI" ? "DEV" : "RUN";
  document.querySelectorAll(".profile-option").forEach((button) => {
    if (!["RUN", "DEV"].includes(button.dataset.profile)) return;
    const active = button.dataset.profile === deploymentMode;
    const indicator = button.querySelector(".planned, .selected");
    if (indicator) {
      indicator.classList.toggle("selected", active);
      indicator.classList.toggle("planned", !active);
      indicator.textContent = active ? "Current" : "Switch";
    }
    button.setAttribute("aria-current", active ? "true" : "false");
  });
}

function setProfileMode(profile) {
  const interactive = profile === "Interactive AI";
  document.body.classList.toggle("interactive-ai-mode", interactive);
  if (interactive) history.replaceState(null, "", "#interactive-ai");
  else history.replaceState(null, "", window.location.pathname);
  window.scrollTo(0, 0);
  syncProfileSelection(profile);
}

function setupProfileControls() {
  document.querySelectorAll("[data-profile]").forEach((button) => button.addEventListener("click", () => {
    const profile = button.dataset.profile;
    if (profile === "DEV" || profile === "RUN") activateProfile(profile);
    if (profile === "GAMING") activateGamingProfile(button);
  }));
  document.querySelector("#ubuntu-session-button")?.addEventListener("click", () => activateProfile("Interactive AI"));
  document.querySelector("#wan2gp-launch-button")?.addEventListener("click", (event) => launchWan2GP(event.currentTarget.dataset.action || "start"));
  if (window.location.hash === "#interactive-ai") {
    setProfileMode("Interactive AI");
    renderInteractiveAI({});
  }
}

function setupVaultPageControls() {
  document.querySelector("#vault-dismiss-completion")?.addEventListener("click", () => {
    document.querySelector("#knowledge-vault")?.scrollIntoView({block:"start"});
  });
  document.querySelector("#vault-stop-session")?.addEventListener("click", () => {
    closeVaultSession();
    window.location.assign("/plugins");
  });
  document.querySelector("#vault-gate-retry")?.addEventListener("click", () => startVaultSession("knowledge-vault"));
}

function setupVaultControls() {
  document.querySelectorAll("[data-vault-action]").forEach((button) => button.addEventListener("click", () => runVaultAction(button)));
  document.querySelectorAll("[data-vault-control]").forEach((button) => button.addEventListener("click", () => controlVaultJob(button)));
}
function setupLaunchActions() {
  const launch = document.querySelector('a[href="/launch/lmstudio"]');
  launch?.addEventListener("click", async (event) => {
    event.preventDefault();
    const status = document.querySelector("#lmstudio-status");
    if (status) {
      status.classList.remove("offline");
      status.classList.add("starting");
      status.textContent = "Launching";
    }
    try {
      const response = await fetch("/launch/lmstudio", {cache: "no-store"});
      if (!response.ok) throw new Error("HTTP " + response.status);
      if (status) {
        status.classList.remove("starting", "offline");
        status.classList.add("online");
        status.textContent = "Online";
      }
      setTimeout(refresh, 900);
    } catch (error) {
      if (status) {
        status.classList.remove("starting", "online");
        status.classList.add("offline");
        status.textContent = "Offline";
      }
    }
  });
  const dungeon = document.querySelector("#launch-dungeon");
  dungeon?.addEventListener("click", async () => {
    const status = document.querySelector("#dungeon-status");
    dungeon.disabled = true;
    if (status) { status.className = "launch-status starting"; status.textContent = "Releasing GPU"; }
    try {
      const response = await fetch("/api/dungeon/start", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
      const result = await response.json();
      if (!response.ok || !result.ok) throw new Error(result.message || `HTTP ${response.status}`);
      if (result.url) dungeon.dataset.launchUrl = result.url;
      if (status) { status.className = "launch-status starting"; status.textContent = "Starting"; }
      setTimeout(refresh, 1000);
    } catch (error) {
      if (status) { status.className = "launch-status offline"; status.textContent = error.message || "Failed"; }
      dungeon.disabled = false;
    }
  });
}
let refreshInFlight = false;

async function refresh() {
  if (window.ariadneRuntime) {
    try { await window.ariadneRuntime.refresh(); } catch (_error) { /* Shared error event clears the gauges. */ }
    return;
  }
  if (refreshInFlight) return;
  refreshInFlight = true;
  try {
    const response = await fetch("/api/status", {cache: "no-store"});
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    render(await response.json());
  } catch (error) {
    document.querySelector("#service-state").textContent = "Unavailable";
    document.querySelector("#service-pill").textContent = "Offline";
    document.querySelector("#service-pill").classList.remove("online");
    document.querySelector("#hero-copy").textContent = "The Ariadne local service is not responding.";
  } finally {
    refreshInFlight = false;
  }
}

setupVaultControls();
const openingVaultWorkspace = isVaultWorkspaceLocation();
if (openingVaultWorkspace) {
  setupVaultPageControls();
  startVaultSession("knowledge-vault");
} else {
  setupLaunchActions();
  setupProfileControls();
  setupResourceControls();
  startVaultSession("home");
  if (window.ariadneRuntime) {
    window.addEventListener("ariadne:runtime", event => render(event.detail));
    window.addEventListener("ariadne:runtime-error", () => {
      renderGauge("memory", null);
      renderGauge("gpu", null);
      renderModelMemory(null);
      document.querySelector("#last-update").textContent = "Telemetry unavailable · retrying…";
    });
    if (window.ariadneRuntime.snapshot) render(window.ariadneRuntime.snapshot);
    refresh();
  } else {
    refresh();
    setInterval(refresh, 5000);
  }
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
  configurationJson("/api/plugins/cleanup").then(data => {
    if (!data.plugin?.configuration?.valid) throw new Error(data.plugin?.configuration?.error || "Filing configuration unavailable.");
    cleanupConfig = data.plugin.configuration.config;
    renderCleanupRun({state:"idle", message: cleanupConfig.enabled === false ? "Filing Assistant is disabled in Setup." : "Ready to run using the saved configuration."});
    if (cleanupConfig.enabled === false) document.querySelector("#cleanup-run-status").textContent = "Filing Assistant is disabled in Setup.";
  }).catch(error => { document.querySelector("#cleanup-run-status").textContent = error.message; });
  const put = (id, value) => { document.getElementById(id).textContent = value ?? "—"; };
  async function refreshEvidence() {
    const button = document.querySelector("#vault-evidence-refresh");
    button.disabled = true;
    put("vault-evidence-status", "Refreshing live evidence…");
    try {
      const data = await configurationJson("/api/vault/evidence");
      const vault = data.vault || {}, counts = vault.counts || {};
      put("vault-source-note", `${vault.path || data.runtime?.active_vault || "Unknown"} · ${vault.source || "configured"}`);
      put("vault-active-badge", vault.active ? "ACTIVE SOURCE" : "CHECK PATH");
      for (const [id, key] of [["catalogue-count","catalogue_records"],["embedding-documents","embedding_documents"],["embedding-chunks","embedding_chunks"]])
        put(id, counts[key] == null ? "Unavailable" : Number(counts[key]).toLocaleString());
      const time = vault.last_known_ingest_rebuild;
      const date = typeof time === "number" && time > 1000000000 ? new Date(time * 1000) : new Date(time);
      put("last-ingest", !time ? "Not recorded" : Number.isNaN(date.getTime()) ? String(time) : date.toLocaleString());
      put("vault-evidence-status", `Updated ${new Date().toLocaleTimeString()}`);
    } catch (error) { put("vault-evidence-status", `Refresh failed · ${error.message}. Previous evidence retained.`); }
    finally { button.disabled = false; }
  }
  document.querySelector("#vault-evidence-refresh").addEventListener("click", refreshEvidence);
  window.addEventListener("ariadne:vault-results", refreshEvidence);
  void refreshEvidence();
})();
