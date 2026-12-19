window.ariadneJobMonitor = function (root, scopeWindow = window, fetchJob = null, media = '') {
  if (!root) return {render() {}};
  root.innerHTML = '<strong data-status role="status"></strong><p data-stage></p><progress style="width:100%"></progress><p data-time></p><details open><summary>Diagnostic log</summary><pre style="white-space:pre-wrap;max-height:12rem;overflow:auto" data-log></pre></details>';
  const status = root.querySelector('[data-status]'), stage = root.querySelector('[data-stage]');
  const bar = root.querySelector('progress'), clock = root.querySelector('[data-time]');
  if (fetchJob && media) {
    const history = document.createElement('details');
    history.innerHTML = '<summary>Previous jobs</summary><select aria-label="Previous job"></select><pre style="white-space:pre-wrap"></pre>';
    root.append(history);
    const select = history.querySelector('select'), output = history.querySelector('pre');
    async function loadHistory() {
      try {
        const response = await fetchJob(`/api/${media}/job-history`);
        const data = await response.json();
        select.replaceChildren(new Option('Choose a job', ''));
        for (const job of data.jobs || []) select.add(new Option(`${new Date(job.started_at*1000).toLocaleString()} · ${job.state}`, job.id));
      } catch (_) { /* History can be retried by reopening. */ }
    }
    history.addEventListener('toggle', () => { if (history.open) void loadHistory(); });
    select.addEventListener('change', async () => {
      if (!select.value) return;
      try {
        const url = media === 'image' ? `/api/image/generation/${select.value}` : `/api/video/job/${select.value}`;
        const data = await (await fetchJob(url)).json();
        output.textContent = JSON.stringify(data.job, null, 2);
      } catch (error) { output.textContent = error.message; }
    });
  }
  let current = null, lastLogKey = '';
  function tick() {
    if (!current) return;
    const busy = ['queued', 'running'].includes(current.state);
    const seconds = busy ? Math.max(0, Date.now()/1000 - current.started_at) : current.elapsed_seconds;
    let eta = '';
    const samples = (current.events || []).filter(e => e.step != null && e.step > 0);
    if (busy && current.step > 1 && samples.length > 1) {
      const first = samples[0], last = samples[samples.length-1];
      if (last.step > first.step && last.at > first.at && current.total_steps > current.step)
        eta = ` · sampling estimate ${Math.ceil((last.at-first.at)/(last.step-first.step)*(current.total_steps-current.step))}s remaining`;
    }
    clock.textContent = `${Math.floor(seconds || 0)}s elapsed${eta}`;
  }
  scopeWindow.setInterval(tick, 1000);
  return {render(job) {
    if (!job) return;
    current = job; root.hidden = false;
    status.textContent = ({completed:'Completed', error:'Failed', cancelled:'Cancelled'})[job.state] || 'Running';
    if (!['queued','running'].includes(job.state)) status.textContent += ` · ${job.elapsed_seconds}s total`;
    if (job.result?.resource_status) status.textContent += ` · ${job.result.resource_status}`;
    stage.textContent = job.stage + (job.step != null ? ` · step ${job.step} of ${job.total_steps}` : '');
    if (job.step != null && job.total_steps) { bar.max = job.total_steps; bar.value = job.step; }
    else if (job.state === 'completed') { bar.max = 1; bar.value = 1; }
    else bar.removeAttribute('value');
    const logKey = `${job.id}:${job.state}:${job.events?.length}`;
    if (logKey !== lastLogKey) {
    lastLogKey = logKey;
    root.querySelector('[data-log]').textContent = (job.events || []).map(e =>
      `${new Date(e.at*1000).toLocaleTimeString()} · ${e.stage}${e.step != null ? ` ${e.step}/${e.total_steps}` : ''}`).join('\n') + (job.result?.message ? '\n' + job.result.message : '');
    if (job.stage_timings?.length) root.querySelector('[data-log]').textContent += '\n\nStage durations\n' +
      job.stage_timings.map(e => `${e.stage} · ${e.seconds}s`).join('\n');
    }
    tick();
  }};
};

window.ariadneMediaNames = function (scope) {
  const {document, fetch} = scope;
  const field = id => document.querySelector('#' + id);
  const creator = field('media-creator'), project = field('media-project-default'), name = field('media-name');
  if (!creator || !project || !name) return {values: () => ({})};
  fetch('/api/media/defaults').then(r => r.json()).then(data => {
    if (!creator.value) creator.value = data.defaults?.creator || '';
    if (!project.value) project.value = data.defaults?.project || '';
  }).catch(() => {});
  field('media-save-defaults').addEventListener('click', async () => {
    const status = field('media-default-status');
    try {
      const response = await fetch('/api/media/defaults', {method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({creator:creator.value, project:project.value})});
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.message || 'Could not save defaults.');
      status.textContent = 'Defaults saved.';
    } catch (error) { status.textContent = error.message; }
  });
  return {values: () => ({asset_name:name.value, creator:creator.value, project:project.value})};
};

window.ariadneImageFormats = function (scope, model, size, ratio) {
  if (!ratio) return;
  let catalog = null;
  function update(infer = false) {
    const formats = catalog?.images?.[model.value];
    if (!formats) return;
    const old = size.value;
    if (infer) {
      const match = Object.entries(formats).find(([,sizes]) => sizes.some(s => `${s.width}x${s.height}` === old));
      if (match) ratio.value = match[0];
    }
    const sizes = formats[ratio.value] || [];
    size.replaceChildren(...sizes.map(s => new Option(`${s.width} × ${s.height}`, `${s.width}x${s.height}`)));
    if (sizes.some(s => `${s.width}x${s.height}` === old)) size.value = old;
  }
  ratio.addEventListener('change', () => update());
  model.addEventListener('change', () => update(true));
  scope.fetch('/api/media/formats').then(r => r.json()).then(data => { catalog = data; update(true); }).catch(() => {});
  return {refresh: () => update(true)};
};
