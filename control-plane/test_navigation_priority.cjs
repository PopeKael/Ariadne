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
    current: {key: '/configuration', root: root(), scope: {setActive() {}}, lifecycle: {}},
    sequence: 0, index: 0, undoPop: false,
    routes: {'/plugins': {scripts: []}, '/workshop': {scripts: []}},
    pages: new Map([['/workshop', {doc, styles: []}]]), instances: new Map(),
    document: {body: {append() {}, className: ''}, documentElement: {className: ''}, createElement: root},
    location: {origin: 'https://ariadne.test', assign() { fallback++; }, reload() { fallback++; }},
    history: {pushState(_state, _title, url) { visited.push(url.pathname); }, go() {}},
    window: {scrollTo() {}}, trace() {}, stylePaths: () => [], prepareStyles: async () => {},
    ensureScript: async () => {}, applyStyles() {}, updateNav() {},
    mount: (key, root) => ({key, root, scope: {setActive() {}}, lifecycle: {}}),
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
