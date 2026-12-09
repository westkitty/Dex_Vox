"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
function gate(){
  let release;
  const promise=new Promise(resolve=>{release=resolve;});
  return {promise,release};
}
function within(promise,message){
  let timeout;
  return Promise.race([promise,new Promise((_,reject)=>{timeout=setTimeout(()=>reject(Error(message)),12000);})])
    .finally(()=>clearTimeout(timeout));
}

(async()=>{
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    for(const [name,width] of [["desktop",1250],["narrow",390]]){
      const page=await browser.newPage({viewport:{width,height:844}});
      page.setDefaultTimeout(12000);
      const errors=[],requests=[];
      page.on("pageerror",e=>errors.push(e.message));
      page.on("request",r=>{
        const action=new URL(r.url()).pathname;
        if(action.startsWith("/api/")&&r.method()==="POST")requests.push([action,r.postDataJSON()]);
      });
      await page.addInitScript(()=>{
        window.micAttempts=0;
        navigator.mediaDevices.getUserMedia=()=>{window.micAttempts++;throw Error("An alternate reply must never open the microphone");};
      });
      const heldResult=gate(),releaseLate=gate(),delivered=gate();
      await page.route("**/api/live/poll",async route=>{
        const response=await route.fetch();
        const body=await response.json();
        const isLate=body.events?.some(event=>event.type==="transcript"&&event.reply?.includes("Alternative answer to Cancel case."));
        if(isLate){heldResult.release();await releaseLate.promise;}
        await route.fulfill({response});
        if(isLate)delivered.release();
      });
      await page.goto(process.env.DEX_TEST_URL);
      await page.locator("#talkView").waitFor();
      const panel=page.locator("#liveAlternateReply"),menu=panel.locator("summary"),originals=page.locator("#callTextTranscriptLog");
      const start=page.locator("#openLiveText"),end=page.getByRole("button",{name:"End text conversation",exact:true});
      const input=page.locator("#liveTranscriptInput"),send=page.getByRole("button",{name:"Send text",exact:true});
      const generate=page.getByRole("button",{name:"Generate alternative",exact:true});
      const turnCount=()=>requests.filter(([action])=>action==="/api/live/text").length;
      const history=name+" history control.", privatePrompt=name+" private query.";
      const type=async(value,reply)=>{
        await input.fill(value);
        await send.press("Enter");
        await originals.getByText(reply,{exact:true}).waitFor();
      };
      await start.press("Enter");
      await type(history,"Original answer to "+history);
      assert(await panel.isVisible(),"history-enabled text also offers a real branch");
      await end.press("Enter");

      await page.locator("#liveSettings > summary").press("Enter");
      await page.locator("#liveNoHistory").check();
      await start.press("Enter");
      await page.getByText(/Active conversation: no history\./).waitFor();
      await type(privatePrompt,"Original answer to "+privatePrompt);
      const before=turnCount();
      await menu.press("Enter");
      assert.equal(turnCount(),before,"opening review does not run the model");
      await generate.press("Enter");
      await panel.getByText("Alternative answer to "+privatePrompt,{exact:true}).waitFor();
      assert.equal(await originals.getByText("Alternative answer to "+privatePrompt,{exact:true}).count(),0);
      assert(await originals.getByText("Original answer to "+privatePrompt,{exact:true}).isVisible());
      assert(await send.isDisabled(),"choose which branch to show before sending");
      assert(await generate.isDisabled(),"at most one alternate is allowed per reply");
      assert.equal(turnCount(),before+1);
      if(process.env.EVIDENCE_DIR)await panel.screenshot({path:`${process.env.EVIDENCE_DIR}/alternate-${name}.png`});
      const retained=name==="desktop"?"Alternative":"Original";
      await panel.getByRole("button",{name:"Keep "+retained.toLowerCase(),exact:true}).press("Enter");
      await originals.getByText(retained+" answer to "+privatePrompt,{exact:true}).waitFor();
      assert.equal(await originals.getByText((retained==="Original"?"Alternative":"Original")+" answer to "+privatePrompt,{exact:true}).count(),0);
      assert(await send.isEnabled());
      await type("Fresh standalone request.","Fresh turn received no previous branch.");

      if(name==="desktop"){
        await type("Cancel case.","Original answer to Cancel case.");
        await menu.press("Enter");
        await generate.press("Enter");
        await within(heldResult.promise,"Canceled alternative never reached the held browser poll");
        const interrupted=page.waitForResponse(r=>r.ok()&&r.url().endsWith("/api/live/interrupt"));
        await panel.getByRole("button",{name:"Cancel alternative",exact:true}).press("Enter");
        await interrupted;
        await panel.getByText("Alternative canceled. Original reply kept.",{exact:true}).waitFor();
        releaseLate.release();
        await within(delivered.promise,"Late response was not delivered to the browser");
        await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
        assert.equal(await panel.getByText("Alternative answer to Cancel case.",{exact:true}).count(),0);
        assert(await originals.getByText("Original answer to Cancel case.",{exact:true}).isVisible());
        await type("Character handoff case.","Original answer to Character handoff case.");
        await menu.press("Enter");
        await generate.press("Enter");
        await panel.getByText("Alternative answer to Character handoff case.",{exact:true}).waitFor();
        assert(await page.locator("#characterPicker summary").isHidden());
        await page.getByRole("button",{name:"End text conversation",exact:true}).press("Enter");
        await page.getByText("Text conversation closed.",{exact:true}).waitFor();
        await page.locator("#characterPicker summary").press("Enter");
        await page.locator("#characterOptions [data-speaker=tiger]").press("Enter");
        assert(await panel.isHidden());
        assert.equal(await page.locator("#liveAlternateText").textContent(),"");
        assert.equal(await originals.textContent(),"");
      }
      assert.equal(await page.evaluate(()=>window.micAttempts),0);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
      assert(!requests.some(([action])=>action==="/api/live/utterance"||action==="/api/profile/save-bookmark"));
      assert.deepEqual(errors,[]);
      if(name==="narrow")await end.press("Enter");
      await page.unrouteAll({behavior:"ignoreErrors"});
      await page.close();
      console.log(`PASS ${name}: no-history text alternative, chosen path displayed, no old model context, no mic.`);
    }
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
