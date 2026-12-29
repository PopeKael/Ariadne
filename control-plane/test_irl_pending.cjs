const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'irl/web/app_v4.js'),'utf8');
const code=source.slice(source.indexOf('let pendingState='),source.indexOf('let batchData='));

test('Inbox recovers and validates without submitting filing',async()=>{
 const elements={}, calls=[];
 const $=id=>elements[id] ||= {hidden:false,disabled:false,removeAttribute(){},open:false};
 const context={$,view:'inbox',info:{filing:true,cleanup:true},analysisActive:false,
  submittingAnalysis:false,filingActive:false,safe:f=>f,Date,
  request:async route=>{
   calls.push(route);
   if(route==='pending-batch')return {count:200,fingerprint:'saved'};
   if(route==='pending-batch/prepare')return {count:200,fingerprint:'saved',batch:'batch',run:'run'};
   return {state:'completed',count:200,ready:200,unready:0,authorization:'ticket'};
  }};
 vm.createContext(context);vm.runInContext(code,context);
 await context.refreshPending();
 assert.equal($('pending-file').textContent,'Approve and file pending batch (200)');
 assert.equal($('pending-file').disabled,false);
 assert.ok(calls.every(x=>!x.includes('approve-and-file')));
});

test('unvalidated items keep the approval button disabled',async()=>{
 const elements={};const $=id=>elements[id] ||= {removeAttribute(){},open:false};
 const context={$,view:'inbox',info:{filing:true,cleanup:true},safe:f=>f,Date,
  analysisActive:false,submittingAnalysis:false,filingActive:false,
  request:async route=>route==='pending-batch'?{count:2,fingerprint:'a'}:
   route==='pending-batch/prepare'?{count:2,fingerprint:'a',batch:'b',run:'r'}:
   {state:'completed',count:2,ready:1,unready:1,authorization:null}};
 vm.createContext(context);vm.runInContext(code,context);
 await context.refreshPending();
 assert.equal($('pending-file').disabled,true);
});
