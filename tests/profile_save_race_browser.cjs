"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function gate(){let release;const promise=new Promise(r=>release=r);return {promise,release};}
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM,args:["--no-sandbox"]});
 let failed=0;
 try{
  for(const width of [390,1280]){
   for(const test of ["pending read","switch during save","edit during save"]){
    const ctx=await browser.newContext({viewport:{width,height:875}});
    const page=await ctx.newPage();page.setDefaultTimeout(5500);
    await page.addInitScript(()=>{window.micCalls=0;navigator.mediaDevices.getUserMedia=()=>{window.micCalls++;throw Error("Unexpected mic");};});
    const errors=[];page.on("pageerror",e=>errors.push(e.message));
    const initial=gate(),initialSeen=gate(),holdSave=gate(),saveSeen=gate(),released=gate();
    const writes=[];let tigerReads=0;
    await page.route("**/api/profile/read",async route=>{
     if(route.request().postDataJSON().speaker==="tiger"){
      tigerReads++; if(test==="pending read"&&tigerReads===1){initialSeen.release();await initial.promise;}
     }
     await route.continue();
    });
    await page.route("**/api/profile/update",async route=>{
     const data=route.request().postDataJSON();writes.push(data);
     if(test!=="pending read" && data.speaker==="dexgpt") {saveSeen.release();await holdSave.promise;}
     const response=await route.fetch();
     await route.fulfill({response});if(data.speaker==="dexgpt")released.release();
    });
    try{
     await page.goto(process.env.DEX_TEST_URL);
     const settings=page.locator("#liveSettings > summary");
     if(await settings.getAttribute("aria-expanded")==="false" || !(await settings.evaluate(x=>x.parentElement.open)))await settings.click();
     const profile=page.getByText("Edit this character’s private profile",{exact:true});
     await profile.click();
     const prompt=page.locator("#profilePrompt"), terms=page.locator("#profilePronunciations");
     const save=page.getByRole("button",{name:"Save character settings",exact:true});
     await page.waitForFunction(()=>document.querySelector("#profilePrompt").value.length>0);
     async function chooseTiger(){
      const summary=page.locator("#characterPicker summary");await summary.click();
      await page.locator('#characterOptions button[data-speaker="tiger"]').click();
      await page.waitForFunction(()=>document.querySelector("#talkView").dataset.character==="tiger");
     }
     if(test==="pending read"){
      await chooseTiger();await initialSeen.promise;
      const enabled=await save.isEnabled();
      if(enabled)await save.evaluate(b=>b.click());
      await sleep(175);
      assert.equal(enabled,false,"Save must be locked until this character’s profile is read");
      assert.deepEqual(writes,[]);
      assert.equal(await prompt.inputValue(),"","The previous character’s instructions cannot remain visible when changing profiles");
      initial.release();
      await page.waitForFunction(()=>document.querySelector("#profilePrompt").value.length>0);
     }else{
      await prompt.fill("Original Dex settings "+width+" "+test);
      await save.click();await saveSeen.promise;
      if(test==="switch during save"){
       const tigerLoaded=page.waitForResponse(r=>r.url().endsWith("/api/profile/read")&&r.request().postDataJSON().speaker==="tiger");await chooseTiger();await tigerLoaded;
       await sleep(120);await prompt.fill("Unsaved Tiger draft "+width);
       const count=tigerReads; holdSave.release();await released.promise;await sleep(350);
       assert.equal(await prompt.inputValue(),"Unsaved Tiger draft "+width);
       assert.equal(tigerReads,count);
      }else{
       await prompt.fill("Newer unsaved Dex draft "+width);
       await terms.fill("Second = draft");
       holdSave.release();await released.promise;
       await page.getByText("Character settings saved. New conversations use these changes.",{exact:true}).waitFor();
       assert.equal(await prompt.inputValue(),"Newer unsaved Dex draft "+width);
       assert.equal(await terms.inputValue(),"Second = draft");
      }
      assert.deepEqual(writes.map(w=>w.speaker),["dexgpt"]);
     }
     assert.deepEqual(errors,[]);assert.equal(await page.evaluate(()=>window.micCalls),0);
     console.log("PASS",width,test);
    }catch(e){failed++;console.log("FAIL",width,test,e.message);}
    finally{initial.release();holdSave.release();await ctx.close();}
   }
  }
 }finally{await browser.close();}
 process.exitCode=failed?1:0;
})().catch(e=>{console.error(e);process.exitCode=1;});
