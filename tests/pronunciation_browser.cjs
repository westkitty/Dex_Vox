"use strict";
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
(async()=>{
  const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,args:[...(helper?.args??[]),"--no-sandbox"]});
  try {
    const page=await browser.newPage({viewport:{width:390,height:844}});
    const errors=[];page.on("pageerror",err=>errors.push(err.message));
    await page.addInitScript(()=>{
      window.fixtureMicRequests=0;
      navigator.mediaDevices.getUserMedia=()=>{window.fixtureMicRequests++;throw Error("This test never uses a microphone.");};
    });
    const headers={"content-type":"application/json","X-Dex-Vox":"desk"};
    const api=(name,data)=>page.request.post(process.env.DEX_TEST_URL+"/api/"+name,{headers,data});
    const counts={open_sessions:0,model_preparations:0,pronunciation_rehearsals:0};
    assert.equal((await page.request.post(process.env.DEX_TEST_URL+"/api/release-occupancy",{data:{}})).status(),403);
    assert.equal((await page.request.post(process.env.DEX_TEST_URL+"/api/release-occupancy",{headers:{...headers,origin:"https://unrelated.invalid"},data:{}})).status(),403);
    assert.deepEqual(await (await api("release-occupancy",{})).json(),counts);
    const started=await (await api("live/start",{speaker:"codec",text_only:true,no_history:true})).json();
    assert.deepEqual(await (await api("release-occupancy",{})).json(),{...counts,open_sessions:1});
    const busy=await api("profile/pronunciation-rehearsal",{speaker:"codec",text:"Test a new phrasing."});
    assert.match((await busy.json()).error,/End the current conversation/);
    await api("live/close",{session:started.session});
    assert.deepEqual(await (await api("release-occupancy",{})).json(),counts);

    await page.goto(process.env.DEX_TEST_URL);
    await page.locator("#talkView").waitFor({state:"visible"});
    await page.locator("#characterPicker summary").click();
    await page.locator('button[data-speaker="codec"]').click();
    await page.locator("#liveSettings > summary").click();
    await page.getByText("Edit this character’s private profile",{exact:true}).click();
    await page.waitForFunction(()=>document.querySelector("#profilePrompt").value.length>0);
    await page.locator("#profilePronunciations").fill("Qarath = Kah-rath");
    await page.getByRole("button",{name:"Save character settings",exact:true}).click();
    await page.getByText("Character settings saved. New conversations use these changes.").waitFor();
    await page.locator("#pronunciationRehearsal > summary").click();
    const line=page.locator("#rehearsalLine"), play=page.locator("#rehearsalPlayer");
    const button=page.getByRole("button",{name:"Render a rehearsal",exact:true});
    assert.equal(await button.isDisabled(),true);
    await line.fill("The Qarath signal.");
    const response=page.waitForResponse(r=>r.url().endsWith("/api/profile/pronunciation-rehearsal")&&r.ok());
    await button.focus();await page.keyboard.press("Enter");
    const take=await (await response).json();
    assert.equal(take.written,"The Qarath signal.");
    assert.equal(take.spoken,"The Kah-rath signal.");
    assert.equal(await line.inputValue(),take.written);
    await page.getByText("Ready to listen · Ready Voice",{exact:true}).waitFor();
    await page.evaluate(()=>document.querySelector("#rehearsalPlayer").load());
    await page.waitForFunction(()=>document.querySelector("#rehearsalPlayer").currentSrc.startsWith("blob:"));
    await page.evaluate(()=>document.querySelector("#rehearsalPlayer").play());
    await page.waitForFunction(()=>document.querySelector("#rehearsalPlayer").currentTime>0);
    assert.equal(await play.isVisible(),true);
    assert.equal(await page.evaluate(()=>window.fixtureMicRequests),0);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    if(process.env.DEX_REVIEW_DIR){
      await page.locator("#pronunciationRehearsal").screenshot({path:process.env.DEX_REVIEW_DIR+"/rehearsal-narrow.png"});
      await page.setViewportSize({width:1440,height:900});
      await page.locator("#pronunciationRehearsal").screenshot({path:process.env.DEX_REVIEW_DIR+"/rehearsal-desktop.png"});
    }
    await page.locator("#pronunciationRehearsal > summary").click();
    await page.waitForFunction(()=>!document.querySelector("#rehearsalPlayer").hasAttribute("src"));
    assert.deepEqual(await (await api("release-occupancy",{})).json(),counts);
    assert.deepEqual(errors,[]);
    console.log("PASS: approved fixture rehearsal, preserved writing, actual browser playback, no microphone, narrow screen, and private release occupancy.");
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
