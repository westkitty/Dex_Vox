"use strict";
const assert=require("node:assert/strict");
const {spawn}=require("node:child_process");
const {once}=require("node:events");
const {createInterface}=require("node:readline");
const {chromium}=require("playwright");

function gate(){
  let release,entered;
  const waiting=new Promise(r=>{release=r;});
  const arrived=new Promise(r=>{entered=r;});
  return {waiting,release,entered,async seen(){
    let timer;
    try{return await Promise.race([arrived,new Promise((_,reject)=>{
      timer=setTimeout(()=>reject(Error("Expected scoped cancel did not arrive.")),7500);
    })]);}finally{clearTimeout(timer);}
  }};
}

async function check(browser,width){
  const child=spawn("python3",["tests/director_drain_fixture.py"],{
    stdio:["ignore","pipe","inherit"],env:{...process.env,PYTHONPATH:".",PYTHONDONTWRITEBYTECODE:"1"},
  });
  const exited=once(child,"exit"),lines=createInterface({input:child.stdout});
  const page=await browser.newPage({viewport:{width,height:850}});page.setDefaultTimeout(8500);
  const delayed=gate(),calls=[],errors=[];
  let fixture,intercepted=false,failFinalCancel=false;
  page.on("pageerror",error=>errors.push(error.name));
  page.on("request",request=>{
    const route=new URL(request.url()).pathname;
    if(route.startsWith("/api/director/"))calls.push({action:route.split("/").at(-1),body:request.postDataJSON()});
    assert(route!=="/api/live/start"&&route!=="/api/talk"&&
      !/\/(?:audio|start-voice|tiger-bind|approve|render)(?:\/|$)/.test(route),"Unexpected roundtable audio or voice route.");
  });
  await page.addInitScript(()=>{
    window.micOpens=0;window.audioStarts=0;
    navigator.mediaDevices.getUserMedia=()=>{micOpens++;throw Error("No mic in Director.");};
    document.addEventListener("play",event=>{if(event.target instanceof HTMLMediaElement)audioStarts++;},true);
  });
  try{
    fixture=await Promise.race([once(lines,"line").then(([row])=>JSON.parse(row)),
      exited.then(()=>{throw Error("The private text fixture did not start.");})]);
    await page.route("**/*",async route=>{
      const request=new URL(route.request().url());
      if(request.origin!==fixture.url)return route.abort();
      if(request.pathname==="/api/director/cancel"&&failFinalCancel){
        return route.fulfill({status:503,json:{error:"Synthetic transport proof only."}});
      }
      if(request.pathname==="/api/director/cancel"&&!intercepted){
        intercepted=true;delayed.entered();await delayed.waiting;
      }
      return route.continue();
    });
    await page.goto(fixture.url);
    await page.locator("#directorMode > summary").press("Enter");
    const start=page.getByRole("button",{name:"Set up round",exact:true});
    const end=page.getByRole("button",{name:"End and clear round",exact:true});
    const draft=page.locator("#directorPrompt"),editor=page.locator("#directorEdit");
    const first=page.locator("#directorFirst"),second=page.locator("#directorSecond");
    const status=page.locator("#directorStatus");
    const response=action=>page.waitForResponse(r=>r.ok()&&r.url().endsWith("/api/director/"+action));
    async function setup(a,b){
      await first.selectOption(a);await second.selectOption(b);
      await page.locator("#directorLimit").fill("2");
      const opened=response("start");await start.focus();await start.press("Enter");
      const state=await (await opened).json();
      assert(state.text_only&&state.no_history);
      return state;
    }
    const firstRound=await setup("codec","mabel");
    assert.strictEqual(calls.filter(x=>x.action==="turn").length,0,"Setup must not send a cue.");
    await draft.fill("Hold the obsolete cue.");
    const underway=response("turn");
    await page.getByRole("button",{name:"Ask Codec",exact:true}).press("Enter");
    assert((await (await underway).json()).busy);
    await page.waitForFunction(()=>fetch("/fixture/text-worker").then(r=>r.json()).then(x=>x.text_worker_entered));
    await end.press("Enter");await delayed.seen();
    assert(await start.isDisabled(),`${width}px: setup opened before host cancellation was acknowledged`);
    await status.filter({hasText:"Waiting for the previous text reply to stop…"}).waitFor();
    assert.equal(await editor.inputValue(),"");
    assert.equal(await draft.inputValue(),"");

    const cancel=response("cancel");
    delayed.release();
    const closing=await (await cancel).json();
    assert.equal(closing.round,firstRound.round);
    assert.equal(closing.state,"cancelled");
    assert.equal(closing.busy,true,"This test must distinguish cancel acknowledgement from worker drain.");
    assert(await start.isDisabled(),"Setup must wait when host confirms cancellation but is still draining.");
    assert.equal(calls.filter(x=>x.action==="start").length,1);

    await page.request.get(fixture.url+"/fixture/release-text-worker");
    await page.waitForFunction(()=>!document.querySelector("#directorStart").disabled);
    await status.filter({hasText:"Round ended and cleared here."}).waitFor();
    assert(await page.locator("#directorReply").isHidden());
    assert.equal(await editor.inputValue(),"");
    assert.equal(calls.filter(x=>x.action==="start").length,1,"Draining must not start another round.");

    const secondRound=await setup("mabel","codec");
    assert.notEqual(secondRound.round,firstRound.round);
    assert.equal(calls.filter(x=>x.action==="turn").length,1,"Swapping speakers must not send a cue.");
    await draft.fill("Use only the new cue.");
    await page.getByRole("button",{name:"Ask Mabel",exact:true}).press("Enter");
    await page.getByText("Latest reply · Mabel",{exact:true}).waitFor();
    assert.equal(await editor.inputValue(),"The new round’s explicit fixture reply.");
    assert.deepEqual(calls.filter(x=>x.action==="turn").map(x=>[x.body.speaker,x.body.text]),
      [["codec","Hold the obsolete cue."],["mabel","Use only the new cue."]]);
    // Also prove an unconfirmed cancel has a different message and never
    // automatically resurrects or restarts a local private round.
    failFinalCancel=width===390;
    const done=page.waitForResponse(r=>r.url().endsWith("/api/director/cancel")&&r.status()===(failFinalCancel?503:200));
    await end.press("Enter");await done;
    if(failFinalCancel){
      await status.filter({hasText:"The host didn’t confirm it stopped."}).waitFor();
      await page.waitForFunction(()=>!document.querySelector("#directorStart").disabled);
      assert.equal(calls.filter(x=>x.action==="start").length,2);
      assert.equal(calls.filter(x=>x.action==="cancel").length,2);
    }
    assert(await page.locator("#directorReply").isHidden());
    assert(await status.isVisible());
    assert.equal(await page.evaluate(()=>micOpens+audioStarts),0);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(errors,[]);
    return {width,awaitedHostCancel:true,awaitedTextWorkerDrain:true,newExplicitSpeakerOrder:true,
      lateReplyHidden:true,noAutomaticTurnOrAudio:true,unconfirmedCancelReported:failFinalCancel};
  }finally{
    delayed.release();
    if(fixture)await page.request.get(fixture.url+"/fixture/release-text-worker").catch(()=>{});
    await page.close();
    child.kill("SIGTERM");lines.close();
    const [code,signal]=await exited;
    assert(code===0&&signal===null,"The fixture did not verify the unchanged local store.");
  }
}

(async()=>{
  const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox","--mute-audio"]});
  try{
    const cases=[];
    for(const width of [1120,390])cases.push(await check(browser,width));
    console.log(JSON.stringify({syntheticPrivateTextOnly:true,directorDrain:cases}));
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
