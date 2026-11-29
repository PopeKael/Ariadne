const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

test('Chat renders arriving chunks and replaces the draft with the checked final answer', async () => {
  const source = fs.readFileSync(require.resolve('./home.js'), 'utf8');
  for (const corrected of [false, true]) {
    const pieces = ['A provisional ', 'claim. [Live Source 1]'];
    const draft = pieces.join('');
    const checked = corrected ? 'No current live sources were supplied for this turn.' : draft;
    const nodes = {
      '#ask-input': {value: 'Research this article.', focus() {}},
      '#ask-submit': {}, '#ask-status': {}, '#knowledge-mode': {value: 'all'}
    };
    const displayed = [];
    const state = {sessionId: 'session', chatId: 'chat', messages: [],
      signalArticleBusy: new Set(), selectedToolIds: new Set(['external-research']),
      articleTldrPending: false, contextMutationInFlight: false};
    let body;
    let clockNow = 1000;
    const telemetryWrites = [];
    const context = vm.createContext({state, CHAT_PAGE: true, currentFocus: null,
      ARTICLE_FETCH_WATCHDOG_MS: 240000, AbortController,
      performance: {now: () => clockNow},
      document: {querySelector: selector => nodes[selector],
        body: {classList: {add() {}}}, documentElement: {scrollHeight: 1000}},
      window: {innerHeight: 1000, scrollY: 0, scrollTo() {}, setTimeout() {return 1;}, clearTimeout() {}},
      loadingSourceArticles: () => [], scrollChatToLatest() {}, showChatActivity() {},
      beginRequestStatus() {}, endRequestStatus() {}, finishChatActivity() {},
      pushChatActivity() {}, showFocus() {}, loadHome() {}, loadRecentChats() {},
      setContextMutationState: value => {state.contextMutationInFlight = value;},
      renderMarkdown: text => text, formatTiming: () => '',
      postWithSessionRecovery: async (url, payload) => { telemetryWrites.push({url, payload}); },
      addMessage(role, text, metadata) {
        const message = {role, text, metadata, removed: false, remove() {this.removed = true;}};
        displayed.push(message);
        if (role === 'assistant' && !text) {
          body = {innerHTML: '', dataset: {}};
          message.querySelector = () => body;
        }
        return message;
      },
      async streamHomeChat(payload, onEvent) {
        assert.equal(payload.message, 'Research this article.');
        for (let index = 0; index < pieces.length; index++) {
          clockNow = 1035 + (index * 10);
          onEvent({type: 'delta', text: pieces[index]});
          assert.equal(body.innerHTML, pieces.slice(0, index + 1).join(''));
          assert.equal(displayed[1].removed, false);
        }
        onEvent({type: 'final', answer: checked});
        return {answer: checked, message_id: 'response-id', timing: {context_recipe: {generation: {source_guard_rejected: corrected}}}};
      }
    });
    vm.runInContext(source.slice(source.indexOf('async function ask(event)'),
      source.indexOf('async function loadChatHealth()')), context);
    await vm.runInContext('ask({preventDefault() {}})', context);
    assert.equal(displayed[1].removed, true);
    assert.equal(displayed[2].text, checked);
    assert.equal(state.messages[1].content, checked);
    assert.equal(nodes['#ask-status'].textContent, 'Complete.');
    assert.equal(nodes['#ask-submit'].disabled, false);
    assert.equal(displayed[2].metadata.timing.time_to_first_visible_token_ms, 35);
    assert.equal(displayed[2].metadata.timing.browser_total_elapsed_ms, 45);
    assert.equal(telemetryWrites[0].url, '/api/home/response-telemetry');
    assert.equal(telemetryWrites[0].payload.time_to_first_visible_token_ms, 35);
    assert.equal(telemetryWrites[0].payload.browser_total_elapsed_ms, 45);
  }
});

test('activity updates stop writing into the assistant body after streaming owns it', () => {
  const source = fs.readFileSync(require.resolve('./home.js'), 'utf8');
  const start = source.indexOf('function applyChatActivity(activity');
  const end = source.indexOf('\nasync function refreshChatActivity()', start);
  assert.notEqual(start, -1); assert.notEqual(end, -1);
  const pendingBody = {dataset: {}, _textContent: '', _innerHTML: ''};
  Object.defineProperties(pendingBody, {
    textContent: {get() { return this._textContent; }, set(value) { this._textContent = value; this._innerHTML = value; }},
    innerHTML: {get() { return this._innerHTML; }, set(value) { this._innerHTML = value; this._textContent = value.replace(/<[^>]*>/g, ''); }}
  });
  const status = {textContent: ''};
  const summary = {textContent: ''};
  const list = {querySelector() { return null; }, querySelectorAll() { return []; }, append() {}};
  const state = {lastActivitySequence: 0};
  const context = vm.createContext({state, document: {querySelector(selector) {
    if (selector === '#ask-status') return status;
    if (selector.includes('activity-placeholder')) return pendingBody;
    if (selector === '#chat-activity-list') return list;
    if (selector === '#chat-activity-summary') return summary;
    return null;
  }}, el: () => ({dataset: {}, classList: {remove() {}, add() {}}})});
  vm.runInContext(source.slice(start, end), context);
  vm.runInContext('applyChatActivity({sequence: 1, message: "Searching"}, {record: true})', context);
  assert.equal(pendingBody.textContent, 'Searching');
  pendingBody.innerHTML = '<p>First streamed answer</p>';
  pendingBody.dataset.responseStreaming = 'true';
  vm.runInContext('applyChatActivity({sequence: 2, message: "Answering"}, {record: true})', context);
  assert.equal(pendingBody.innerHTML, '<p>First streamed answer</p>');
  assert.equal(pendingBody.textContent, 'First streamed answer');
  assert.equal(status.textContent.startsWith('Answering · '), true);
  assert.equal(summary.textContent, 'Answering');
});

test('response telemetry distinguishes measured aggregates from unavailable values', () => {
  const source = fs.readFileSync(require.resolve('./home.js'), 'utf8');
  const helpersStart = source.indexOf('function finiteMetric(value)');
  const helpersEnd = source.indexOf('\nfunction positionTelemetryPopover', helpersStart);
  const popoverStart = source.indexOf('function buildTelemetryPopover(metadata)', helpersEnd);
  const popoverEnd = source.indexOf('\nfunction formatClock', popoverStart);
  assert.notEqual(helpersStart, -1); assert.notEqual(helpersEnd, -1);
  assert.notEqual(popoverStart, -1); assert.notEqual(popoverEnd, -1);
  class Node {
    constructor(tag, className, text) {
      this.tag = tag; this.className = className; this.textContent = text;
      this.children = []; this.attributes = {};
      this.classList = {toggle() {}};
    }
    append(...nodes) { this.children.push(...nodes); }
    setAttribute(name, value) { this.attributes[name] = value; }
  }
  const context = vm.createContext({
    el: (tag, className, text) => new Node(tag, className, text),
    window: {innerWidth: 1280},
  });
  vm.runInContext(source.slice(helpersStart, helpersEnd) + source.slice(popoverStart, popoverEnd), context);
  const textContent = node => [node.textContent, ...node.children.flatMap(child => child ? [textContent(child)] : [])].filter(Boolean).join(' ');
  const measured = vm.runInContext(`buildTelemetryPopover({model: 'model-a', timing: {
    ollama: {call_count: 2, reported_call_counts: {prompt_eval_count: 2, eval_count: 2, load_duration: 2,
      prompt_eval_duration: 2, eval_duration: 2, total_duration: 2}, prompt_eval_count: 1000, eval_count: 200, load_duration_ns: 1000000,
      prompt_eval_duration_ns: 2000000000, eval_duration_ns: 4000000000, total_duration_ns: 7000000000},
    total_duration_ms: 9000, browser_total_elapsed_ms: 9500, time_to_first_visible_token_ms: 120,
    context_prompt_tokens: 800, context_limit_tokens: 4096
  }})`, context);
  const measuredText = textContent(measured);
  assert.match(measuredText, /2 model calls summed/);
  assert.match(measuredText, /Input tokens · summed 1,000/);
  assert.match(measuredText, /Output tokens · summed 200/);
  assert.match(measuredText, /Prompt processing speed 500 tokens\/sec · aggregate/);
  assert.match(measuredText, /Total elapsed · submit to response 9\.50 seconds · browser measured/);
  assert.match(measuredText, /Server processing elapsed 9\.00 seconds · server measured/);
  assert.match(measuredText, /Time to first visible token 120\.0 ms · browser measured/);
  assert.match(measuredText, /800 \/ 4,096 tokens · 19\.5% · measured/);

  const unavailable = vm.runInContext('buildTelemetryPopover({timing: {}})', context);
  const unavailableText = textContent(unavailable);
  assert.match(unavailableText, /Input tokens Unavailable/);
  assert.match(unavailableText, /Model load time Unavailable/);
  assert.match(unavailableText, /Prompt processing speed Unavailable/);
  assert.match(unavailableText, /Generation speed Unavailable/);
  assert.match(unavailableText, /Total elapsed · submit to response Unavailable/);
  assert.match(unavailableText, /Server processing elapsed Unavailable/);
  assert.match(unavailableText, /Time to first visible token Unavailable/);
  assert.match(unavailableText, /Final-call context usage Unavailable/);
});

test('Closed coding workbench reopens from the edge tab and on hover', () => {
  const source = fs.readFileSync(require.resolve('./home.js'), 'utf8');
  const start = source.indexOf('const workbenchToggle =');
  const end = source.indexOf('const webSearchToggle =', start);
  assert.notEqual(start, -1); assert.notEqual(end, -1);
  class Button {
    constructor() { this.hidden = false; this.attributes = {}; this.handlers = {}; }
    getAttribute(name) { return this.attributes[name] ?? null; }
    setAttribute(name, value) { this.attributes[name] = value; }
    addEventListener(name, callback) { this.handlers[name] = callback; }
    focus() { this.focused = true; }
    fire(name) { this.handlers[name]?.({}); }
  }
  const elements = Object.fromEntries([
    '#workbench-toggle', '#workbench-close', '#workbench-maximize', '#workbench-reopen',
    '#diagnostics-toggle', '#diagnostics-close', '#workbench', '#diagnostics-drawer'
  ].map(selector => [selector, new Button()]));
  elements['#workbench-toggle'].attributes['aria-expanded'] = 'false';
  elements['#diagnostics-toggle'].attributes['aria-expanded'] = 'false';
  const drawerClasses = new Set();
  elements['#workbench'].classList = {
    contains(name) { return drawerClasses.has(name); },
    toggle(name, force) { if (force) drawerClasses.add(name); else drawerClasses.delete(name); }
  };
  const classes = new Set();
  const context = vm.createContext({
    document: {body: {classList: {
      toggle(name, force) { if (force) classes.add(name); else classes.delete(name); },
      contains(name) { return classes.has(name); }
    }}, querySelector: selector => elements[selector]},
    window: {addEventListener() {}},
    addEventListener() {}
  });
  vm.runInContext(source.slice(start, end), context);
  vm.runInContext('window.setCodingWorkbenchAvailable(true)', context);
  assert.equal(elements['#workbench-reopen'].hidden, false);
  elements['#workbench-reopen'].fire('mouseenter');
  assert.equal(elements['#workbench'].hidden, false);
  assert.equal(elements['#workbench-reopen'].hidden, true);
  elements['#workbench-close'].fire('click');
  assert.equal(elements['#workbench'].hidden, true);
  assert.equal(elements['#workbench-reopen'].hidden, false);
  elements['#workbench-maximize'].fire('click');
  assert.equal(drawerClasses.has('workbench-maximized'), true);
  assert.equal(elements['#workbench-maximize'].attributes['aria-label'], 'Restore Workbench');
  elements['#workbench-maximize'].fire('click');
  assert.equal(drawerClasses.has('workbench-maximized'), false);
  assert.equal(elements['#workbench-maximize'].attributes['aria-label'], 'Maximise Workbench');
});

test('collapsed chat sidebar gives chat-panel a single full-width grid track', () => {
  const css = fs.readFileSync(require.resolve('./chat.css'), 'utf8');
  assert.match(css, /\.chat-page\.chat-sidebar-collapsed\s+\.chat-layout\s*\{\s*grid-template-columns:\s*minmax\(0,\s*1fr\);/);
  assert.doesNotMatch(css, /\.chat-page\.chat-sidebar-collapsed\s+\.chat-layout\s*\{\s*grid-template-columns:\s*0\s+0\b/);
});
