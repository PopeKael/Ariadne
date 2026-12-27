(function () {
  "use strict";
  const routes = [["Home","/home",["/","/home"]],["Chat","/chat",["/chat"]],["Create","/create",["/create","/image-reference-library","/visual-reference-library/discover","/image","/video","/music","/sequence","/speech","/visual-reference-library"]],["Vault","/knowledge-vault",["/knowledge-vault"],"vault-nav-link"],["Tools","/plugins",["/plugins","/rabbit-hole","/watchlist","/camera-console","/news-service"]],["Workshop","/workshop",["/workshop"],"workshop-link"],["Model Lab","/model-lab",["/model-lab"],"model-lab-link"],["System","/system-details",["/system-details","/details","/index.html","/configuration","/setup","/configuration/avatar"]],["About","/about",["/about"]]];
  window.ariadneNavigationRoutes = routes;
  function make(tag,className,text){const node=document.createElement(tag);if(className)node.className=className;if(text!==undefined)node.textContent=text;return node}
  function addRuntimeChip(root,label,value,id){const chip=make("span","ariadne-runtime-chip");chip.id=id;chip.append(make("span","chip-label",label),make("span","chip-value",value));root.append(chip);return chip}
  const bar=make("header","ariadne-appbar"),inner=make("div","ariadne-appbar-inner"),brand=make("a","ariadne-appbrand");brand.href="/home";brand.setAttribute("aria-label","Ariadne Home");
  const brandCopy=make("span","ariadne-appbrand-copy");brandCopy.append(make("strong","","Ariadne"),make("small","","Local production system"));brand.append(make("span","ariadne-appbrand-mark","◈"),brandCopy);
  const nav=make("nav","ariadne-primary-nav");nav.setAttribute("aria-label","Primary Ariadne navigation");const currentPath=window.location.pathname;
  routes.forEach(([label,href,matches,extraClass])=>{const link=make("a",extraClass||"",label);link.href=href;if(matches.includes(currentPath)){link.classList.add("active");link.setAttribute("aria-current","page")}nav.append(link)});
  const commands=make("div","ariadne-command-area"),profileChip=addRuntimeChip(commands,"Environment","Checking","ariadne-profile-chip"),gpuChip=addRuntimeChip(commands,"GPU","Checking","ariadne-gpu-chip"),serviceChip=addRuntimeChip(commands,"Services","Checking","ariadne-service-chip");
  const modelWrap=make("div","ariadne-model-wrap"),modelTrigger=make("button","ariadne-model-trigger");modelTrigger.id="ariadne-model-trigger";modelTrigger.type="button";modelTrigger.setAttribute("aria-expanded","false");
  const triggerCopy=make("span","ariadne-model-trigger-copy");triggerCopy.append(make("small","","Selected chat model"),make("strong","","Checking…"));modelTrigger.append(triggerCopy,make("span","ariadne-model-chevron","▾"));
  const panel=make("section","ariadne-model-panel");panel.hidden=true;panel.setAttribute("aria-label","Ariadne model selection");const panelHead=make("div","ariadne-model-panel-head"),heading=make("div");heading.append(make("span","","ARIADNE MODEL CONTROL"),make("strong","","Choose the working model"));const current=make("div","ariadne-model-current","Reading runtime…");panelHead.append(heading,current);
  const label=make("label","","Installed Ollama model"),select=make("select");select.id="ariadne-model-select";select.setAttribute("aria-label","Installed Ollama model");label.append(select);const meta=make("div","ariadne-model-meta"),residency=make("span","","Resident: checking"),provider=make("span","","Provider: local");meta.append(residency,provider);
  const actions=make("div","ariadne-model-actions"),status=make("span","ariadne-model-status","Select a model, then apply."),apply=make("button","ariadne-model-apply","Use this model");status.setAttribute("role","status");apply.type="button";actions.append(status,apply);panel.append(panelHead,label,meta,actions);modelWrap.append(modelTrigger,panel);commands.append(modelWrap);inner.append(brand,nav,commands);bar.append(inner);document.body.prepend(bar);document.body.classList.add("has-ariadne-shell");
  function setChip(chip,value,state){chip.querySelector(".chip-value").textContent=value;chip.classList.remove("attention","offline");if(state)chip.classList.add(state)}
  function bytes(value){const amount=Number(value||0);return amount?`${(amount/1024**3).toFixed(1)} GB`:"size unknown"}
  function describeModel(item){const context=Math.round(Number(item.effective_context_tokens||32768)/1024);const size=bytes(item.size);const vram=item.size_vram?`${bytes(item.size_vram)} VRAM`:(item.resident?"VRAM in use":"not resident");const roles=Array.isArray(item.roles)&&item.roles.length?item.roles.join("/"):item.role||"Chat";return `${item.canonical_name||item.name} · ${roles} · ${context}K · ${size} · ${vram}`}
  let modelData = null, modelAt = 0, modelPending = null;
  function invalidateModelControl() { modelAt = 0; }
  async function modelControl() {
    if (modelData && Date.now() - modelAt < 15000)
      return new Response(JSON.stringify(modelData), {headers: {"Content-Type": "application/json"}});
    if (!modelPending) {
      modelPending = (async () => {
        const response = await fetch("/api/model-control", {cache: "no-store"});
        if (!response.ok) throw new Error("Model control unavailable");
        modelData = await response.json();
        modelAt = Date.now();
        return modelData;
      })().finally(() => { modelPending = null; });
    }
    return new Response(JSON.stringify(await modelPending), {headers: {"Content-Type": "application/json"}});
  }
  async function loadModelControl(){try{const response=await window.ariadneRuntime.modelControl(),payload=await response.json();if(!response.ok)throw new Error(payload.message||`HTTP ${response.status}`);const active=payload.active_model||"No model selected";triggerCopy.querySelector("strong").textContent=active;current.textContent=`${active} · ${Math.round(Number(payload.active_context_tokens||32768)/1024)}K context · ${payload.location||"desktop"}`;provider.textContent=`Provider: ${payload.provider_id||"unconfigured"}`;const loaded=Array.isArray(payload.loaded)?payload.loaded:[];residency.textContent=loaded.length?`Resident: ${loaded.join(", ")}`:"Resident: none";const selectedBefore=select.value;select.replaceChildren();(payload.models||[]).forEach(item=>select.add(new Option(describeModel(item),item.canonical_name||item.name)));select.value=selectedBefore&&[...select.options].some(option=>option.value===selectedBefore)?selectedBefore:active;const selected=(payload.models||[]).find(item=>(item.canonical_name||item.name)===select.value);if(selected){const roles=Array.isArray(selected.roles)&&selected.roles.length?selected.roles.join("/"):selected.role||"Chat";provider.textContent=`Role: ${roles} · effective context ${Math.round(Number(selected.effective_context_tokens||32768)/1024)}K · ${bytes(selected.size)} installed · ${selected.size_vram?`${bytes(selected.size_vram)} VRAM`:(selected.resident?"VRAM in use":"not resident")}`}apply.disabled=!select.options.length;select.disabled=!select.options.length;if(status.textContent==="Loading model...")status.textContent="Select a model, then apply.";const homeModel=document.querySelector("#model-name");if(homeModel)homeModel.textContent=active}catch(error){triggerCopy.querySelector("strong").textContent=modelData ? (modelData.active_model || "No model selected") + " · stale" : "Model control unavailable";status.textContent=error.message;status.className="ariadne-model-status error";apply.disabled=true}}
  select.addEventListener("change",()=>{const chosen=select.options[select.selectedIndex];if(chosen)provider.textContent=chosen.textContent});
  let runtimePending = null, firstRuntimeFailure = 0;
  function publishRuntime(payload) {
    firstRuntimeFailure = 0;
    if (payload.operational_state) {
      let incoming = payload.operational_state;
      const previous = window.ariadneRuntime.operationalState;
      if (previous && !incoming.telemetry?.observed_at && previous.telemetry?.observed_at) {
        incoming = {...incoming, telemetry: {...previous.telemetry, freshness: "stale"},
          model_residency: previous.model_residency, services: previous.services,
          gpu: {...incoming.gpu, memory: previous.gpu.memory}};
        if (window.ariadneRuntime.snapshot) payload = {...window.ariadneRuntime.snapshot, operational_state: incoming};
      }
      if (previous && incoming.jobs?.freshness === "unknown" && previous.jobs?.observed_at)
        incoming = {...incoming, jobs: {...previous.jobs, freshness: "stale"}};
      const projection = {...incoming,
        workspace: {source: "browser", route: location.pathname},
        connectivity: {source: "browser", state: "connected", last_success_at: new Date().toISOString()}};
      window.ariadneRuntime.operationalState = projection;
      const selected = projection.model_residency?.selected_chat_model;
      if (selected && !modelData) triggerCopy.querySelector("strong").textContent = selected;
      window.dispatchEvent(new CustomEvent("ariadne:operational-state", {detail: projection}));
    }
    const age = Date.now() - Date.parse(payload.timestamp);
    const stale = !Number.isFinite(age) || age > 30000;
    const snapshot = stale ? {...payload, telemetry_stale: true} : payload;
    window.ariadneRuntime.snapshot = snapshot;
    const deployment = snapshot.deployment?.display || snapshot.profile || "Unknown";
    setChip(profileChip, deployment, snapshot.deployment?.transition_state === "ready" ? "" : "attention");
    const owner = snapshot.gpu_owner?.current_gpu_owner || "NONE";
    const free = snapshot.gpu?.available ? `${snapshot.gpu.free_gb} GB free` : stale ? "Refreshing…" : "telemetry pending";
    setChip(gpuChip, `${owner} · ${free}${stale ? " · stale" : ""}`, stale || snapshot.gpu_owner?.transition_state !== "IDLE" ? "attention" : "");
    gpuChip.title = snapshot.gpu?.available ? `Total GPU memory · ${snapshot.gpu.used_gb} / ${snapshot.gpu.total_gb} GB used · updated ${new Date(snapshot.timestamp).toLocaleTimeString()}` : snapshot.gpu?.detail || "";
    const nativeState = String(snapshot.native_runtime?.state || "unknown").toLowerCase();
    setChip(serviceChip, nativeState === "ready" ? "Native online" : nativeState === "unknown" ? "Checking" : "Attention", nativeState === "ready" ? "" : nativeState === "unknown" ? "attention" : "offline");
    window.dispatchEvent(new CustomEvent("ariadne:runtime", {detail: snapshot}));
    return snapshot;
  }
  function loadRuntime() {
    // Every consumer receives the same snapshot; overlapping polls share one request.
    if (runtimePending) return runtimePending;
    runtimePending = (async () => {
      try {
        const response = await fetch("/api/status", {cache: "no-store", signal: AbortSignal.timeout(8000)});
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return publishRuntime(await response.json());
      } catch (error) {
        if (!firstRuntimeFailure) firstRuntimeFailure = Date.now();
        {
          const previous = window.ariadneRuntime.operationalState || {version: 1};
          const connection = !navigator.onLine || Date.now() - firstRuntimeFailure > 30000 ? "offline" : "reconnecting";
          window.ariadneRuntime.operationalState = {...previous,
            workspace: {source: "browser", route: location.pathname},
            connectivity: {...previous.connectivity, source: "browser", state: connection}};
          window.dispatchEvent(new CustomEvent("ariadne:operational-state", {detail: window.ariadneRuntime.operationalState}));
        }
        if (window.ariadneRuntime.snapshot) window.ariadneRuntime.snapshot = {...window.ariadneRuntime.snapshot, connection_stale: true};
        if (window.ariadneRuntime.snapshot) {
          for (const chip of [profileChip, gpuChip, serviceChip]) {
            const value = chip.querySelector(".chip-value").textContent.replace(/ · stale$/, "");
            setChip(chip, value + " · stale", "attention");
            chip.title = "Status refresh failed; showing the last known reading.";
          }
        } else {
          setChip(gpuChip, "Unavailable", "offline");
          setChip(serviceChip, "Refresh failed", "offline");
        }
        window.dispatchEvent(new CustomEvent("ariadne:runtime-error", {detail: error}));
        throw error;
      }
    })().finally(() => { runtimePending = null; });
    return runtimePending;
  }
  window.ariadneRuntime = {snapshot: null, operationalState: null, refresh: loadRuntime, modelControl};
  // Every page enters at its default pose. Actual activity events remain
  // authoritative while work is in progress.
  const pageAvatarDefaults = new Map(routes.flatMap(([, , paths]) => paths.map(path => [path, "idle"])));
  let pageAvatarEntry = 0;
  document.addEventListener("pointerdown", () => { pageAvatarEntry++; }, true);
  document.addEventListener("keydown", () => { pageAvatarEntry++; }, true);
  function avatarWorkIsActive(snapshot) {
    const state = snapshot?.operational_state;
    if (!state || !state.conversation || !state.jobs || !state.gpu) return true;
    if (!["idle", "complete", "error"].includes(state.conversation.state)) return true;
    if (state.gpu.transition_state !== "IDLE" || state.gpu.current_gpu_owner !== "NONE") return true;
    return (state.jobs.items || []).some(job => ["running", "starting", "releasing", "pausing", "stopping"].includes(job.state));
  }
  async function enterPageAvatar(path, launch = false) {
    const entry = ++pageAvatarEntry, pose = pageAvatarDefaults.get(path);
    if (!pose || launch) return;
    try {
      const snapshot = await window.ariadneRuntime.refresh();
      if (entry !== pageAvatarEntry || location.pathname !== path || avatarWorkIsActive(snapshot)) return;
      // This existing Host preview endpoint also works with the resident Core.
      // No host or core restart is needed for page-entry synchronization.
      await fetch("/api/configuration/avatar/preview", {method: "POST",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify({state: pose})});
    } catch (_) { /* Presentation must never block navigation. */ }
  }
  window.ariadnePageAvatar = {enter: enterPageAvatar};
  function refreshRuntime() { void loadRuntime().catch(() => {}); }
  modelTrigger.addEventListener("click",()=>{panel.hidden=!panel.hidden;modelTrigger.setAttribute("aria-expanded",String(!panel.hidden));if(!panel.hidden)void loadModelControl()});document.addEventListener("click",event=>{if(!modelWrap.contains(event.target)){panel.hidden=true;modelTrigger.setAttribute("aria-expanded","false")}});
  apply.addEventListener("click",async()=>{const model=select.value;if(!model)return;apply.disabled=true;status.className="ariadne-model-status";status.textContent=`Ariadne is loading ${model}…`;try{const response=await fetch("/api/model-control/select",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({model})}),payload=await response.json();if(!response.ok||!payload.ok)throw new Error(payload.message||`HTTP ${response.status}`);status.className="ariadne-model-status success";status.textContent=payload.message;invalidateModelControl();await Promise.all([loadModelControl(),loadRuntime()])}catch(error){status.className="ariadne-model-status error";status.textContent=error.message}finally{apply.disabled=!select.options.length}});
  const vaultLink = nav.querySelector(".vault-nav-link");
  let reviewCount = null;
  let lastVaultJob = null;
  function renderVaultLink() {
    const job = lastVaultJob;
    const state = job?.state;
    const view = job?.presentation;
    const active = ["starting", "running", "pausing", "stopping", "releasing"].includes(state);
    const recoverable = ["paused", "interrupted", "stopped"].includes(state);
    const label = active ? "Working" : recoverable ? (state === "paused" ? "Paused" : "Stopped") : state === "error" ? "Failed" : null;
    vaultLink.textContent = label ? `Vault: ${label}` : reviewCount > 0 ? `Vault: Review (${reviewCount})` : "Vault";
    vaultLink.href = reviewCount > 0 && !label ? "/knowledge-vault#review-queue" : "/knowledge-vault";
    vaultLink.classList.toggle("vault-job-active", active || recoverable);
    vaultLink.dataset.tone = label ? (view?.tone || "active") : reviewCount > 0 ? "review" : "quiet";
    vaultLink.title = label && view ? `${view.title} · ${view.detail}` : reviewCount > 0 ? `${reviewCount} outstanding Vault records. Open Review Queue.` : "Open Knowledge Vault";
  }
  async function refreshReviewCount() {
    try {
      const response = await fetch("/api/vault/review", {cache:"no-store"});
      const result = await response.json();
      if (!response.ok || !result.ok) throw new Error("Review queue unavailable");
      reviewCount = result.data.length;
      renderVaultLink();
    } catch (_) {
      vaultLink.title = "Review queue status unavailable. Open Knowledge Vault to check.";
    }
  }
  window.addEventListener("ariadne:review-refresh", refreshReviewCount);
  window.addEventListener("focus", refreshReviewCount);
  window.setInterval(refreshReviewCount, 60000);
  void refreshReviewCount();
  function showVaultOperation(job) {
    lastVaultJob = job;
    renderVaultLink();
  }
  window.addEventListener("ariadne:vault-operation", event => showVaultOperation(event.detail));
  window.addEventListener("ariadne:runtime", event => {
    if (event.detail?.vault?.activity?.presentation) {
      showVaultOperation(event.detail.vault.activity);
      return;
    }
    const jobs = event.detail?.operational_state?.jobs;
    const job = jobs?.freshness === "fresh"
      ? jobs.items.find(item => item.workspace === "vault" && ["running", "paused", "pausing", "stopping", "releasing", "interrupted", "stopped"].includes(item.state)) || jobs.vault_last_observation
      : event.detail?.vault?.activity;
    showVaultOperation(job);
  });
  window.addEventListener("ariadne:runtime-error", () => {
    vaultLink.title = "Status refresh failed; showing last known state";
  });
  window.addEventListener("focus", refreshRuntime);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { refreshRuntime(); if (!panel.hidden) void loadModelControl(); } });
(function () {
  "use strict";
  const routes = {
    "/about": {name: "about", scripts: []},
    "/plugins": {name: "plugins", scripts: ["/plugin.js"]},
    "/knowledge-vault": {name: "vault", scripts: ["/vault-workspace.js"]},
    "/configuration": {name: "configuration", scripts: ["/configuration-state.js", "/configuration.js"]},
    "/setup": {name: "configuration", scripts: ["/configuration-state.js", "/configuration.js"]},
    "/workshop": {name: "workshop", scripts: ["/workshop.js"]},
    "/visual-reference-library": {name: "vrl", scripts: []},
    "/create": {name: "create", scripts: ["/create.js"]},
    "/image": {name: "image", scripts: ["/vrl-picker.js", "/media-workspace.js", "/media-job-monitor.js", "/image.js"]},
    "/video": {name: "video", scripts: ["/vrl-picker.js", "/media-workspace.js", "/media-job-monitor.js", "/video.js"]},
    "/model-lab": {name: "model-lab", scripts: ["/model-lab.js"]}
  };
  const factories = new Map(), instances = new Map(), pages = new Map(), styles = new Map();
  const reads = new Map(), scripts = new Map();
  const allowedReads = new Set(["/api/configuration", "/api/configuration/health", "/api/inference/models", "/api/home/adaptive"]);
  const bar = document.querySelector(".ariadne-appbar");
  let current = null, sequence = 0, index = history.state?.ariadneIndex || 0, undoPop = false;
  let navigationRequest = null;
  function cancelNavigation() {
    sequence++;
    navigationRequest?.abort();
    navigationRequest = null;
    bar.removeAttribute("aria-busy");
  }
  const trace = (event, detail = {}) => window.dispatchEvent(new CustomEvent("ariadne:workspace-trace", {detail: {event, at: performance.now(), ...detail}}));
  function makeScope(root) {
    const controller = new AbortController(), timers = new Set();
    let readController = new AbortController(), readsPaused = false;
    let active = true, writes = 0;
    const scopedDocument = new Proxy(document, {get(target, prop) {
      if (prop === "querySelector" || prop === "querySelectorAll") return root[prop].bind(root);
      if (prop === "getElementById") return id => root.querySelector("#" + CSS.escape(id));
      if (prop === "addEventListener") return (type, fn, opts = {}) => {
        const node = type === "visibilitychange" ? document : root;
        node.addEventListener(type, event => { if (active) fn(event); }, {...opts, signal: controller.signal});
      };
      const value = Reflect.get(target, prop, target);
      return typeof value === "function" ? value.bind(target) : value;
    }});
    const interval = (fn, delay, ...args) => {
      const id = window.setInterval(() => { if (active) fn(...args); }, delay);
      timers.add(id); return id;
    };
    const timeout = (fn, delay, ...args) => {
      const id = window.setTimeout(() => { timers.delete(id); if (active) fn(...args); }, delay);
      timers.add(id); return id;
    };
    const clear = id => { timers.delete(id); window.clearTimeout(id); window.clearInterval(id); };
    const scopedWindow = new Proxy(window, {get(target, prop) {
      if (prop === "addEventListener") return (type, fn, opts = {}) => {
        window.addEventListener(type, event => {
          if (active && (type !== "beforeunload" || root.isConnected)) fn(event);
        }, {...opts, signal: controller.signal});
        if (type === "ariadne:runtime" && window.ariadneRuntime?.snapshot) {
          queueMicrotask(() => { if (active) fn(new CustomEvent(type, {detail: window.ariadneRuntime.snapshot})); });
        }
      };
      if (prop === "setInterval") return interval;
      if (prop === "setTimeout") return timeout;
      if (prop === "clearInterval" || prop === "clearTimeout") return clear;
      const value = Reflect.get(target, prop, target);
      return typeof value === "function" ? value.bind(target) : value;
    }});
    async function scopedFetch(input, options = {}) {
      const method = String(options.method || "GET").toUpperCase();
      // Heartbeats maintain an existing session and must not lock navigation.
      const write = (method !== "GET" && method !== "HEAD" && input !== "/api/session/heartbeat")
        || String(input).startsWith("/launch/");
      if (!write && input === "/api/model-control") return window.ariadneRuntime.modelControl();
      // Job monitoring must survive navigation. Other reads belong to this view
      // and can be cancelled as soon as the user selects another workspace.
      const viewRead = !write && (method === "GET" || method === "HEAD") && !String(input).startsWith("/api/vault/jobs/");
      if (viewRead && readsPaused) throw new DOMException("Workspace navigation", "AbortError");
      if (write) writes++;
      try {
        const signals = [controller.signal, ...(viewRead ? [readController.signal] : []), ...(options.signal ? [options.signal] : [])];
        const signal = write ? options.signal : AbortSignal.any(signals);
        return await window.fetch(input, {...options, ...(viewRead ? {priority: "low"} : {}), signal});
      } finally { if (write) writes--; }
    }
    return {
      api: {document: scopedDocument, window: scopedWindow, fetch: scopedFetch, signal: controller.signal,
        get attached() { return root.isConnected; },
        get readsPaused() { return readsPaused; },
        get writing() { return writes > 0; },
        setInterval: interval, setTimeout: timeout, clearInterval: clear, clearTimeout: clear, navigator,
        peek: key => reads.get(key), remember: (key, data) => { if (allowedReads.has(key)) reads.set(key, {data, at: Date.now()}); },
        invalidate: () => reads.clear()},
      get writing() { return writes > 0; },
      get readsPaused() { return readsPaused; },
      pauseReads() { if (!readsPaused) { readsPaused = true; readController.abort(); } },
      resumeReads() { if (readsPaused) { readController = new AbortController(); readsPaused = false; } },
      setActive(value) { active = value; },
      destroy() { active = false; controller.abort(); timers.forEach(clear); }
    };
  }
  function mount(key, root, launch = false) {
    const name = routes[new URL(key, location.origin).pathname]?.name;
    const scope = makeScope(root);
    const lifecycle = factories.get(name)?.({...scope.api, launch}) || {};
    return {root, scope, lifecycle, key};
  }
  function activateInitial() {
    if (!routes[location.pathname]) return;
    const initialDoc = document.cloneNode(true);
    initialDoc.querySelector(".ariadne-appbar")?.remove();
    const initialKey = location.pathname + location.search;
    pages.set(initialKey, {doc: initialDoc, styles: stylePaths(initialDoc)});
    const root = document.createElement("div");
    root.className = "ariadne-workspace-root";
    for (const node of [...document.body.childNodes]) {
      if (node !== bar && !(node.nodeType === 1 && node.tagName === "SCRIPT")) root.append(node);
    }
    document.body.append(root);
    current = {key: location.pathname + location.search, root, scope: null, lifecycle: {}};
    history.replaceState({...history.state, ariadneIndex: index}, "", location.href);
  }
  function define(name, factory) {
    factories.set(name, factory);
    if (current && routes[location.pathname]?.name === name && !current.scope) {
      Object.assign(current, mount(current.key, current.root));
      instances.set(current.key, current);
    }
  }
  function ensureScript(path) {
    if (document.querySelector('script[src="' + path + '"]')) return Promise.resolve();
    if (scripts.has(path)) return scripts.get(path);
    const promise = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = path;
      script.onload = resolve;
      script.onerror = () => { script.remove(); scripts.delete(path); reject(new Error("Workspace script unavailable")); };
      document.head.append(script);
    });
    scripts.set(path, promise);
    return promise;
  }
  function stylePaths(doc) {
    return [...doc.querySelectorAll('head link[rel="stylesheet"]')].map(link => new URL(link.getAttribute("href"), location.origin).pathname);
  }
  function registerStyles() {
    document.querySelectorAll('head link[rel="stylesheet"]').forEach(link => styles.set(new URL(link.href).pathname, link));
  }
  async function prepareStyles(paths) {
    await Promise.all(paths.map(path => {
      if (styles.has(path)) return Promise.resolve();
      return new Promise((resolve, reject) => {
        const link = document.createElement("link");
        link.rel = "stylesheet"; link.href = path; link.media = "not all";
        link.onload = () => { styles.set(path, link); resolve(); };
        link.onerror = () => { link.remove(); reject(new Error("Workspace stylesheet unavailable")); };
        document.head.append(link);
      });
    }));
  }
  function applyStyles(paths) {
    for (const [path, link] of styles) link.media = path === "/page-shell.css" || paths.includes(path) ? "all" : "not all";
  }
  function updateNav() {
    const nav = bar.querySelector("nav");
    nav.querySelectorAll("a").forEach(link => {
      const active = window.ariadneNavigationRoutes.find(([, href]) => href === link.getAttribute("href"))?.[2].includes(location.pathname);
      link.classList.toggle("active", !!active);
      if (active) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
    });
  }
  async function navigate(url, mode, targetIndex, launch = false) {
    cancelNavigation();
    const key = url.pathname + url.search;
    if (key === current?.key) return;
    const id = sequence, request = new AbortController(), started = performance.now();
    navigationRequest = request;
    const previous = current;
    previous?.scope?.pauseReads();
    bar.setAttribute("aria-busy", "true");
    trace("navigation-start", {key});
    try {
      const wasCached = instances.has(key);
      let page = pages.get(key);
      if (!page) {
        const response = await fetch(url.href, {headers: {Accept: "text/html"}, priority: "high", signal: request.signal});
        if (!response.ok || new URL(response.url).origin !== location.origin) throw new Error("Workspace unavailable");
        const doc = new DOMParser().parseFromString(await response.text(), "text/html");
        if (!doc.querySelector('script[src="/page-shell.js"]') || !doc.querySelector("main")) throw new Error("Unsupported workspace");
        page = {doc, styles: stylePaths(doc)};
        pages.set(key, page);
      }
      await prepareStyles(page.styles);
      for (const script of routes[url.pathname].scripts) await ensureScript(script);
      if (id !== sequence) return;
      // Recheck after asynchronous loading so edits or operations begun during it survive.
      if (current?.lifecycle.canLeave?.({recheck: true}) === false) {
        trace("navigation-blocked", {key});
        if (mode === "pop") { undoPop = true; history.go(index - targetIndex); }
        return;
      }
      if (current) {
        current.lifecycle.suspend?.();
        current.scope?.setActive(Boolean(current.lifecycle.keepAlive?.()));
        current.root.remove();
        if (current.lifecycle.discardOnLeave?.()) {
          current.scope?.destroy(); instances.delete(current.key);
        } else instances.set(current.key, current);
      }
      let next = instances.get(key);
      if (!next) {
        const root = document.createElement("div");
        root.className = "ariadne-workspace-root";
        for (const node of [...page.doc.body.childNodes]) {
          if (!(node.nodeType === 1 && node.tagName === "SCRIPT")) root.append(document.importNode(node, true));
        }
        next = {key, root, scope: null, lifecycle: {}};
      }
      document.body.append(next.root);
      document.body.className = page.doc.body.className + " has-ariadne-shell";
      document.documentElement.className = page.doc.documentElement.className;
      document.title = page.doc.title;
      applyStyles(page.styles);
      if (mode === "push") {
        index++;
        history.pushState({ariadneIndex: index}, "", url);
      } else index = targetIndex;
      if (!next.scope) Object.assign(next, mount(key, next.root, launch));
      else { next.scope.setActive(true); next.scope.resumeReads(); next.lifecycle.resume?.({launch}); }
      current = next; instances.set(key, next);
      void window.ariadnePageAvatar?.enter(location.pathname, launch);
      updateNav();
      next.root.querySelector("main")?.focus({preventScroll: true});
      window.scrollTo(0, 0);
      trace("navigation-complete", {key, duration: performance.now() - started, cached: wasCached});
    } catch (error) {
      if (request.signal.aborted || id !== sequence) return;
      trace("navigation-error", {key, message: error.message});
      if (id === sequence) { if (mode === "pop") location.reload(); else location.assign(url.href); }
    } finally {
      if (id === sequence) {
        navigationRequest = null;
        bar.removeAttribute("aria-busy");
        if (current === previous) {
          previous?.scope?.resumeReads();
          previous?.lifecycle.resume?.();
        }
      }
    }
  }
  window.ariadneWorkspaceRuntime = {define, open(path, {launch = false} = {}) {
    const url = new URL(path, location.origin);
    if (url.origin !== location.origin || !routes[url.pathname]) throw new Error("Unsupported workspace");
    return navigate(url, "push", index + 1, launch);
  }};
  registerStyles();
  activateInitial();
  const resize = () => document.documentElement.style.setProperty("--ariadne-shell-height", bar.getBoundingClientRect().height + "px");
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(resize).observe(bar);
  resize();
  function isAriadneDestination(url) {
    return [location.origin, "https://ariadne.dia.net.au"].includes(url.origin);
  }
  // Apply to links created by plugins as well as links in the page markup.
  // Keep downloads and external source links under their existing behaviour.
  document.addEventListener("click", event => {
    const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
    if (!link || link.hasAttribute("download") || !isAriadneDestination(new URL(link.href, location.href))) return;
    if (link.target && link.target !== "_self") link.removeAttribute("target");
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
      event.preventDefault();
      location.assign(link.href);
    }
  }, true);
  document.addEventListener("auxclick", event => {
    const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
    if (event.button === 1 && link && !link.hasAttribute("download") && isAriadneDestination(new URL(link.href, location.href))) {
      event.preventDefault();
      location.assign(link.href);
    }
  }, true);
  function handleNavigationClick(event) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
    if (!link || (link.target && link.target !== "_self") || link.hasAttribute("download")) return;
    const url = new URL(link.href, location.href);
    if (url.origin !== location.origin) return;
    // Every global navigation supersedes pending workspace preparation, including
    // links which use ordinary document navigation.
    if (bar.contains(link)) {
      cancelNavigation();
      if (url.pathname + url.search !== current?.key) current?.scope?.pauseReads();
      // Workspace handlers must never intercept a global menu selection.
      event.stopPropagation();
    }
    if (!current || url.hash || !routes[url.pathname] || !routes[location.pathname]) return;
    if (url.pathname + url.search === current.key) {
      event.preventDefault();
      if (current.scope?.readsPaused) {
        current.scope.resumeReads();
        current.lifecycle.resume?.();
      }
      return;
    }
    event.preventDefault();
    void navigate(url, "push", index + 1);
  }
  // Global links are handled at the shell before workspace event handlers.
  bar.addEventListener("click", handleNavigationClick, true);
  document.addEventListener("click", event => {
    if (!bar.contains(event.target)) handleNavigationClick(event);
  });
  window.addEventListener("popstate", event => {
    if (undoPop) { undoPop = false; return; }
    // Native fragment navigation stays inside the current workspace.
    if (current && location.pathname + location.search === current.key) {
      if (!Number.isInteger(event.state?.ariadneIndex)) {
        history.replaceState({...history.state, ariadneIndex: index}, "", location.href);
      }
      return;
    }
    if (!current || !routes[location.pathname] || !Number.isInteger(event.state?.ariadneIndex)) { location.reload(); return; }
    void navigate(new URL(location.href), "pop", event.state.ariadneIndex);
  });
  window.addEventListener("beforeunload", event => {
    if (current?.lifecycle.blockUnload?.()) {
      event.preventDefault(); event.returnValue = "";
    }
  });
  function resumeCurrentReads() {
    if (current?.scope?.readsPaused && !navigationRequest) {
      current.scope.resumeReads();
      current.lifecycle.resume?.();
    }
  }
  window.addEventListener("pageshow", resumeCurrentReads);
  window.addEventListener("focus", resumeCurrentReads);
  window.addEventListener("pagehide", () => {
    for (const instance of instances.values()) instance.lifecycle.suspend?.();
  });
})();


  refreshRuntime(); void enterPageAvatar(location.pathname); window.setInterval(refreshRuntime,5000);window.setInterval(()=>{if(!panel.hidden)void loadModelControl()},30000);
})();
