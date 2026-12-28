const $ = id => document.getElementById(id);
const api = '/irl/api/v1/';
const params = new URLSearchParams(location.search);
const view = location.pathname.endsWith('/discover') ? 'discover' : (params.get('view') || 'browse');
const categories = ['people','places','documents','food','nature','technology','screenshots','vehicles','receipts','other'];
const selected = new Set();
let offset=0, total=0, current=null, currentRoot=null, info={}, browseRequest=0, controller=null;
let pageKey='', pageReady=false;
let reviewViewer=null, restoreScroll=null;
let restoredSelection=false, submittingAnalysis=false, monitorTimer=null, monitorId=null;
let latestOperations=[], gallerySignature='';
let selectionSignature='', previewSerial=0;
let infoReady=false;
function markGalleryReady(){
 if(pageReady&&infoReady)window.irlMark?.('controls-usable');
 requestAnimationFrame(()=>requestAnimationFrame(()=>{
  const images=[...$('gallery').querySelectorAll('img')].filter(img=>{
   const r=img.getBoundingClientRect();return r.bottom>0&&r.top<innerHeight&&r.right>0&&r.left<innerWidth;
  });
  if(images.length&&images.every(img=>img.complete))window.irlMark?.('visible-gallery-complete');
 }));
}
document.addEventListener('load',e=>{if(e.target.tagName==='IMG'&&e.target.closest('#gallery'))markGalleryReady();},true);
document.addEventListener('error',e=>{if(e.target.tagName==='IMG'&&e.target.closest('#gallery'))markGalleryReady();},true);
const legacyDismissed=new Set();
function rememberBrowse(){
 const state={url:location.pathname+location.search,offset,scroll:window.scrollY,
  search:$('search').value,category:$('category').value,status:$('status').value,sort:$('sort').value,
  'type-filter':$('type-filter').value,'origin-filter':$('origin-filter').value};
 history.replaceState({...history.state,irlBrowse:state},'',location.href);
 sessionStorage.setItem('irl-return',JSON.stringify(state));
 sessionStorage.setItem('irl-browse-state:'+view,JSON.stringify(state));
}
function restoreBrowse(){
 let state=history.state?.irlBrowse;
 if(params.get('resume')==='1'){
  try{state=JSON.parse(sessionStorage.getItem('irl-browse-state:'+view)||'null');}catch(_){}
  const u=new URL(location.href);u.searchParams.delete('resume');history.replaceState(history.state,'',u);
 }
 if(params.get('restore')==='1'){
  try{state=JSON.parse(sessionStorage.getItem('irl-return')||'null');}catch(_){}
  const u=new URL(location.href);u.searchParams.delete('restore');history.replaceState(history.state,'',u);
 }
 if(!state){if(params.get('status'))$('status').value=params.get('status');return;}
 for(const key of ['search','category','status','sort','type-filter','origin-filter']){
  const input=$(key), value=state[key]||'';
  if(value&&input.tagName==='SELECT'&&![...input.options].some(o=>o.value===value))input.append(new Option(value,value));
  input.value=value;
 }
 offset=state.offset||0;restoreScroll=state.scroll||0;
}
function returnURL(){
 if(params.get('from')==='batch'&&params.get('batch'))return base+'?view=batches&batch='+encodeURIComponent(params.get('batch'));
 if(params.get('from')==='approved')return base+'?view=inbox&status=ready_to_file';
 if(params.get('from')!=='browse')return base+'?view=review';
 try{
  const s=JSON.parse(sessionStorage.getItem('irl-return')||'null');
  if(s){const u=new URL(s.url,location.origin);
   if(u.origin===location.origin && [base,'/visual-reference-library/discover'].includes(u.pathname)){
    u.searchParams.set('restore','1');return u.pathname+u.search;
   }}
 }catch(_){}
 return base+'?view=review';
}
function reportTiming(name){if(params.get('perf')==='1')console.info('IRL '+name,performance.getEntriesByName(name).at(-1)?.duration.toFixed(1)+' ms');}
const pageSize=40;
function notice(s=''){ $('notice').textContent=s; }
async function request(path, body, timeout=body===undefined?15000:30000){
 const options={signal:AbortSignal.timeout(timeout)};
 if(body!==undefined)Object.assign(options,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 const r=await fetch(api+path,options);
 const data=await r.json(); if(!r.ok) throw Error(data.error||r.statusText); return data;
}
function safe(fn){return (...args)=>Promise.resolve().then(()=>fn(...args)).catch(e=>notice(e.message));}
function el(tag,text,cls){const n=document.createElement(tag); if(text!==undefined)n.textContent=text; if(cls)n.className=cls; return n;}
function saveSelection(){
 $('selected').textContent=selected.size+' selected across pages';
 sessionStorage.setItem('irl-selection:'+view,JSON.stringify({ids:[...selected],items:[...selected].map(id=>selectionInfo.get(id)).filter(Boolean)}));
}
function link(label,href){const a=el('a',label,'button'); a.href=href; return a;}
const base='/image-reference-library';
const focusedReview=view==='review'&&!!params.get('asset');
if(focusedReview)document.body.classList.add('review-mode');
if(view==='jobs'||view==='batches'||focusedReview)$('browser').hidden=true;
const selectionInfo=new Map();
const names={browse:'Browse archive',inbox:'Inbox',review:'Assisted review',batches:'Batch results',jobs:'Bulk jobs',discover:'VRL discovery'};
for(const [key,label] of Object.entries(names)){
 const a=el('a',label); a.href=key==='discover'?'/visual-reference-library/discover':base+'?view='+key;
 a.addEventListener('click',()=>{
  if(!focusedReview&&!['jobs'].includes(view))rememberBrowse();
  if(sessionStorage.getItem('irl-browse-state:'+key))a.href+=(key==='discover'?'?':'&')+'resume=1';
 });
 if(key===view){a.className='active';a.setAttribute('aria-current','page');} $('nav').append(a);
}
for(const id of ['category','review-category','allowed-category']){
 if(id==='review-category') $(id).append(new Option('Uncategorised',''));
 for(const c of categories) $(id).append(new Option(c,c));
}
const headings={browse:['Image Reference Library','Discover the archive and review incoming images.'],
 inbox:['Image Inbox','Inspect incoming files before filing.'],review:['Assisted review','Review suggested metadata and accept changes.'],
 batches:['Batch results','Review saved analysis and file approved images together.'],
 jobs:['Processing jobs','Manage durable background jobs and resource admission.'],
 discover:['Discover from IRL','Select an archive image for a managed VRL copy.']};
if(!headings[view]) location.replace(base);
$('heading').textContent=headings[view][0]; $('subtitle').textContent=headings[view][1];
if(view==='discover') $('kicker').textContent='VRL / DISCOVER FROM IRL';
async function browse(preserve=false){
 const serial=++browseRequest, q=filters();q.set('offset',offset);q.set('limit',pageSize);q.set('sort',$('sort').value);q.set('compact','1');
 const key=q.toString();
 if(key!==pageKey){
  pageKey=key;
  if(!restoredSelection){
   restoredSelection=true;
   try{const saved=JSON.parse(sessionStorage.getItem('irl-selection:'+view)||'null');
    for(const id of saved?.ids||[])selected.add(id);
    for(const item of saved?.items||[])selectionInfo.set(item.id,item);
   }catch(_){}
  }
  saveSelection();
 }
 pageReady=false;$('select-all').disabled=true;updateBatchActions();
 $('gallery').setAttribute('aria-busy','true');
 const initial=window.irlInitialPage;window.irlInitialPage=null;
 if(controller)controller.abort();
 if(initial&&initial.key!==key)initial.controller.abort();
 controller=initial?.key===key?initial.controller:new AbortController();
 const signal=controller.signal;
 const scroll=window.scrollY;
 $('browse-state').textContent=preserve?'Updating images…':'Loading images…';if(!preserve)$('gallery').replaceChildren();
 $('prev').disabled=$('next').disabled=true;performance.mark('irl-browse-start');
 window.irlMark?.('catalogue-request-start');
 let data;
 try{
  for(let attempt=0;attempt<2;attempt++){
   try{
    const r=(attempt===0&&initial?.key===key?await initial.promise:null)||
     await fetch(api+'assets?'+q,{signal:AbortSignal.any([signal,AbortSignal.timeout(12000)])});
    if(r.error)throw r.error;
    window.irlMark?.('catalogue-headers');data=await r.json();window.irlMark?.('catalogue-parsed');
    if(!r.ok){if(r.status===503)throw new TypeError(data.error||'Catalogue unavailable.');
     throw Error(data.error||r.statusText);}
    break;
   }catch(e){
    if(attempt||serial!==browseRequest||signal.aborted||!['TypeError','TimeoutError'].includes(e.name))throw e;
    $('browse-state').textContent='Catalogue is starting. Retrying…';
    window.irlMark?.('catalogue-retry');
    await new Promise(resolve=>setTimeout(resolve,250));
   }
  }
 }catch(e){if(serial!==browseRequest)return;
  if(preserve&&$('gallery').childElementCount){
   $('gallery').setAttribute('aria-busy','false');pageReady=true;
   $('browse-state').textContent='Could not refresh images. Showing the previous page. '+e.message+' ';
   const retry=el('button','Retry refresh');retry.onclick=safe(()=>browse(true));$('browse-state').append(retry);
   $('prev').disabled=offset===0;$('next').disabled=offset+pageSize>=total;
   $('select-all').disabled=!selectionInfo.size;updateBatchActions();return;
  }
  saveSelection();
  $('gallery').replaceChildren();$('gallery').setAttribute('aria-busy','false');
  $('browse-state').textContent='Could not load images. '+e.message+' ';
  const retry=el('button','Retry loading');retry.onclick=safe(()=>browse());$('browse-state').append(retry);
  $('count').textContent='';return;}
 if(serial!==browseRequest)return;
 const signature=JSON.stringify(data);
 if(preserve&&signature===gallerySignature){
  pageReady=true;$('gallery').setAttribute('aria-busy','false');
  $('browse-state').textContent='';$('select-all').disabled=!selectionInfo.size;
  $('prev').disabled=offset===0;$('next').disabled=offset+pageSize>=total;
  updateBatchActions();markGalleryReady();return;
 }
 gallerySignature=signature;
 total=data.total; $('gallery').replaceChildren();
 $('filter-label').textContent=total+' images';
 $('browse-state').textContent=data.items.length?'Loading thumbnails…':'No images match these filters.';
 let firstLoaded=false, eagerFailures=0;
 for(const [index,item] of data.items.entries()){
  const displayId=item.linked_asset||item.id;
  const card=el('article',undefined,'card'), img=el('img'); img.loading=index<8?'eager':'lazy';img.decoding='async';img.alt=item.title;
  img.onload=()=>{if(!firstLoaded&&serial===browseRequest){firstLoaded=true;$('browse-state').textContent='';
   performance.mark('irl-first-thumbnail');performance.measure('irl-first-image','irl-browse-start','irl-first-thumbnail');reportTiming('irl-first-image');}};
  img.onerror=()=>{img.alt='Preview unavailable';img.classList.add('preview-error');
   if(index<8&&++eagerFailures===Math.min(8,data.items.length)&&!firstLoaded&&serial===browseRequest)
    $('browse-state').textContent='Thumbnail previews unavailable. Check KStore and retry Search.';};
  img.src=api+'assets/'+displayId+'/thumbnail?v='+encodeURIComponent(item.cache_version);
  const thumb=el('button',undefined,'rv-thumb');thumb.type='button';thumb.setAttribute('aria-label','View original: '+item.title);thumb.append(img);
  thumb.onclick=()=>ReferenceViewer.open({source:api+'assets/'+displayId+'/original',metadata:{title:item.title},errorHint:'Check the KStore connection.',
   actions:[{label:'Add to VRL',run:safe(()=>importImages([displayId]))}]});
  card.append(thumb,el('h3',item.title),el('small',`${item.format} · ${item.width?item.width+' × '+item.height:'Dimensions pending'} · ${item.status}`));
  if(item.filename&&item.filename.replace(/\.[^.]+$/,'')!==item.title)card.append(el('small','File · '+item.filename));
  const actions=el('div',undefined,'actions');
  if(view==='discover'){
   const b=el('button','Select'); b.onclick=()=>{current=item.id;$('import').hidden=false;$('import-title').value=item.title;notice('Selected: '+item.title);};actions.append(b);
  }else{
   const check=el('input');check.type='checkbox';check.dataset.assetId=item.id;check.checked=selected.has(item.id);check.disabled=item.status==='source_removed';check.setAttribute('aria-label','Select '+item.title);
   selectionInfo.set(item.id,item);
   check.onchange=()=>{check.checked?selected.add(item.id):selected.delete(item.id);saveSelection();updateBatchActions();};
   const target=base+'?view=review&asset='+displayId+'&from=browse';
   const label=item.status==='source_removed'?'View filed record':item.status==='reviewed'?'View approved image':item.status==='needs_review'||item.status==='analysed'?'Review':'Inspect image';
   const review=link(label,item.status==='source_removed'?base+'?view=review&asset='+item.id+'&from=browse':target);
   review.addEventListener('click',rememberBrowse);actions.append(check,review);
  }
  card.append(actions);$('gallery').append(card);
 }
 performance.mark('irl-gallery-rendered');performance.measure('irl-gallery-render','irl-browse-start','irl-gallery-rendered');
 reportTiming('irl-gallery-render');
 $('count').textContent=total?`${offset+1}–${Math.min(offset+pageSize,total)} of ${total}`:'0 results';
 $('prev').disabled=offset===0;$('next').disabled=offset+pageSize>=total;saveSelection();updateBatchActions();
 const eligible=new Set(data.items.filter(x=>x.status!=='source_removed').map(x=>x.id));
 if(selected.size){
  try{const fresh=await request('selection-state',{ids:[...selected]});if(serial!==browseRequest)return;
   const found=new Set(fresh.map(x=>x.id));for(const id of selected)if(!found.has(id)){selected.delete(id);selectionInfo.delete(id);}
   for(const item of fresh)selectionInfo.set(item.id,item);
  }catch(e){pageReady=false;notice('Selection could not be refreshed. Retry loading before acting.');return;}
 }
 pageReady=true;$('select-all').disabled=!eligible.size;$('gallery').setAttribute('aria-busy','false');
 saveSelection();updateBatchActions();markGalleryReady();
 if(preserve)requestAnimationFrame(()=>window.scrollTo(0,scroll));
 if(restoreScroll!==null){const y=restoreScroll;restoreScroll=null;requestAnimationFrame(()=>window.scrollTo(0,y));}
}
function filters(){
 const q=new URLSearchParams({q:$('search').value,category:$('category').value});
 if($('type-filter').value)q.set('asset_type',$('type-filter').value);
 if($('origin-filter').value)q.set('origin',$('origin-filter').value);
 if(view==='browse'||view==='discover')q.set('root','archive');
 if(view==='inbox')q.set('root','inbox');
 if(view==='review')q.set('status','needs_review'); else if($('status').value)q.set('status',$('status').value);
 return q;
}
function selectionGroups(items){
 const groups={analysis:[],review:[],filing:[],other:[]};
 for(const item of items){
  if(['indexed','unverified'].includes(item.status)&&!item.has_suggestion)groups.analysis.push(item.id);
  else if(item.root==='inbox'&&(['needs_review','analysed'].includes(item.status)||item.has_suggestion&&['indexed','unverified'].includes(item.status))&&!item.linked_asset)groups.review.push(item.id);
  else if(item.root==='inbox'&&item.status==='reviewed'&&!item.linked_asset)groups.filing.push(item.id);
  else groups.other.push(item.id);
 }
 return groups;
}
function updateBatchActions(){
 const items=[...selected].map(id=>selectionInfo.get(id)).filter(Boolean);
 const complete=pageReady&&items.length===selected.size&&items.length>0;
 const every=fn=>complete&&items.every(fn);
 const groups=selectionGroups(complete?items:[]);
 const signature=[...selected].sort().join(',');
 if(signature!==selectionSignature){selectionSignature=signature;previewSerial++;$('plan-results').replaceChildren();$('plan-results').hidden=true;}
 const counts=[['analysis','awaiting analysis'],['review','awaiting review'],['filing','awaiting filing'],['other','other']];
 $('selected').textContent=selected.size+' selected'+(complete?counts.filter(([key])=>groups[key].length)
  .map(([key,label])=>' · '+groups[key].length+' '+label).join(''):'');
 $('clear').disabled=!selected.size;
 for(const [id,key,label,available] of [
  ['classify','analysis','Analyse selected',!!info.classification&&!submittingAnalysis],
  ['review-selected','review','Review selected',true],
  ['plan-selected','filing','Prepare selected for filing',!!info.filing]]){
  const button=$(id), n=groups[key].length;
  button.hidden=view==='discover'||(selected.size>0&&!n);
  button.disabled=!complete||!n||!available;
  button.textContent=label+(n?' ('+n+')':'');
 }
 $('classify').title=!info.classification?'Local analysis is unavailable.':'Analyse only images awaiting analysis.';
 const prepared=groups.review.length+groups.filing.length;
 $('plan-selected').hidden=view!=='inbox'||!prepared;
 $('plan-selected').disabled=!complete||!prepared||!info.filing;
 $('plan-selected').textContent='Prepare selected for filing ('+prepared+')';
 $('cleanup').hidden=!info.cleanup||!every(x=>x.root==='inbox'&&x.status==='reviewed'&&!!x.linked_asset);
 $('approve-selected').hidden=!every(x=>x.root==='inbox'&&['needs_review','analysed'].includes(x.status));
 $('import-selected').hidden=!complete;
}
function goStatus(status,clearFilters=false){
 if(clearFilters)for(const id of ['search','category','type-filter','origin-filter'])$(id).value='';
 $('status').value=status;offset=0;
 const u=new URL(location.href);status?u.searchParams.set('status',status):u.searchParams.delete('status');
 history.replaceState(history.state,'',u);
 return browse().then(()=>{$('results-heading').scrollIntoView({block:'start'});$('results-heading').focus({preventScroll:true});});
}
async function submitJob(body){const r=await request('jobs',body);
 if(body.ids){for(const id of body.ids)selected.delete(id);
  for(const c of $('gallery').querySelectorAll('input[type=checkbox]')){
   const id=c.dataset.assetId;if(id&&!selected.has(id))c.checked=false;
  }saveSelection();updateBatchActions();}
 notice('Operation queued.');await pollOperations();return r;}
function analysisStorage(){return 'irl-analysis-job:'+view;}
async function showAnalysisResults(id,results){
 let manifest=[];
 try{manifest=JSON.parse(sessionStorage.getItem('irl-analysis-items:'+id)||'[]');}catch(_){}
 if(!manifest.length){results.textContent='Open Bulk jobs to inspect this job.';return;}
 if(results.dataset.loaded===id)return;
 results.textContent='Checking saved review results…';
 const found=[], errors=[];let index=0;
 async function worker(){
  while(index<manifest.length){
   const item=manifest[index++];
   try{const a=await request('assets/'+item.id);
    if(a.suggestion&&['needs_review','analysed'].includes(a.status))found.push({id:a.id,title:a.title||item.title});
   }catch(e){errors.push(e.message);}
  }
 }
 await Promise.all(Array.from({length:Math.min(4,manifest.length)},worker));
 if(monitorId!==id)return;
 results.replaceChildren();
 if(found.length){
  const details=el('details'), list=el('div',undefined,'analysis-result-list');
  details.open=true;details.append(el('summary','Review results ('+found.length+')'),list);
  for(const item of found){const a=link(item.title,base+'?view=review&asset='+item.id+'&from=browse');
   a.addEventListener('click',rememberBrowse);list.append(a);}
  results.append(details);
 }else results.append(el('p','No pending review suggestions found for this selection.'));
 if(errors.length)results.append(el('p','Some results could not be checked. '+errors[0]));
 else results.dataset.loaded=id;
}
async function monitorAnalysis(id){
 if(!id)return;
 monitorId=id;clearTimeout(monitorTimer);
 $('analysis-monitor').hidden=false;
 const status=$('analysis-status'), progress=$('analysis-progress'), controls=$('analysis-controls'), results=$('analysis-results');
 try{
  const d=await request('jobs/'+id);
  if(monitorId!==id)return;
  const j=d.job, op=latestOperations.find(r=>r.id==='irl:'+id);
  let manifest=[];try{manifest=JSON.parse(sessionStorage.getItem('irl-analysis-items:'+id)||'[]');}catch(_){}
  const total=op?.total??manifest.length;
  const done=j.state==='completed'?Math.max(0,total-d.errors.length):(op?.done??0);
  const stage=['completed','paused','cancelled','failed'].includes(j.state)
   ?(j.status_info?.label||j.state):(op?.stage||j.status_info?.label||j.state);
  const end=['completed','paused','cancelled','failed'].includes(j.state)?Date.parse(j.updated):Date.now();
  const elapsedSeconds=Math.max(0,Math.floor((end-Date.parse(j.created))/1000));
  status.textContent='Assisted analysis · '+stage+' · '+done+' / '+total+
   (total?' ('+Math.round(100*done/total)+'%)':'')+' · '+Math.floor(elapsedSeconds/60)+':'+String(elapsedSeconds%60).padStart(2,'0')+
   (j.error?' · '+j.error:'');
  progress.hidden=!total;progress.max=total||1;progress.value=done;
  controls.replaceChildren();
  for(const action of (j.state==='paused'?['resume','cancel']:['queued','running'].includes(j.state)?['pause','cancel']:[])){
   const b=el('button',action[0].toUpperCase()+action.slice(1)+' analysis');
   b.onclick=safe(async()=>{b.disabled=true;try{await request('jobs/'+id+'/'+action,{});await monitorAnalysis(id);await pollOperations();}
    finally{b.disabled=false;}});controls.append(b);
  }
  if(['completed','cancelled','failed'].includes(j.state)){
   const dismiss=el('button','Dismiss');
   dismiss.onclick=()=>{clearTimeout(monitorTimer);monitorId=null;sessionStorage.removeItem(analysisStorage());
    $('analysis-monitor').hidden=true;};controls.append(dismiss);
  }
  if(j.state==='completed'){
   results.replaceChildren(link('Open completed batch results',base+'?view=batches&batch='+id));
   let pending;try{pending=JSON.parse(sessionStorage.getItem('irl-open-batch')||'null');}catch(_){}
   if(pending?.job===id){
    const group=await request('batches',{ids:pending.ids});
    sessionStorage.removeItem('irl-open-batch');location.href=base+'?view=batches&batch='+group.id;return;
   }
  }else if(['paused','cancelled'].includes(j.state)&&done>0)await showAnalysisResults(id,results);
  if(['queued','running'].includes(j.state))monitorTimer=setTimeout(()=>monitorAnalysis(id),1500);
  else if(j.state==='completed'){await browse(true);await pollOperations();}
 }catch(e){
  if(monitorId!==id)return;
  status.textContent='Analysis status unavailable. Retrying. '+e.message;
  monitorTimer=setTimeout(()=>monitorAnalysis(id),4000);
 }
}
async function importImages(ids){
 if(!ids.length||ids.length>100)throw Error('Select between 1 and 100 images.');
 if(!confirm('Copy '+ids.length+' original image(s) to VRL for review?'))return;
 let ok=0,duplicates=0,errors=[];
 for(const id of ids){try{const a=await request('assets/'+id);
  const r=await request('assets/'+id+'/import',{title:a.title,origin:'other'});
  r.duplicate?duplicates++:ok++;
 }catch(e){errors.push(id+': '+e.message);}}
 notice('VRL · '+ok+' imported, '+duplicates+' already present, '+errors.length+' failed. '+errors.join(' · '));
}
$('import-selected').onclick=safe(()=>importImages([...selected]));
$('approve-selected').onclick=safe(async()=>{
 const ids=[...selected];if(!ids.length||ids.length>100)throw Error('Select 1–100 pending inbox suggestions.');
 if(confirm('Approve the selected existing suggestions without repeating analysis?')){
  const r=await request('approve',{ids});selected.clear();saveSelection();notice(r.approved.length+' suggestions approved.');lastSummary=0;await summary();await browse(true);
 }});
async function appendNextFilingTask(target,continueAction=false){
 try{
  const next=(await request('summary')).next_action;
  if(!next)return;
  const href=continueAction&&next.kind==='cleanup'?base+'?view=inbox':next.asset?base+'?view=review&asset='+next.asset+'&from=approved':
   next.kind==='paused'?base+'?view=jobs&job='+next.job:
   base+'?view=inbox'+(next.kind==='analyse'?'&status=awaiting_analysis':'');
  const action=link(continueAction?'Continue to next image':next.kind==='cleanup'?'Review retained Inbox copy':next.label,href);
  if(continueAction)action.classList.add('primary');
  target.append(action);
 }catch(_){const action=link(continueAction?'Continue to next image':'Open active Inbox',base+'?view=inbox');
  if(continueAction)action.classList.add('primary');target.append(action);}
}
async function monitorFiling(id){
 const box=$('filing-monitor');box.hidden=false;
 for(;;){
  let d;try{d=await request('jobs/'+id);}catch(e){box.textContent='Could not check filing status. Open Bulk jobs. '+e.message;return;}
  const j=d.job;box.textContent='Filing and indexing · '+(j.done||0)+' / '+(j.total||0)+' · '+j.state;
  if(!['queued','running'].includes(j.state)){
   sessionStorage.removeItem('irl-filing-job');
   box.append(el('p',d.errors.length?'Filing needs attention: '+d.errors.map(x=>x.error).join(' · '):
    j.state==='completed'?'Archive copy verified and indexed. Inbox source retained.':'Filing '+j.state+'. Check Bulk jobs.'));
   box.append(link('Open archive',base+'?view=browse'),link('Bulk jobs',base+'?view=jobs'));
   if(j.state==='completed'&&!d.errors.length)await appendNextFilingTask(box);
   if(view==='inbox')await browse(true);return;
  }
  await new Promise(resolve=>setTimeout(resolve,1200));
 }
}
async function showFilingPreview(ids){
 if(!info.filing||!ids.length)return;
 const serial=++previewSerial, box=$('plan-results');box.hidden=false;box.replaceChildren();
 box.append(el('h2','Filing preview'),el('p','Checking proposed destinations. Inbox originals will be retained.'));
 const rows=el('div'), actions=el('div',undefined,'actions');
 const confirmButton=el('button','Confirm filing ('+ids.length+')','primary');confirmButton.disabled=true;
 const cancel=el('button','Cancel preview');cancel.onclick=()=>{previewSerial++;box.hidden=true;box.replaceChildren();};
 actions.append(confirmButton,cancel);box.append(rows,actions);box.scrollIntoView({block:'nearest'});
 let valid=true;
 for(const id of ids){
  const line=el('p',(selectionInfo.get(id)?.title||'Approved image')+' · Checking destination…');rows.append(line);
  try{const p=await request('assets/'+id+'/filing-plan',undefined,60000);
   if(serial!==previewSerial)return;
   line.textContent=(selectionInfo.get(id)?.title||'Approved image')+' → '+p.filename+' · '+p.relative+' · '+p.date_source+(p.duplicate?' · Existing verified copy':'');
  }catch(e){if(serial!==previewSerial)return;valid=false;line.textContent=(selectionInfo.get(id)?.title||'Approved image')+' · Destination check failed: '+e.message;}
 }
 if(serial!==previewSerial)return;
 if(!valid){box.append(el('p','Nothing was filed. Cancel and retry the preview when storage is available.'));return;}
 box.querySelector('p').textContent='Review the destination above. Confirm copies the selected images and verifies the archive copies.';
 confirmButton.disabled=false;
 confirmButton.onclick=safe(async()=>{
  confirmButton.disabled=true;
  try{const r=await request('jobs',{kind:'file',ids});sessionStorage.setItem('irl-filing-job',r.id);
   box.hidden=true;selected.clear();for(const c of $('gallery').querySelectorAll('input[type=checkbox]'))c.checked=false;
   saveSelection();updateBatchActions();await monitorFiling(r.id);
  }catch(e){box.append(el('p','Could not confirm submission. Check Bulk jobs before retrying. '+e.message));}
 });
}
$('plan-selected').onclick=safe(async()=>{
 const groups=selectionGroups([...selected].map(id=>selectionInfo.get(id)).filter(Boolean));
 const ids=[...groups.review,...groups.filing];if(!pageReady||!ids.length)return;
 $('plan-selected').disabled=true;
 try{const r=await request('batches',{ids});location.href=base+'?view=batches&batch='+r.id;}
 finally{updateBatchActions();}
});
let lastSummary=0;
async function summary(){
 if(focusedReview||!info.readiness_version||!['inbox','review'].includes(view)||Date.now()-lastSummary<10000)return;
 const s=await request('summary');lastSummary=Date.now();$('summary-panel').hidden=false;
 const target=$('summary-actions');target.replaceChildren();
 const next=s.next_action;
 if(next){
  const box=$('next-step');box.replaceChildren(el('strong','Recommended next action · '+next.label));
  if(next.reason)box.append(el('p',next.reason));
  const b=el('button',next.label,'primary');b.onclick=safe(async()=>{
   if(next.asset){rememberBrowse();location.href=base+'?view=review&asset='+next.asset+'&from=browse';}
   else if(next.kind==='paused')location.href=base+'?view=jobs&job='+next.job;
   else if(next.kind==='exceptions'){$('exception-list').scrollIntoView();$('show-exceptions')?.click();}
   else if(next.kind==='analyse'){
    if(view==='inbox')await goStatus('awaiting_analysis',true);
    else location.href=base+'?view=inbox&status=awaiting_analysis';
   }
   else await goStatus('');
  });box.append(b);
 }
 for(const [key,label,status] of [['awaiting_analysis','Awaiting analysis','awaiting_analysis'],['processing','Processing',''],
  ['filing_in_progress','Filing or cleanup in progress',''],['awaiting_cleanup','Awaiting cleanup','awaiting_cleanup'],
  ['awaiting_review','Awaiting review','needs_review'],['ready_to_file','Ready to file','reviewed'],
  ['filed','Filed','source_removed']]){
  const a=el('button',label+' · '+s[key]);a.setAttribute('aria-pressed',String($('status').value===status&&!!status));
  a.onclick=safe(async()=>{if(key==='processing'||key==='filing_in_progress')location.href=base+'?view=jobs';
   else if(view==='inbox')await goStatus(key==='ready_to_file'?'ready_to_file':status,true);
   else location.href=base+'?view=inbox&status='+(key==='ready_to_file'?'ready_to_file':status);});target.append(a);
 }
 const b=el('button','Exceptions · '+s.exceptions);b.id='show-exceptions';b.onclick=safe(async()=>{
  const list=$('exception-list');list.replaceChildren();
  for(const row of await request('exceptions')){const line=el('p',row.reason+' · ');
   line.append(link('Review',base+'?view=review&asset='+row.asset_id));list.append(line);}
  if(!list.childElementCount)list.textContent='No open exceptions.';
 });target.append(b);
}
async function taxonomy(){
 const t=await request('taxonomy');
 $('manage-category').replaceChildren();
 for(const row of t.all_subjects)$('manage-category').append(new Option(row.name+(row.enabled?' · enabled':' · disabled'),row.name));
 for(const id of ['category','review-category','allowed-category','bulk-category']){
  const select=$(id), value=select.value;select.replaceChildren();
  if(id==='category')select.append(new Option('All categories',''));
  if(id==='review-category')select.append(new Option('Uncategorised',''));
  for(const name of t.subjects)select.append(new Option(name,name));
  if([...select.options].some(o=>o.value===value))select.value=value;
 }
 for(const [ids,values] of [[['type-filter','review-type'],t.asset_types],[['origin-filter','review-origin'],t.origins]]){
  for(const id of ids){const select=$(id), old=select.value;
   while(select.options.length>(['type-filter','origin-filter'].includes(id)?1:0))select.remove(select.options.length-1);
   for(const value of values)select.append(new Option(value,value));
   if([...select.options].some(o=>o.value===old))select.value=old;
  }
 }
}
$('add-category').onclick=safe(async()=>{const subject=$('new-category').value.trim();
 if(!subject)throw Error('Enter a category name.');
 await request('taxonomy',{subject});$('new-category').value='';notice('Category added.');location.reload();
});
$('toggle-category').onclick=safe(async()=>{const subject=$('manage-category').value;
 const t=await request('taxonomy'), row=t.all_subjects.find(x=>x.name===subject);
 if(row&&confirm('Change availability of '+subject+'?')){await request('taxonomy',{subject,enabled:!row.enabled});await taxonomy();}
});
$('bulk-start').onclick=safe(async()=>{
 const root=$('bulk-root').value,mode=$('bulk-mode').value,raw=$('bulk-size').value;
 if(mode==='autonomous_file'&&(!info.unattended||root!=='inbox'))throw Error('Unattended filing is disabled or requires the inbox.');
 const rules=mode==='autonomous_file'?{enabled:true,version:1,threshold:Number($('bulk-threshold').value),categories:[$('bulk-category').value]}:undefined;
 if(confirm('Queue eligible '+root+' images for '+mode+'?'))await submitJob({kind:'classify',root,mode,rules,...(raw?{batch_size:Number(raw)}:{})});
});
$('find').onclick=safe(()=>{offset=0;return browse();});$('search').onkeydown=e=>{if(e.key==='Enter')$('find').click();};
$('search').oninput=()=>{
 ++browseRequest;if(controller)controller.abort();pageKey='';
 saveSelection();pageReady=false;$('select-all').disabled=true;
 for(const c of $('gallery').querySelectorAll('input[type=checkbox]')){c.checked=false;c.disabled=true;}
 updateBatchActions();$('browse-state').textContent='Press Search to apply the new query.';
};
$('category').onchange=$('sort').onchange=$('type-filter').onchange=$('origin-filter').onchange=()=>{offset=0;safe(browse)();};
$('status').onchange=safe(()=>goStatus($('status').value));
$('prev').onclick=safe(()=>{offset=Math.max(0,offset-pageSize);return browse();});$('next').onclick=safe(()=>{offset+=pageSize;return browse();});
$('scan').onclick=safe(()=>submitJob({kind:'inventory',root:view==='inbox'?'inbox':'archive'}));
$('classify').onclick=safe(async()=>{
 const ids=selectionGroups([...selected].map(id=>selectionInfo.get(id)).filter(Boolean)).analysis;
 if(!pageReady||!ids.length)throw Error('Select eligible images on this page.');
 submittingAnalysis=true;updateBatchActions();
 $('analysis-monitor').hidden=false;$('analysis-status').textContent='Submitting assisted analysis…';
 try{
  const r=await request('jobs',{kind:'classify',root:view==='inbox'?'inbox':'archive',mode:'assisted',ids});
  if(view==='inbox'){
   const group=selectionGroups([...selected].map(id=>selectionInfo.get(id)).filter(Boolean));
   sessionStorage.setItem('irl-open-batch',JSON.stringify({job:r.id,ids:[...group.analysis,...group.review,...group.filing]}));
  }
  sessionStorage.setItem(analysisStorage(),r.id);
  sessionStorage.setItem('irl-analysis-items:'+r.id,JSON.stringify(ids.map(id=>({id,title:selectionInfo.get(id)?.title}))));
  saveSelection();$('analysis-results').replaceChildren();delete $('analysis-results').dataset.loaded;
  await monitorAnalysis(r.id);await pollOperations();
 }catch(e){$('analysis-status').textContent='Could not confirm submission. Check Bulk jobs before retrying. '+e.message;throw e;}
 finally{submittingAnalysis=false;updateBatchActions();}
});
$('review-selected').onclick=safe(()=>{
 if(!pageReady)return;
 const ids=selectionGroups([...selected].map(id=>selectionInfo.get(id)).filter(Boolean)).review;
 if(!ids.length)return;
 sessionStorage.setItem('irl-review-selection',JSON.stringify(ids));
 rememberBrowse();
 location.href=base+'?view=review&asset='+ids[0]+'&from=browse&selection=review';
});
$('clear').onclick=safe(()=>{selected.clear();saveSelection();return browse();});
$('select-all').onclick=safe(async()=>{
 if(!pageReady)return;
 for(const check of $('gallery').querySelectorAll('input[type=checkbox]'))if(!check.disabled){selected.add(check.dataset.assetId);check.checked=true;}
 saveSelection();updateBatchActions();
});
$('auto').onclick=safe(()=>{const threshold=Number($('threshold').value), category=$('allowed-category').value;
 if(threshold<.9||threshold>1||!category)throw Error('Choose valid rules.');
 if(confirm('Apply these rules to the selected images?'))return submitJob({kind:'classify',ids:[...selected],mode:'autonomous',rules:{enabled:true,version:1,threshold,categories:[category]}});
});
$('cleanup').onclick=safe(()=>{if(confirm('Remove verified inbox copies after retaining recovery copies?'))return submitJob({kind:'cleanup',ids:[...selected]});});
async function loadReview(id){
 const a=await request('assets/'+id);current=id;currentRoot=a.root;$('review').hidden=false;
 renderEnrichment(a);
 if(reviewViewer)reviewViewer.destroy();
 const originalId=a.status==='source_removed'?(a.filing_links||[]).find(l=>l.root==='archive'&&l.relation==='filed_as')?.id:id;
 reviewViewer=ReferenceViewer.mount($('review-viewer'),{source:originalId?api+'assets/'+originalId+'/original':'',metadata:{title:a.title},errorHint:'Check the KStore connection.',
  actions:originalId?[{label:'Add to VRL',run:safe(()=>importImages([originalId]))}]:[]});
 $('review-back').href=returnURL();$('review-back').textContent=params.get('from')==='batch'?'Back to batch results':params.get('from')==='approved'?'Back to ready-to-file Inbox':params.get('from')==='browse'?'Back to library':'Back to queue';
 $('facts').textContent=`${a.path} · ${a.width&&a.height?a.width+' × '+a.height:'Dimensions unverified'} · ${a.format}`+
  ((a.filing_links||[]).length?' · Linked source: '+a.filing_links.map(x=>x.path).join(', '):'');
 const s=a.suggestion||{};$('suggestion').textContent=a.suggestion?`AI suggestion · ${s.category||'Uncategorised'} · confidence ${s.confidence??'unknown'} · Alternatives: ${(s.alternatives||[]).map(x=>x.category+' ('+(x.confidence??'unknown')+')').join(', ')||'none'}`+(s.uncertainty?' · '+s.uncertainty:''):'No AI suggestion. Catalogue metadata is shown below.';
 const [category,...sub]=String(a.category||'').split('/'), reviewed=a.status==='reviewed';
 const completed=a.status==='source_removed', filed=(a.filing_links||[]).some(l=>l.relation==='filed_as'&&l.root==='archive');
 $('classification-heading').textContent=reviewed||completed?'Approved image':'Classification';
 $('suggestion').hidden=reviewed||completed;
 $('accepted-suggestions').open=!reviewed&&!completed&&!a.suggestion&&!a.enrichment;
 $('generate-enrichment').textContent=reviewed||completed||a.suggestion||a.enrichment?'Regenerate AI suggestions':'Generate AI suggestions';
 $('generate-enrichment').classList.toggle('primary',!reviewed&&!completed&&!a.suggestion&&!a.enrichment);
 $('approved-actions').hidden=!reviewed&&!completed;
 $('review-fields').hidden=reviewed||completed;
 $('save-review').hidden=$('save-next').hidden=reviewed||completed;
 if(params.get('selection')==='review'){
  let ids=[];try{ids=JSON.parse(sessionStorage.getItem('irl-review-selection')||'[]');}catch(_){}
  $('save-next').hidden=reviewed||completed||ids.indexOf(id)<0||ids.indexOf(id)>=ids.length-1;
  $('save-next').textContent='Save and next selected';
 }
 $('undo-review').hidden=completed||!reviewed||filed;
 $('edit-reviewed').hidden=completed||filed;
 $('inspect-metadata').hidden=completed;
 $('review-import').hidden=completed;
 $('preview-file').hidden=true;
 $('file-image').hidden=!reviewed||filed||a.root!=='inbox';
 $('file-image').disabled=true;$('file-image').textContent='File image to archive';
 $('clean-image').hidden=!reviewed||!filed||a.root!=='inbox'||!info.cleanup;
 $('approved-info').textContent=completed?a.title+' · '+a.category+' · Filed and verified.':filed?'Archive copy verified. Inbox cleanup remains.':
  'Approved · '+a.title+' · '+(a.category||'Uncategorised')+(a.root==='inbox'?' · Awaiting filing':'');
 if(completed&&a.filing_operations?.length){
  $('approved-info').textContent+=' · '+a.filing_operations[0].destination+' · Transaction '+a.filing_operations[0].id;
 }
 $('file-preview').replaceChildren();
 $('next-filing-task').replaceChildren();
 if(filed||completed)appendNextFilingTask($('next-filing-task'),true);
 renderSource(a.metadata||{});
 const provenance=$('catalogue-provenance');provenance.replaceChildren(
  el('p','Original filename · '+(a.original_filename||'Unknown')),
  el('p','Origin · '+(a.details?.origin||'unknown')+' / '+(a.details?.origin_basis||'unknown')));
 if(a.details?.origin_evidence)provenance.append(el('p',a.details.origin_evidence));
 for(const [field,origin] of Object.entries(a.details?.field_provenance||{}))
  provenance.append(el('p',field+' · '+origin.authority+' · '+origin.source));
 if(!Object.keys(a.details?.field_provenance||{}).length)
  provenance.append(el('p','Field-level approval history is unavailable for this record.'));
 const proposed=a.proposed_fields||a, [proposedCategory,...proposedSub]=String(proposed.category||'').split('/');
 $('title').value=proposed.title||a.title;$('review-category').value=proposedCategory||'';$('subcategory').value=proposedSub.join('/');
 $('description').value=proposed.description||'';$('tags').value=(proposed.tags||[]).join(', ');
 const d=proposed.details||{};$('review-type').value=d.asset_type||'image';$('review-origin').value=d.origin||'unknown';
 $('origin-basis').value=d.origin_basis||'unknown';
 $('origin-notes').value=d.origin_evidence||'';
 for(const [id,key] of [['secondary','secondary_categories'],['collections','collections'],['entities','entities']])$(id).value=(d[key]||[]).join(', ');
 if(reviewed&&!filed&&a.root==='inbox')await prepareApprovedDestination(id);
}
function renderEnrichment(a){
 const target=$('enrichment-results'), status=$('enrichment-status'), generate=$('generate-enrichment');
 target.replaceChildren();$('accept-recommended').hidden=true;
 const linked=(a.filing_links||[]).find(l=>l.root==='archive'&&l.relation==='filed_as');
 generate.disabled=!info.classification||a.status==='source_removed'||(a.root==='inbox'&&!!linked);
 status.textContent=generate.disabled?(linked?'Open the archive record to enrich it.': 'Local analysis is unavailable.'):'Suggestions are prepared for review. Approved metadata stays unchanged.';
 if(linked&&a.status==='source_removed'){
  const open=el('a','Open archive review');open.href=base+'?view=review&asset='+linked.id;target.append(open);
 }
 const e=a.enrichment;if(!e)return;
 const p=e.payload, labels={title:'Title',description:'Description',tags:'Tags',category:'Primary category',
  subcategory:'Subcategory',asset_type:'Asset type',secondary_categories:'Secondary categories',
  collections:'Collections',entities:'Entities',origin:'Origin (inferred)'};
 const fmt=v=>Array.isArray(v)?v.join(', '):(v||'Not set');
 const [primary,...sub]=String(a.category||'').split('/');
 const d=a.details||{}, live={title:a.title,description:a.description,tags:a.tags,category:primary,
  subcategory:sub.join('/'),asset_type:d.asset_type,origin:d.origin,
  secondary_categories:d.secondary_categories,collections:d.collections,entities:d.entities};
 status.textContent='AI suggestions · '+e.model+' · '+e.created;
 if(p.origin_evidence)target.append(el('p','Origin evidence: '+p.origin_evidence));
 if(p.uncertainty)target.append(el('p','Uncertainty: '+p.uncertainty));
 const accept=async fields=>{
  const updated=await request('assets/'+a.id+'/enrichment/accept',{id:e.id,fields});
  await loadReview(updated.id);notice('Selected suggestions approved.');
 };
 for(const [key,value] of Object.entries(p.values)){
  const row=el('div');row.className='enrichment-row';
  const conflict=p.conflicts.includes(key);
  row.append(el('strong',labels[key]||key),el('p','Current · '+fmt(live[key])),
   el('p','AI suggested · '+fmt(value)+(conflict?' · Conflicts with current value':'')));
  const button=el('button','Accept '+(labels[key]||key));button.type='button';
  button.onclick=safe(()=>accept([key]));row.append(button);target.append(row);
 }
 const recommended=Object.keys(p.values).filter(k=>!p.conflicts.includes(k)&&JSON.stringify(live[k])!==JSON.stringify(p.values[k]));
 const all=$('accept-recommended');all.hidden=!recommended.length;
 all.onclick=safe(()=>accept(recommended));
}
$('generate-enrichment').onclick=async()=>{
 const button=$('generate-enrichment'), id=current;button.disabled=true;
 try{
  $('enrichment-status').textContent='Queued for AI analysis…';
  const {id:job}=await request('assets/'+id+'/enrich',{});
  for(;;){
   const d=await request('jobs/'+job);
   if(current!==id)return;
   if(d.job.state==='completed'){
    if(d.errors.length)throw Error(d.errors[0].error);
    await loadReview(id);notice('AI suggestions ready for review.');return;
   }
   if(['paused','cancelled','failed'].includes(d.job.state))throw Error(d.job.error||d.job.state);
   $('enrichment-status').textContent='AI analysis · '+d.job.state+' · '+job;
   await new Promise(r=>setTimeout(r,1200));
  }
 }catch(e){$('enrichment-status').textContent='Analysis could not complete: '+e.message;}
 finally{if(current===id)button.disabled=false;}
};
function renderSource(metadata){
 const target=$('source-metadata');target.replaceChildren();
 const inspection=metadata.source_inspection;
 $('inspection-status').textContent=inspection?.state==='unavailable'?'Inspection unavailable · '+inspection.error:
  inspection?.state==='extracted'?'Inspection complete · verified technical metadata saved.':'Not yet inspected.';
 if(!inspection){target.append(el('p','Inspect the source to extract embedded metadata and companions.'));return;}
 if(inspection.technical)target.append(el('p','Verified · '+inspection.technical.width+' × '+inspection.technical.height+' · '+inspection.technical.format));
 const source=metadata.source_provenance||{};
 let found=false;
 for(const [group,values] of Object.entries(source)){
  if(!values||(Array.isArray(values)&&!values.length)||(typeof values==='object'&&!Object.keys(values).length))continue;
  found=true;const section=el('details');section.append(el('summary',group==='companions'?'Companion files':group.toUpperCase()));
  const data=el('pre',typeof values==='string'?values:JSON.stringify(values,null,2));section.append(data);target.append(section);
 }
 if(!found)target.append(el('p','No supported embedded or companion metadata found.'));
}
let approvedPlanSerial=0;
async function prepareApprovedDestination(id){
 const serial=++approvedPlanSerial;
 $('file-image').disabled=true;$('preview-file').hidden=true;$('file-preview').textContent='Checking destination…';
 try{const p=await request('assets/'+id+'/filing-plan',undefined,60000);if(id!==current)return;
  if(serial!==approvedPlanSerial)return;
  const folder=p.relative.includes('/')?p.relative.slice(0,p.relative.lastIndexOf('/')):'Archive root';
  $('file-preview').textContent='Destination folder: '+folder+' · Filename: '+p.filename+(p.duplicate?' · Existing verified copy':'');
  $('file-image').disabled=!info.filing;
  if(!info.filing)$('file-preview').textContent+=' · Archive writes are disabled. Enable manual filing in IRL configuration.';
 }catch(e){if(id!==current||serial!==approvedPlanSerial)return;
  $('file-preview').textContent='Destination check failed: '+e.message+' Check the archive connection and filename, then retry or edit metadata.';
  $('preview-file').hidden=false;
 }
}
$('edit-reviewed').onclick=()=>{$('review-fields').hidden=false;$('save-review').hidden=false;$('save-next').hidden=false;$('edit-reviewed').hidden=true;$('file-image').hidden=true;$('preview-file').hidden=true;};
$('preview-file').onclick=safe(()=>prepareApprovedDestination(current));
async function singleJob(kind){
 const id=await request('jobs',{kind,ids:[current]});
 const job=typeof id==='string'?id:id.id||id.job;
 if(!job)throw Error('Job could not be identified. Check Bulk jobs.');
 $('file-preview').textContent='Queued. Checking progress…';
 for(;;){
  const d=await request('jobs/'+job);
  if(d.job.state==='completed'){
   if(d.errors.length)throw Error(d.errors.map(x=>x.error).join(' · '));
   await loadReview(current);notice(kind==='file'?'Archive copy verified and indexed.':'Inbox cleanup completed with recovery copy retained.');return;
  }
  if(['paused','cancelled','failed'].includes(d.job.state))throw Error(d.job.error||'Job '+d.job.state+'. See Bulk jobs.');
  $('file-preview').textContent='Filing and verification · '+(d.job.done||0)+' / '+(d.job.total||0)+' · '+d.job.state;
  await new Promise(resolve=>setTimeout(resolve,1200));
 }
}
$('file-image').onclick=safe(async()=>{
 const button=$('file-image');if(button.disabled)return;button.disabled=true;
 try{await singleJob('file');}catch(e){
  $('file-preview').textContent='Filing could not be confirmed: '+e.message+' Check Bulk jobs before retrying.';
 }
});
$('clean-image').onclick=safe(async()=>{
 if(confirm('Remove the verified inbox copy after retaining a recovery copy?'))await singleJob('cleanup');
});
const csv=id=>$(id).value.split(',').map(x=>x.trim()).filter(Boolean);
async function saveReview(){const sub=$('subcategory').value.trim().replaceAll('/','-');const category=$('review-category').value;
 await request('assets/'+current+'/review',{title:$('title').value,category:category+(category&&sub?'/'+sub:''),description:$('description').value,tags:csv('tags'),
  details:{asset_type:$('review-type').value,origin:$('review-origin').value,origin_basis:$('origin-basis').value,origin_evidence:$('origin-notes').value,
   secondary_categories:csv('secondary'),collections:csv('collections'),entities:csv('entities')}});}
$('review-form').onsubmit=e=>{e.preventDefault();safe(async()=>{await saveReview();
 if(params.get('from')==='batch'){location.href=returnURL();return;}
 if(currentRoot==='inbox'){
  const u=new URL(location.href);u.searchParams.delete('selection');
  if(params.get('from')!=='browse')u.searchParams.set('from','approved');
  location.href=u.pathname+u.search;return;
 }
 location.href=returnURL();})();};
$('save-next').onclick=safe(async()=>{await saveReview();
 if(params.get('selection')==='review'){
  let ids=[];try{ids=JSON.parse(sessionStorage.getItem('irl-review-selection')||'[]');}catch(_){}
  const next=ids[ids.indexOf(current)+1];
  location.href=next?base+'?view=review&asset='+next+'&from=browse&selection=review':returnURL();return;
 }
 const q=new URLSearchParams({status:'needs_review',root:'inbox',limit:1});
 const next=(await request('assets?'+q)).items[0];if(next){history.replaceState(null,'',base+'?view=review&asset='+next.id);await loadReview(next.id);}else location.href=base+'?view=review';});
$('inspect-metadata').onclick=safe(async()=>{
 const b=$('inspect-metadata');b.disabled=true;$('inspection-status').textContent='Inspecting source and companion metadata…';
 try{await request('assets/'+current+'/inspect-provenance',{});
  const a=await request('assets/'+current);renderSource(a.metadata||{});
  $('source-details').open=true;
  $('facts').textContent=a.path+' · '+a.width+' × '+a.height+' · '+a.format;
  $('inspection-status').textContent='Inspection complete · technical metadata saved.';
 }catch(e){
  try{const a=await request('assets/'+current);renderSource(a.metadata||{});}catch(_){}
  $('inspection-status').textContent='Inspection failed · '+e.message;
 }
 finally{b.disabled=false;}
});
$('review-import').onclick=safe(()=>importImages([current]));
$('undo-review').onclick=safe(async()=>{if(confirm('Restore metadata from before the last review?')){await request('assets/'+current+'/undo-review',{});await loadReview(current);notice('Review undone.');}});
let jobSignature='', jobFocused=false;
async function jobs(){
 const rows=await request('jobs');
 const signature=JSON.stringify(rows.map(({id,state,done,total,failed,error,status_info})=>[id,state,done,total,failed,error,status_info]));
 if(signature===jobSignature)return;
 jobSignature=signature;$('job-list').replaceChildren();
 for(const j of rows){const p=el('div',undefined,'panel');p.id='job-'+j.id;p.append(el('h2',j.title+' — '+(j.status_info?.label||j.state)),el('p',`${j.done||0} / ${j.total||0} completed · ${j.failed||0} errors`));
  if(j.state==='paused'){
   p.append(el('p',j.status_info?.reason||'The pause reason was not recorded.'));
   if(j.status_info?.resumable){
    p.append(el('p','Resume explicitly from the saved checkpoint after resolving the cause.'));
    if(j.status_info.label==='Waiting for resources or calibration'){
     p.append(el('p','Open Model Lab and check the vision model’s residency profile. Calibrate explicitly only if the host requires it, then resume.'));
     p.append(link('Open Model Lab','/model-lab'));
    }
   }
  }
  else if(j.error)p.append(el('p',j.error));const acts=el('div',undefined,'actions');
  if(j.kind==='classify'&&j.state==='completed'&&j.total>0&&j.total<=10000)
   acts.append(link('Open batch results',base+'?view=batches&batch='+j.id));
  const detail=el('button','Details');detail.onclick=safe(async()=>{const d=await request('jobs/'+j.id);notice(d.errors.length?d.errors.map(x=>x.item+': '+x.error).join(' · '):'No item errors.');});acts.append(detail);
  if(j.failed){const retry=el('button','Retry failed items');retry.onclick=safe(async()=>{await request('jobs/'+j.id+'/retry',{});await jobs();});acts.append(retry);}
  for(const action of (j.state==='paused'?(j.status_info?.resumable?['resume','cancel']:['cancel']):['queued','running'].includes(j.state)?['pause','cancel']:[])){
   const b=el('button',action);b.onclick=safe(async()=>{await request('jobs/'+j.id+'/'+action,{});await jobs();});acts.append(b);
  }p.append(acts);$('job-list').append(p);
 }
 if(!jobFocused&&params.get('job')){const target=$('job-'+params.get('job'));if(target){jobFocused=true;target.scrollIntoView({block:'start'});}}
}
let lastDiscovery=-1, discoveryActive=false, pollBusy=false, lastRefresh=0, lastFilingActivity='';
function elapsed(start,end){const seconds=Math.max(0,Math.floor((end||Date.now()/1000)-start));
 return Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');}
async function pollOperations(){
 if(pollBusy)return;pollBusy=true;
 try{
  const activity=await request('operations'), rows=activity.items, now=Date.now();
  latestOperations=rows;
  const activeOp=rows.find(r=>['working','waiting','queued'].includes(r.state));
  $('activity-caption').textContent=activeOp?activeOp.title+' · '+activeOp.stage:
   view==='inbox'?activity.inbox_total+' incoming · Library activity':'Library activity';
  const filingActivity=rows.filter(r=>['Filing images','Inbox cleanup','Image classification'].includes(r.title)
    &&['success','warning','error','cancelled'].includes(r.state))
   .map(r=>r.id+':'+r.state).join('|');
  if(filingActivity!==lastFilingActivity){
   const hadActivity=!!lastFilingActivity||!!filingActivity;lastFilingActivity=filingActivity;
   if(hadActivity&&['inbox','review'].includes(view)&&!focusedReview){
    lastSummary=0;
    if(view==='inbox')await browse(true);
   }
  }
  if(view==='inbox'){$('inbox-total').hidden=false;$('inbox-total').textContent=activity.inbox_total+' incoming images indexed';}
  const visible=rows.filter(r=>!legacyDismissed.has(r.id+':'+r.updated)&&
   (['working','waiting','queued','warning','error'].includes(r.state)||now/1000-(r.finished||0)<30));
  const list=$('operation-list');list.replaceChildren();$('operation-panel').hidden=!visible.length;
  for(const r of visible){
   const line=el('div',undefined,'operation-line');
   const amount=r.done==null?'':r.total==null?' · '+r.done+' found':' · '+r.done+' / '+r.total+(r.total?' ('+Math.round(100*r.done/r.total)+'%)':'');
   line.append(el('strong',r.title+' — '+r.stage),el('p',r.state+amount+' · '+elapsed(r.started,r.finished)+(r.message?' · '+r.message:'')));
   if(['warning','error'].includes(r.state)){
    const dismiss=el('button','Dismiss');dismiss.onclick=safe(async()=>{
     if(info.readiness_version)await request('acknowledge',{id:r.id,token:r.ack_token});
     else legacyDismissed.add(r.id+':'+r.updated);
     await pollOperations();});line.append(dismiss);
   }
   list.append(line);
  }
  if(view==='inbox'){
   const d=rows.find(r=>r.title==='Inbox discovery');
   const active=!!d&&['working','queued','waiting'].includes(d.state);
   if(d && ((active && d.done!==lastDiscovery && now-lastRefresh>3000) ||
      (!active && (discoveryActive || (d.done!=null && d.done!==lastDiscovery))))){
    lastDiscovery=d.done;lastRefresh=now;await browse(true);
   }
   discoveryActive=active;
  }
  if(view==='jobs')await jobs();
  await summary();
 }catch(e){$('operation-panel').hidden=false;$('operation-list').textContent='Activity unavailable. Retrying. '+e.message;}
 finally{pollBusy=false;}
}
$('refresh').onclick=safe(jobs);$('scan-archive').onclick=safe(()=>submitJob({kind:'inventory',root:'archive'}));$('scan-inbox').onclick=safe(()=>submitJob({kind:'inventory',root:'inbox'}));
$('verify-archive').onclick=safe(()=>submitJob({kind:'scan',root:'archive'}));
$('import-go').onclick=safe(async()=>{if(!current)throw Error('Select an image first.');const r=await request('assets/'+current+'/import',{title:$('import-title').value,origin:$('import-origin').value});notice((r.duplicate?'Already registered in VRL · ':'Imported to VRL for review · ')+(r.id||''));});
let batchData=null,batchPlans=new Map(),batchLoading=false,batchGeneration=0;
function batchReviewURL(id){return base+'?view=review&asset='+id+'&from=batch&batch='+batchData.id;}
function updateBatchActions(){
 if(!batchData)return;
 const ready=batchData.items.filter(x=>!x.deferred&&!x.blocking.length&&batchPlans.get(x.id)?.token===x.token);
 const concerns=ready.filter(x=>x.concerns.length).length;
 $('batch-approval-note').textContent='Filing approves the displayed metadata and destinations.'+
  (concerns?' Includes '+concerns+' images with the displayed classification concerns.':'');
 $('batch-file').disabled=batchLoading||!info.filing||!ready.length;
 $('batch-file').textContent='Approve and file selected ('+ready.length+')';
}
async function loadBatch(id){
 const generation=++batchGeneration;batchData=null;batchPlans=new Map();batchLoading=true;
 $('batch-actions').hidden=true;$('batch-continue').hidden=true;$('batch-cards').replaceChildren();
 $('batch-status').textContent='Loading saved analysis…';
 try{
  const data=await request('batches/'+id);if(generation!==batchGeneration)return;
  batchData=data;$('batch-actions').hidden=false;
  const groups={ready:[],concerns:[],blocked:[],excluded:[]};
  for(const item of data.items){
   const key=item.deferred||item.filed?'excluded':item.blocking.length?'blocked':item.concerns.length?'concerns':'ready';
   groups[key].push(item);
  }
  const destinations=new Map();
  for(const [key,label] of [['ready','Ready for filing'],['concerns','Classification concerns · acknowledgement required'],['blocked','Exceptions · individual review required'],['excluded','Deferred or already filed']]){
   if(!groups[key].length)continue;
   const section=el('section',undefined,'batch-group');section.append(el('h3',label+' ('+groups[key].length+')'));
   for(const item of groups[key]){
    const card=el('article',undefined,'batch-card');
    const image=el('img');image.src=api+'assets/'+item.id+'/thumbnail';image.alt=item.fields?.title||item.title;image.loading='lazy';
    const body=el('div'), check=el('input');check.type='checkbox';check.value=item.id;check.className='batch-select';
    const select=el('label');select.append(check,document.createTextNode(' Select for review or deferral'));
    body.append(el('h4',item.fields?.title||item.title),el('p','Classification · '+(item.fields?.category||'Unclassified')),
     el('p',item.fields?.description||'No description saved.'),el('p','Tags · '+(item.fields?.tags||[]).join(', ')));
    const details=item.fields?.details||{};
    body.append(el('p','Type · '+(details.asset_type||'image')+' · Origin · '+(details.origin||'unknown')+' ('+(details.origin_basis||'unknown')+')'));
    for(const [key,label] of [['secondary_categories','Secondary categories'],['collections','Collections'],['entities','People and entities']])
     if(details[key]?.length)body.append(el('p',label+' · '+details[key].join(', ')));
    if(item.status==='reviewed')body.append(el('p','Previously approved metadata retained.'));
    if(item.confidence!==null&&item.confidence!==undefined)body.append(el('p','Classification confidence · '+item.confidence));
    if(item.concerns.length||item.blocking.length){
     const warning=el('div',undefined,'batch-warning');
     warning.append(el('strong','Review concerns'),el('p',[...item.blocking,...item.concerns,item.uncertainty].filter(Boolean).join(' · ')));body.append(warning);
    }
   const dest=el('p',item.deferred?'Deferred from this batch.':item.filed?'Already filed.':item.blocking.length?'Resolve the exception in individual review.':'Checking destination…','batch-destination');
    body.append(dest,select,link('Review individually',batchReviewURL(item.id)));
    if(item.deferred){const restore=el('button','Restore to batch');restore.onclick=safe(async()=>{
     await request('batches/'+id+'/defer',{ids:[item.id],deferred:false});await loadBatch(id);
    });body.append(restore);}
    card.append(image,body);section.append(card);
    if(!item.deferred&&!item.blocking.length)destinations.set(item.id,{item,dest});
   }
   $('batch-cards').append(section);
  }
  const work=[...destinations.values()];let index=0,failed=0;
  async function worker(){while(index<work.length&&generation===batchGeneration){
   const {item,dest}=work[index++];
   try{const p=await request('batches/'+id+'/plan/'+item.id,undefined,60000);
    if(generation!==batchGeneration)return;
    if(p.token!==item.token)throw Error('Metadata changed. Refresh batch results.');
    batchPlans.set(item.id,p);dest.textContent='Destination · '+p.relative;
   }catch(e){failed++;dest.textContent='Destination unavailable · '+e.message;}
  }}
  await Promise.all(Array.from({length:Math.min(6,work.length)},worker));
  if(generation!==batchGeneration)return;
  // Resolve collisions within this selection in the same ID order used by the filing worker.
  const reserved=new Map(), hashes=new Map();
  for(const item of [...data.items].sort((a,b)=>a.id.localeCompare(b.id))){
   let plan=batchPlans.get(item.id);if(!plan)continue;
   const card=[...$('batch-cards').querySelectorAll('.batch-select')].find(c=>c.value===item.id)?.closest('.batch-card');
   const same=plan.sha256&&hashes.get(plan.sha256);
   if(same){
    plan={...plan,relative:same.relative,filename:same.filename,duplicate:true};
    batchPlans.set(item.id,plan);
    if(card)card.querySelector('.batch-destination').textContent='Destination · '+plan.relative+' (same content)';
    continue;
   }
   const key=plan.relative.toLowerCase(), prior=reserved.get(key);
   if(prior&&prior.sha256!==plan.sha256){
    try{const avoid=[...reserved.values()].filter(p=>p.sha256!==plan.sha256&&p.relative.startsWith(plan.relative.slice(0,plan.relative.lastIndexOf('.')))).map(p=>p.relative);
     plan=await request('batches/'+id+'/plan/'+item.id+'?avoid='+encodeURIComponent(JSON.stringify(avoid)),undefined,60000);
     if(plan.token!==item.token)throw Error('Metadata changed. Refresh batch results.');
     batchPlans.set(item.id,plan);
     if(card)card.querySelector('.batch-destination').textContent='Destination · '+plan.relative;
    }catch(e){batchPlans.delete(item.id);failed++;if(card)card.querySelector('.batch-destination').textContent='Destination unavailable · '+e.message;}
   }
   if(batchPlans.has(item.id)){reserved.set(plan.relative.toLowerCase(),plan);if(plan.sha256)hashes.set(plan.sha256,plan);}
  }
  const ready=batchPlans.size;
  $('batch-status').textContent=data.items.length+' selected · '+ready+' validated · '+failed+' destination failures · '+
   data.items.filter(x=>x.deferred||x.filed||x.blocking.length).length+' excluded. No files submitted.';
 }catch(e){$('batch-status').textContent='Could not load batch: '+e.message;}
 finally{if(generation===batchGeneration){batchLoading=false;updateBatchActions();}}
}
async function initBatches(){
 $('batch-results').hidden=false;
 const list=await request('batches');const select=$('batch-select');select.replaceChildren();
 for(const b of list)select.append(new Option(b.created+' · '+b.total+' images · '+b.id.slice(0,8),b.id));
 const requested=params.get('batch');
 if(requested&&!list.some(b=>b.id===requested))select.append(new Option('Requested batch · '+requested.slice(0,8),requested));
 if(!list.length&&!requested){$('batch-status').textContent='No completed batches.';return;}
 if(requested)select.value=requested;
 select.onchange=()=>{location.href=base+'?view=batches&batch='+select.value;};
 await loadBatch(select.value);
}
$('batch-review').onclick=()=>{
 const ids=[...document.querySelectorAll('.batch-select:checked')].map(x=>x.value);
 if(ids.length!==1){notice('Select one image to review individually, or use its Review individually link.');return;}
 location.href=batchReviewURL(ids[0]);
};
$('batch-defer').onclick=safe(async()=>{
 const ids=[...document.querySelectorAll('.batch-select:checked')].map(x=>x.value);
 if(!ids.length)throw Error('Select images to defer first.');
 await request('batches/'+batchData.id+'/defer',{ids,deferred:true});await loadBatch(batchData.id);
});
$('batch-file').onclick=safe(async()=>{
 if($('batch-file').disabled||!batchData)return;
 const entries=batchData.items.filter(x=>!x.deferred&&!x.blocking.length&&batchPlans.get(x.id)?.token===x.token)
  .map(x=>({id:x.id,token:x.token,acknowledged:true,destination:batchPlans.get(x.id).relative}));
 if(!entries.length)return;
 $('batch-file').disabled=true;$('batch-status').textContent='Approving and submitting guarded filing…';
 try{
  const r=await request('batches/'+batchData.id+'/approve-and-file',{entries});
  if(!r.job){$('batch-status').textContent=r.error;return;}
  for(;;){const d=await request('jobs/'+r.job);const j=d.job;
   $('batch-status').textContent='Filing and verification · '+j.done+' / '+j.total+' · '+j.state;
   if(!['queued','running'].includes(j.state)){
   const errors=j.failed||0, ok=(j.done||0)-errors;
    $('batch-status').textContent='Filing '+j.state+' · '+ok+' verified · '+errors+' failed · '+
     Math.max(0,entries.length-ok-errors)+' remaining.'+(errors?' '+d.errors.map(e=>e.error).join(' · '):'')+' Inbox originals retained.';
    $('batch-continue').hidden=false;return;
   }
   await new Promise(r=>setTimeout(r,1200));
  }
 }catch(e){$('batch-status').textContent='Submission or status could not be confirmed. Check Bulk jobs before retrying. '+e.message;}
});
safe(async()=>{
 const browsing=!['jobs','batches'].includes(view)&&!focusedReview;
 let firstPage;
 if(browsing){
  restoreBrowse();
  if(view==='discover')for(const id of ['scan','classify','select-all','clear','cleanup','rules','selected'])$(id).hidden=true;
  firstPage=browse(); // Catalogue results do not depend on host status or taxonomy.
 }
 try{info=await request('info');if(info.readiness_version)await taxonomy();}
 catch(e){notice('Library controls unavailable. Reload to retry. '+e.message);}
 finally{infoReady=true;markGalleryReady();}
 if(!info.readiness_version){
  for(const id of ['type-filter','origin-filter','approve-selected','plan-selected','import-selected','save-next','inspect-metadata','review-import'])
   $(id).hidden=true;
  for(const id of ['review-type','review-origin','origin-basis','secondary','collections','entities'])$(id).closest('label').hidden=true;
 }
 $('classify').disabled=!info.classification;
 updateBatchActions();
 $('bulk-mode').querySelector('[value="autonomous_file"]').disabled=!info.unattended;
 $('rules').hidden=!info.classification;$('cleanup').hidden=!info.cleanup;
 if(view==='batches'){await initBatches();}
 else if(view==='jobs'){$('jobs').hidden=false;$('bulk-controls').hidden=!info.classification||!info.readiness_version;$('taxonomy-controls').hidden=!info.readiness_version;await jobs();}
 else if(view==='review'&&params.get('asset')){await loadReview(params.get('asset'));}
 else{await firstPage;
  if(view==='inbox'){ $('scan').textContent='Refresh inbox discovery';
   try{await request('jobs',{kind:'inventory',root:'inbox'});}catch(e){notice('Inbox discovery unavailable. '+e.message);}
  }
  if(['inbox','browse'].includes(view)){
   const id=sessionStorage.getItem(analysisStorage());if(id)await monitorAnalysis(id);
  }
 }
 const filingJob=sessionStorage.getItem('irl-filing-job');if(filingJob&&browsing)monitorFiling(filingJob);
 await pollOperations();setInterval(pollOperations,1500);
})();
