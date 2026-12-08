"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
(async()=>{
  const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try {
    const p=await b.newPage({viewport:{width:390,height:844}});
    const errors=[];p.on("pageerror",e=>errors.push(e.message));
    await p.addInitScript(()=>{
      window.micRequests=0;
      navigator.mediaDevices.getUserMedia=()=>{window.micRequests++;throw Error("Unexpected mic");};
    });
    await p.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4316");
    await p.locator("#talkView").waitFor({state:"visible"});
    assert.equal(await p.locator("#talkView").getAttribute("data-character"),"dexgpt");
    assert.equal(await p.locator("#liveStart").isDisabled(),true);
    await p.getByRole("button",{name:"Chat by text",exact:true}).click();
    for(const [input,reply] of [["Check the receipt.", "Receipt checked. The useful part is intact."],
      ["And where is it?", "The first receipt is still on the desk. The drawer is empty. The ledger is closed. The seal is intact. The copy is signed. The last page is here."]]){
      await p.locator("#liveTranscriptInput").fill(input);
      await p.getByRole("button",{name:"Send text",exact:true}).click();
      await p.getByText(reply,{exact:true}).waitFor();
    }
    const input=p.locator("#liveTranscriptInput");
    const send=p.getByRole("button",{name:"Send text",exact:true});
    let submitted=0;
    p.on("request",r=>{if(r.url().endsWith("/api/live/text"))submitted++;});
    await input.fill("Fail this fixture turn.");
    await send.click();
    await p.getByText("Preparing a reply…",{exact:true}).waitFor();
    await input.fill("My newer draft stays here.");
    assert(await send.isDisabled());
    const recovery=p.getByText("Recover failed message",{exact:true});
    await recovery.waitFor();
    await recovery.click();
    assert.equal(await input.inputValue(),"My newer draft stays here.");
    assert.equal(await p.locator("#liveFailedMessage").inputValue(),"Fail this fixture turn.");
    const restore=p.getByRole("button",{name:"Move to message box"});
    assert(await restore.isDisabled());
    await input.fill("");
    await restore.click();
    assert.equal(await input.inputValue(),"Fail this fixture turn.");
    assert.equal(submitted,1,"No automatic resend after model error");
    assert.equal(await p.evaluate(()=>window.micRequests),0);
    await p.getByRole("button",{name:"End text conversation"}).click();
    assert.equal(await p.locator("#liveFailedMessage").inputValue(),"");
    assert.equal(await input.inputValue(),"");
    await p.locator("#characterPicker summary").click();
    await p.locator('#characterOptions button[data-speaker="tiger"]').click();
    await p.getByRole("button",{name:"Set up voice",exact:true}).click();
    await p.locator("#shelfView").waitFor({state:"visible"});
    assert.equal(await p.locator("#bindSpeaker").inputValue(),"tiger");
    assert.equal(await p.locator("#manualReview").isChecked(),false);
    await p.getByRole("button",{name:"Live Talk",exact:true}).click();
    assert.equal(await p.locator("#talkView").getAttribute("data-character"),"tiger");
    assert.equal(await p.locator("#liveStart").isDisabled(),true);
    // Simulate a voice changing after a successful readiness lookup.
    await p.route("**/api/live/voice-readiness",route=>route.fulfill({json:{state:"ready",name:"Exact saved voice"}}));
    await p.route("**/api/live/start",route=>route.fulfill({
      status:409,json:{code:"voice_not_ready",error:"Pinned voice no longer ready."},
    }));
    await p.locator("#characterPicker summary").click();
    await p.locator('#characterOptions button[data-speaker="dexgpt"]').click();
    await p.getByText("Approved voice: Exact saved voice",{exact:true}).waitFor();
    await p.locator("#liveStart").click();
    await p.getByText(/The assigned voice is unavailable/).waitFor();
    assert.equal(await p.locator("#liveStart").isDisabled(),true);
    assert.equal(await p.evaluate(()=>window.micRequests),0);
    await p.getByRole("button",{name:"Set up voice",exact:true}).click();
    await p.locator("#shelfView").waitFor({state:"visible"});
    assert.equal(await p.locator("#bindSpeaker").inputValue(),"dexgpt");
    assert.equal(await p.locator("#manualReview").isChecked(),false);
    assert.deepEqual(errors,[]);
    console.log("PASS: DexGPT cold entry, two text turns, no microphone, exact Tiger setup handoff.");
  } finally { await b.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
