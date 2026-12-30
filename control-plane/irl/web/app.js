const $ = id => document.getElementById(id);
const api = '/irl/api/v1/';
const params = new URLSearchParams(location.search);
const view = location.pathname.endsWith('/discover') ? 'discover' : (params.get('view') || 'browse');
const categories = ['people','places','documents','food','nature','technology','screenshots','vehicles','receipts','other'];
const selected = new Set(JSON.parse(sessionStorage.getItem('irl-selected') || '[]'));
let offset=0, total=0, current=null, info={}, browseRequest=0, controller=null;
let reviewViewer=null, restoreScroll=null;
const legacyDismissed=new Set();
function rememberBrowse(){
 const state={url:location.pathname+location.search,offset,scroll:window.scrollY,
  search:$('search').value,category:$('category').value,status:$('status').value,sort:$('sort').value,
  'type-filter':$('type-filter').value,'origin-filter':$('origin-filter').value};
 history.replaceState({...history.state,irlBrowse:state},'',location.href);
 sessionStorage.setItem('irl-return',JSON.stringify(state));
}
function restoreBrowse(){
 let state=history.state?.irlBrowse;
 if(params.get('restore')==='1'){
  try{state=JSON.parse(sessionStorage.getItem('irl-return')||'null');}catch(_){}
  const u=new URL(location.href);u.searchParams.delete('restore');history.replaceState(history.state,'',u);
 }
 if(!state){if(params.get('status'))$('status').value=params.get('status');return;}
 for(const key of ['search','category','status','sort','type-filter','origin-filter'])$(key).value=state[key]||'';
 offset=state.offset||0;restoreScroll=state.scroll||0;
}
function returnURL(){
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
async function request(path, body){
 const r=await fetch(api+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 const data=await r.json(); if(!r.ok) throw Error(data.error||r.statusText); return data;
}
function safe(fn){return (...args)=>Promise.resolve().then(()=>fn(...args)).catch(e=>notice(e.message));}
function el(tag,text,cls){const n=document.createElement(tag); if(text!==undefined)n.textContent=text; if(cls)n.className=cls; return n;}
function saveSelection(){sessionStorage.setItem('irl-selected',JSON.stringify([...selected])); $('selected').textContent=selected.size+' selected';}
function link(label,href){const a=el('a',label,'button'); a.href=href; return a;}
const base='/image-reference-library';
const names={browse:'Browse archive',inbox:'Inbox',review:'Assisted review',jobs:'Bulk jobs',discover:'VRL discovery'};
for(const [key,label] of Object.entries(names)){
 const a=el('a',label); a.href=key==='discover'?'/visual-reference-library/discover':base+'?view='+key;
 if(key===view){a.className='active';a.setAttribute('aria-current','page');} $('nav').append(a);
}
for(const id of ['category','review-category','allowed-category']){
 if(id==='review-category') $(id).append(new Option('Uncategorised',''));
 for(const c of categories) $(id).append(new Option(c,c));
}
const headings={browse:['Photo Vault','Discover the archive and review incoming images.'],
 inbox:['Image Inbox','Inspect incoming files before filing.'],review:['Assisted review','Review suggested metadata and accept changes.'],
 jobs:['Processing jobs','Manage durable background jobs and resource admission.'],
 discover:['Discover from Photo Vault','Select an archive image for a managed VRL copy.']};
if(!headings[view]) location.replace(base);
$('heading').textContent=headings[view][0]; $('subtitle').textContent=headings[view][1];
if(view==='discover') $('kicker').textContent='VRL / DISCOVER FROM PHOTO VAULT';
async function browse(preserve=false){
 const serial=++browseRequest, q=filters();q.set('offset',offset);q.set('limit',pageSize);q.set('sort',$('sort').value);q.set('compact','1');
 if(controller)controller.abort();controller=new AbortController();
 const scroll=window.scrollY;
 $('browse-state').textContent=preserve?'Updating images…':'Loading images…';if(!preserve)$('gallery').replaceChildren();
 $('prev').disabled=$('next').disabled=true;performance.mark('irl-browse-start');
 let data;
 try{
  const r=await fetch(api+'assets?'+q,{signal:controller.signal});data=await r.json();
  if(!r.ok)throw Error(data.error||r.statusText);
 }catch(e){if(serial!==browseRequest)return;$('browse-state').textContent='Could not load images. Use Search to retry. '+e.message;$('count').textContent='';return;}
 if(serial!==browseRequest)return;
 total=data.total; $('gallery').replaceChildren();
 $('browse-state').textContent=data.items.length?'':'No images match these filters.';
 let firstLoaded=false;
 for(const [index,item] of data.items.entries()){
  const displayId=item.linked_asset||item.id;
  const card=el('article',undefined,'card'), img=el('img'); img.loading=index<8?'eager':'lazy';img.decoding='async';img.alt=item.title;
  img.onload=()=>{if(!firstLoaded){firstLoaded=true;performance.mark('irl-first-thumbnail');performance.measure('irl-first-image','irl-browse-start','irl-first-thumbnail');reportTiming('irl-first-image');}};
  img.onerror=()=>{img.alt='Preview unavailable';img.classList.add('preview-error');};
  img.src=api+'assets/'+displayId+'/thumbnail?v='+encodeURIComponent(item.cache_version);
  const thumb=el('button',undefined,'rv-thumb');thumb.type='button';thumb.setAttribute('aria-label','View original: '+item.title);thumb.append(img);
  thumb.onclick=()=>ReferenceViewer.open({source:api+'assets/'+displayId+'/original',metadata:{title:item.title},errorHint:'Check the KStore connection.',
   actions:[{label:'Add to VRL',run:safe(()=>importImages([displayId]))}]});
  card.append(thumb,el('h3',item.title),el('small',`${item.format} · ${item.width?item.width+' × '+item.height:'Dimensions pending'} · ${item.status}`));
  const actions=el('div',undefined,'actions');
  if(view==='discover'){
   const b=el('button','Select'); b.onclick=()=>{current=item.id;$('import').hidden=false;$('import-title').value=item.title;notice('Selected: '+item.title);};actions.append(b);
  }else{
   const check=el('input');check.type='checkbox';check.checked=selected.has(item.id);check.disabled=item.status==='source_removed';check.setAttribute('aria-label','Select '+item.title);
   check.onchange=()=>{check.checked?selected.add(item.id):selected.delete(item.id);saveSelection();};
   const review=link('Review',base+'?view=review&asset='+displayId+'&from=browse');review.addEventListener('click',rememberBrowse);actions.append(check,review);
  }
  card.append(actions);$('gallery').append(card);
 }
 performance.mark('irl-gallery-rendered');performance.measure('irl-gallery-render','irl-browse-start','irl-gallery-rendered');
 reportTiming('irl-gallery-render');
 $('count').textContent=total?`${offset+1}–${Math.min(offset+pageSize,total)} of ${total}`:'0 results';
 $('prev').disabled=offset===0;$('next').disabled=offset+pageSize>=total;saveSelection();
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
async function submitJob(body){const r=await request('jobs',body);notice('Operation queued.');await pollOperations();return r;}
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
$('plan-selected').onclick=safe(async()=>{
 const ids=[...selected];if(!ids.length||ids.length>100)throw Error('Select 1–100 inbox images.');
 const target=$('plan-results');target.replaceChildren();
 for(const id of ids){try{const a=await request('assets/'+id),p=await request('assets/'+id+'/filing-plan');
  target.append(el('p',a.path+' · '+a.title+' → '+p.relative+' · '+p.date_source+(p.duplicate?' · existing canonical copy':'')));
 }catch(e){target.append(el('p',id+' · '+e.message));}}
});
let lastSummary=0;
async function summary(){
 if(!info.readiness_version||!['inbox','review'].includes(view)||Date.now()-lastSummary<10000)return;
 const s=await request('summary');lastSummary=Date.now();$('summary-panel').hidden=false;
 const target=$('summary-actions');target.replaceChildren();
 for(const [key,label,status] of [['awaiting_analysis','Awaiting analysis','awaiting_analysis'],['processing','Processing',''],
  ['awaiting_review','Awaiting review','needs_review'],['ready_to_file','Ready to file','reviewed'],
  ['filed','Filed','source_removed']]){
  const a=link(label+' · '+s[key],key==='processing'?base+'?view=jobs':base+'?view=inbox&status='+status);target.append(a);
 }
 const b=el('button','Exceptions · '+s.exceptions);b.onclick=safe(async()=>{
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
  const select=$(id);select.replaceChildren();
  if(id==='category')select.append(new Option('All categories',''));
  if(id==='review-category')select.append(new Option('Uncategorised',''));
  for(const name of t.subjects)select.append(new Option(name,name));
 }
 for(const [ids,values] of [[['type-filter','review-type'],t.asset_types],[['origin-filter','review-origin'],t.origins]]){
  for(const id of ids)for(const value of values)$(id).append(new Option(value,value));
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
$('category').onchange=$('status').onchange=$('sort').onchange=$('type-filter').onchange=$('origin-filter').onchange=()=>{offset=0;safe(browse)();};
$('prev').onclick=safe(()=>{offset=Math.max(0,offset-pageSize);return browse();});$('next').onclick=safe(()=>{offset+=pageSize;return browse();});
$('scan').onclick=safe(()=>submitJob({kind:'inventory',root:view==='inbox'?'inbox':'archive'}));
$('classify').onclick=safe(()=>submitJob({kind:'classify',ids:[...selected]}));
$('clear').onclick=safe(()=>{selected.clear();saveSelection();return browse();});
$('select-all').onclick=safe(async()=>{
 if(total>10000)throw Error('Narrow the search to at most 10,000 results.');
 for(let i=0;i<total;i+=100){const q=filters();q.set('offset',i);q.set('limit',100);
  for(const a of (await request('assets?'+q)).items)selected.add(a.id);}
 saveSelection();await browse();
});
$('auto').onclick=safe(()=>{const threshold=Number($('threshold').value), category=$('allowed-category').value;
 if(threshold<.9||threshold>1||!category)throw Error('Choose valid rules.');
 if(confirm('Apply these rules to the selected images?'))return submitJob({kind:'classify',ids:[...selected],mode:'autonomous',rules:{enabled:true,version:1,threshold,categories:[category]}});
});
$('cleanup').onclick=safe(()=>{if(confirm('Remove verified inbox copies after retaining recovery copies?'))return submitJob({kind:'cleanup',ids:[...selected]});});
$('file').onclick=safe(()=>{if(confirm('Copy reviewed inbox images to the configured archive? Originals will be retained.'))return submitJob({kind:'file',ids:[...selected]});});
async function loadReview(id){
 const a=await request('assets/'+id);current=id;$('review').hidden=false;
 if(reviewViewer)reviewViewer.destroy();
 reviewViewer=ReferenceViewer.mount($('review-viewer'),{source:api+'assets/'+id+'/original',metadata:{title:a.title},errorHint:'Check the KStore connection.',
  actions:[{label:'Add to VRL',run:safe(()=>importImages([id]))}]});
 $('review-back').href=returnURL();$('review-back').textContent=params.get('from')==='browse'?'Back to archive':'Back to queue';
 $('facts').textContent=`${a.path} · ${a.width} × ${a.height} · ${a.format}`+
  ((a.filing_links||[]).length?' · Linked source: '+a.filing_links.map(x=>x.path).join(', '):'');
 const s=a.suggestion||{};$('suggestion').textContent=a.suggestion?`Model suggestion · confidence ${s.confidence??'unknown'} · Alternatives: ${(s.alternatives||[]).map(x=>x.category+' ('+(x.confidence??'unknown')+')').join(', ')||'none'}`:'No model suggestion. Edit manually.';
 const [category,...sub]=String(a.category||'').split('/'), reviewed=a.status==='reviewed';
 $('title').value=reviewed?a.title:(s.short_name||a.title);$('review-category').value=reviewed?category:(s.category||category||'');$('subcategory').value=reviewed?sub.join('/'):(s.subcategory||sub.join('/'));
 $('description').value=reviewed?a.description:(s.description||a.description);$('tags').value=(reviewed?a.tags:(s.tags||a.tags)).join(', ');
 const d=a.details||{};$('review-type').value=d.asset_type||'image';$('review-origin').value=d.origin||'unknown';
 $('origin-basis').value=d.origin_basis||'unknown';
 for(const [id,key] of [['secondary','secondary_categories'],['collections','collections'],['entities','entities']])$(id).value=(d[key]||[]).join(', ');
}
const csv=id=>$(id).value.split(',').map(x=>x.trim()).filter(Boolean);
async function saveReview(){const sub=$('subcategory').value.trim().replaceAll('/','-');const category=$('review-category').value;
 await request('assets/'+current+'/review',{title:$('title').value,category:category+(category&&sub?'/'+sub:''),description:$('description').value,tags:csv('tags'),
  details:{asset_type:$('review-type').value,origin:$('review-origin').value,origin_basis:$('origin-basis').value,
   secondary_categories:csv('secondary'),collections:csv('collections'),entities:csv('entities')}});}
$('review-form').onsubmit=e=>{e.preventDefault();safe(async()=>{await saveReview();location.href=returnURL();})();};
$('save-next').onclick=safe(async()=>{await saveReview();const q=new URLSearchParams({status:'needs_review',root:'inbox',limit:1});
 const next=(await request('assets?'+q)).items[0];if(next){history.replaceState(null,'',base+'?view=review&asset='+next.id);await loadReview(next.id);}else location.href=base+'?view=review';});
$('inspect-metadata').onclick=safe(async()=>{const data=await request('assets/'+current+'/inspect-provenance',{});notice('Source metadata recorded · '+Object.keys(data).join(', '));});
$('review-import').onclick=safe(()=>importImages([current]));
$('undo-review').onclick=safe(async()=>{if(confirm('Restore metadata from before the last review?')){await request('assets/'+current+'/undo-review',{});await loadReview(current);notice('Review undone.');}});
let jobSignature='';
async function jobs(){
 const rows=await request('jobs');
 const signature=JSON.stringify(rows.map(({id,state,done,total,failed,error})=>[id,state,done,total,failed,error]));
 if(signature===jobSignature)return;
 jobSignature=signature;$('job-list').replaceChildren();
 for(const j of rows){const p=el('div',undefined,'panel');p.append(el('h2',j.title+' — '+j.state),el('p',`${j.done||0} / ${j.total||0} completed · ${j.failed||0} errors`));
  if(j.error)p.append(el('p',j.error));const acts=el('div',undefined,'actions');
  const detail=el('button','Details');detail.onclick=safe(async()=>{const d=await request('jobs/'+j.id);notice(d.errors.length?d.errors.map(x=>x.item+': '+x.error).join(' · '):'No item errors.');});acts.append(detail);
  if(j.failed){const retry=el('button','Retry failed items');retry.onclick=safe(async()=>{await request('jobs/'+j.id+'/retry',{});await jobs();});acts.append(retry);}
  for(const action of (j.state==='paused'?['resume','cancel']:['queued','running'].includes(j.state)?['pause','cancel']:[])){
   const b=el('button',action);b.onclick=safe(async()=>{await request('jobs/'+j.id+'/'+action,{});await jobs();});acts.append(b);
  }p.append(acts);$('job-list').append(p);
 }
}
let lastDiscovery=-1, discoveryActive=false, pollBusy=false, lastRefresh=0;
function elapsed(start,end){const seconds=Math.max(0,Math.floor((end||Date.now()/1000)-start));
 return Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');}
async function pollOperations(){
 if(pollBusy)return;pollBusy=true;
 try{
  const activity=await request('operations'), rows=activity.items, now=Date.now();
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
safe(async()=>{
 info=await request('info');
 if(info.readiness_version)await taxonomy();
 else{
  for(const id of ['type-filter','origin-filter','approve-selected','plan-selected','import-selected','save-next','inspect-metadata','review-import'])
   $(id).hidden=true;
  for(const id of ['review-type','review-origin','origin-basis','secondary','collections','entities'])$(id).closest('label').hidden=true;
 }
 $('classify').disabled=!info.classification;$('file').disabled=!info.filing;
 $('bulk-mode').querySelector('[value="autonomous_file"]').disabled=!info.unattended;
 $('rules').hidden=!info.classification;$('cleanup').hidden=!info.cleanup;
 if(view==='jobs'){$('jobs').hidden=false;$('bulk-controls').hidden=!info.classification||!info.readiness_version;$('taxonomy-controls').hidden=!info.readiness_version;await jobs();}
 else if(view==='review'&&params.get('asset')){await loadReview(params.get('asset'));}
 else{$('browser').hidden=false;restoreBrowse();if(view==='discover'){for(const id of ['scan','classify','file','select-all','clear','cleanup','rules','selected'])$(id).hidden=true;}await browse();
  if(view==='inbox'){ $('scan').textContent='Refresh inbox discovery'; await request('jobs',{kind:'inventory',root:'inbox'}); }
 }
 await pollOperations();setInterval(pollOperations,1500);
})();
