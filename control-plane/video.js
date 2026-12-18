(function () {
  "use strict";
  const form = document.querySelector("#video-form");
  const button = document.querySelector("#render");
  const feedback = document.querySelector("#feedback");
  const result = document.querySelector("#result");
  let busy = false;
  async function refresh() {
    try {
      const [status, jobs] = await Promise.all([
        fetch("/api/status", {cache: "no-store"}).then(r => r.json()),
        fetch("/api/video/job", {cache: "no-store"}).then(r => r.json())
      ]);
      const state = status.interactive_ai?.wan2gp?.state;
      const job = jobs.job;
      busy = ["queued", "running"].includes(job?.state);
      document.querySelector("#video-state").textContent = state || "Unknown";
      button.disabled = state !== "online" || busy;
      if (job) {
        feedback.textContent = job.result?.message || job.stage;
        if (job.state === "completed" && job.result?.filename) {
          const url = "/api/video/output?filename=" + encodeURIComponent(job.result.filename);
          if (result.getAttribute("src") !== url) result.src = url;
          result.hidden = false;
        }
      }
    } catch (error) {
      button.disabled = true;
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
    } catch (error) {
      feedback.textContent = error.message;
    } finally { void refresh(); }
  });
  void refresh();
  window.setInterval(refresh, 5000);
})();
