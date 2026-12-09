"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);

(async()=>{
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    const page=await browser.newPage({viewport:{width:390,height:844}});
    const errors=[],requests=[];
    page.on("pageerror",e=>errors.push(e.message));
    page.on("request",r=>{if(r.url().endsWith("/api/live/start"))requests.push(r.postDataJSON());});
    await page.addInitScript(()=>{
      window.micAttempts=0;
      navigator.mediaDevices.getUserMedia=()=>{micAttempts++;throw Error("Unexpected microphone.");};
    });
    await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4333");
    await page.locator("#liveSettings > summary").click();
    const mode=page.getByRole("combobox",{name:"Purpose of the next conversation",exact:true});
    assert.equal(await mode.inputValue(),"neutral");
    await mode.selectOption("challenge");
    await page.getByRole("button",{name:"Chat by text",exact:true}).click();
    await page.getByText("Current purpose: Challenge a premise.",{exact:true}).waitFor();
    assert.equal(await mode.isDisabled(),true);
    assert.equal(requests.at(-1).session_mode,"challenge");
    assert.equal(requests.at(-1).text_only,true);
    await page.locator("#liveTranscriptInput").fill("A test premise.");
    await page.getByRole("button",{name:"Send text",exact:true}).click();
    await page.getByText("Local fixture reply.",{exact:true}).waitFor();
    await page.getByRole("button",{name:"End text conversation",exact:true}).click();
    await page.getByText("Text conversation closed.",{exact:true}).waitFor();
    assert.equal(await mode.inputValue(),"neutral");
    assert.equal(await mode.isDisabled(),false);
    assert.equal(await page.evaluate(()=>micAttempts),0);
    assert.deepEqual(errors,[]);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    console.log("PASS: opt-in purpose reaches one exact local session and resets on end; no microphone.");
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
