"use strict";
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
const {setTimeout:after}=require("node:timers/promises");
(async()=>{
  const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,args:[...(h?.args??[]),"--no-sandbox"]});
  try {
    const page=await b.newPage({viewport:{width:390,height:844}});
    page.setDefaultTimeout(8000);
    const errors=[],saves=[],unexpectedAudio=[];
    page.on("pageerror",e=>errors.push(e.message));
    page.on("request",r=>{
      if(/\/api\/live\/(utterance|audio|stream)([/?]|$)/.test(r.url()))unexpectedAudio.push(r.url());
      if(r.url().endsWith("/api/profile/response-policy"))saves.push(r.postDataJSON());
    });
    await page.addInitScript(()=>{
      window.policyMicCalls=0;window.policyAudioCalls=0;
      navigator.mediaDevices.getUserMedia=()=>{window.policyMicCalls++;throw Error("No microphone for style tests.");};
      HTMLMediaElement.prototype.play=()=>{window.policyAudioCalls++;throw Error("No audio in text conversation.");};
    });
    let release, outcome="normal";
    let reached, returned;
    const blocked=new Promise(resolve=>{release=resolve;});
    const arrived=new Promise(resolve=>{reached=resolve;});
    const delivered=new Promise(resolve=>{returned=resolve;});
    await page.route("**/api/profile/read",async route=>{
      const {speaker}=route.request().postDataJSON();
      if(speaker!=="codec")return route.continue();
      if(outcome==="fail")return route.fulfill({status:503,json:{error:"Synthetic local profile unavailable."}});
      if(outcome==="hold"){
        outcome="normal";
        const result=await route.fetch({timeout:5000});
        reached(result.status());
        await blocked;
        await route.fulfill({response:result});
        returned(true);
        return;
      }
      return route.continue();
    });
    await page.goto(process.env.DEX_TEST_URL);
    await page.locator("#talkView").waitFor({state:"visible"});
    const show=async()=>{
      await page.locator("#liveSettings > summary").click();
      await page.getByText("Edit this character’s private profile",{exact:true}).click();
      await page.waitForFunction(()=>document.querySelector("#profilePrompt").value.length>0);
    };
    await show();
    const cadence=page.locator("#responsePolicy");
    assert.equal(await cadence.inputValue(),"standard");
    const oldPrivacy=await page.locator("#profileNoHistory").isChecked();
    await cadence.selectOption("brief");
    await page.getByRole("button",{name:"Save reply style",exact:true}).click();
    await page.getByText("Reply style saved. It applies to new conversations and does not change the voice.").waitFor();
    await page.reload();await show();
    assert.equal(await cadence.inputValue(),"brief");
    assert.equal(await page.locator("#profileNoHistory").isChecked(),oldPrivacy);
    const choose=async speaker=>{
      await page.locator("#characterPicker summary").click();
      await page.locator('button[data-speaker="'+speaker+'"]').click();
    };
    const exact=label=>page.getByRole("button",{name:label,exact:true});
    const save=exact("Save reply style");
    const styleSaved=()=>page.getByText("Reply style saved. It applies to new conversations and does not change the voice.").waitFor();
    const speakByText=async (speaker,policy)=>{
      await exact("Chat by text").click();
      await page.locator("#liveTranscriptInput").fill("Verify the fixture reply style.");
      await exact("Send text").click();
      await page.getByText("Fixture reply style verified: "+speaker+" / "+policy+".",{exact:true}).waitFor();
      await exact("End text conversation").click();
      await page.getByText("Text conversation closed.",{exact:true}).waitFor();
    };
    outcome="hold";
    await choose("codec");
    assert.equal(await Promise.race([arrived,after(6000,"timeout",{ref:false})]),200);
    assert.equal(await cadence.inputValue(),"","a previous character’s saved style must not be shown while the new one loads");
    assert(await cadence.isDisabled());
    assert(await save.isDisabled());
    await save.evaluate(button=>button.click());
    assert.deepEqual(saves,[{speaker:"dexgpt",response_policy:"brief"}],"old reply style cannot be submitted for Codec");
    await choose("mabel");
    await page.waitForFunction(()=>document.querySelector("#responsePolicy").value==="standard");
    release();
    assert.equal(await Promise.race([delivered,after(6000,"timeout",{ref:false})]),true);
    await speakByText("mabel","standard");
    outcome="fail";
    await choose("codec");
    await page.getByText("Couldn’t load this reply style. Retry before saving.",{exact:true}).waitFor();
    assert.equal(await cadence.inputValue(),"");
    assert(await save.isDisabled());
    outcome="normal";
    await exact("Retry loading reply style").press("Enter");
    await page.waitForFunction(()=>document.querySelector("#responsePolicy").value==="standard");
    await speakByText("codec","standard");
    await choose("dexgpt");
    await page.waitForFunction(()=>document.querySelector("#responsePolicy").value==="brief");
    await speakByText("dexgpt","brief");
    await cadence.selectOption("deliberate");
    await save.press("Enter");
    await styleSaved();
    await page.reload();await show();
    assert.equal(await cadence.inputValue(),"deliberate");
    await speakByText("dexgpt","deliberate");
    assert.deepEqual(saves,[{speaker:"dexgpt",response_policy:"brief"},{speaker:"dexgpt",response_policy:"deliberate"}]);
    assert.deepEqual(await page.evaluate(()=>[policyMicCalls,policyAudioCalls]),[0,0]);
    assert.deepEqual(unexpectedAudio,[]);
    assert.deepEqual(errors,[]);
    console.log("PASS: per-character reply style across load failure, stale switch, saved reload, exact Standard/Brief/Deliberate prompts, and text only.");
  }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
