(function () {
  "use strict";
  window.ariadneMediaWorkspace = {create(scope, workload, refresh) {
    const {document, window: view, fetch} = scope;
    const banner = document.querySelector("#media-preparation");
    const message = document.querySelector("#media-preparation-message");
    const elapsed = document.querySelector("#media-preparation-time");
    const title = document.querySelector("#media-preparation-title");
    const tools = document.querySelector("#media-tools");
    const startButton = document.querySelector("#media-start");
    const stopButton = document.querySelector("#media-stop");
    const endpoint = workload === "image" ? "/api/image" : "/api/wan2gp";
    let session = null, heartbeat = null, starting = false, stopping = false, active = false, state = "unknown", actionError = "";
    let clock = null;
    function updateElapsed() {
      if (!elapsed || !clock) return;
      const seconds = Math.max(0, Math.floor(clock.seconds + (Date.now() - clock.at) / 1000));
      elapsed.textContent = `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, "0")}s elapsed` +
        (clock.idle != null && clock.idle >= 90 ? " · No recent backend log activity. Check the Host native-comfy log if startup does not finish." : "");
    }
    view.setInterval(updateElapsed, 1000);
    async function sessionAction(id, action) {
      const response = await fetch("/api/media/workspace", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({workload, action, session_id: id}), keepalive: true});
      if (!response.ok) {
        const error = new Error("Workspace registration failed.");
        error.status = response.status;
        throw error;
      }
    }
    let renewing = false;
    async function renew() {
      const current = session;
      if (!active || !current || renewing) return;
      renewing = true;
      try {
        await current.ready;
        await sessionAction(current.id, "heartbeat");
      } catch (error) {
        if (error.status === 409 && active && session === current) {
          try {
            await sessionAction(current.id, "open");
            if (!active || session !== current) await sessionAction(current.id, "close");
          } catch (_) { /* Retry on the next heartbeat. */ }
        }
      } finally { renewing = false; }
    }
    function render(payload = {}) {
      state = String(payload.state || "unknown").toLowerCase();
      const ready = state === "online";
      banner.hidden = ready && !actionError && !stopping;
      tools.hidden = !ready || stopping;
      const progress = state === "starting" ? payload.startup : null;
      if (title) title.textContent = state === "error" ? "Startup needs attention" : state === "offline" ? "Process stopped" : "Preparing the workspace";
      if (progress) clock = {seconds: Number(progress.elapsed_seconds || 0), at: Date.now(), idle: progress.log_idle_seconds};
      else if (!starting) clock = null;
      if (elapsed) { elapsed.hidden = !clock; updateElapsed(); }
      message.textContent = stopping ? "Stopping ComfyUI and releasing the GPU…" :
        actionError || (ready ? "Ready" : progress?.stage || payload.detail || "Preparing the shared GPU and starting ComfyUI…");
      startButton.disabled = starting || stopping || ready || state === "starting";
      stopButton.disabled = stopping || (!ready && state !== "starting") || payload.lifecycle_state === "BUSY";
    }
    async function start() {
      if (!active || starting) return;
      starting = true;
      clock = {seconds: 0, at: Date.now(), idle: null};
      if (elapsed) { elapsed.hidden = false; updateElapsed(); }
      actionError = "";
      banner.hidden = false;
      tools.hidden = true;
      message.textContent = "Preparing GPU handover and starting ComfyUI…";
      startButton.disabled = true;
      try {
        if (!session) throw new Error("Workspace registration is unavailable. Return to Create and reopen it.");
        await session.ready;
        if (!active) return;
        const response = await fetch(endpoint + "/start", {method: "POST",
          headers: {"Content-Type": "application/json"}, body: "{}"});
        const payload = await response.json();
        if (!response.ok || payload.ok === false || payload.state === "error")
          throw new Error(payload.message || payload.detail || "Startup failed.");
        await refresh();
      } catch (error) {
        actionError = error.message;
        banner.hidden = false;
        message.textContent = actionError;
        startButton.disabled = false;
      } finally { starting = false; }
    }
    async function stop() {
      if (stopping) return;
      stopping = true;
      actionError = "";
      stopButton.disabled = true;
      banner.hidden = false;
      message.textContent = "Stopping ComfyUI and releasing the GPU…";
      try {
        const response = await fetch(endpoint + "/stop", {method: "POST",
          headers: {"Content-Type": "application/json"}, body: "{}"});
        const payload = await response.json();
        if (!response.ok || payload.ok === false) throw new Error(payload.message || payload.detail || "Stop failed.");
      } catch (error) {
        actionError = error.message;
        message.textContent = actionError;
      } finally {
        stopping = false;
        await refresh();
      }
    }
    function suspend() {
      active = false;
      if (heartbeat !== null) view.clearInterval(heartbeat);
      heartbeat = null;
      const previous = session;
      session = null;
      if (previous) void previous.ready.then(() => sessionAction(previous.id, "close")).catch(() => {});
    }
    function resume({launch = false} = {}) {
      if (active) { if (launch) void start(); return; }
      active = true;
      const id = crypto.randomUUID().replaceAll("-", "");
      session = {id, ready: sessionAction(id, "open")};
      session.ready.catch(error => { message.textContent = error.message; });
      heartbeat = view.setInterval(() => void renew(), 5000);
      if (launch) void start();
      void refresh();
    }
    startButton.addEventListener("click", () => void start());
    stopButton.addEventListener("click", () => void stop());
    view.addEventListener("pagehide", suspend);
    view.addEventListener("pageshow", () => void renew());
    document.addEventListener?.("visibilitychange", () => {
      if (document.visibilityState === "visible") void renew();
    });
    return {render, resume, suspend};
  }};
})();
