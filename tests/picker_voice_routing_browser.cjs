"use strict";
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM,args:["--no-sandbox"]});
  try{
    const page=await browser.newPage({viewport:{width:1200,height:850}});
    const errors=[];page.on("pageerror",e=>errors.push(e.message));
    await page.addInitScript(()=>{
      Object.defineProperty(navigator.mediaDevices,"enumerateDevices",{value:async()=>[
        {kind:"audioinput",deviceId:"desk",label:"Desk microphone"},
        {kind:"audioinput",deviceId:"headset",label:"Headset microphone"}
      ]});
      window.binding=null;
      navigator.mediaDevices.getUserMedia=()=>{throw Error("Unexpected mic access");};
    });
    const profile={id:"fixture-projector",name:"midcentury projector",type:"cloned",ready:true,approval:"draft",engine:"fixture",fingerprint:"a".repeat(16)};
    let bound=null, voiceServiceDown=true;
    await page.route("**/api/shelf/library",route=>route.fulfill({json:{profiles:[profile],bindings:bound?{projector:bound}:{}}}));
    await page.route("**/api/shelf/bind",async route=>{
      const {speaker,profile_id,fingerprint,reviewed}=route.request().postDataJSON();
      assert.deepEqual([speaker,profile_id,fingerprint,reviewed],["projector",profile.id,profile.fingerprint,true]);
      bound={profile:profile_id,fingerprint,engine:profile.engine,reviewed:1};
      await route.fulfill({json:profile});
    });
    await page.route("**/api/live/voice-readiness",route=>route.fulfill({json:voiceServiceDown
      ?{state:"unavailable",reason:"voice_service"}
      :route.request().postDataJSON().speaker==="projector"&&bound?{state:"ready",name:profile.name}:{state:"unassigned"}}));
    await page.route("**/api/readiness",route=>route.fulfill({json:{services:{voice_shelf:{state:"unavailable"}}}}));
    await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4316");
    await page.evaluate(()=>window.dispatchEvent(new Event("focus")));
    await page.locator("#liveMicDevice option[value=headset]").waitFor({state:"attached"});
    const mic=page.locator("#liveMicDevice");
    await mic.evaluate(el=>{window.originalOption=el.options[2]; window.dispatchEvent(new Event("focus"));});
    await page.waitForTimeout(100);
    assert(await mic.evaluate(el=>el.options[2]===window.originalOption),"refresh replaced the option while the picker was in use");
    await page.locator("#talkTab").click();
    await page.getByRole("status").filter({hasText:"Big Mac’s voice service isn’t responding"}).waitFor({timeout:6000});
    assert(await page.getByRole("button",{name:"Start conversation",exact:true}).isDisabled());
    assert(await page.getByRole("button",{name:"Chat by text",exact:true}).isEnabled());
    await page.getByRole("button",{name:"Check voice connection",exact:true}).click();
    await page.locator("#serviceReadiness").getByText("Not responding",{exact:true}).waitFor();
    assert(await page.locator("#serviceReadiness summary").evaluate(el=>document.activeElement===el));
    voiceServiceDown=false;
    await page.locator("#shelfTab").click();
    const cast=page.locator("#bindSpeaker");
    await cast.click();
    await page.waitForFunction(()=>document.querySelector("#bindSpeaker").matches(":open"),{},{timeout:3000});
    await page.mouse.move(2,2);
    assert(await cast.evaluate(el=>el.matches(":open")),"moving off the field closed the menu");
    await cast.locator("option[value=projector]").click();
    assert.equal(await cast.inputValue(),"projector");
    assert.match(await cast.evaluate(el=>el.selectedOptions[0].textContent),/Projector/i);
    await page.locator("#voiceSearch").fill("Mid-Century Projector");
    await page.getByRole("button",{name:/midcentury projector/i}).click({timeout:3000});
    assert.equal(await page.locator("#manualReview").isDisabled(),true,"approval waits for listening");
    await page.locator("#listenedElsewhere").check();
    await page.locator("#manualReview").check();
    await page.getByRole("button",{name:/^Assign voice to /}).click();
    await page.getByText("Current voice: midcentury projector",{exact:true}).waitFor();
    await page.getByRole("button",{name:"Open this character in Live Talk"}).click();
    await page.getByText("Approved voice: midcentury projector",{exact:true}).waitFor();
    assert.equal(await page.locator("#talkView").getAttribute("data-character"),"projector");
    assert.deepEqual(errors,[]);
    console.log("PASS: lost voice service offers direct checks and text chat; Projector search, exact assignment and dropdown selection agree.");
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
