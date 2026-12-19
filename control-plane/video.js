window.ariadneWorkspaceRuntime.define("video", function (scope) {
  "use strict";
  const {document, window, fetch} = scope;
  const el = id => document.querySelector("#" + id);
  const form = el("video-form"), button = el("render"), feedback = el("feedback");
  const monitor = window.ariadneJobMonitor(el("video-monitor"), window, fetch, 'video');
  const names = window.ariadneMediaNames(scope);
  let busy = false, runtime = {}, active = localStorage.getItem("ariadne.videoJob"), terminal = null;
  let sourceUrl = null, outputPath = "", polling = false, lastRuntimeCheck = 0;
  function controls() {
    const prod = el("quality").value === "production";
    el("duration").min = prod ? "5" : "1";
    if (prod) el("duration").value = "5";
    el("quality-note").textContent = prod
      ? "Generates 640 × 384, crops to 16:9 and upscales to 1280 × 720 with Lanczos. Native 720p is unverified."
      : "Draft uses native resolution and remains silent unless a soundtrack is attached.";
    const seconds = Number(el("duration").value);
    const frames = 4 * Math.ceil(Math.max(0, Math.ceil(seconds * 16) - 1) / 4) + 1;
    el("frame-info").textContent = `Native 16 fps · ${frames} generated frames. Playback rate conversion preserves duration using frame duplication or removal.`;
  }
  ["quality","duration","fps"].forEach(id => el(id).addEventListener("input", controls));
  controls();
  el("source").addEventListener("change", () => {
    if (sourceUrl) URL.revokeObjectURL(sourceUrl);
    const file = el("source").files[0];
    el('media-name').placeholder = file ? file.name.replace(/\.[^.]+$/, '') : 'Inherit source image name';
    sourceUrl = file ? URL.createObjectURL(file) : null;
    if (sourceUrl) el("source-preview").src = sourceUrl;
    el("source-preview").hidden = !sourceUrl;
    el("result").hidden = true;
  });
  function show(job) {
    if (!job || (terminal === job.id && ["queued","running"].includes(job.state))) return;
    busy = ["queued","running"].includes(job.state);
    monitor.render(job);
    el("cancel").hidden = !busy;
    button.disabled = busy || runtime.state !== "online";
    if (busy) {
      active = job.id;
      localStorage.setItem("ariadne.videoJob", active);
      feedback.textContent = "Rendering in the background. You can reconnect after leaving.";
      return;
    }
    terminal = job.id; active = null;
    localStorage.removeItem("ariadne.videoJob");
    const r = job.result || {};
    feedback.textContent = r.message || job.stage;
    if (job.state === "completed" && r.filename) {
      const url = "/api/video/output?filename=" + encodeURIComponent(r.filename);
      if (el("result").getAttribute("src") !== url) el("result").src = url;
      el("result").hidden = false; el("source-preview").hidden = true;
      el("download").href = url; el("download").download = r.filename;
      el("download").hidden = false; el("location").hidden = false; outputPath = r.path || "";
      el("summary").textContent = `${r.width} × ${r.height} · ${r.aspect_ratio} · ${r.duration?.toFixed(3)}s · ${r.frames} frames · ${r.fps} fps\nAudio: ${r.audio_present ? "present" : "none"} · ${r.model} · seed ${r.seed}\nGeneration: ${job.generation_seconds ?? "unrecorded"}s · Total: ${job.elapsed_seconds}s\n${r.path}\n${r.resource_status}`;
    }
  }
  async function refresh() {
    if (polling) return;
    polling = true;
    try {
      const [s,j] = await Promise.all([
        Date.now() - lastRuntimeCheck >= 5000
          ? fetch("/api/video/runtime",{cache:"no-store"}).then(r=>r.json()) : Promise.resolve(runtime),
        fetch(active ? "/api/video/job/" + active : "/api/video/job",{cache:"no-store"}).then(r=>r.json())
      ]);
      if (s !== runtime) lastRuntimeCheck = Date.now();
      runtime = s || {};
      el("video-state").textContent = runtime.lifecycle_state || runtime.state || "Unknown";
      media.render(runtime);
      if (active && !j.job) {
        active = null; busy = false; localStorage.removeItem("ariadne.videoJob");
        feedback.textContent = "Job unavailable. Check the Videos folder before retrying.";
      } else if (j.job && (!terminal || j.job.id !== terminal || busy)) show(j.job);
      button.disabled = runtime.state !== "online" || busy;
    } catch (error) {
      if (error.name !== "AbortError") feedback.textContent = "Reconnecting to job status…";
    } finally { polling = false; }
  }
  form.addEventListener("submit", async event => {
    event.preventDefault(); if (busy) return;
    const data = new FormData(form);
    for (const [key, value] of Object.entries(names.values())) data.set(key, value);
    data.set("width", el("quality").value === "small" ? "576" : "640"); data.set("height","384");
    if (el("quality").value === "small") data.set("quality","draft");
    active = crypto.randomUUID().replaceAll("-","");
    data.set("request_id",active); localStorage.setItem("ariadne.videoJob",active);
    busy = true; button.disabled = true; terminal = null;
    el("download").hidden = true; el("location").hidden = true; el("summary").textContent = "";
    el("result").hidden = true; el("source-preview").hidden = !sourceUrl;
    try {
      const response = await fetch("/api/video/generate",{method:"POST",body:data});
      const payload = await response.json();
      if (!response.ok || !payload.ok) {
        active = null; busy = false; localStorage.removeItem("ariadne.videoJob");
        throw new Error(payload.message || "Video request failed.");
      }
      show(payload.job);
    } catch (error) { feedback.textContent = error.message; }
    finally { void refresh(); }
  });
  el("cancel").addEventListener("click", async () => {
    if (!active) return;
    try {
      const response = await fetch("/api/video/job/" + active + "/cancel",{method:"POST"});
      const payload = await response.json();
      feedback.textContent = payload.message; el("cancel").disabled = response.ok;
    } catch (error) { feedback.textContent = error.message; }
  });
  el("location").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(outputPath); feedback.textContent = "Output path copied."; }
    catch (_error) { feedback.textContent = outputPath; }
  });
  const media = window.ariadneMediaWorkspace.create(scope,"renderer",refresh);
  media.resume({launch:scope.launch});
  window.setInterval(refresh,1000);
  return {suspend:media.suspend,resume:media.resume,discardOnLeave:()=>true};
});
