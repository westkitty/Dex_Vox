"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
function gate(){let release;const promise=new Promise(r=>{release=r;});return {promise,release};}

(async()=>{
  const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    for(const width of [390,1280])for(const outcome of ["saved","rejected"]){
      const page=await browser.newPage({viewport:{width,height:875}});
      page.setDefaultTimeout(6000);
      await page.addInitScript(()=>{window.micCalls=0;navigator.mediaDevices.getUserMedia=()=>{window.micCalls++;throw Error("Unexpected mic");};});
      const errors=[],starts=[];
      const pending=gate(),arrived=gate();
      page.on("pageerror",e=>errors.push(e.message));
      page.on("request",r=>{
        if(r.url().endsWith("/api/live/start"))starts.push(r.postDataJSON());
      });
      async function select(speaker){
        await page.locator("#characterPicker summary").click();
        await page.locator('#characterOptions button[data-speaker="'+speaker+'"]').click();
        await page.waitForFunction(who=>document.querySelector("#talkView").dataset.character===who,speaker);
      }
      try{
        const seed=await page.request.post(process.env.DEX_TEST_URL+"/api/profile/update",{
          data:{speaker:"dexgpt",settings:{prompt:"Original fixture "+width+" "+outcome,no_history:false}},
          headers:{"X-Dex-Vox":"desk","Origin":process.env.DEX_TEST_URL}
        });
        assert.equal(seed.ok(),true);
      await page.route("**/api/profile/update",async route=>{
        arrived.release();await pending.promise;
        if(outcome==="rejected"){
          return route.fulfill({status:400,json:{error:"Fixture refused the save."}});
        }
        return route.continue();
      });
        await page.goto(process.env.DEX_TEST_URL);
        await page.locator("#liveSettings > summary").click();
        await page.getByText("Edit this character’s private profile",{exact:true}).click();
        const prompt=page.locator("#profilePrompt");
        await page.waitForFunction(()=>document.querySelector("#profilePrompt").value.length>0);
        const original=await prompt.inputValue();
        await prompt.fill("Draft waiting for a receipt "+outcome);
        await page.locator("#profileNoHistory").check();
        await page.getByRole("button",{name:"Save character settings",exact:true}).click();
        await arrived.promise;
        await select("tiger");
        await page.waitForFunction(()=>!document.querySelector("#profilePrompt").disabled);
        await select("dexgpt");
        await page.getByRole("button",{name:"Chat by text",exact:true}).click();
        await page.locator("#liveTranscriptInput").waitFor();
        assert.deepEqual(starts.map(r=>[r.speaker,r.no_history,r.recap_id]),[["dexgpt",true,null]]);
        pending.release();
        const expected=outcome==="saved"?"Draft waiting for a receipt saved":original;
        await page.waitForFunction(e=>document.querySelector("#profilePrompt").value===e,expected);
        if(outcome==="saved"){
          // The existing host deliberately closes conversations on a successful
          // private-default save; the interim conversation must never be public.
          await page.getByText("Text chat ended. Start a new conversation when you’re ready.",{exact:true}).waitFor();
          await page.locator("#liveTranscriptInput").waitFor({state:"hidden"});
        }else{
          assert.match(await page.locator("#livePrivacyState").textContent(),/Active conversation: no history/);
          await page.getByRole("button",{name:"End text chat",exact:true}).click();
          await page.getByText("Text conversation closed.",{exact:true}).waitFor();
        }
        assert.equal(await page.locator("#liveNoHistory").isChecked(),outcome==="saved");
        assert.deepEqual(errors,[]);
        assert.equal(await page.evaluate(()=>window.micCalls),0);
        console.log("PASS",width,outcome,"returning character waits for its own earlier save and keeps active chat private");
      }finally{pending.release();await page.unrouteAll({behavior:"ignoreErrors"});await page.close();}
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
