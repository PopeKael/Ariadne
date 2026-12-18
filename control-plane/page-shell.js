(function () {
  "use strict";
  const routes = [["Home","/home",["/home"]],["Chat","/chat",["/chat"]],["Create","/create",["/create","/image","/music","/sequence","/speech"]],["Vault","/knowledge-vault",["/knowledge-vault"],"vault-nav-link"],["Tools","/plugins",["/plugins","/rabbit-hole","/watchlist","/camera-console","/news-service"]],["Workshop","/workshop",["/workshop"],"workshop-link"],["Model Lab","/model-lab",["/model-lab"],"model-lab-link"],["Setup","/configuration",["/configuration","/setup","/configuration/avatar"]],["System","/system-details",["/","/system-details","/details","/index.html"]],["About","/about",["/about"]]];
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
  async function loadModelControl(){try{const response=await fetch("/api/model-control",{cache:"no-store"}),payload=await response.json();if(!response.ok)throw new Error(payload.message||`HTTP ${response.status}`);const active=payload.active_model||"No model selected";triggerCopy.querySelector("strong").textContent=active;current.textContent=`${active} · ${Math.round(Number(payload.active_context_tokens||32768)/1024)}K context · ${payload.location||"desktop"}`;provider.textContent=`Provider: ${payload.provider_id||"unconfigured"}`;const loaded=Array.isArray(payload.loaded)?payload.loaded:[];residency.textContent=loaded.length?`Resident: ${loaded.join(", ")}`:"Resident: none";const selectedBefore=select.value;select.replaceChildren();(payload.models||[]).forEach(item=>select.add(new Option(describeModel(item),item.canonical_name||item.name)));select.value=selectedBefore&&[...select.options].some(option=>option.value===selectedBefore)?selectedBefore:active;const selected=(payload.models||[]).find(item=>(item.canonical_name||item.name)===select.value);if(selected){const roles=Array.isArray(selected.roles)&&selected.roles.length?selected.roles.join("/"):selected.role||"Chat";provider.textContent=`Role: ${roles} · effective context ${Math.round(Number(selected.effective_context_tokens||32768)/1024)}K · ${bytes(selected.size)} installed · ${selected.size_vram?`${bytes(selected.size_vram)} VRAM`:(selected.resident?"VRAM in use":"not resident")}`}apply.disabled=!select.options.length;select.disabled=!select.options.length;if(status.textContent==="Loading model...")status.textContent="Select a model, then apply.";const homeModel=document.querySelector("#model-name");if(homeModel)homeModel.textContent=active}catch(error){triggerCopy.querySelector("strong").textContent="Model control unavailable";status.textContent=error.message;status.className="ariadne-model-status error";apply.disabled=true}}
  select.addEventListener("change",()=>{const chosen=select.options[select.selectedIndex];if(chosen)provider.textContent=chosen.textContent});
  let runtimePending = null;
  function publishRuntime(payload) {
    const age = Date.now() - Date.parse(payload.timestamp);
    const stale = !Number.isFinite(age) || age > 30000;
    const snapshot = stale ? {...payload, telemetry_stale: true,
      memory: {available: false, detail: "Reading is stale; refreshing…"},
      gpu: {available: false, detail: "Reading is stale; refreshing…"},
      model_memory: {available: false, detail: "Reading is stale; refreshing…"}} : payload;
    window.ariadneRuntime.snapshot = snapshot;
    const deployment = snapshot.deployment?.display || snapshot.profile || "Unknown";
    setChip(profileChip, deployment, snapshot.deployment?.transition_state === "ready" ? "" : "attention");
    const owner = snapshot.gpu_owner?.current_gpu_owner || "NONE";
    const free = snapshot.gpu?.available ? `${snapshot.gpu.free_gb} GB free` : stale ? "Refreshing…" : "telemetry pending";
    setChip(gpuChip, `${owner} · ${free}`, stale || snapshot.gpu_owner?.transition_state !== "IDLE" ? "attention" : "");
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
        window.ariadneRuntime.snapshot = null;
        setChip(gpuChip, "Unavailable", "offline");
        setChip(serviceChip, "Unavailable", "offline");
        window.dispatchEvent(new CustomEvent("ariadne:runtime-error", {detail: error}));
        throw error;
      }
    })().finally(() => { runtimePending = null; });
    return runtimePending;
  }
  window.ariadneRuntime = {snapshot: null, refresh: loadRuntime};
  function refreshRuntime() { void loadRuntime().catch(() => {}); }
  modelTrigger.addEventListener("click",()=>{panel.hidden=!panel.hidden;modelTrigger.setAttribute("aria-expanded",String(!panel.hidden))});document.addEventListener("click",event=>{if(!modelWrap.contains(event.target)){panel.hidden=true;modelTrigger.setAttribute("aria-expanded","false")}});
  apply.addEventListener("click",async()=>{const model=select.value;if(!model)return;apply.disabled=true;status.className="ariadne-model-status";status.textContent=`Ariadne is loading ${model}…`;try{const response=await fetch("/api/model-control/select",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({model})}),payload=await response.json();if(!response.ok||!payload.ok)throw new Error(payload.message||`HTTP ${response.status}`);status.className="ariadne-model-status success";status.textContent=payload.message;await Promise.all([loadModelControl(),loadRuntime()])}catch(error){status.className="ariadne-model-status error";status.textContent=error.message}finally{apply.disabled=!select.options.length}});
  const vaultLink = nav.querySelector(".vault-nav-link");
  window.addEventListener("ariadne:runtime", event => {
    const job = event.detail?.vault?.activity;
    const state = job?.state;
    const active = ["running", "paused", "pausing", "stopping", "releasing"].includes(state);
    const recoverable = ["interrupted", "stopped"].includes(state);
    vaultLink.textContent = active ? `Vault: ${state}` : recoverable ? "Vault: Resume" : "Vault";
    vaultLink.classList.toggle("vault-job-active", active || recoverable);
    vaultLink.title = job ? `Knowledge Vault: ${state}${job.segments ? ` — segment ${job.segment || 0}/${job.segments}` : ""}` : "Open Knowledge Vault";
  });
  window.addEventListener("ariadne:runtime-error", () => {
    vaultLink.textContent = "Vault";
    vaultLink.classList.remove("vault-job-active");
    vaultLink.title = "Knowledge Vault status unavailable; open monitor";
  });
  window.addEventListener("focus", refreshRuntime);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { refreshRuntime(); void loadModelControl(); } });
  function updateNavigation() {
    nav.querySelectorAll("a").forEach((link, index) => {
      const active = routes[index][2].includes(window.location.pathname);
      link.classList.toggle("active", active);
      if (active) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
  }
  // Only these two workspaces have a mountable lifecycle. All other routes
  // retain ordinary navigation until their session and timer ownership is audited.
  const pilotRoutes = new Set(["/about", "/plugins"]);
  let navigationSequence = 0;
  let navigationPending = false;
  let workspaceCleanup = location.pathname === "/plugins"
    ? () => window.ariadnePluginWorkspace?.unmount() : null;
  const sharedStyles = new Set(["/page-shell.css"]);
  function workspaceStyles(doc) {
    return [...doc.querySelectorAll('head link[rel="stylesheet"]')]
      .map(link => new URL(link.getAttribute("href"), location.origin).pathname)
      .filter(path => !sharedStyles.has(path));
  }
  let currentStyles = workspaceStyles(document);
  async function prepareStyles(paths) {
    const added = [];
    try {
      for (const path of paths) {
        if (currentStyles.includes(path)) continue;
        const link = document.createElement("link");
        link.rel = "stylesheet";
        link.href = path;
        await new Promise((resolve, reject) => {
          link.onload = resolve;
          link.onerror = reject;
          document.head.append(link);
        }).catch(() => { link.remove(); throw new Error("Workspace styles unavailable"); });
        added.push(link);
      }
      return added;
    } catch (error) { added.forEach(link => link.remove()); throw error; }
  }
  async function loadPluginWorkspace() {
    if (window.ariadnePluginWorkspace) return;
    await new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "/plugin.js";
      script.onload = resolve;
      script.onerror = reject;
      document.head.append(script);
    });
    if (!window.ariadnePluginWorkspace) throw new Error("Tools workspace unavailable");
  }
  async function navigateWorkspace(url, historyMode) {
    const sequence = ++navigationSequence;
    navigationPending = true;
    let added = [];
    try {
      const response = await fetch(url.href, {cache: "no-store", headers: {"Accept": "text/html"}});
      if (!response.ok) throw new Error("Workspace unavailable");
      const doc = new DOMParser().parseFromString(await response.text(), "text/html");
      if (!doc.querySelector("main") || !doc.querySelector('script[src="/page-shell.js"]'))
        throw new Error("Unsupported workspace");
      if (url.pathname === "/plugins") await loadPluginWorkspace();
      if (sequence !== navigationSequence) return;
      const styles = workspaceStyles(doc);
      added = await prepareStyles(styles);
      if (sequence !== navigationSequence) { added.forEach(link => link.remove()); return; }
      const content = [...doc.body.childNodes].filter(node =>
        !(node.nodeType === 1 && node.tagName === "SCRIPT"));
      if (typeof workspaceCleanup === "function") workspaceCleanup();
      workspaceCleanup = null;
      [...document.body.childNodes].filter(node => node !== bar).forEach(node => node.remove());
      document.body.append(...content.map(node => document.importNode(node, true)));
      document.body.className = doc.body.className + " has-ariadne-shell";
      document.documentElement.className = doc.documentElement.className;
      document.title = doc.title;
      for (const link of document.querySelectorAll('head link[rel="stylesheet"]')) {
        const path = new URL(link.href).pathname;
        if (!sharedStyles.has(path) && !styles.includes(path)) link.remove();
      }
      currentStyles = styles;
      if (historyMode === "push") history.pushState({ariadneWorkspace: true}, "", url);
      updateNavigation();
      if (url.pathname === "/plugins") workspaceCleanup = window.ariadnePluginWorkspace.mount();
      const main = document.querySelector("main");
      if (main) { main.tabIndex = -1; main.focus({preventScroll: true}); }
      window.scrollTo(0, 0);
    } catch (_error) {
      added.forEach(link => link.remove());
      if (sequence === navigationSequence) {
        if (historyMode === "pop") location.reload();
        else location.assign(url.href);
      }
    } finally { if (sequence === navigationSequence) navigationPending = false; }
  }
  document.addEventListener("click", event => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey ||
        event.shiftKey || event.altKey) return;
    const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
    if (!link || link.target || link.hasAttribute("download")) return;
    const url = new URL(link.href, location.href);
    if (url.origin !== location.origin || url.hash || url.search ||
        !pilotRoutes.has(location.pathname) || !pilotRoutes.has(url.pathname) ||
        url.pathname === location.pathname) return;
    event.preventDefault();
    void navigateWorkspace(url, "push");
  });
  window.addEventListener("popstate", () => {
    if (pilotRoutes.has(location.pathname)) void navigateWorkspace(new URL(location.href), "pop");
    else if (navigationPending) location.reload();
  });
  loadModelControl();refreshRuntime();window.setInterval(refreshRuntime,5000);window.setInterval(loadModelControl,30000);
})();
