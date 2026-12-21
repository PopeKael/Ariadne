const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const flush = () => new Promise(resolve => setImmediate(resolve));

function setup() {
  const elements = new Map(), posts = [];
  const defaults = {quality:'production', 'video-ratio':'16:9', 'output-mode':'standard',
    conditioning:'start', duration:'5', fps:'16', seed:'42', 'native-frames':'41'};
  function element(id) {
    if (!elements.has(id)) elements.set(id, {
      value:defaults[id] || '', checked:false, files:[], options:[], listeners:{},
      addEventListener(name, fn) { this.listeners[name] = fn; },
      replaceChildren(...options) {
        this.options = options;
        this.value = options[0]?.value || '';
      },
      fire(name) { return this.listeners[name]?.({preventDefault() {}}); }
    });
    return elements.get(id);
  }
  const document = {querySelector: selector => element(selector.slice(1))};
  const formats = {video_controls_version:2, quick_available:false, quick_frames:[9],
    wan_tiers:{'16:9':[{tier:'balanced', label:'Balanced', width:640, height:384, crop:{width:640,height:360}}],
      '9:16':[{tier:'balanced',label:'Balanced',width:384,height:640,crop:{width:360,height:640}}]}};
  element('quality').options = [{value:'quick'}];
  const fetch = async (url, options) => {
    if (url === '/api/video/generate') {
      posts.push(Object.fromEntries(options.body.values));
      return {ok:true,json:async()=>({ok:true,job:{id:'a',state:'queued'}})};
    }
    return {ok:true,json:async()=>url === '/api/media/formats' ? formats :
      url === '/api/video/runtime' ? {state:'online'} : {job:null}};
  };
  const window = {
    ariadneWorkspaceRuntime:{define:(_name, fn)=>fn({document,window,fetch})},
    ariadneJobMonitor:()=>({render(){}}), ariadneMediaNames:()=>({values:()=>({})}),
    ariadneMediaWorkspace:{create:(_scope,_kind,refresh)=>({resume:()=>void refresh(),render(){},suspend(){}})},
    setInterval(){}
  };
  const storage = new Map();
  class FormData {
    constructor() { this.values = new Map(['quality','duration','fps','seed'].map(k=>[k,element(k).value])); }
    set(k,v) { this.values.set(k,v); }
    delete(k) { this.values.delete(k); }
  }
  vm.runInNewContext(fs.readFileSync(__dirname + '/video.js','utf8'), {
    window, localStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},
    Option:class {constructor(text,value){this.text=text;this.value=value;}},
    FormData, crypto:{randomUUID:()=> 'a'.repeat(32)}, URL
  });
  return {element, posts};
}

test('creative timing submits the qualified portrait without a manual frame override', async () => {
  const {element, posts} = setup();
  await flush();
  element('video-ratio').value = '9:16'; element('video-ratio').fire('change');
  element('fps').value = '8'; element('fps').fire('input');
  element('conditioning').value = 'loop'; element('conditioning').fire('change');
  assert.match(element('frame-info').textContent, /41 generated frames.*5.125 s/);
  assert.match(element('quality-note').textContent, /384 × 640.*720 × 1280.*Hardware verified/);
  await element('video-form').fire('submit');
  assert.equal(posts[0].timing_mode, 'duration');
  assert.equal(posts[0].native_controls, '1');
  assert.equal(posts[0].tier, 'balanced');
  assert.equal(posts[0].conditioning, 'loop');
  assert.equal(posts[0].frames, undefined);
});

test('invalid timing prevents submission and explains the limit', async () => {
  const {element, posts} = setup();
  await flush();
  element('fps').value = '30'; element('fps').fire('input');
  assert.equal(element('render').disabled, true);
  assert.match(element('timing-error').textContent, /81 frames/);
  await element('video-form').fire('submit');
  assert.equal(posts.length, 0);
});
