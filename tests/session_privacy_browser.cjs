"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");

(async()=>{
  const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox","--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream"]});
  try{
    const p=await b.newPage({viewport:{width:390,height:844}});
    const errors=[], sent=[];
    p.on("pageerror",e=>errors.push(e.message));
    let rejectFirst=true;
    await p.route("**/api/live/start",async r=>{
      sent.push(r.request().postDataJSON());
      if(rejectFirst){
        rejectFirst=false;
        await new Promise(resolve=>setTimeout(resolve,600));
        await r.fulfill({status:400,json:{error:"Fixture startup failure."}});
      }else await r.continue();
    });
    await p.goto(process.env.DEX_TEST_URL);
    await p.locator("#talkView").waitFor({state:"visible"});
    const settings=p.locator("#liveSettings > summary");
    await settings.click();
    const privacy=p.locator("#liveNoHistory"), recap=p.locator("#liveRecap"), state=p.locator("#livePrivacyState");
    await p.getByText("Edit this character’s private profile",{exact:true}).click();
    await p.waitForFunction(()=>document.querySelector("#profilePrompt").value.length>0);
    await p.locator("#recapName").fill("Fixture continuity");
    await p.locator("#recapText").fill("Rehearsal notes only.");
    await p.getByRole("button",{name:"Save recap",exact:true}).click();
    await recap.selectOption({label:"Fixture continuity"});
    const saved=await recap.inputValue();
    const mode=p.locator("#liveSessionMode");
    await mode.selectOption("challenge");
    await p.getByRole("button",{name:"Start conversation",exact:true}).click();
    await p.getByText("Opening a conversation. Settings are locked.",{exact:true}).waitFor();
    assert(await privacy.isDisabled());
    assert(await recap.isDisabled());
    await p.getByText("Fixture startup failure.",{exact:true}).waitFor();
    assert.equal(await privacy.isDisabled(),false);
    assert.equal(await recap.inputValue(),saved);
    await privacy.check();
    assert(await recap.isDisabled());
    await p.getByRole("button",{name:"Start conversation",exact:true}).click();
    await p.getByText("Active conversation: no history. End the conversation to change these settings.",{exact:true}).waitFor();
    assert(await privacy.isDisabled());
    await p.getByRole("button",{name:"Hold conversation",exact:true}).click();
    await p.getByText(/On hold. Microphone off. Resume within/).waitFor();
    assert(await privacy.isDisabled());
    await p.getByRole("button",{name:/Switch to text/}).click();
    await p.locator("#liveTranscriptInput").waitFor();
    assert.match(await state.textContent(),/Active conversation: no history/);
    await p.getByText("Current purpose: Challenge a premise.",{exact:true}).waitFor();
    assert.equal(await mode.inputValue(),"challenge","the locked picker must show the carried-over purpose");
    assert(await mode.isDisabled());
    assert(await privacy.isDisabled());
    await p.getByRole("button",{name:"End text conversation",exact:true}).click();
    assert.equal(await mode.inputValue(),"neutral","purpose is not a default for the next conversation");
    await privacy.uncheck();
    await p.getByRole("button",{name:"Chat by text",exact:true}).click();
    await p.locator("#liveTranscriptInput").waitFor();
    assert.match(await state.textContent(),/Active conversation: local context is available/);
    assert(await privacy.isDisabled());
    assert(await recap.isDisabled());
    assert.deepEqual(sent.map(s=>[s.no_history,s.recap_id]),[[false,saved],[true,null],[false,saved]]);
    await p.getByRole("button",{name:"End text conversation",exact:true}).click();
    await p.getByText("Text conversation closed.",{exact:true}).waitFor();
    assert.equal(await recap.inputValue(),saved);
    assert.match(await state.textContent(),/apply to new conversations/);
    assert.deepEqual(errors,[]);
    console.log("PASS: confirmed active privacy, locked settings during startup/voice/hold/text, failed-start unlock, and clearly reusable recap.");
  }finally{await b.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
