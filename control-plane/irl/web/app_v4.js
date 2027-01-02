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
let analysisActive=false,filingActive=false,approvedFiling=null;
let latestOperations=[], gallerySignature='';
let selectionSignature='', previewSerial=0;
let infoReady=false;
let sourceOriginSuggestion=null;
function galleryPager(busy=false){
 // Both sets of controls share the same offset and selection.
 for(const id of ['prev','prev-top'])$(id).disabled=busy||offset===0;
 for(const id of ['next','next-top'])$(id).disabled=busy||offset+pageSize>=total;
 $('count-top').textContent=$('count').textContent;
}
function imagePresentation(item){
 const approved=['reviewed','source_removed'].includes(item.status)||['ready_to_file','filed'].includes(item.lifecycle);
 const review=['needs_review','analysed'].includes(item.status)||item.lifecycle==='awaiting_approval';
 const labels={indexed:'Indexed',unverified:'Unverified',analysed:'Analysed',needs_review:'Awaiting approval',
  reviewed:'Approved',reviewedFile:'Approved',source_removed:'Source removed',filing:'Filing',
  awaiting_cleanup:'Awaiting cleanup',exception:'Needs attention'};
 return {action:approved?'View image':review?'Review image':'Inspect image',
  physical:item.root==='archive'?'In archive':item.status==='source_removed'?'Source removed':'In Inbox',
  semantic:labels[item.status]||String(item.status||'Unknown').replace(/([a-z])([A-Z])/g,'$1 $2').replaceAll('_',' ')};
}
function markGalleryReady(){
 if(pageReady&&infoReady)window.irlMark?.('controls-usable');
 requestAnimationFrame(()=>requestAnimationFrame(()=>{
  const images=[...$('gallery').querySelectorAll('img')].filter(img=>{
   const r=img.getBoundingClientRect();return r.bottom>0&&r.top<innerHeight&&r.right>0&&r.left<innerWidth;
  });
  if(!$('gallery').querySelector('.gallery-placeholder')&&images.length&&images.every(img=>img.complete))
   window.irlMark?.('visible-gallery-complete');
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
 if(params.get('from')==='historical')return base+'?view=historical';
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
const pageSize=42, batchSize=6;
function notice(s=''){ $('notice').textContent=s; }
async function request(path, body, timeout=body===undefined?15000:30000){
 const options={signal:AbortSignal.timeout(timeout)};
 if(path==='transfers'||path==='historical/status')options.cache='no-store';
 if(body!==undefined)Object.assign(options,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 const r=await fetch(api+path,options);
 if(!r.headers.get('content-type')?.toLowerCase().includes('application/json'))
  throw Error('Ariadne returned a non-JSON response (HTTP '+r.status+'). Please retry.');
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
let inboxSignature='', inboxPrepareTimer=null;
if(view==='inbox'){
 const panel=$('batch-results');document.querySelector('.selection-bar').after(panel);
 panel.querySelector('h2').textContent='Selected images for filing';
 $('batch-group-label').hidden=true;$('batch-details').open=false;$('batch-review').hidden=true;
}
const names={browse:'Browse archive',historical:'Historical Archive',inbox:'Inbox',review:'Assisted review',batches:'Batch results',jobs:'Bulk jobs',discover:'VRL discovery'};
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
const headings={browse:['Photo Vault','Discover the archive and review incoming images.'],
 historical:['Historical Archive','Classify and file images remaining directly in the archive root.'],
 inbox:['Image Inbox','Inspect incoming files before filing.'],review:['Assisted review','Review suggested metadata and accept changes.'],
 batches:['Batch results','Review saved analysis and file approved images together.'],
 jobs:['Processing jobs','Manage durable background jobs and resource admission.'],
 discover:['Discover from Photo Vault','Select an archive image for a managed VRL copy.']};
if(!headings[view]) location.replace(base);
$('heading').textContent=headings[view][0]; $('subtitle').textContent=headings[view][1];
if(view==='discover') $('kicker').textContent='VRL / DISCOVER FROM PHOTO VAULT';
function galleryPlaceholder(){
 const card=el('article',undefined,'card gallery-placeholder');
 card.setAttribute('aria-hidden','true');
 card.append(el('div',undefined,'placeholder-image'),el('div',undefined,'placeholder-line'),
  el('div',undefined,'placeholder-line short'));
 return card;
}
// Let an in-flight read finish. Keep only the newest operator intent while it
// runs, so a browser abort cannot leave a pile of server-side SQL requests.
let browseActive=false, pendingBrowse=null, browseRetry=null, browseFailures=0;
function browse(preserve=false){
 const serial=++browseRequest;
 clearTimeout(browseRetry);browseRetry=null;
 return new Promise(resolve=>{
  if(pendingBrowse)pendingBrowse.resolve();
  pendingBrowse={serial,preserve,resolve};
  if(!browseActive)drainBrowse();
 });
}
async function drainBrowse(){
 browseActive=true;
 try{
  while(pendingBrowse){
   const next=pendingBrowse;pendingBrowse=null;
   try{await browsePage(next.serial,next.preserve);}
   catch(e){if(next.serial===browseRequest)notice(e.message);}
   finally{next.resolve();}
  }
 }finally{browseActive=false;}
}
async function browsePage(serial,preserve){
 const q=filters();q.set('quick','1');
 q.set('offset',offset);q.set('limit',pageSize);q.set('sort',$('sort').value);q.set('compact','1');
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
 const gallery=$('gallery'), scroll=window.scrollY;
 gallery.setAttribute('aria-busy','true');
 const initial=window.irlInitialPage;window.irlInitialPage=null;
 // The initial HTML prefetch may already be executing on the server.
 if(initial&&initial.key!==key)await initial.promise;
 if(serial!==browseRequest)return;
 controller=initial?.key===key?initial.controller:new AbortController();
 const signal=controller.signal;
 const keepPrevious=preserve&&!!gallery.querySelector('.card:not(.gallery-placeholder)');
 let slots=[], startedGallery=false, firstLoaded=false, eagerFailures=0, data={items:[]};
 let settled=0, thumbnailFailures=0, catalogueComplete=false;
 const seen=new Set();
 let recordObserver=null;
 if(typeof IntersectionObserver==='function'){
  recordObserver=new IntersectionObserver(entries=>{
   if(entries.some(e=>e.isIntersecting)&&serial===browseRequest){
    window.irlMark?.('first-record-visible');recordObserver.disconnect();recordObserver=null;
   }
  });
  signal.addEventListener('abort',()=>recordObserver?.disconnect(),{once:true});
 }
 const checkThumbnails=()=>{
  if(catalogueComplete&&settled===data.items.length){
   window.irlMark?.(thumbnailFailures?'gallery-thumbnails-with-errors':'gallery-thumbnails-complete');
   performance.mark('irl-gallery-thumbnails-complete');
   performance.measure('irl-gallery-thumbnails','irl-browse-start','irl-gallery-thumbnails-complete');
   reportTiming('irl-gallery-thumbnails');
  }
 };
 const startGallery=()=>{
  gallery.replaceChildren();slots=Array.from({length:pageSize},()=>galleryPlaceholder());
  gallery.append(...slots);startedGallery=true;
  window.irlMark?.('placeholders-visible');
 };
 $('browse-state').textContent=preserve?'Updating images…':'Loading images…';
 if(!keepPrevious)startGallery();
 galleryPager(total===0);performance.mark('irl-browse-start');window.irlMark?.('catalogue-request-start');
 const renderItem=(item,index)=>{
  const displayId=item.linked_asset||item.id;
  const card=el('article',undefined,'card'), img=el('img');card.dataset.assetId=item.id; img.loading=index<8?'eager':'lazy';img.decoding='async';img.alt=item.title;
  img.onload=()=>{if(serial!==browseRequest)return;settled++;checkThumbnails();
   if(!firstLoaded){firstLoaded=true;if(catalogueComplete)$('browse-state').textContent=data.scanning?'Showing catalogue images while the archive root is verified…':'';
   performance.mark('irl-first-thumbnail');performance.measure('irl-first-image','irl-browse-start','irl-first-thumbnail');reportTiming('irl-first-image');}};
  img.onerror=()=>{if(serial!==browseRequest)return;settled++;thumbnailFailures++;checkThumbnails();img.alt='Preview unavailable';img.classList.add('preview-error');
   if(index<8&&++eagerFailures===Math.min(8,pageSize)&&!firstLoaded&&serial===browseRequest)
    $('browse-state').textContent='Thumbnail previews unavailable. Check KStore and retry Search.';};
  img.src=api+'assets/'+displayId+'/thumbnail?v='+encodeURIComponent(item.cache_version);
  const thumb=el('button',undefined,'rv-thumb');thumb.type='button';thumb.setAttribute('aria-label','View original: '+item.title);thumb.append(img);
  thumb.onclick=()=>ReferenceViewer.open({source:api+'assets/'+displayId+'/original',metadata:{title:item.title},errorHint:'Check the KStore connection.',
   actions:[{label:'Add to VRL',run:safe(()=>importImages([displayId]))}]});
  const presentation=imagePresentation(item);
  card.append(thumb,el('h3',item.title),el('small',`${item.format} · ${item.width?item.width+' × '+item.height:'Dimensions pending'}`),
   el('small',presentation.physical+' · '+presentation.semantic));
  if(item.filename&&item.filename.replace(/\.[^.]+$/,'')!==item.title)card.append(el('small','File · '+item.filename));
  const actions=el('div',undefined,'actions');
  if(view==='discover'){
   const b=el('button','Select'); b.onclick=()=>{current=item.id;$('import').hidden=false;$('import-title').value=item.title;notice('Selected: '+item.title);};actions.append(b);
  }else{
   const check=el('input');check.type='checkbox';check.dataset.assetId=item.id;check.dataset.removed=String(item.status==='source_removed');check.checked=selected.has(item.id);check.disabled=item.status==='source_removed';check.setAttribute('aria-label','Select '+item.title);
   selectionInfo.set(item.id,item);
   if(view==='historical'){check.disabled=!!data.scanning||!['pending','exception','failure'].includes(item.historical_state);check.dataset.eligible=String(!check.disabled);}
   check.onchange=()=>{
    check.checked?selected.add(item.id):selected.delete(item.id);saveSelection();updateBatchActions();
   };
   if(view==='historical'){
    card.append(el('small',item.historical_state+(item.historical_error?' · '+item.historical_error:''),'historical-status'));
    actions.append(check);
    if(['exception','failure','reappeared'].includes(item.historical_state)){
     actions.append(link('Inspect catalogue',base+'?view=review&asset='+item.id+'&from=browse'));
    }
   }else{
   const target=base+'?view=review&asset='+displayId+'&from=browse';
   const label=presentation.action;
   const review=link(label,item.status==='source_removed'?base+'?view=review&asset='+item.id+'&from=browse':target);
   review.addEventListener('click',rememberBrowse);actions.append(check,review);
   }
  }
  card.append(actions);slots[index].replaceWith(card);
  recordObserver?.observe(card);
  if(index===0){
   window.irlMark?.('first-record-inserted');
   if(!recordObserver)requestAnimationFrame(()=>requestAnimationFrame(()=>window.irlMark?.('first-record-visible')));
  }
 };
 try{
  const r=(initial?.key===key?await initial.promise:null)||await fetch(api+'assets?'+q,{signal});
  if(r.error)throw r.error;
  if(!r.headers.get('content-type')?.toLowerCase().includes('application/json'))
   throw new TypeError('Catalogue returned an unexpected response (HTTP '+r.status+').');
  window.irlMark?.('catalogue-headers');const part=await r.json();
  if(!r.ok){
   const error=Error(part.error||r.statusText);
   error.retryable=[429,502,503,504].includes(r.status);throw error;
  }
  if(serial!==browseRequest)return;
  if(!startedGallery)startGallery();
  data=part;
  // Paint complete rows in order, yielding to the browser between rows.
  for(let position=0;position<part.items.length;position+=batchSize){
   if(serial!==browseRequest)return;
   for(const [i,item] of part.items.slice(position,position+batchSize).entries()){
    if(seen.has(item.id))throw Error('Catalogue changed while loading. Refresh this page.');
    seen.add(item.id);renderItem(item,position+i);
   }
   if(position+batchSize<part.items.length)
    await new Promise(resolve=>setTimeout(resolve,0));
  }
  $('filter-label').textContent=data.total==null?'Catalogue images':data.total+' images';
  browseFailures=0;
 }catch(e){
  if(serial!==browseRequest)return;
  gallery.querySelectorAll('.gallery-placeholder').forEach(n=>n.remove());
  gallery.setAttribute('aria-busy','false');
  $('browse-state').textContent=(startedGallery&&data.items.length?'Some images loaded. ':
   keepPrevious?'Could not refresh images. Showing the previous page. ':'Could not load images. ')+e.message+' ';
  const retry=el('button','Retry loading');retry.onclick=safe(()=>browse(preserve));$('browse-state').append(retry);
  galleryPager();pageReady=false;
  if(view==='historical'||e.retryable||e instanceof TypeError){
   const delay=Math.min(30000,5000*2**Math.min(browseFailures++,3));
   $('browse-state').append(' Retrying automatically in '+delay/1000+'s.');
   browseRetry=setTimeout(()=>{if(serial===browseRequest&&!document.hidden)browse(true);},delay);
  }
  return;
 }
 if(serial!==browseRequest)return;
 slots.slice(data.items.length).forEach(n=>n.remove());
 if(!data.items.length)$('browse-state').textContent='No images match these filters.';
 else $('browse-state').textContent=firstLoaded?'':'Loading thumbnails…';
 window.irlMark?.('catalogue-complete');
 catalogueComplete=true;if(data.items.length)checkThumbnails();
 const estimated=data.total==null;
 total=estimated?offset+data.items.length+(data.has_more?1:0):data.total;
 gallerySignature=JSON.stringify(data);
 performance.mark('irl-gallery-rendered');performance.measure('irl-gallery-render','irl-browse-start','irl-gallery-rendered');
 reportTiming('irl-gallery-render');
 $('count').textContent=estimated?(data.items.length?`${offset+1}–${offset+data.items.length}${data.has_more?' · more available':''}`:'0 results'):
  total?`${offset+1}–${Math.min(offset+pageSize,total)} of ${total}`:'0 results';
 galleryPager();saveSelection();updateBatchActions();
 const eligible=new Set(data.items.filter(x=>x.status!=='source_removed'&&(view!=='historical'||x.historical_state==='pending')).map(x=>x.id));
 if((selected.size&&view!=='historical')||view==='inbox'){
  try{const fresh=await request('selection-state',{ids:[...new Set([...selected,...(view==='inbox'?data.items.map(x=>x.id):[])])]});if(serial!==browseRequest)return;
   const found=new Set(fresh.map(x=>x.id));for(const id of selected)if(!found.has(id))
    selectionInfo.set(id,{...selectionInfo.get(id),id,workflow:'other'});
   for(const item of fresh){selectionInfo.set(item.id,item);
    const card=[...$('gallery').querySelectorAll('.card')].find(c=>c.dataset.assetId===item.id);
    if(card&&item.display_title){card.querySelector('h3').textContent=item.display_title;
     card.querySelector('img').alt=item.display_title;card.querySelector('input')?.setAttribute('aria-label','Select '+item.display_title);}
   }
  }catch(e){pageReady=false;notice('Selection could not be refreshed. Retry loading before acting.');return;}
 }
 pageReady=!data.scanning;$('select-all').disabled=!eligible.size||!!data.scanning;$('gallery').setAttribute('aria-busy','false');
 if(pageReady)window.dispatchEvent(new Event('irl-gallery-ready'));
 saveSelection();updateBatchActions();markGalleryReady();
 if(data.scanning)setTimeout(()=>{if(serial===browseRequest)browse(true).catch(e=>notice(e.message));},2500);
  if(data.snapshot_refreshing)setTimeout(()=>{if(serial===browseRequest&&!document.hidden)browse(true);},15000);
 if(preserve)requestAnimationFrame(()=>window.scrollTo(0,scroll));
 if(restoreScroll!==null){const y=restoreScroll;restoreScroll=null;requestAnimationFrame(()=>window.scrollTo(0,y));}
}
function filters(){
 const q=new URLSearchParams({q:$('search').value,category:$('category').value});
 if($('type-filter').value)q.set('asset_type',$('type-filter').value);
 if($('origin-filter').value)q.set('origin',$('origin-filter').value);
 if(view==='browse'||view==='discover'||view==='historical')q.set('root','archive');
 if(view==='historical'){q.set('historical','1');q.set('quick','1');if($('historical-filter').value)q.set('historical_state',$('historical-filter').value);return q;}
 if(view==='inbox')q.set('root','inbox');
 if(view==='review')q.set('status','needs_review'); else if($('status').value)q.set('status',$('status').value);
 return q;
}
function selectionGroups(items){
 const groups={analysis:[],review:[],filing:[],other:[]};
 for(const item of items){
  if(item.workflow){groups[['analysis','review','filing'].includes(item.workflow)?item.workflow:'other'].push(item.id);continue;}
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
 if(signature!==selectionSignature){selectionSignature=signature;previewSerial++;}
 const counts=[['analysis','awaiting analysis'],['review','awaiting review'],['filing','awaiting filing'],['other','other']];
 $('selected').textContent=selected.size+' selected'+(complete?counts.filter(([key])=>groups[key].length)
  .map(([key,label])=>' · '+groups[key].length+' '+label).join(''):'');
 const busy=submittingAnalysis||analysisActive||filingActive;
 $('clear').disabled=!selected.size||busy;$('select-all').disabled=busy||!pageReady;
 for(const c of $('gallery').querySelectorAll('input[data-asset-id]'))c.disabled=busy||(view==='historical'&&c.dataset.eligible!=='true')||c.dataset.removed==='true';
 for(const [id,key,label,available] of [
  ['classify','analysis','Analyse selected',!!info.classification&&!busy],
  ['review-selected','review','Review selected',!busy]]){
  const button=$(id), n=groups[key].length;
  button.hidden=['discover','historical'].includes(view)||(selected.size>0&&!n);
  button.disabled=!complete||!n||!available;
  button.textContent=label+(n?' ('+n+')':'');
 }
 $('classify').title=!info.classification?'Local analysis is unavailable.':'Analyse only images awaiting analysis.';
 $('import-selected').hidden=!complete;
 if(view==='historical'){
  $('selected').textContent=selected.size+' selected';
  $('historical-sample').disabled=!info.historical||!window.historicalCanStart||selected.size>10;
  window.historicalControls?.();
 }
 if(view==='inbox'&&complete)queueInboxPreparation([...groups.review,...groups.filing]);
 else if(view==='inbox'&&!selected.size)queueInboxPreparation([]);
 else if(view==='inbox'&&selected.size)$('batch-file').disabled=true;
 if(busy)$('batch-file').disabled=true;
 if(view==='inbox')updatePendingButton();
}
function goStatus(status,clearFilters=false){
 if(clearFilters)for(const id of ['search','category','type-filter','origin-filter'])$(id).value='';
 $('status').value=status;offset=0;
 const u=new URL(location.href);status?u.searchParams.set('status',status):u.searchParams.delete('status');
 history.replaceState(history.state,'',u);
 return browse().then(()=>{$('results-heading').scrollIntoView({block:'start'});$('results-heading').focus({preventScroll:true});});
}
async function submitJob(body){const r=await request('jobs',body);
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
  analysisActive=true;updateBatchActions();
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
  }else if(['paused','cancelled'].includes(j.state)&&done>0)await showAnalysisResults(id,results);
  if(['queued','running'].includes(j.state))monitorTimer=setTimeout(()=>monitorAnalysis(id),1500);
  else if(['completed','cancelled','failed'].includes(j.state)){
   await browse(true);analysisActive=false;updateBatchActions();await pollOperations();
  }
 }catch(e){
  if(monitorId!==id)return;
  status.textContent='Analysis status unavailable. Retrying. '+e.message;
  monitorTimer=setTimeout(()=>monitorAnalysis(id),4000);
 }
}
let transferRunning=false,transferRefresh=0,transferRows=[];
const dismissedTransfers=new Set(),dismissingTransfers=new Set();
function transferReturnUrl(id){
 const params=new URLSearchParams({asset:id,returnTo:location.pathname+location.search});
 return '/vrl/?'+params.toString();
}
async function importImages(ids){
 if(!ids.length||ids.length>100)throw Error('Select between 1 and 100 images.');
 if(!confirm('Copy '+ids.length+' original image(s) to VRL for review?'))return;
 transferRunning=true;
 let ok=0,duplicates=0,errors=[];
 $('transfer-receipts').hidden=false;
 for(const id of ids){$('transfer-list').textContent='Transferring to VRL · '+(ok+duplicates+errors.length)+' / '+ids.length;
  try{const a=await request('assets/'+id);
  const r=await request('assets/'+id+'/import',{title:a.title,origin:'other'});
  r.duplicate?duplicates++:ok++;
 }catch(e){errors.push(id+': '+e.message);}}
 notice('VRL · '+ok+' imported, '+duplicates+' already present, '+errors.length+' failed. '+errors.join(' · '));
 transferRunning=false;
 await loadTransferReceipts();
}
async function loadTransferReceipts(){
 if(transferRunning)return;
 const serial=++transferRefresh;
 const rows=await request('transfers');
 if(serial!==transferRefresh||transferRunning)return;
 transferRows=rows.filter(r=>!dismissedTransfers.has(r.receipt_id));
 renderTransferReceipts();
}
function renderTransferReceipts(){
 const visible=transferRows;
 $('transfer-receipts').hidden=!visible.length;
 const box=$('transfer-list');box.replaceChildren();
 for(const r of visible){const row=el('p',r.title+' · '+(r.duplicate?'Already in VRL; existing metadata retained':'Transferred')+' · '+r.created+' ');
  const dismiss=el('button','Dismiss');dismiss.type='button';
  dismiss.disabled=dismissingTransfers.has(r.receipt_id);
  dismiss.onclick=safe(async()=>{
   if(dismissingTransfers.has(r.receipt_id))return;
   dismissingTransfers.add(r.receipt_id);dismiss.disabled=true;
   try{
    await request('transfers/'+r.receipt_id+'/dismiss',{});
    dismissedTransfers.add(r.receipt_id);++transferRefresh;
    transferRows=transferRows.filter(item=>item.receipt_id!==r.receipt_id);
    renderTransferReceipts();
    // The write is durable. A refresh may update other receipts independently.
    void loadTransferReceipts().catch(()=>{});
   }finally{
    dismissingTransfers.delete(r.receipt_id);dismiss.disabled=false;
    if(!dismissedTransfers.has(r.receipt_id))renderTransferReceipts();
   }
  });
  row.append(link('Open in VRL',transferReturnUrl(r.vrl_id)),' ',dismiss);box.append(row);}
}
$('import-selected').onclick=safe(()=>importImages([...selected]));
async function appendNextFilingTask(target,continueAction=false){
 try{
  const next=(await request('summary')).next_action;
  if(!next)return;
  const href=next.kind==='cleanup'?base+'?view=inbox&status=awaiting_cleanup':next.asset?base+'?view=review&asset='+next.asset+'&from=approved':
   next.kind==='paused'?base+'?view=jobs&job='+next.job:
   base+'?view=inbox'+(next.kind==='analyse'?'&status=awaiting_analysis':'');
  const action=link(continueAction?'Continue to next image':next.label,href);
  if(continueAction)action.classList.add('primary');
  target.append(action);
 }catch(_){const action=link(continueAction?'Continue to next image':'Open active Inbox',base+'?view=inbox');
  if(continueAction)action.classList.add('primary');target.append(action);}
}
async function monitorFiling(id){
 filingActive=true;updateBatchActions();
 const box=$('filing-monitor');box.hidden=false;
 for(;;){
  let d;try{d=await request('jobs/'+id);}catch(e){box.textContent='Could not check filing status. Open Bulk jobs. '+e.message;return;}
  const j=d.job;box.textContent='Filing and indexing · '+(j.done||0)+' / '+(j.total||0)+' · '+j.state;
  if(!['queued','running'].includes(j.state)){
   filingActive=false;updateBatchActions();
   sessionStorage.removeItem('irl-filing-job');
   if(view==='inbox'&&selected.size){
    const fresh=await request('selection-state',{ids:[...selected]});
    for(const item of fresh){selectionInfo.set(item.id,item);if(item.workflow==='filed')selected.delete(item.id);}
    saveSelection();inboxSignature=null;
   }
   box.append(el('p',d.errors.length?'Filing needs attention: '+d.errors.map(x=>x.error).join(' · '):
    j.state==='completed'?'Archive, catalogue and recovery copy verified. Inbox sources removed.':'Filing '+j.state+'. Check Bulk jobs.'));
   box.append(link('Open archive',base+'?view=browse'),link('Bulk jobs',base+'?view=jobs'));
   if(j.state==='completed'&&!d.errors.length)await appendNextFilingTask(box,true);
   if(view==='inbox')await browse(true);return;
  }
  await new Promise(resolve=>setTimeout(resolve,1200));
 }
}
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
   if(next.kind==='cleanup'){location.href=base+'?view=inbox&status=awaiting_cleanup';}
   else if(next.asset){rememberBrowse();location.href=base+'?view=review&asset='+next.asset+'&from=browse';}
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
  ['awaiting_review','Awaiting approval','needs_review'],['ready_to_file','Ready to file','ready_to_file'],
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
 ++browseRequest;clearTimeout(browseRetry);pageKey='';
 saveSelection();pageReady=false;$('select-all').disabled=true;
 for(const c of $('gallery').querySelectorAll('input[type=checkbox]')){c.checked=false;c.disabled=true;}
 updateBatchActions();$('browse-state').textContent='Press Search to apply the new query.';
};
$('category').onchange=$('sort').onchange=$('type-filter').onchange=$('origin-filter').onchange=()=>{offset=0;safe(browse)();};
$('status').onchange=safe(()=>goStatus($('status').value));
$('prev').onclick=safe(()=>{offset=Math.max(0,offset-pageSize);return browse();});$('next').onclick=safe(()=>{offset+=pageSize;return browse();});
$('prev-top').onclick=()=>$('prev').onclick();$('next-top').onclick=()=>$('next').onclick();
$('scan').onclick=safe(()=>submitJob({kind:'inventory',root:view==='inbox'?'inbox':'archive'}));
$('classify').onclick=safe(async()=>{
 const ids=selectionGroups([...selected].map(id=>selectionInfo.get(id)).filter(Boolean)).analysis;
 if(!pageReady||!ids.length)throw Error('Select eligible images on this page.');
 if(analysisActive||filingActive||submittingAnalysis)return;
 submittingAnalysis=true;analysisActive=true;updateBatchActions();
 $('analysis-monitor').hidden=false;$('analysis-status').textContent='Submitting assisted analysis…';
 try{
  const r=await request('jobs',{kind:'classify',root:view==='inbox'?'inbox':'archive',mode:'assisted',ids});
  sessionStorage.setItem(analysisStorage(),r.id);
  sessionStorage.setItem('irl-analysis-items:'+r.id,JSON.stringify(ids.map(id=>({id,title:selectionInfo.get(id)?.title}))));
  saveSelection();$('analysis-results').replaceChildren();delete $('analysis-results').dataset.loaded;
  await monitorAnalysis(r.id);await pollOperations();
 }catch(e){analysisActive=false;$('analysis-status').textContent='Could not confirm submission. Check Bulk jobs before retrying. '+e.message;throw e;}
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
 for(const check of $('gallery').querySelectorAll('input[type=checkbox]'))if(!check.disabled){
  selected.add(check.dataset.assetId);check.checked=true;
 }
 saveSelection();updateBatchActions();
});
$('auto').onclick=safe(()=>{const threshold=Number($('threshold').value), category=$('allowed-category').value;
 if(threshold<.9||threshold>1||!category)throw Error('Choose valid rules.');
 if(confirm('Apply these rules to the selected images?'))return submitJob({kind:'classify',ids:[...selected],mode:'autonomous',rules:{enabled:true,version:1,threshold,categories:[category]}});
});
let historicalReviewRecovery=null, historicalReviewSubmitting=false, historicalDraftDirty=false;
function showHistoricalIssues(issues=[]){
 const list=$('historical-review-issues');list.replaceChildren();
 for(const issue of issues)list.append(el('li',issue.message));
 for(const field of ['title','category','description']){
  const input=$(field==='category'?'review-category':field), message=issues.filter(i=>i.field===field).map(i=>i.message).join(' ');
  $(field+'-issue').textContent=message;input.setAttribute('aria-invalid',String(!!message));
 }
 $('historical-review-actions').classList.toggle('needs-attention',!!issues.length);
}
async function showHistoricalNext(source,id){
 const next=$('historical-next');next.hidden=true;
 try{
  const {next:row}=await request('historical/next?after='+encodeURIComponent(source));
  if(current!==id||!row||row.id===id)return;
  next.href=base+'?view=review&asset='+encodeURIComponent(row.id)+'&from=historical';
  next.onclick=event=>{
   if(historicalDraftDirty&&!confirm('Leave this image with unsaved review changes?'))event.preventDefault();
  };
  next.hidden=false;
 }catch(e){if(current===id)$('historical-review-status').textContent+=' Next image could not be loaded. Return to Historical Archive to continue.';}
}
function renderHistoricalReview(a){
 const recovery=historicalReviewRecovery, issues=recovery?.issues||[];
 $('historical-next').hidden=true;
 showHistoricalIssues(issues);
 if(!recovery)return;
 $('historical-review-recover').disabled=!recovery.available||a.status!=='reviewed'||!!issues.length||historicalReviewSubmitting;
 if(issues.length){
  $('historical-review-status').textContent='Action needed before filing. Complete the highlighted fields, or accept the saved AI suggestions.';
  $('classification-heading').textContent='Complete required metadata';
  $('review-fields').hidden=false;$('save-review').hidden=false;$('save-next').hidden=true;
  $('approved-actions').hidden=true;$('edit-reviewed').hidden=true;
 }else{
  $('historical-review-status').textContent=a.status!=='reviewed'?'Save the reviewed metadata before filing.':
   !recovery.available?'Filing is unavailable while another historical job is active or filing is disabled.':
   'Metadata approved. Verified filing remains outstanding.';
 }
 showHistoricalNext(recovery.source,a.id);
}
async function loadReview(id){
 const a=await request('assets/'+id);current=id;currentRoot=a.root;$('review').hidden=false;
 historicalDraftDirty=false;
 historicalReviewRecovery=a.historical_recovery||null;
 $('historical-review-actions').hidden=!historicalReviewRecovery;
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
 if(historicalReviewRecovery)$('save-next').hidden=true;
 $('undo-review').hidden=completed||!reviewed||filed;
 $('edit-reviewed').hidden=completed||filed;
 $('inspect-metadata').hidden=completed;
 $('review-import').hidden=completed;
 $('preview-file').hidden=true;
 $('file-image').hidden=!reviewed||filed||a.root!=='inbox';
 $('file-image').disabled=true;$('file-image').textContent='File image to archive';
 $('approved-info').textContent=completed?a.title+' · '+a.category+' · Filed and verified.':filed?'Archive copy verified. Inbox cleanup remains.':
  'Approved · '+a.title+' · '+(a.category||'Uncategorised')+(a.root==='inbox'?' · Awaiting filing':'');
 if(completed&&a.filing_operations?.length){
  $('approved-info').textContent+=' · '+a.filing_operations[0].destination+' · Transaction '+a.filing_operations[0].id;
 }
 $('file-preview').replaceChildren();
 $('next-filing-task').replaceChildren();
 if(filed||completed)appendNextFilingTask($('next-filing-task'),true);
 renderSource(a.metadata||{});
 if(completed)$('use-origin-suggestion').hidden=true;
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
 renderHistoricalReview(a);
 if(reviewed&&!filed&&a.lifecycle==='ready_to_file'&&a.root==='inbox')await prepareApprovedDestination(id);
 return a;
}
$('historical-review-recover').onclick=async()=>{
 const id=current, button=$('historical-review-recover'), status=$('historical-review-status');
 if(button.disabled||!historicalReviewRecovery?.available||historicalReviewSubmitting)return;
 if(!confirm('Recover and file this historical image using its approved metadata? If the filename is occupied, a dated subfolder will be used. The source is removed only after verified filing.'))return;
 historicalReviewSubmitting=true;button.disabled=true;status.textContent='Submitting verified historical recovery…';
 try{
  const {job}=await request('assets/'+id+'/historical-recover',{confirmed:true});
  if(!job)throw Error('Recovery job could not be identified.');
  while(current===id){
   const d=await request('jobs/'+job);
   if(d.job.state==='completed'){
    const source=historicalReviewRecovery.source;
    historicalReviewSubmitting=false;
    const refreshed=await loadReview(id);
    if(historicalReviewRecovery)status.textContent='Recovery did not finish successfully. '+(historicalReviewRecovery.error||'Check Bulk jobs for details.');
    else{
     $('historical-review-actions').hidden=false;$('historical-review-recover').hidden=true;
     status.textContent='Historical filing verified. Filed at '+refreshed.path+'.';await showHistoricalNext(source,id);
    }
    return;
   }
   if(['paused','cancelled','failed'].includes(d.job.state))throw Error(d.job.error||d.job.state);
   status.textContent='Historical recovery · '+d.job.state+' · '+job;
   await new Promise(resolve=>setTimeout(resolve,1200));
  }
 }catch(e){
  if(current===id)status.textContent='Recovery could not be confirmed. Check Bulk jobs before retrying. '+e.message;
 }finally{historicalReviewSubmitting=false;}
};
function renderEnrichment(a){
 const target=$('enrichment-results'), status=$('enrichment-status'), generate=$('generate-enrichment');
 target.replaceChildren();$('accept-recommended').hidden=true;$('historical-use-suggestions').hidden=true;
 $('review-recommendations').hidden=true;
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
 const accept=async (fields,returnToControls=false)=>{
  if(a.historical_recovery&&historicalDraftDirty&&!confirm('Replace unsaved review edits with the saved AI suggestions?'))return;
  status.textContent='Saving selected suggestions…';
  if(a.historical_recovery)$('historical-review-status').textContent='Saving selected suggestions…';
  try{
   const updated=await request('assets/'+a.id+'/enrichment/accept',{id:e.id,fields});
   await loadReview(updated.id);
   if(a.historical_recovery){
    $('historical-review-status').textContent=historicalReviewRecovery?.issues?.length?
     'Suggestions saved. Complete the remaining highlighted fields before filing.':
     updated.status==='reviewed'?'Suggestions saved. The image is ready for verified filing.':
     'Suggestions saved. Review the populated fields and save the metadata before filing.';
   }
   notice('Selected suggestions saved.');
   if(returnToControls){
    const heading=$('classification-heading');heading.tabIndex=-1;
    heading.scrollIntoView({block:'start'});heading.focus({preventScroll:true});
   }
  }catch(error){
   status.textContent='Suggestions were not saved. '+error.message;
   if(a.historical_recovery)$('historical-review-status').textContent=status.textContent;
   throw error;
  }
 };
 for(const [key,value] of Object.entries(p.values)){
  const row=el('div');row.className='enrichment-row';
  const conflict=p.conflicts.includes(key);
  row.append(el('strong',labels[key]||key),el('p','Current · '+fmt(live[key])),
   el('p','AI suggested · '+fmt(value)+(conflict?' · Conflicts with current value':'')));
  const button=el('button','Accept '+(labels[key]||key));button.type='button';
  button.onclick=safe(()=>accept([key]));row.append(button);target.append(row);
 }
 const recommended=Object.keys(p.values).filter(k=>
  (!p.conflicts.includes(k)||(k==='title'&&a.title_is_placeholder&&p.baseline.title===a.title))&&
  JSON.stringify(live[k])!==JSON.stringify(p.values[k]));
 const jump=$(a.historical_recovery?'historical-use-suggestions':'review-recommendations');
 jump.hidden=!recommended.length;
 jump.onclick=()=>{
  $('accepted-suggestions').open=true;
  $('recommendations-heading').scrollIntoView({block:'start'});
  $('recommendations-heading').focus({preventScroll:true});
 };
 const all=$('accept-recommended');
 all.hidden=!recommended.length;all.onclick=safe(()=>accept(recommended,true));
}
$('back-to-review-controls').onclick=()=>{
 const heading=$('classification-heading');
 heading.tabIndex=-1;heading.scrollIntoView({block:'start'});heading.focus({preventScroll:true});
};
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
 sourceOriginSuggestion=inspection?.origin_suggestion?.basis==='inferred'?inspection.origin_suggestion:null;
 $('use-origin-suggestion').hidden=!sourceOriginSuggestion;
 $('inspection-status').textContent=inspection?.state==='unavailable'?'Inspection unavailable · '+inspection.error:
  inspection?.state==='extracted'?'Inspection complete · verified technical metadata saved.':'Not yet inspected.';
 if(!inspection){target.append(el('p','Inspect the source to extract embedded metadata and companions.'));return;}
 if(inspection.technical)target.append(el('p','Verified · '+inspection.technical.width+' × '+inspection.technical.height+' · '+inspection.technical.format));
 if(inspection.origin_suggestion){const h=inspection.origin_suggestion;
  target.append(el('p','Origin suggestion · '+h.origin+' · '+h.basis+' · '+h.evidence+' (approved metadata unchanged)'));}
 const source=metadata.source_provenance||{};
 let found=false;
 for(const [group,values] of Object.entries(source)){
  if(!values||(Array.isArray(values)&&!values.length)||(typeof values==='object'&&!Object.keys(values).length))continue;
  found=true;const section=el('details');section.append(el('summary',group==='companions'?'Companion files':group.toUpperCase()));
  const data=el('pre',typeof values==='string'?values:JSON.stringify(values,null,2));section.append(data);target.append(section);
 }
 if(!found)target.append(el('p','No supported embedded or companion metadata found.'));
}
$('use-origin-suggestion').onclick=()=>{
 if(!sourceOriginSuggestion)return;
 // Applying evidence opens an editable draft. Saving still requires operator approval.
 if($('review-fields').hidden)$('edit-reviewed').onclick();
 $('review-origin').value=sourceOriginSuggestion.origin;
 $('origin-basis').value='inferred';
 $('origin-notes').value=sourceOriginSuggestion.evidence;
 notice('Origin suggestion added to the review draft. Save to apply it.');
};
let approvedPlanSerial=0;
async function prepareApprovedDestination(id){
 const serial=++approvedPlanSerial;
 approvedFiling=null;
 $('file-image').disabled=true;$('preview-file').hidden=true;$('file-preview').textContent='Checking destination…';
 try{const group=await request('batches',{ids:[id]});
  const prepared=await request('batches/'+group.id+'/prepare',{},180000), p=prepared.plans[id];
  if(!p)throw Error(prepared.errors[id]||'Image is not eligible for filing.');
  if(id!==current)return;
  if(serial!==approvedPlanSerial)return;
  approvedFiling={group:group.id,authorization:prepared.authorization,entry:{id,token:p.token,acknowledged:true,destination:p.relative}};
  const folder=p.relative.includes('/')?p.relative.slice(0,p.relative.lastIndexOf('/')):'Archive root';
  $('file-preview').textContent='Destination folder: '+folder+' · Filename: '+p.filename+(p.duplicate?' · Existing verified copy':'');
  $('file-image').disabled=!info.filing;
  if(!info.filing)$('file-preview').textContent+=' · Archive writes are disabled. Enable manual filing in Photo Vault configuration.';
 }catch(e){if(id!==current||serial!==approvedPlanSerial)return;
  $('file-preview').textContent='Destination check failed: '+e.message+' Check the archive connection and filename, then retry or edit metadata.';
  $('preview-file').hidden=false;
 }
}
$('edit-reviewed').onclick=()=>{$('review-fields').hidden=false;$('save-review').hidden=false;$('save-next').hidden=!!historicalReviewRecovery;$('edit-reviewed').hidden=true;$('file-image').hidden=true;$('preview-file').hidden=true;
 if(historicalReviewRecovery){$('historical-review-recover').disabled=true;$('historical-review-status').textContent='Save the catalogue changes before filing.';}};
$('preview-file').onclick=safe(()=>prepareApprovedDestination(current));
async function singleJob(job){
 if(!job)throw Error('Job could not be identified. Check Bulk jobs.');
 $('file-preview').textContent='Queued. Checking progress…';
 for(;;){
  const d=await request('jobs/'+job);
  if(d.job.state==='completed'){
   if(d.errors.length)throw Error(d.errors.map(x=>x.error).join(' · '));
   await loadReview(current);notice('Archive and catalogue verified. Inbox source removed with recovery copy retained.');return;
  }
  if(['paused','cancelled','failed'].includes(d.job.state))throw Error(d.job.error||'Job '+d.job.state+'. See Bulk jobs.');
  $('file-preview').textContent='Filing and verification · '+(d.job.done||0)+' / '+(d.job.total||0)+' · '+d.job.state;
  await new Promise(resolve=>setTimeout(resolve,1200));
 }
}
$('file-image').onclick=safe(async event=>{
 const button=$('file-image');if(!event.isTrusted||button.disabled||!approvedFiling||filingActive)return;
 button.disabled=true;filingActive=true;
 try{const p=approvedFiling;approvedFiling=null;
  const r=await request('batches/'+p.group+'/approve-and-file',{entries:[p.entry],authorization:p.authorization,confirmed:true});
  if(!r.job)throw Error(r.error);await singleJob(r.job);
 }catch(e){
  $('file-preview').textContent='Filing could not be confirmed: '+e.message+' Check Bulk jobs before retrying.';
 }finally{filingActive=false;}
});
const csv=id=>$(id).value.split(',').map(x=>x.trim()).filter(Boolean);
async function saveReview(){const sub=$('subcategory').value.trim().replaceAll('/','-');const category=$('review-category').value;
 const payload={title:$('title').value,category:category+(category&&sub?'/'+sub:''),description:$('description').value,tags:csv('tags'),
  details:{asset_type:$('review-type').value,origin:$('review-origin').value,origin_basis:$('origin-basis').value,origin_evidence:$('origin-notes').value,
   secondary_categories:csv('secondary'),collections:csv('collections'),entities:csv('entities')}};
 if(historicalReviewRecovery){
  const {issues}=await request('assets/'+current+'/historical-review-check',payload);
  showHistoricalIssues(issues);
  if(issues.length){
   $('historical-review-status').textContent='Metadata was not saved. Complete the highlighted fields before filing.';
   const field=issues[0].field;$('review-fields').hidden=false;
   $(field==='category'?'review-category':field)?.focus();return false;
  }
 }
 await request('assets/'+current+'/review',payload);return true;
}
$('review-form').addEventListener('input',()=>{
 if(historicalReviewRecovery&&!$('review-fields').hidden){
  historicalDraftDirty=true;
  $('historical-review-recover').disabled=true;
  $('historical-review-status').textContent='Changes are not saved. Save reviewed metadata before filing.';
 }
});
$('review-form').onsubmit=e=>{e.preventDefault();safe(async()=>{if(!await saveReview())return;
 if(historicalReviewRecovery){await loadReview(current);notice('Metadata saved. Use Recover and file to file this image.');return;}
 if(params.get('from')==='batch'){location.href=returnURL();return;}
 if(currentRoot==='inbox'){
  const u=new URL(location.href);u.searchParams.delete('selection');
  if(params.get('from')!=='browse')u.searchParams.set('from','approved');
  location.href=u.pathname+u.search;return;
 }
 location.href=returnURL();})();};
$('save-next').onclick=safe(async()=>{if(!await saveReview())return;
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
let pendingState=null,pendingRefreshing=false,pendingFingerprint='',pendingPreparedAt=0,pendingOffset=0;
function updatePendingButton(){
 const b=$('pending-file'), n=pendingState?.count||0;
 b.textContent='Approve and file pending batch'+(n?' ('+n+')':'');
 b.disabled=!pendingState?.authorization||!info.filing||!info.cleanup||analysisActive||submittingAnalysis||filingActive;
}
async function pendingItems(){
 if(!pendingState?.run||!$('pending-details').open)return;
 const state=pendingState, d=await request('pending-batch/'+state.batch+'/'+state.run+'/items?offset='+pendingOffset);
 if(state!==pendingState)return;
 const box=$('pending-items');box.replaceChildren();
 for(const item of d.items){
  const row=el('article',undefined,'pending-item');
  row.append(el('strong',item.fields?.title||item.id),el('p',item.fields?.description||'No description'),
   el('p','Classification · '+(item.fields?.category||'Unclassified')+' · Tags · '+(item.fields?.tags||[]).join(', ')),
   el('p','Type · '+(item.fields?.details?.asset_type||'image')+' · Origin · '+(item.fields?.details?.origin||'unknown')),
   el('p','Destination · '+(item.destination||'Unavailable')));
  for(const key of ['secondary_categories','collections','entities']){
   const values=item.fields?.details?.[key]||[];if(values.length)row.append(el('p',key.replaceAll('_',' ')+' · '+values.join(', ')));
  }
  const issues=[...item.blocking,...item.concerns,item.error].filter(Boolean);
  if(issues.length)row.append(el('p',issues.join(' · '),'batch-warning'));
  box.append(row);
 }
 $('pending-page').textContent=(d.offset+1)+'–'+Math.min(d.offset+40,d.total)+' of '+d.total;
 $('pending-prev').disabled=d.offset===0;$('pending-next').disabled=d.offset+40>=d.total;
}
async function refreshPending(force=false){
 if(view!=='inbox'||pendingRefreshing||filingActive)return;
 pendingRefreshing=true;
 try{
  const found=await request('pending-batch');
  $('pending-batch').hidden=!found.count;
  if(!found.count){pendingState=null;pendingFingerprint=found.fingerprint;updatePendingButton();return;}
  if(!force&&found.fingerprint===pendingFingerprint&&pendingState&&Date.now()-pendingPreparedAt<600000)return;
  pendingState={count:found.count};updatePendingButton();
  $('pending-details').hidden=true;$('pending-details').open=false;
  $('pending-progress').hidden=false;$('pending-progress').removeAttribute('value');
  $('pending-status').textContent='Recovering saved analysis and preparing destinations…';
  $('pending-note').textContent='No analysis is repeated. Filing requires your approval.';
  const run=await request('pending-batch/prepare',{});
  if(!run.count){pendingState=null;pendingFingerprint='';$('pending-batch').hidden=true;return;}
  pendingState={...run};updatePendingButton();
  for(;;){
   const s=await request('pending-batch/'+run.batch+'/'+run.run+'/status');
   if(s.state==='failed')throw Error(s.error||'Preparation failed.');
   if(s.state==='completed'){
    pendingState={...run,...s};pendingFingerprint=run.fingerprint;pendingPreparedAt=Date.now();pendingOffset=0;
    $('pending-progress').hidden=true;$('pending-details').hidden=false;
    $('pending-status').textContent=s.ready+' / '+s.count+' destinations validated'+(s.unready?' · '+s.unready+' need attention.':'.');
    $('pending-note').textContent=s.unready?'Review the issues below and refresh validation before filing.':
     'Approval applies the displayed metadata and destinations, including any listed concerns. Verified source recovery remains enabled.';
    updatePendingButton();return;
   }
   $('pending-progress').max=s.total||1;$('pending-progress').value=s.done;
   $('pending-status').textContent=(s.phase==='metadata'?'Reading saved metadata':'Checking filing destinations')+' · '+s.done+' / '+s.total;
   await new Promise(resolve=>setTimeout(resolve,1500));
  }
 }catch(e){
  pendingState=null;pendingFingerprint='';$('pending-progress').hidden=true;
  $('pending-status').textContent='Could not prepare the pending batch. '+e.message;
  updatePendingButton();
 }finally{pendingRefreshing=false;}
}
$('pending-retry').onclick=()=>refreshPending(true);
$('pending-details').ontoggle=()=>{if($('pending-details').open)pendingItems().catch(e=>notice(e.message));};
$('pending-prev').onclick=()=>{pendingOffset=Math.max(0,pendingOffset-40);pendingItems().catch(e=>notice(e.message));};
$('pending-next').onclick=()=>{pendingOffset+=40;pendingItems().catch(e=>notice(e.message));};
$('pending-file').onclick=safe(async event=>{
 if(!event.isTrusted||$('pending-file').disabled||!pendingState?.authorization)return;
 const state=pendingState;filingActive=true;updatePendingButton();updateBatchActions();
 $('pending-status').textContent='Submitting approved filing to the durable queue…';
 try{
  const r=await request('pending-batch/'+state.batch+'/approve-and-file',{authorization:state.authorization,confirmed:true});
  pendingState=null;pendingFingerprint='';sessionStorage.setItem('irl-filing-job',r.job);
  $('pending-status').textContent='Filing queued. See filing progress below.';
  await monitorFiling(r.job);
 }catch(e){
  pendingState=null;pendingFingerprint='';filingActive=false;
  $('pending-status').textContent='Submission could not be confirmed. Check Bulk jobs before retrying. '+e.message;
 }finally{updatePendingButton();}
});
let batchData=null,batchPlans=new Map(),batchLoading=false,batchGeneration=0,batchAuthorization=null;
function queueInboxPreparation(ids){
 const signature=[...ids].sort().join(',');
 if(signature===inboxSignature){if(batchData&&!batchLoading)updatePreparedBatchActions();return;}
 inboxSignature=signature;clearTimeout(inboxPrepareTimer);++batchGeneration;batchData=null;batchPlans=new Map();batchLoading=false;
 $('batch-results').hidden=!ids.length;$('batch-result-actions').hidden=true;$('batch-cards').replaceChildren();
 if(!ids.length)return;
 $('batch-status').textContent='Preparing saved metadata and destinations…';
 const generation=batchGeneration;
 inboxPrepareTimer=setTimeout(async()=>{
  try{const group=await request('batches',{ids});if(generation!==batchGeneration)return;await loadBatch(group.id);}
  catch(e){if(generation===batchGeneration){$('batch-status').textContent='Preparation failed. '+e.message;
   const retry=el('button','Retry preparation');retry.onclick=()=>{inboxSignature='';updateBatchActions();};$('batch-status').append(retry);}}
 },350);
}
function batchReviewURL(id){return view==='inbox'?base+'?view=review&asset='+id+'&from=browse':base+'?view=review&asset='+id+'&from=batch&batch='+batchData.id;}
function updatePreparedBatchActions(){
 if(!batchData)return;
 const ready=batchData.items.filter(x=>!x.deferred&&!x.blocking.length&&batchPlans.get(x.id)?.token===x.token);
 const concerns=ready.filter(x=>x.concerns.length).length;
 $('batch-approval-note').textContent='Filing approves the displayed metadata and destinations.'+
  (concerns?' Clicking the button acknowledges the displayed advisory concerns for '+concerns+' images.':'');
 $('batch-file').disabled=batchLoading||analysisActive||submittingAnalysis||filingActive||(view==='inbox'&&!pageReady)||!info.filing||!ready.length||!batchAuthorization;
 $('batch-file').textContent='Approve and file selected ('+ready.length+')';
}
async function prepareBatch(id,generation){
 const run=await request('batches/'+id+'/prepare-start',{});
 while(generation===batchGeneration){
  const state=await request('batches/'+id+'/preparations/'+run.id);
  if(generation!==batchGeneration)return null;
  if(state.state==='completed')return {data:state.data,prepared:state.prepared};
  if(state.state==='failed')throw Error(state.error||'Filing preview failed.');
  $('batch-status').textContent=(state.phase==='metadata'?'Reading saved metadata':'Checking filing destinations')+
   ' · '+state.done+' / '+state.total+'…';
  await new Promise(resolve=>setTimeout(resolve,1000));
 }
 return null;
}
async function loadBatch(id){
 const generation=++batchGeneration;batchData=null;batchPlans=new Map();batchAuthorization=null;batchLoading=true;
 $('batch-result-actions').hidden=true;$('batch-continue').hidden=true;$('batch-cards').replaceChildren();
 $('batch-status').textContent='Loading saved analysis…';
 try{
  const preview=await prepareBatch(id,generation);if(!preview||generation!==batchGeneration)return;
  const {data,prepared}=preview;
  batchData=data;$('batch-result-actions').hidden=false;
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
    const reviewLink=link('Review individually',batchReviewURL(item.id));if(view==='inbox')reviewLink.onclick=rememberBrowse;
    body.append(dest,select,reviewLink);
    if(item.deferred){const restore=el('button','Restore to batch');restore.onclick=safe(async()=>{
     await request('batches/'+id+'/defer',{ids:[item.id],deferred:false});await loadBatch(id);
    });body.append(restore);}
    card.append(image,body);section.append(card);
    if(!item.deferred&&!item.blocking.length)destinations.set(item.id,{item,dest});
   }
   $('batch-cards').append(section);
  }
  batchAuthorization=prepared.authorization;
  let failed=0;
  for(const {item,dest} of destinations.values()){
   const plan=prepared.plans[item.id];
   if(!plan||plan.token!==item.token){failed++;dest.textContent='Destination unavailable · '+(prepared.errors[item.id]||'Metadata changed. Refresh selection.');continue;}
   batchPlans.set(item.id,plan);dest.textContent='Destination · '+plan.relative+(plan.duplicate?' (verified duplicate)':'');
  }
  const ready=batchPlans.size;
  $('batch-status').textContent=data.items.length+' selected · '+ready+' validated · '+failed+' destination failures · '+
   data.items.filter(x=>x.deferred||x.filed||x.blocking.length).length+' excluded. No files submitted.';
 }catch(e){if(generation===batchGeneration){
  $('batch-status').textContent='Could not prepare batch: '+e.message+' ';
  const retry=el('button','Retry preparation');retry.onclick=()=>loadBatch(id);$('batch-status').append(retry);
 }}
 finally{if(generation===batchGeneration){batchLoading=false;updatePreparedBatchActions();}}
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
 if(view==='inbox'){
  for(const id of ids)selected.delete(id);saveSelection();
  for(const c of $('gallery').querySelectorAll('input[data-asset-id]'))c.checked=selected.has(c.dataset.assetId);
  updateBatchActions();return;
 }
 await request('batches/'+batchData.id+'/defer',{ids,deferred:true});await loadBatch(batchData.id);
});
$('batch-file').onclick=safe(async event=>{
 if(!event.isTrusted||$('batch-file').disabled||!batchData||analysisActive||filingActive)return;
 const entries=batchData.items.filter(x=>!x.deferred&&!x.blocking.length&&batchPlans.get(x.id)?.token===x.token)
  .map(x=>({id:x.id,token:x.token,acknowledged:true,destination:batchPlans.get(x.id).relative}));
 if(!entries.length)return;
 filingActive=true;$('batch-file').disabled=true;$('batch-status').textContent='Approving and submitting guarded filing…';
 try{
  const r=await request('batches/'+batchData.id+'/approve-and-file',{entries,authorization:batchAuthorization,confirmed:true});
  batchAuthorization=null;
  if(!r.job){filingActive=false;$('batch-status').textContent=r.error;return;}
  if(view==='inbox'){
   sessionStorage.setItem('irl-filing-job',r.job);
   $('batch-status').textContent='Filing submitted. See filing progress below.';
   await monitorFiling(r.job);return;
  }
  for(;;){const d=await request('jobs/'+r.job);const j=d.job;
   $('batch-status').textContent='Filing and verification · '+j.done+' / '+j.total+' · '+j.state;
   if(!['queued','running'].includes(j.state)){
   const errors=j.failed||0, ok=(j.done||0)-errors;
    $('batch-status').textContent='Filing '+j.state+' · '+ok+' verified · '+errors+' failed · '+
     Math.max(0,entries.length-ok-errors)+' remaining.'+(errors?' '+d.errors.map(e=>e.error).join(' · '):'')+' Verified sources moved to recovery storage.';
    filingActive=false;$('batch-continue').hidden=false;return;
   }
   await new Promise(r=>setTimeout(r,1200));
  }
 }catch(e){$('batch-status').textContent='Submission or status could not be confirmed. Check Bulk jobs before retrying. '+e.message;}
});
async function initHistorical(){
 let data=null, busy=false, lastJob='', stopPending=false, revision=0, mutating=false;
  let job=null, statusBusy=false, statusKnown=false, legacyStatus=false, inventoryAt=0, scanPoll=null;
  let galleryRevision='', refreshTimer=null;
  function scheduleGalleryRefresh(){
   if(refreshTimer!==null||document.hidden)return;
   refreshTimer=setTimeout(function refreshWhenIdle(){
    refreshTimer=null;
    if(document.hidden)return;
    if(browseActive||busy||mutating){refreshTimer=setTimeout(refreshWhenIdle,3000);return;}
    if(pageReady)browse(true);
   },12000);
  }
 try{job=JSON.parse(sessionStorage.getItem('irl-historical-job')||'null');}catch(_){}
 const fmt=s=>{s=Math.max(0,Math.round(s||0));return Math.floor(s/3600)+'h '+Math.floor(s%3600/60)+'m '+s%60+'s';};
 const controls=()=>{
  const j=job, active=j&&['queued','running','stopping','paused'].includes(j.state);
  const selection=[...selected].map(id=>selectionInfo.get(id));
  const pending=selection.every(i=>i?.historical_state==='pending');
  const held=selection.length>0&&selection.length<=10&&selection.every(i=>['exception','failure'].includes(i?.historical_state));
  window.historicalCanStart=statusKnown&&!data?.inventory_pending&&!busy&&(!active||(j.state==='paused'&&j.full&&selected.size>0))&&!!data?.counts?.remaining;
  $('historical-sample').disabled=!info.historical||!window.historicalCanStart||selected.size>10||!pending;
  $('historical-recover').disabled=!statusKnown||busy||!!data?.inventory_pending||!info.historical||!held||!!(active&&!(j.state==='paused'&&j.full));
  $('historical-full').disabled=!statusKnown||busy||!!data?.inventory_pending||!info.historical||!!active||!data?.counts?.remaining;
  $('historical-stop').disabled=stopPending||!j||!['queued','running'].includes(j.state);
   $('historical-resume').disabled=!statusKnown||!info.historical||j?.state!=='paused'||!j?.resume_ready;
 };
 window.historicalControls=controls;
 function renderJob(){
  const j=job;
  const done=j?(j.counts?.done||0)+(j.counts?.error||0):0;
  const rate=j?.elapsed_seconds?done/j.elapsed_seconds:0;
  $('historical-progress').textContent=j?
   j.state+' · '+done+' / '+(j.total||0)+(j.elapsed_seconds!=null?
   ' · Elapsed '+fmt(j.elapsed_seconds)+' · '+(rate*60).toFixed(2)+' images/min · ETA '+(rate?fmt((j.total-done)/rate):'unknown'):'')+
   (j.current?' · '+j.current:'')+(j.operation&&!(j.state==='running'&&j.operation.startsWith('Paused'))?' · '+j.operation:'')+(j.error?' · '+j.error:''):
   'No historical job has been started.';
  if(j?.state==='paused'&&!j.resume_ready)$('historical-progress').textContent+=' · Full resume awaits controlled sample acceptance.';
  const bar=$('historical-bar');bar.hidden=!j;if(j){bar.max=j.total||1;bar.value=done;}
  $('historical-results').hidden=!j?.results?.length;
  const results=$('historical-result-list');results.replaceChildren();
  for(const r of j?.results||[]){
   const row=el('p',r.source+' · '+r.state+(r.destination?' · '+r.destination:'')+(r.error?' · '+r.error:''));
   if(r.asset_id)row.append(' ',link('Inspect catalogue',base+'?view=review&asset='+r.asset_id));
   results.append(row);
  }
  controls();
 }
 async function loadStatus(){
  if(statusBusy||mutating)return;
  const version=revision;statusBusy=true;
  try{
   let d, useLegacy=legacyStatus;
   if(!legacyStatus){
    try{d=await request('historical/status',undefined,5000);}
    catch(e){useLegacy=true;if(e.message==='Route not found.')legacyStatus=true;}
   }
   if(useLegacy){
    // Older hosts can still reconnect to a running job without an archive scan.
    const activity=await request('operations');
    const op=activity.items.find(r=>r.title==='Historical archive processing'&&['working','waiting','queued'].includes(r.state));
    if(op){
     const id=op.id.slice(4);
     if(version!==revision)return;
     if(job?.id!==id){
      job={id,state:op.state==='queued'?'queued':'running',counts:{done:op.done||0},total:op.total||0,operation:op.stage};
      sessionStorage.setItem('irl-historical-job',JSON.stringify(job));
       renderJob();
     }
     const detail=await request('jobs/'+id);
     const j=detail.job;
     const checkpoint=data?.job?.id===id?data.job:null;
     d={job:{...checkpoint,...j,counts:{done:j.done-j.failed,error:j.failed},
      elapsed_seconds:checkpoint?checkpoint.elapsed_seconds+Math.max(0,(Date.now()-inventoryAt)/1000):undefined,
      operation:op.stage}};
    }else{
     // The full inventory supplies paused and completed job details on older hosts.
     const known=job?.id||data?.job?.id;
     if(known){
      const detail=await request('jobs/'+known);
      d={job:{...(data?.job?.id===known?data.job:job),...detail.job,
       counts:{done:detail.job.done-detail.job.failed,error:detail.job.failed}}};
     }else{if(!data)return;d={job:data.job};}
    }
   }
   if(version!==revision)return;
   job=d.job;statusKnown=true;
   if(job)sessionStorage.setItem('irl-historical-job',JSON.stringify(job));
   else sessionStorage.removeItem('irl-historical-job');
   renderJob();
    const nextRevision=job?JSON.stringify([job.id,job.state,job.counts?.done,job.counts?.error]):'';
    if(galleryRevision&&nextRevision!==galleryRevision)scheduleGalleryRefresh();
    galleryRevision=nextRevision;
  }catch(e){
   if(version===revision)$('historical-progress').textContent='Job status temporarily unavailable. '+
    (job&&['queued','running'].includes(job.state)?'Stop remains available for the last known job. ':'')+'Retrying automatically. '+e.message;
  }finally{statusBusy=false;}
 }
 async function load(refresh=false){
  if(busy||mutating)return;
  clearTimeout(scanPoll);scanPoll=null;
  const version=revision;busy=true;controls();
  try{
   const d=await request('historical?limit=1'+(refresh?'&refresh=1':''));
   if(version!==revision)return;
   if(d.scanning){data=null;$('historical-counts').textContent='Verifying archive root in the background…';
    scanPoll=setTimeout(()=>{if(!document.hidden)load();},5000);return;}
   if(d.error)throw Error(d.error);
   data=d;inventoryAt=Date.now();
   if(legacyStatus&&!statusKnown)loadStatus();
   const c=d.counts;
   $('historical-counts').textContent='Remaining '+c.remaining+' · Processed '+c.processed+
    ' · Filed '+c.filed+' · Exceptions '+c.exceptions+' · Failures '+c.failures;
   if(d.discovery_warning)$('historical-counts').textContent+=' · Archive refresh failed: '+d.discovery_warning;
   if(d.inventory_pending){$('historical-counts').textContent+=' · Indexing missing catalogue facts in the background.';
    scanPoll=setTimeout(()=>{if(!document.hidden)load();},5000);}
   const signature=JSON.stringify(c);
   if(signature!==lastJob){lastJob=signature;if(pageReady)await browse(true);}
  }catch(e){$('historical-counts').textContent='Archive verification temporarily unavailable. Retrying in the background.';
   scanPoll=setTimeout(()=>{if(!document.hidden)load();},15000);}
  finally{busy=false;controls();}
 }
 async function send(path,body){
  mutating=true;revision++;
  try{
   const response=await request('historical/'+path,Object.assign({confirmed:true},body));
   if(response.job)job={id:response.job,state:'queued',total:response.total,counts:{}};
   else if(response.state&&job)job.state=response.state;
   if(job)sessionStorage.setItem('irl-historical-job',JSON.stringify(job));
  }
  finally{mutating=false;revision++;}
  await loadStatus();
  await load();
 }
 $('historical-filter').onchange=safe(()=>{offset=0;return browse();});
 $('historical-recover').onclick=safe(async()=>{
  const names=[...selected].map(id=>selectionInfo.get(id)?.filename).filter(Boolean);
  if(!names.length||names.length>10)return;
  if(confirm('Recover these '+names.length+' selected images using their saved analysis?')){
   $('historical-recover').disabled=true;
   try{await send('start',{recover:true,names});selected.clear();saveSelection();await browse(true);}
   finally{controls();}
  }
 });
 $('historical-sample').onclick=safe(async()=>{
  const selection=[...selected].map(id=>selectionInfo.get(id)?.filename).filter(Boolean);
  if(confirm('Authorise classification and verified moves for '+(selection.length||'up to 10')+' root images?')){
   await send('start',selection.length?{names:selection}:{limit:10});selected.clear();saveSelection();await browse(true);
  }
 });
 $('historical-full').onclick=safe(async()=>{
  $('historical-full').disabled=true;
  try{await send('start',{full:true});}finally{controls();}
 });
 $('historical-stop').onclick=safe(async()=>{
  if(!job||stopPending)return;
  const id=job.id;stopPending=true;mutating=true;revision++;controls();
  $('historical-progress').textContent='Stopping · waiting for the current verified transaction…';
  try{
   const response=await request('historical/'+id+'/stop',{confirmed:true});
   if(job?.id===id)job.state=response.state;
   if(job)sessionStorage.setItem('irl-historical-job',JSON.stringify(job));
   $('historical-progress').textContent=response.state==='paused'?'Paused · processing stopped':
    'Stopping · completing the current verified transaction…';
  }catch(e){
   stopPending=false;controls();
   $('historical-progress').textContent='Stop not confirmed. Retry Stop or check the job status. '+e.message;
   throw e;
  }finally{stopPending=false;mutating=false;revision++;controls();}
  await loadStatus();
 });
 for(const action of ['resume']){
  $('historical-'+action).onclick=safe(async()=>{
   const message={stop:'Stop after the current image?',resume:'Authorise resuming this historical job?',
    accept:'Accept the completed controlled subset and enable full-archive start?'}[action];
    if(job&&confirm(message)){
     try{await send(job.id+'/'+action,{});await loadStatus();}
     catch(e){$('historical-progress').textContent='Resume was not confirmed. '+e.message;throw e;}
    }
  });
 }
 $('historical-refresh').onclick=safe(async()=>{lastJob='';await load(true);});
 controls();
 setInterval(()=>{if(!document.hidden)loadStatus();},3000);
 timer=setInterval(()=>{if(!document.hidden&&pageReady)load();},900000);
 document.addEventListener('visibilitychange',()=>{if(!document.hidden){loadStatus();if(pageReady)load();}});
 loadStatus();
 if(pageReady)load();else window.addEventListener('irl-gallery-ready',()=>load(),{once:true});
}

safe(async()=>{
 if(view==='historical'){
  $('historical').hidden=false;
  for(const id of ['batch-actions','status'])$(id).hidden=true;
  initHistorical().catch(e=>notice(e.message));
 }
 const browsing=!['jobs','batches'].includes(view)&&!focusedReview;
 let firstPage;
 if(browsing){
  restoreBrowse();
  if(['inbox','browse'].includes(view))loadTransferReceipts().catch(()=>{});
  if(['inbox','browse'].includes(view)){
   setInterval(()=>{if(!document.hidden)loadTransferReceipts().catch(()=>{});},15000);
   document.addEventListener('visibilitychange',()=>{if(!document.hidden)loadTransferReceipts().catch(()=>{});});
  }
  if(view==='discover')for(const id of ['scan','classify','select-all','clear','rules','selected'])$(id).hidden=true;
  firstPage=browse(); // Catalogue results do not depend on host status or taxonomy.
 }
  try{info=await request('info');if(info.readiness_version)await taxonomy();}
  catch(e){
   notice('Library controls temporarily unavailable. Retrying. '+e.message);
   if(!info.readiness_version){
    const retryInfo=async()=>{
     try{
      info=await request('info');window.historicalControls?.();
      $('classify').disabled=!info.classification;updateBatchActions();
      if(info.readiness_version)await taxonomy();
      notice();
     }catch(_){setTimeout(retryInfo,15000);}
    };
    setTimeout(retryInfo,5000);
   }
  }
 finally{infoReady=true;markGalleryReady();}
 if(!info.readiness_version){
  for(const id of ['type-filter','origin-filter','import-selected','save-next','inspect-metadata','review-import'])
   $(id).hidden=true;
  for(const id of ['review-type','review-origin','origin-basis','secondary','collections','entities'])$(id).closest('label').hidden=true;
 }
 $('classify').disabled=!info.classification;
 updateBatchActions();
 if(view==='inbox'){
  refreshPending();
  setInterval(()=>refreshPending(),15000);
 }
 $('bulk-mode').querySelector('[value="autonomous_file"]').disabled=!info.unattended;
 $('rules').hidden=!info.classification;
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
