window.ariadneWorkspaceRuntime.define("video", function (scope) {
  "use strict";
  const {document, window, fetch} = scope;
  const el = id => document.querySelector("#" + id);
  const form = el("video-form"), button = el("render"), feedback = el("feedback");
  const monitor = window.ariadneJobMonitor(el("video-monitor"), window, fetch, 'video');
  const names = window.ariadneMediaNames(scope);
  let busy = false, runtime = {}, active = localStorage.getItem("ariadne.videoJob"), terminal = null;
  let sourceUrl = null, outputPath = "", polling = false, lastRuntimeCheck = 0;
  let formats = null, previousMode = 'production';
  const canRender = () => Boolean(formats) && (el('quality').value !== 'quick' || formats.quick_available);
  const custom = () => el('quality').value !== 'quick' && el('native-controls').checked;
  const conditioning = () => el('quality').value === 'quick' ? 'start' : (el('conditioning').value || 'start');
  function outputDimensions(size, mode, ratio) {
    if (mode === 'native') return [size.width, size.height];
    if (mode === 'crop') return [size.crop.width, size.crop.height];
    const [a,b] = ratio.split(':').map(Number);
    return a >= b ? [720*a/b, 720] : [720, 720*b/a];
  }
  function nativeChoices(ratio) {
    const tiers = formats?.wan_tiers?.[ratio] || [];
    const extra = (formats?.wan_native?.[ratio] || []).flatMap((size, index) =>
      tiers.some(t => t.width === size.width && t.height === size.height) ? [] :
        [{...size, tier: `size:${index}`, label: 'Additional native'}]);
    return [...tiers, ...extra];
  }
  function rebuildSizes() {
    const mode = el('quality').value, ratio = el('video-ratio').value;
    if (mode !== previousMode) {
      if (mode === 'quick') el('fps').value = '24';
      else if (previousMode === 'quick') el('fps').value = '16';
      previousMode = mode;
    }
    el('native-controls-label').hidden = mode === 'quick';
    el('native-options').hidden = !custom();
    el('video-size-label').textContent = custom() ? 'Native generation preset' : 'Resolution';
    const sizes = (custom() ? nativeChoices(ratio) : formats?.video?.[mode]?.[ratio]) || [];
    el('video-size').replaceChildren(...sizes.map((s, i) => new Option(
      custom() ? `${s.label} · ${s.width} × ${s.height} · ${s.evidence}` :
      mode === 'production' ? `${s.output_width} × ${s.output_height} · upscale from ${s.width} × ${s.height}`
        : `${s.width} × ${s.height} · native`, custom() ? s.tier : String(i))));
    controls();
  }
  function controls() {
    const prod = el("quality").value === "production";
    const quick = el('quality').value === 'quick';
    const frameMode = conditioning(), separateEnd = frameMode === 'start_end';
    el('conditioning-options').hidden = quick;
    el('conditioning').disabled = quick;
    el('end-frame-field').hidden = !separateEnd;
    el('end-image').disabled = !separateEnd;
    el('end-image').required = separateEnd;
    el('conditioning-note').textContent = separateEnd
      ? 'Provide a separate end image. Both images are centre-cropped to the generation dimensions.'
      : frameMode === 'loop'
      ? 'Reuses the source as the end frame. A seamless motion transition is not guaranteed.'
      : 'Uses the source image as the starting frame.';
    if (frameMode !== 'start') {
      const first = [...el('native-frames').options].find(o => o.value === '1');
      if (first) first.disabled = true;
      if (el('native-frames').value === '1') el('native-frames').value = '5';
    } else {
      const first = [...el('native-frames').options].find(o => o.value === '1');
      if (first) first.disabled = false;
    }
    el('quick-length').hidden = !quick;
    el('duration').disabled = quick || custom();
    el('fps').disabled = quick;
    el("duration").min = prod ? "5" : "1";
    if (prod) el("duration").value = "5";
    const ratio = el('video-ratio').value, index = Number(el('video-size').value || 0);
    const size = custom() ? nativeChoices(ratio).find(s => s.tier === el('video-size').value)
      : formats?.video?.[el('quality').value]?.[ratio]?.[index];
    const output = custom() && size ? outputDimensions(size, el('output-mode').value, ratio) : null;
    el('quality-note').textContent = custom() && size
      ? `Generate ${size.width} × ${size.height} → output ${output[0]} × ${output[1]}. ${size.evidence}.`
        + (el('output-mode').value !== 'native' && (size.crop.width !== size.width || size.crop.height !== size.height) ? ' Centre crop applied.' : '')
      : quick
      ? (formats?.quick_available ? 'LTX 2B · 24 native fps · no upscale or frame-rate conversion.' : 'LTX 2B model files are unavailable.')
      : prod && size ? `Wan generates ${size.width} × ${size.height} and upscales to ${size.output_width} × ${size.output_height}.`
        + (el('video-ratio').value === '16:9' ? ' The source is cropped to 16:9 first.' : '')
      : 'Draft uses native resolution. Soundtrack attachment is optional.';
    const seconds = Number(el("duration").value);
    const frames = 4 * Math.ceil(Math.max(0, Math.ceil(seconds * 16) - 1) / 4) + 1;
    const selectedFrames = Number(el('native-frames').value || 41), fps = Number(el('fps').value);
    el("frame-info").textContent = custom() ? `${selectedFrames} generated frames · ${fps} fps playback · ${fps > 0 ? (selectedFrames/fps).toFixed(3) : '—'} s`
      : quick ? `${el('quick-frames').value || 9} frames at 24 fps · native playback`
      : `Native 16 fps · ${frames} generated frames. Playback conversion duplicates or removes frames.`;
    if (!custom() && size) el('quality-note').textContent += ` Generation ${size.width} × ${size.height} · output ${size.output_width} × ${size.output_height}.`;
    button.disabled = busy || runtime.state !== 'online' || !canRender();
  }
  ['quality','video-ratio','native-controls'].forEach(id => el(id).addEventListener('change', rebuildSizes));
  el('conditioning').addEventListener('change', controls);
  ['duration','fps','video-size','quick-frames','output-mode','native-frames'].forEach(id => el(id).addEventListener('input', controls));
  el('native-frames').replaceChildren(...Array.from({length: 21}, (_, i) => new Option(String(4*i+1), String(4*i+1))));
  el('native-frames').value = '41';
  fetch('/api/media/formats').then(r => r.json()).then(data => {
    formats = data;
    const quickOption = [...el('quality').options].find(o => o.value === 'quick');
    quickOption.disabled = !data.quick_available;
    el('quick-frames').replaceChildren(...data.quick_frames.map(n => new Option(`${n} frames · ${(n/24).toFixed(3)} s`, String(n))));
    rebuildSizes();
  }).catch(() => { el('quality-note').textContent = 'Format catalogue unavailable. Reload to retry.'; });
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
    button.disabled = busy || runtime.state !== "online" || !canRender();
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
      button.disabled = runtime.state !== "online" || busy || !canRender();
    } catch (error) {
      if (error.name !== "AbortError") feedback.textContent = "Reconnecting to job status…";
    } finally { polling = false; }
  }
  form.addEventListener("submit", async event => {
    event.preventDefault(); if (busy || !canRender()) return;
    const data = new FormData(form);
    data.set('conditioning', conditioning());
    if (conditioning() !== 'start_end') data.delete('end_image');
    for (const [key, value] of Object.entries(names.values())) data.set(key, value);
    data.set('size_index', el('video-size').value || '0');
    if (custom()) {
      const choice = el('video-size').value;
      if (choice.startsWith('size:')) data.set('size_index', choice.slice(5));
      else { data.delete('size_index'); data.set('tier', choice); }
      data.set('native_controls', '1'); data.set('output_mode', el('output-mode').value);
      data.set('frames', el('native-frames').value); data.delete('duration');
    }
    if (el('quality').value === 'quick') {
      data.delete('duration'); data.set('frames', el('quick-frames').value || '9'); data.set('fps','24');
    }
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
