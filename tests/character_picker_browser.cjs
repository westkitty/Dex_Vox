"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");

(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM,args:["--no-sandbox"]});
  try{
    for(const viewport of [{width:1100,height:800},{width:390,height:844}]){
      const context=await browser.newContext({viewport,hasTouch:viewport.width<500});
      const page=await context.newPage();
      const errors=[];
      page.on("pageerror",error=>errors.push(error.message));
      await page.addInitScript(()=>{
        window.micRequests=0;
        navigator.mediaDevices.getUserMedia=()=>{window.micRequests++;throw Error("Unexpected microphone access");};
      });
      const readiness=[];
      await page.route("**/api/live/voice-readiness",async route=>{
        const speaker=route.request().postDataJSON().speaker;
        if(speaker==="dexgpt")await new Promise(resolve=>setTimeout(resolve,900));
        readiness.push(speaker);
        await route.fulfill({json:{state:"unassigned"}});
      });
      await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4316");
      const summary=page.locator("#characterPicker summary");
      await summary.click({timeout:4000});
      const tiger=page.locator('#characterOptions button[data-speaker="tiger"]');
      await tiger.waitFor({state:"visible"});
      // Late readiness and focus/blur are ordinary while reading a menu.
      await page.evaluate(()=>{window.dispatchEvent(new Event("blur"));window.dispatchEvent(new Event("focus"));});
      await page.waitForFunction(()=>!document.querySelector("#liveStatus").textContent.includes("Checking"));
      assert(readiness.includes("dexgpt"));
      assert(await tiger.isVisible());
      if(viewport.width<500)await tiger.tap();else await tiger.click();
      await page.waitForFunction(()=>document.querySelector("#talkView").dataset.character==="tiger");
      assert.equal(await page.locator("#liveIdentity").textContent(),"Shard-God Tiger");
      assert.equal(await summary.evaluate(el=>el===document.activeElement),true);
      assert.equal(await tiger.isVisible(),false);
      await page.getByRole("button",{name:"Set up voice",exact:true}).click();
      assert.equal(await page.locator("#bindSpeaker").inputValue(),"tiger");
      assert.equal(await page.locator("#manualReview").isChecked(),false);
      await page.getByRole("button",{name:"Live Talk",exact:true}).click();
      await summary.press("Enter");
      await tiger.waitFor({state:"visible"});
      await tiger.press("Escape");
      assert.equal(await tiger.isVisible(),false);
      assert.equal(await summary.evaluate(el=>el===document.activeElement),true);
      await summary.press("Space");
      const buttons=page.locator("#characterOptions button");
      const ids=await buttons.evaluateAll(items=>items.map(item=>item.dataset.speaker));
      assert(ids.includes("dexgpt"));
      for(const id of ids){
        await page.keyboard.press("Tab");
        assert.equal(await page.evaluate(()=>document.activeElement.dataset.speaker),id);
        if(id==="dexgpt")break;
      }
      await page.keyboard.press("Enter");
      await page.waitForFunction(()=>document.querySelector("#talkView").dataset.character==="dexgpt");
      assert.equal(await page.evaluate(()=>window.micRequests),0);
      assert.deepEqual(errors,[]);
      await context.close();
    }
    console.log("PASS: Character picker stays open on desktop and touch, chooses characters, and keeps keyboard focus.");
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
