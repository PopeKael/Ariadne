window.ariadneWorkspaceRuntime.define("video", function (scope) {
  "use strict";
  const {document, window, fetch} = scope;
  const el = id => document.querySelector("#" + id);
  const form = el("video-form"), button = el("render"), feedback = el("feedback");
  const monitor = window.ariadneJobMonitor(el("video-monitor"), window, fetch, 'video');
  const names = window.ariadneMediaNames(scope);
  let busy = false, runtime = {}, active = localStorage.getItem("ariadne.videoJob"), terminal = null;
  let sourceUrl = null, outputPath = "", polling = false, lastRuntimeCheck = 0;
  let submitting = false, submissionRevision = 0;
  let formats = null, previousMode = 'production';
  const quick = () => el('quality').value === 'quick';
  const canRender = () => Boolean(formats && formats.video_controls_version === 2 && (!quick() || formats.quick_available));
  const conditioning = () => quick() ? 'start' : el('conditioning').value;
  const verifiedSizes = new Set(['288x512','384x640','512x288','384x384','384x512','512x384','384x576','576x384','640x384','512x512','480x640','640x480','768x432','432x768']);
  function selectedSize() {
    const ratio = el('video-ratio').value;
    return (formats?.wan_tiers?.[ratio] || []).find(s => s.tier === el('video-size').value);
  }
  function outputDimensions(size, mode, ratio) {
    if (mode === 'native') return [size.width, size.height];
    if (mode === 'crop') return [size.crop.width, size.crop.height];
    const [a,b] = ratio.split(':').map(Number);
    return a >= b ? [Math.floor(720*a/b), 720] : [720, Math.floor(720*b/a)];
  }
  function rebuildSizes() {
    const ratio = el('video-ratio').value, mode = el('quality').value;
    const previous = el('video-size').value;
    const sizes = quick() ? (formats?.video?.quick?.[ratio] || []) : (formats?.wan_tiers?.[ratio] || []);
    el('video-size').replaceChildren(...sizes.map((s,i) => new Option(
      quick() ? s.width + ' × ' + s.height : s.label + ' · ' + s.width + ' × ' + s.height,
      quick() ? String(i) : s.tier)));
    if (!quick() && sizes.some(s => s.tier === previous)) el('video-size').value = previous;
    else if (!quick()) el('video-size').value = 'balanced';
    if (mode !== previousMode) {
      if (quick()) el('fps').value = '24';
      else if (previousMode === 'quick') el('fps').value = '16';
      previousMode = mode;
    }
    controls();
  }
  function controls() {
    const isQuick = quick(), frameMode = conditioning(), separateEnd = frameMode === 'start_end';
    el('conditioning-options').hidden = isQuick;
    el('conditioning').disabled = isQuick;
    el('end-frame-field').hidden = !separateEnd;
    el('end-image').disabled = !separateEnd;
    el('end-image').required = separateEnd;
    el('conditioning-note').textContent = separateEnd ? 'Provide a separate end image. Both images are centre-cropped.'
      : frameMode === 'loop' ? 'Reuses the source as the end frame. Seamless motion is not guaranteed.'
      : 'Uses the source image as the starting frame.';
    el('native-options').hidden = isQuick;
    el('quick-length').hidden = !isQuick;
    el('duration').disabled = isQuick || el('manual-frames').checked;
    el('fps').disabled = isQuick;
    el('native-frames').disabled = !el('manual-frames').checked || isQuick;
    const ratio = el('video-ratio').value, size = selectedSize();
    const seconds = Number(el('duration').value), fps = Number(el('fps').value);
    const manual = el('manual-frames').checked;
    const frames = isQuick ? Number(el('quick-frames').value || 9) : manual
      ? Number(el('native-frames').value) : 4*Math.ceil(Math.max(0, Math.ceil(seconds*fps)-1)/4)+1;
    let error = '', timingError = '', conditioningError = '';
    if (!canRender()) error = 'The Video Studio backend is unavailable or needs a core restart.';
    else if (!isQuick && ((!manual && (!Number.isFinite(seconds) || seconds < 1 || seconds > 5)) || !Number.isInteger(fps) || fps < 1 || fps > 30))
      timingError = 'Choose 1–5 seconds and a whole playback FPS between 1 and 30.';
    else if (!isQuick && (frames > 81 || frames < 1 || !Number.isInteger(frames) || (frames-1)%4))
      timingError = 'This duration and FPS need more than 81 frames. Reduce either setting.';
    else if (frameMode !== 'start' && frames < 5) conditioningError = 'End conditioning needs at least five generated frames.';
    else if (separateEnd && !el('end-image').files.length) conditioningError = 'Choose an end frame image.';
    el('timing-error').textContent = timingError;
    el('conditioning-error').textContent = conditioningError;
    error = error || timingError || conditioningError;
    el('validation').textContent = error;
    if (isQuick) {
      const s = formats?.video?.quick?.[ratio]?.[Number(el('video-size').value)];
      el('quality-note').textContent = s ? 'LTX native ' + s.width + ' × ' + s.height + ' · 24 fps' : '';
    } else if (size) {
      const output = outputDimensions(size, el('output-mode').value, ratio);
      const exactVerified = ratio === '9:16' && size.tier === 'balanced' && frames === 41 && fps === 8
        && frameMode === 'loop' && el('output-mode').value === 'standard';
      const shortVerified = frames === 5 && fps === 8 && frameMode === 'start' && el('output-mode').value === 'native'
        && verifiedSizes.has(size.width + 'x' + size.height);
      el('quality-note').textContent = 'Generate ' + size.width + ' × ' + size.height + ' → output ' + output[0] + ' × ' + output[1]
        + ' · ' + (exactVerified || shortVerified ? 'Hardware verified for these settings' : 'Experimental for these settings');
    }
    el('frame-info').textContent = frames + ' generated frames · ' + fps + ' fps playback · '
      + (fps > 0 ? (frames/fps).toFixed(3) : '—') + ' s actual';
    button.disabled = busy || runtime.state !== 'online' || !canRender() || Boolean(error);
  }
  ['quality','video-ratio'].forEach(id => el(id).addEventListener('change', rebuildSizes));
  ['conditioning','manual-frames','end-image'].forEach(id => el(id).addEventListener('change', controls));
  ['duration','fps','video-size','quick-frames','output-mode','native-frames'].forEach(id => el(id).addEventListener('input', controls));
  el('native-frames').replaceChildren(...Array.from({length: 21}, (_, i) => new Option(String(4*i+1), String(4*i+1))));
  el('native-frames').value = '41';
  fetch('/api/media/formats', {cache:'no-store'}).then(r => r.json()).then(data => {
    formats = data;
    const quickOption = [...el('quality').options].find(o => o.value === 'quick');
    quickOption.disabled = !data.quick_available;
    el('quick-frames').replaceChildren(...data.quick_frames.map(n => new Option(n + ' frames · ' + (n/24).toFixed(3) + ' s', String(n))));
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
      el("download").href = url + "&download=1"; el("download").download = r.filename;
      el("download").hidden = false; el("location").hidden = false; outputPath = r.path || "";
      el("summary").textContent = `${r.width} × ${r.height} · ${r.aspect_ratio} · ${r.duration?.toFixed(3)}s · ${r.frames} frames · ${r.fps} fps\nAudio: ${r.audio_present ? "present" : "none"} · ${r.model} · seed ${r.seed}\nGeneration: ${job.generation_seconds ?? "unrecorded"}s · Total: ${job.elapsed_seconds}s\n${r.path}\n${r.resource_status}`;
    }
  }
  async function refresh() {
    if (polling) return;
    polling = true;
    const revision = submissionRevision;
    try {
      const [s,j] = await Promise.all([
        Date.now() - lastRuntimeCheck >= 5000
          ? fetch("/api/video/runtime",{cache:"no-store"}).then(r=>r.json()) : Promise.resolve(runtime),
        fetch(active ? "/api/video/job/" + active : "/api/video/job",{cache:"no-store"}).then(r=>r.json())
      ]);
      if (submitting || revision !== submissionRevision) return;
      if (s !== runtime) lastRuntimeCheck = Date.now();
      runtime = s || {};
      el("video-state").textContent = runtime.lifecycle_state || runtime.state || "Unknown";
      media.render(runtime);
      // Keep creative settings available while the shared GPU is released.
      el('media-tools').hidden = false;
      if (active && !j.job) {
        active = null; busy = false; localStorage.removeItem("ariadne.videoJob");
        feedback.textContent = "Job unavailable. Check the Videos folder before retrying.";
      } else if (j.job && (active || busy || ['queued','running','completed'].includes(j.job.state))
          && (!terminal || j.job.id !== terminal || busy)) show(j.job);
      controls();
    } catch (error) {
      if (error.name !== "AbortError") feedback.textContent = "Reconnecting to job status…";
    } finally { polling = false; }
  }
  let librarySource = false;
  window.ariadneVRL.mount(el("source"), async item => {
    if (!item) {
      if (librarySource) { el("source").value = ""; el("source").dispatchEvent(new Event("change")); }
      librarySource = false; return;
    }
    const response = await fetch("/vrl/api/v1/assets/" + item.id + "/content");
    if (!response.ok) throw new Error("Reference unavailable.");
    const blob = await response.blob(), transfer = new DataTransfer();
    const ext = {"image/png":"png","image/jpeg":"jpg","image/webp":"webp"}[blob.type] || "png";
    transfer.items.add(new File([blob], "vrl-" + item.id + "." + ext, {type:blob.type}));
    el("source").files = transfer.files; librarySource = true;
    el("source").dispatchEvent(new Event("change"));
  });
  form.addEventListener("submit", async event => {
    event.preventDefault(); if (busy || !canRender() || button.disabled) return;
    const data = new FormData(form);
    data.set('conditioning', conditioning());
    if (conditioning() !== 'start_end') data.delete('end_image');
    for (const [key, value] of Object.entries(names.values())) data.set(key, value);
    if (!quick()) {
      data.delete('size_index'); data.set('native_controls', '1');
      data.set('tier', el('video-size').value); data.set('output_mode', el('output-mode').value);
      data.set('timing_mode', el('manual-frames').checked ? 'frames' : 'duration');
      if (el('manual-frames').checked) data.set('frames', el('native-frames').value);
      else data.delete('frames');
    } else {
      data.set('size_index', el('video-size').value || '0');
      data.delete('duration'); data.set('frames', el('quick-frames').value || '9'); data.set('fps','24');
    }
    active = crypto.randomUUID().replaceAll("-","");
    data.set("request_id",active); localStorage.setItem("ariadne.videoJob",active);
    busy = true; submitting = true; submissionRevision++; button.disabled = true; terminal = null;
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
    finally { submitting = false; submissionRevision++; void refresh(); }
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
