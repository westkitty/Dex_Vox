"use strict";
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
  const b=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox"]});
  try{
    const p=await b.newPage({viewport:{width:390,height:844}});
    const errors=[],checks=[],other=[];
    p.on("pageerror",e=>errors.push(e.message));
    p.on("request",r=>{
      const path=new URL(r.url()).pathname;
      if(path==="/api/shelf/integrity-check")checks.push(r.postDataJSON().speaker);
      if(["/api/live/start","/api/shelf/bind","/api/shelf/tiger-bind","/api/start"].includes(path))other.push(path);
    });
    await p.goto(process.env.DEX_TEST_URL);
    await p.getByRole("button",{name:"Voice Shelf",exact:true}).click();
    const status=p.locator("#voiceIntegrityStatus");
    await p.getByText("Check the assigned voice",{exact:true}).click();
    await status.filter({hasText:"No voice checks recorded."}).waitFor();
    const slot=p.locator("#bindSpeaker");
    await slot.selectOption("codec");
    await status.filter({hasText:"No voice checks recorded."}).waitFor();
    assert.deepEqual(checks,[]);
    const check=p.getByRole("button",{name:"Check voice now",exact:true});
    const reply=p.waitForResponse(r=>r.url().endsWith("/api/shelf/integrity-check")&&r.ok());
    await check.click();
    const payload=await (await reply).json();
    assert.equal(payload.state,"ready");
    assert.deepEqual(Object.keys(payload.history[0]).sort(),["checked_at","state"]);
    await status.filter({hasText:"The assigned voice is ready."}).waitFor();
    assert.equal(await p.locator("#voiceIntegrityHistory li").count(),1);
    await check.click();
    await status.filter({hasText:"The assigned voice is ready."}).waitFor();
    assert.equal(await p.locator("#voiceIntegrityHistory li").count(),1);
    await slot.selectOption("dexgpt");
    await status.filter({hasText:"No voice checks recorded."}).waitFor();
    assert.equal(await p.locator("#voiceIntegrityHistory li").count(),0);
    await check.click();
    await status.filter({hasText:"This character has no assigned voice."}).waitFor();
    assert.deepEqual(checks,["codec","codec","dexgpt"]);
    assert.deepEqual(other,[]);
    assert.deepEqual(errors,[]);
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    console.log("PASS: explicit status checks, one local transition row, isolated cast history, no voice or session mutation.");
  }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
