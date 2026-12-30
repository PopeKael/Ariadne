const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const candidates=['../irl/web/app_v4.js','irl/web/app_v4.js'];
const file=candidates.map(p=>path.join(__dirname,p)).find(p=>fs.existsSync(p));
const source=fs.readFileSync(file,'utf8');
const start=source.indexOf('let transferRunning=');
const code=source.slice(start,source.indexOf("$('import-selected')",start));

function fixture(){
 const elements={'transfer-receipts':{},'transfer-list':{children:[],replaceChildren(){this.children=[];},append(x){this.children.push(x);}}};
 let rows=[{receipt_id:1,title:'Study',vrl_id:'one',created:'today'}];
 const ctx={location:{pathname:'/image-reference-library',search:'?view=inbox'},URLSearchParams,
  $:id=>elements[id],el:(tag,text)=>({tag,text,children:[],append(...items){this.children.push(...items);}}),
  link:(text,href)=>({text,href}),safe:fn=>fn,request:async p=>{
   if(p==='transfers')return rows.slice();
   const id=Number(p.split('/')[1]);rows=rows.filter(r=>r.receipt_id!==id);return {ok:true};
  }};
 vm.createContext(ctx);vm.runInContext(code,ctx);
 return {ctx,elements,setRows:r=>{rows=r;}};
}

test('dismiss refreshes and hides the panel; later notifications appear',async()=>{
 const {ctx,elements,setRows}=fixture();
 await ctx.loadTransferReceipts();
 assert.equal(elements['transfer-receipts'].hidden,false);
 const row=elements['transfer-list'].children[0];
 const button=row.children.find(x=>x?.tag==='button');
 assert.equal(button.text,'Dismiss');
 await button.onclick();
 assert.equal(elements['transfer-receipts'].hidden,true);
 assert.equal(elements['transfer-list'].children.length,0);
 setRows([{receipt_id:2,title:'New study',vrl_id:'two',created:'later'}]);
 await ctx.loadTransferReceipts();
 assert.equal(elements['transfer-receipts'].hidden,false);
 assert.match(elements['transfer-list'].children[0].text,/New study/);
});

test('an older refresh cannot restore a dismissed notification',async()=>{
 const {ctx,elements}=fixture();
 let resolve;
 ctx.request=()=>new Promise(r=>{resolve=r;});
 const old=ctx.loadTransferReceipts();const finishOld=resolve;
 const fresh=ctx.loadTransferReceipts();resolve([]);await fresh;
 finishOld([{receipt_id:1,title:'Old'}]);await old;
 assert.equal(elements['transfer-receipts'].hidden,true);
});

test('a confirmed dismissal disappears even if the refresh fails or returns stale data',async()=>{
 const {ctx,elements}=fixture();
 await ctx.loadTransferReceipts();
 const button=elements['transfer-list'].children[0].children.find(x=>x?.tag==='button');
 ctx.request=async p=>{if(p==='transfers')throw Error('offline');return {ok:true};};
 await button.onclick();
 assert.equal(elements['transfer-receipts'].hidden,true);
 ctx.request=async()=>[{receipt_id:1,title:'Old',vrl_id:'one'}];
 await ctx.loadTransferReceipts();
 assert.equal(elements['transfer-receipts'].hidden,true);
});

test('failed dismissal remains visible and can be retried',async()=>{
 const {ctx,elements}=fixture();await ctx.loadTransferReceipts();
 const button=elements['transfer-list'].children[0].children.find(x=>x?.tag==='button');
 ctx.request=async()=>{throw Error('write failed');};
 await assert.rejects(button.onclick(),/write failed/);
 assert.equal(elements['transfer-receipts'].hidden,false);assert.equal(button.disabled,false);
});
