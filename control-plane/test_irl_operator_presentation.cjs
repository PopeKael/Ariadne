const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'irl/web/app_v4.js'),'utf8');
const functions=source.slice(source.indexOf('function galleryPager('),source.indexOf('function markGalleryReady('));

test('image actions separate physical location from approval',()=>{
  const ctx={};vm.createContext(ctx);vm.runInContext(functions,ctx);
  assert.equal(ctx.imagePresentation({root:'archive',status:'reviewed'}).action,'View image');
  assert.equal(ctx.imagePresentation({root:'archive',status:'reviewed'}).physical,'In archive');
  assert.equal(ctx.imagePresentation({root:'inbox',status:'needs_review'}).action,'Review image');
  assert.equal(ctx.imagePresentation({root:'inbox',status:'unverified'}).action,'Inspect image');
  assert.equal(ctx.imagePresentation({status:'reviewedFile'}).semantic,'Approved');
});

test('top and bottom pagers share loading and boundary state',()=>{
  const elements={count:{textContent:'41–80 of 90'}};
  const ctx={$:id=>elements[id] ||= {},offset:40,pageSize:40,total:90};
  vm.createContext(ctx);vm.runInContext(functions,ctx);ctx.galleryPager();
  assert.equal(elements['prev-top'].disabled,elements.prev.disabled);
  assert.equal(elements['next-top'].disabled,elements.next.disabled);
  assert.equal(elements['count-top'].textContent,elements.count.textContent);
  ctx.galleryPager(true);
  assert.equal(elements['next-top'].disabled,true);
  assert.equal(elements.prev.disabled,true);
});
