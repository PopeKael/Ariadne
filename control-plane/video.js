window.ariadneWorkspaceRuntime.define("video", function (scope) {
  "use strict";
  const {document, window, fetch} = scope;
  const form = document.querySelector("#video-form");
  const button = document.querySelector("#render");
  const feedback = document.querySelector("#feedback");
  const result = document.querySelector("#result");
  let busy = false;
  async function refresh() {
    try {
      const [status, jobs] = await Promise.all([
        fetch("/api/video/runtime", {cache: "no-store"}).then(r => r.json()),
        fetch("/api/video/job", {cache: "no-store"}).then(r => r.json())
      ]);
      const runtime = status || {};
      const job = jobs.job;
      busy = ["queued", "running"].includes(job?.state);
      document.querySelector("#video-state").textContent = runtime.lifecycle_state || runtime.state || "Unknown";
      media.render(runtime);
      button.disabled = runtime.state !== "online" || busy;
      if (job) {
        feedback.textContent = job.result?.message || job.stage;
        if (job.state === "completed" && job.result?.filename) {
          const url = "/api/video/output?filename=" + encodeURIComponent(job.result.filename);
          if (result.getAttribute("src") !== url) result.src = url;
          result.hidden = false;
        }
      }
    } catch (error) {
      if (error.name === "AbortError") return;
      button.disabled = true;
      media.render({state: "error", detail: `Cannot read Video runtime status. Check Ariadne connectivity and retry. ${error.message}`});
      feedback.textContent = error.message;
    }
  }
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (busy) return;
    button.disabled = true;
    const data = new FormData(form);
    const [width, height] = document.querySelector("#size").value.split("x");
    data.set("width", width); data.set("height", height);
    data.set("request_id", crypto.randomUUID().replaceAll("-", ""));
    try {
      const response = await fetch("/api/video/generate", {method: "POST", body: data});
      const payload = await response.json();
      if (!response.ok || !payload.ok) throw new Error(payload.message || "Video request failed.");
      feedback.textContent = payload.job.stage;
    } catch (error) { feedback.textContent = error.message; }
    finally { void refresh(); }
  });
  const media = window.ariadneMediaWorkspace.create(scope, "renderer", refresh);
  media.resume({launch: scope.launch});
  window.setInterval(refresh, 5000);
  return {suspend: media.suspend, resume: media.resume, discardOnLeave: () => true};
});
