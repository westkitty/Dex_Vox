"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox","--use-fake-device-for-media-stream",
      "--use-fake-ui-for-media-stream","--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE]});
  try{
    const p=await browser.newPage({viewport:{width:390,height:844}});
    p.setDefaultTimeout(12000);
    const errors=[],sent=[];
    p.on("pageerror",e=>errors.push(e.message));
    p.on("request",r=>{
      if(/\/api\/live\/(start|utterance|review-confirm|heard)$/.test(r.url()))sent.push({path:r.url(),body:r.postDataJSON()});
    });
    await p.goto(process.env.DEX_TEST_URL);
    await p.locator("#liveSettings > summary").click();
    const spelling=p.getByRole("checkbox",{name:"Use saved spellings for speech recognition",exact:true});
    assert.equal(await spelling.isChecked(),false);
    assert.equal(await p.locator("#reviewSpeech").isChecked(),false);
    await spelling.check();
    await p.getByRole("button",{name:"Start conversation",exact:true}).click();
    const draft=p.locator("#speechReviewText");
    await draft.waitFor({timeout:22000});
    assert.equal(await draft.inputValue(),"Cwm Idwal.");
    assert.equal(await spelling.isDisabled(),true);
    assert.equal(sent.find(x=>x.path.endsWith("/start")).body.asr_vocabulary,true);
    assert.equal(sent.find(x=>x.path.endsWith("/utterance")).body.review,true);
    assert.equal(sent.filter(x=>x.path.endsWith("/heard")).length,0);
    await p.getByRole("button",{name:"Discard and listen again"}).click();
    await p.getByText("Draft discarded. Listening…",{exact:true}).waitFor();
    assert.equal(await draft.inputValue(),"");
    await p.getByRole("button",{name:"End conversation",exact:true}).click();
    assert.equal(await spelling.isEnabled(),true);
    assert.equal(await spelling.isChecked(),false);
    assert.deepEqual(errors,[]);
    console.log("PASS: an opt-in local spelling hint reached the fixture, and no reply played before review.");
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
