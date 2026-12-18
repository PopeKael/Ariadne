const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync(__dirname + '/page-shell.js', 'utf8');
const cancellation = source.slice(source.indexOf('  let navigationRequest'), source.indexOf('  const trace ='));
const navigation = source.slice(source.indexOf('  async function navigate('), source.indexOf('  window.ariadneWorkspaceRuntime = {define};'));
assert.ok(cancellation.includes('navigationRequest?.abort()'));
assert.ok(navigation.includes('signal: request.signal'));

async function check() {
  let pendingSignal, fallback = 0;
  const visited = [];
  const bar = {setAttribute() {}, removeAttribute() {}};
  const root = () => ({remove() {}, append() {}, querySelector: () => null});
  const doc = {body: {childNodes: [], className: ''}, documentElement: {className: ''}, title: 'Tools'};
  const context = vm.createContext({
    AbortController, URL, performance, bar,
    current: {key: '/configuration', root: root(), scope: {writing: true, setActive() {}, pauseReads() {}, resumeReads() {}}, lifecycle: {canLeave: () => true}},
    sequence: 0, index: 0, undoPop: false,
    routes: {'/plugins': {scripts: []}, '/workshop': {scripts: []}},
    pages: new Map([['/workshop', {doc, styles: []}]]), instances: new Map(),
    document: {body: {append() {}, className: ''}, documentElement: {className: ''}, createElement: root},
    location: {origin: 'https://ariadne.test', assign() { fallback++; }, reload() { fallback++; }},
    history: {pushState(_state, _title, url) { visited.push(url.pathname); }, go() {}},
    window: {scrollTo() {}}, trace() {}, stylePaths: () => [], prepareStyles: async () => {},
    ensureScript: async () => {}, applyStyles() {}, updateNav() {},
    mount: (key, root) => ({key, root, scope: {setActive() {}, pauseReads() {}, resumeReads() {}}, lifecycle: {}}),
    fetch: (_url, {signal}) => new Promise((_resolve, reject) => {
      pendingSignal = signal;
      signal.addEventListener('abort', () => reject(new Error('aborted')), {once: true});
    })
  });
  vm.runInContext(cancellation + navigation + '\nglobalThis.navigate = navigate;', context);
  const slow = context.navigate(new URL('https://ariadne.test/plugins'), 'push', 1);
  const latest = context.navigate(new URL('https://ariadne.test/workshop'), 'push', 1);
  await Promise.all([slow, latest]);
  assert.equal(pendingSignal.aborted, true);
  assert.deepEqual(visited, ['/workshop']);
  assert.equal(fallback, 0);
  console.log('Latest navigation wins over an outstanding workspace request.');
}
check().catch(error => { console.error(error); process.exitCode = 1; });

async function checkReadLifecycle() {
  const body = source.slice(source.indexOf('  function makeScope('), source.indexOf('  function mount('));
  const requests = [];
  const context = vm.createContext({
    AbortController, AbortSignal, DOMException, document: {}, navigator: {},
    window: {fetch(url, options) {
      return new Promise((resolve, reject) => {
        requests.push({url, options, resolve});
        options.signal?.addEventListener('abort', () => reject(new Error('aborted')), {once: true});
      });
    }}
  });
  vm.runInContext(body + '\nglobalThis.makeScope = makeScope;', context);
  const scope = context.makeScope({isConnected: true});
  const read = scope.api.fetch('/api/configuration/health');
  const job = scope.api.fetch('/api/vault/jobs/123');
  const write = scope.api.fetch('/api/configuration', {method: 'POST'});
  const launch = scope.api.fetch('/launch/lmstudio');
  scope.pauseReads();
  await assert.rejects(read, /aborted/);
  assert.equal(requests[1].options.signal.aborted, false);
  assert.equal(requests[2].options.signal, undefined);
  assert.equal(requests[3].options.signal, undefined, "an explicit launch continues after navigation");
  await assert.rejects(scope.api.fetch('/api/home/adaptive'), /Workspace navigation/);
  requests[1].resolve('job'); requests[2].resolve('saved'); requests[3].resolve('launched');
  assert.deepEqual(await Promise.all([job, write, launch]), ['job', 'saved', 'launched']);
  scope.resumeReads();
  const refreshed = scope.api.fetch('/api/configuration/health');
  assert.equal(requests[4].options.signal.aborted, false);
  requests[4].resolve('fresh'); assert.equal(await refreshed, 'fresh');
  scope.destroy();
  console.log('Navigation cancels view reads while preserving job monitoring and writes.');
}
checkReadLifecycle().catch(error => { console.error(error); process.exitCode = 1; });
