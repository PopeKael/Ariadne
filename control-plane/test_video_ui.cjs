const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {execFileSync} = require('node:child_process');
const catalogue = JSON.parse(execFileSync('python', ['-c',
  'import json, media_formats; print(json.dumps(media_formats.catalogue()))'], {cwd: __dirname, encoding: 'utf8'}));
const fields = new Map(), requests = [], storage = new Map();
class Option {
  constructor(text, value) { this.text = text; this.value = value; }
}
function field(id) {
  if (!fields.has(id)) fields.set(id, {
    value: '', checked: false, options: [], events: {}, hidden: false,
    addEventListener(name, fn) { this.events[name] = fn; },
    replaceChildren(...options) { this.options = options; this.value = options[0]?.value || ''; },
    getAttribute() { return null; },
  });
  return fields.get(id);
}
const el = id => field('#' + id);
Object.assign(el('quality'), {value: 'production', options: [new Option('Quick', 'quick')]});
el('video-ratio').value = '16:9';
el('duration').value = '5';
el('fps').value = '16';
el('output-mode').value = 'native';
class FormData {
  constructor() { this.values = new Map(); }
  set(k,v) { this.values.set(k,v); }
  delete(k) { this.values.delete(k); }
}
const fetch = async (url, options) => {
  if (url === '/api/media/formats') return {json: async () => catalogue};
  if (url === '/api/video/runtime') return {json: async () => ({state: 'online'})};
  if (url === '/api/video/job') return {json: async () => ({job: null})};
  if (url === '/api/video/generate') {
    requests.push(options.body);
    return {ok: false, json: async () => ({ok: false, message: 'Mock request'})};
  }
  throw Error('Unexpected request ' + url);
};
const sandbox = {
  document: {querySelector: field}, fetch, Option, FormData,
  crypto: {randomUUID: () => 'a'.repeat(32)},
  localStorage: {getItem: k => storage.get(k), setItem: (k,v) => storage.set(k,v), removeItem: k => storage.delete(k)},
  window: {setInterval() {}, ariadneJobMonitor: () => ({render() {}}),
    ariadneMediaNames: () => ({values: () => ({})}),
    ariadneMediaWorkspace: {create: () => ({resume() {}, suspend() {}, render() {}})}},
};
sandbox.window.ariadneWorkspaceRuntime = {define(_name, factory) { factory(sandbox); }};
vm.runInNewContext(fs.readFileSync(__dirname + '/video.js', 'utf8'), sandbox);
(async () => {
  await new Promise(resolve => setImmediate(resolve));
  assert.match(el('quality-note').textContent, /640 × 384.*1280 × 720/);
  assert.equal(el('end-image').disabled, true);
  el('conditioning').value = 'start_end';
  el('conditioning').events.change();
  assert.equal(el('end-frame-field').hidden, false);
  assert.equal(el('end-image').required, true);
  el('conditioning').value = 'loop';
  el('conditioning').events.change();
  assert.equal(el('end-image').disabled, true);
  assert.match(el('conditioning-note').textContent, /Reuses/);
  el('native-controls').checked = true;
  el('native-controls').events.change();
  for (const ratio of catalogue.ratios) {
    el('video-ratio').value = ratio;
    el('video-ratio').events.change();
    assert.deepEqual(el('video-size').options.slice(0, 3).map(o => o.value), ['rough', 'balanced', 'quality']);
    for (const tier of catalogue.wan_tiers[ratio]) {
      el('video-size').value = tier.tier;
      for (const mode of ['native', 'crop', 'standard']) {
        el('output-mode').value = mode;
        el('output-mode').events.input();
        assert.ok(el('quality-note').textContent.includes(`${tier.width} × ${tier.height}`));
        assert.ok(el('quality-note').textContent.includes('output '));
      }
    }
  }
  el('video-ratio').value = '9:16';
  el('video-ratio').events.change();
  assert.deepEqual(el('video-size').options.slice(0, 3).map(o => o.value), ['rough', 'balanced', 'quality']);
  assert.match(el('video-size').options[0].text, /Rough Draft/);
  el('video-size').value = 'balanced';
  el('output-mode').value = 'crop';
  el('fps').value = '8';
  el('output-mode').events.input();
  assert.match(el('quality-note').textContent, /384 × 640.*360 × 640.*Experimental/);
  assert.match(el('frame-info').textContent, /41 generated frames.*8 fps/);
  await el('video-form').events.submit({preventDefault() {}});
  assert.equal(requests[0].values.get('native_controls'), '1');
  assert.equal(requests[0].values.get('tier'), 'balanced');
  assert.equal(requests[0].values.get('conditioning'), 'loop');
  assert.equal(requests[0].values.get('frames'), '41');
  assert.equal(requests[0].values.get('output_mode'), 'crop');
  assert.equal(requests[0].values.has('duration'), false);
  el('quality').value = 'quick';
  el('quality').events.change();
  assert.equal(el('native-options').hidden, true);
  assert.equal(el('native-controls-label').hidden, true);
  assert.equal(el('conditioning-options').hidden, true);
  console.log('Video Studio controls and request serialization passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });
