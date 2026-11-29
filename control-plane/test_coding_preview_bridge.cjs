const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const source = fs.readFileSync(path.join(__dirname, 'coding-preview-bridge.js'), 'utf8');

async function runBridge({hasControl, changesOnClick}) {
  const listeners = {};
  const messages = [];
  const body = {innerText: 'Demo app'};
  const button = hasControl ? {
    tagName: 'BUTTON', id: 'advance', textContent: 'Advance', value: '', disabled: false,
    isConnected: true, getBoundingClientRect: () => ({width: 80, height: 30}),
    click() { if (changesOnClick) body.innerText = 'Demo app · advanced'; },
    getAttribute: () => '',
  } : null;
  const document = {
    body,
    title: 'Preview fixture',
    querySelectorAll(selector) {
      if (selector === 'button,input,select,textarea,[role=button]' || selector === 'button,input[type=button],input[type=submit],[role=button]') return button ? [button] : [];
      if (selector === 'body *') return button ? [button] : [];
      return [];
    },
  };
  const context = vm.createContext({
    window: {__ariadneCodingPreview: {run_id: 'a'.repeat(32), token: 'b'.repeat(32)}},
    document, __messages: messages,
    addEventListener: (name, callback) => { listeners[name] = callback; },
    getComputedStyle: () => ({visibility: 'visible', display: 'block'}),
    setTimeout: callback => callback(),
    Event: class Event { constructor(type) { this.type = type; } },
  });
  context.__handlers = listeners;
  vm.runInContext('parent = {postMessage: message => __messages.push(message)}', context);
  vm.runInContext(source.replace('if (event.source !== parent || event.data?.type', 'if (event.data?.type'), context);
  listeners.DOMContentLoaded();
  await vm.runInContext("__handlers.message({source: parent, data: {type: 'ariadne-coding-verify', token: 'b'.repeat(32)}})", context);
  return messages.find(message => message.kind === 'verification')?.payload;
}

(async () => {
  const noControls = await runBridge({hasControl: false, changesOnClick: false});
  assert.equal(noControls.passed, false);
  assert.ok(noControls.warnings.some(warning => warning.includes('No visible control')));
  const noChange = await runBridge({hasControl: true, changesOnClick: false});
  assert.equal(noChange.passed, false);
  const changed = await runBridge({hasControl: true, changesOnClick: true});
  assert.equal(changed.passed, true);
  console.log('Coding preview bridge checks passed.');
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
