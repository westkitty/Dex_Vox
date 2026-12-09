"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    const page=await browser.newPage({viewport:{width:390,height:844}});
    const calls=[],errors=[];
    page.on("request",r=>{
      const path=new URL(r.url()).pathname;
      if(path.startsWith("/api/director/")||path==="/api/live/start"||path==="/api/talk"){
        calls.push({action:path.split("/").at(-1),body:r.postDataJSON()});
      }
    });
    page.on("pageerror",e=>errors.push(e.message));
    await page.addInitScript(()=>{
      window.micAttempts=0;
      navigator.mediaDevices.getUserMedia=()=>{micAttempts++;throw Error("Director requested microphone");};
    });
    await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4333");
    await page.locator("#directorMode > summary").click();
    await page.locator("#directorFirst").selectOption("mabel");
    await page.locator("#directorSecond").selectOption("codec");
    await page.locator("#directorLimit").fill("2");
    await page.getByRole("button",{name:"Set up round",exact:true}).click();
    const prompt=page.locator("#directorPrompt");
    await prompt.fill("Speak only to the first cue.");
    await page.getByRole("button",{name:"Ask Mabel",exact:true}).click();
    await page.getByText("Latest reply · Mabel",{exact:true}).waitFor();
    assert.equal(await page.locator("#directorEdit").inputValue(),"Local fixture reply.");
    await prompt.fill("Second cue. Do not share the first reply.");
    await page.getByRole("button",{name:"Ask Codec",exact:true}).click();
    await page.getByText("Latest reply · Codec",{exact:true}).waitFor();
    await page.getByText("Turn limit reached. No more replies will run.",{exact:true}).waitFor();
    const ends=page.waitForResponse(r=>r.ok()&&r.url().endsWith("/api/director/cancel"));
    await page.getByRole("button",{name:"End and clear round",exact:true}).click();
    await ends;
    const dispatched=calls.filter(x=>x.action==="turn").map(({body})=>[body.speaker,body.text]);
    assert.deepEqual(dispatched,[["mabel","Speak only to the first cue."],["codec","Second cue. Do not share the first reply."]]);
    assert(!calls.some(x=>x.action==="talk"));
    assert.equal(await page.locator("#directorEdit").inputValue(),"");
    assert.equal(await page.evaluate(()=>micAttempts),0);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(errors,[]);
    console.log("PASS: actual browser → Director HTTP → exact local fixture engine, manual order, 2-turn limit and no capture.");
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
