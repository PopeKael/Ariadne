const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(__dirname + '/vault-workspace.js', 'utf8');
const body = source.slice(source.indexOf('function activateVaultSession('), source.indexOf('async function startVaultSession('));
assert.doesNotMatch(source, /sessionStorage\.getItem/);
assert.match(source, /monitorAttachedVaultJob\(session.job\)/);
assert.match(source, /window\.addEventListener\("pagehide", \(\) => \{\s*if \(isVaultWorkspaceLocation\(\)\) \{[\s\S]*?return;/);

async function check() {
  let heartbeat;
  let failure;
  const lost = [];
  const closed = [];
  const context = vm.createContext({
    vaultHeartbeat: null, vaultSessionId: null, vaultHeartbeatInFlight: false,
    persistVaultWorkspaceState() {}, clearVaultWorkspaceState() {},
    document: {querySelector: () => null},
    window: {location: {hash: "#task/ingest"}},
    clearInterval() {}, setInterval(fn) { heartbeat = fn; return 1; },
    vaultSessionLabel() {}, setVaultControlsDisabled() {}, updateSessionButtons() {}, setVaultGateReady() {},
    postJson: async (url, data) => {
      if (url.endsWith('/close')) { closed.push(data.session_id); return {}; }
      if (failure) throw failure;
      return {ok: true};
    },
    markVaultSessionLost(message) { lost.push(message); context.vaultSessionId = null; },
  });
  vm.runInContext(body, context);
  context.activateVaultSession({session_id: 'owner', heartbeat_seconds: 5}, 'knowledge-vault');
  failure = new Error('temporary network failure');
  await heartbeat();
  assert.equal(context.vaultSessionId, 'owner');
  assert.equal(lost.length, 0);
  failure = null;
  await heartbeat();
  failure = new Error('persistent network failure');
  await heartbeat(); await heartbeat();
  assert.equal(lost.length, 0, 'successful heartbeat resets the failure count');
  await heartbeat();
  assert.equal(lost.length, 0, 'a detached Vault monitor never closes a running job');
  assert.deepEqual(closed, []);
  context.activateVaultSession({session_id: 'expired'}, 'knowledge-vault');
  failure = Object.assign(new Error('not active'), {status: 404});
  await heartbeat();
  assert.equal(lost.length, 1);
  assert.deepEqual(closed, []);
  let rendered, watched, disabled;
  context.renderVaultJob = job => { rendered = job; };
  context.setVaultControlsDisabled = value => { disabled = value; };
  context.waitForVaultJob = async id => { watched = id; return {state:'complete'}; };
  context.monitorAttachedVaultJob({job_id:'live', state:'running', action:'ingest'});
  assert.equal(rendered.job_id, 'live');
  assert.equal(watched, 'live');
  assert.equal(disabled, true);
  await Promise.resolve();
  watched = null;
  context.monitorAttachedVaultJob({job_id:'checkpoint', state:'interrupted', action:'ingest'});
  assert.equal(rendered.state, 'interrupted');
  assert.equal(watched, null, 'interrupted checkpoint does not poll a dead worker');
  assert.equal(disabled, true);
  console.log('Vault heartbeat: transient recovery, persistent reconnect and expired-session checks passed.');
}
check().catch(error => { console.error(error); process.exitCode = 1; });
