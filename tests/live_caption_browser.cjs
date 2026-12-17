"use strict";
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const path = require("node:path");
const readline = require("node:readline");
const {chromium} = require("playwright");

const DRAFT = "Tentative fixture only.";
const LATER_DRAFT = "New tentative fixture after more audio.";
const FINAL = "Fresh final fixture.";
const EDITED = "Only the owner-edited fixture reaches inference.";
const STALE = "Stale caption response from the former capture.";

function action(response, name) {
  return response.ok() && new URL(response.url()).pathname === "/api/live/" + name;
}
function deferred() {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return {promise, resolve};
}
async function watch(page, url) {
  page.setDefaultTimeout(12000);
  const calls = [], frames = [], errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("request", request => {
    const route = new URL(request.url()).pathname;
    if (route.startsWith("/api/live/") && request.method() === "POST") {
      calls.push({name:route.split("/").at(-1), body:request.postDataJSON()});
    }
  });
  await page.route("**/api/live/poll", async route => {
    const response = await route.fetch();
    if (response.ok()) frames.push(...(await response.json()).events ?? []);
    await route.fulfill({response});
  });
  await page.addInitScript(() => {
    const capture = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    window.fixtureStreams = [];
    window.seenCaptions = [];
    window.fixturePauseFrames=false;
    const NativeWorklet=window.AudioWorkletNode;
    window.AudioWorkletNode=class extends NativeWorklet {
      constructor(context,name,options){
        super(context,name,options);
        if(name!=="vox-capture")return;
        const descriptor=Object.getOwnPropertyDescriptor(MessagePort.prototype,"onmessage");
        Object.defineProperty(this.port,"onmessage",{
          get:()=>descriptor.get.call(this.port),
          set:handler=>{
            window.fixtureFrame=typeof handler==="function"
              ?sample=>handler.call(this.port,{data:new Int16Array(320).fill(sample)})
              :null;
            descriptor.set.call(this.port,typeof handler==="function"
              ?event=>{if(!window.fixturePauseFrames)handler.call(this.port,event);}
              :handler);
          },
        });
      }
    };
    navigator.mediaDevices.getUserMedia = async (...args) => {
      const stream = await capture(...args); fixtureStreams.push(stream); return stream;
    };
    addEventListener("DOMContentLoaded", () => {
      const label = document.getElementById("liveCaptionText");
      if (!label) return;
      new MutationObserver(() => seenCaptions.push(label.textContent)).observe(label, {
        subtree:true, childList:true, characterData:true,
      });
    });
  });
  await page.goto(url);
  await page.locator("#liveSettings > summary").click();
  await page.getByRole("button", {name:"Start conversation", exact:true}).waitFor();
  return {calls, frames, errors};
}

async function end(page) {
  const result = page.waitForResponse(response => action(response, "close"));
  await page.getByRole("button", {name:"End conversation", exact:true}).click();
  await result;
  assert(await page.evaluate(() =>
    fixtureStreams.length > 0 && fixtureStreams.every(s => s.getTracks().every(t => t.readyState === "ended"))),
  "ending must release the actual Chromium capture track");
}

async function optionalAndExplicit(browser, url) {
  const unavailable = await browser.newPage();
  try {
    await unavailable.route("**/api/cast", async route => {
      const response = await route.fetch();
      await route.fulfill({response, json:{...await response.json(), caption_preview_available:false}});
    });
    await watch(unavailable, url);
    assert(await unavailable.locator("#liveCaptionPreview").isHidden());
    assert.equal(await unavailable.evaluate(() => fixtureStreams.length), 0);
  } finally { await unavailable.close(); }

  const page = await browser.newPage({viewport:{width:390,height:720}});
  try {
    const trace = await watch(page, url);
    const optIn = page.locator("#liveCaptionPreview");
    await optIn.waitFor();
    assert.equal(await optIn.isChecked(), false, "caption preview must default off");
    assert.equal(await page.evaluate(() => fixtureStreams.length), 0);
    await page.locator("#reviewSpeech").check();
    await page.getByRole("button", {name:"Start conversation", exact:true}).click();
    await page.locator("#speechReviewText").waitFor();
    assert.equal(await page.locator("#speechReviewText").inputValue(), FINAL);
    assert(await page.locator("#liveCaptionDraft").isHidden());
    assert.equal(trace.calls.find(row => row.name === "start")?.body.caption_preview === true, false);
    assert.equal(trace.calls.some(row => row.name.startsWith("caption-")), false);
    assert.equal(trace.calls.some(row => row.name === "confirm-review"), false);
    assert.equal(trace.frames.some(row => row.type === "audio"), false);
    await end(page);
    assert.deepEqual(trace.errors, []);
  } finally { await page.close(); }
}

async function approvedFinalOnly(browser, url) {
  const page = await browser.newPage({viewport:{width:390,height:720}});
  try {
    const trace = await watch(page, url);
    await page.locator("#liveNoHistory").check();
    await page.locator("#liveCaptionPreview").check();
    await page.getByRole("button", {name:"Start conversation", exact:true}).click();
    await page.locator("#liveCaptionDraft").waitFor();
    await page.waitForFunction(text => document.querySelector("#liveCaptionText").textContent.trim() === text, DRAFT);
    assert.equal(trace.calls.find(row => row.name === "start")?.body.caption_preview, true);
    assert.equal(trace.calls.find(row => row.name === "start")?.body.no_history, true);
    assert(await page.locator("#speechReview").isHidden(), "the tentative caption is not a confirmable draft");
    assert.equal(trace.frames.some(row => row.type === "audio"), false);
    assert.equal(trace.calls.some(row => row.name === "confirm-review" || row.name === "text"), false);
    await page.waitForFunction(text => document.querySelector("#speechReviewText").value === text, FINAL);
    assert(await page.locator("#speechReview").isVisible());
    assert(await page.locator("#liveCaptionDraft").isHidden());
    assert.equal((await page.locator("#liveCaptionText").textContent()).trim(), "");
    assert.equal(trace.calls.some(row => row.name === "confirm-review"), false);
    assert.equal(trace.frames.some(row => row.type === "audio"), false);
    const ack = page.waitForResponse(response => action(response, "heard"));
    await page.locator("#speechReviewText").fill(EDITED);
    await page.getByRole("button", {name:"Send corrected message", exact:true}).click();
    assert.equal((await (await ack).json()).heard, true);
    const confirms = trace.calls.filter(row => row.name === "confirm-review");
    assert.equal(confirms.length, 1);
    assert.equal(confirms[0].body.text, EDITED);
    assert.equal(trace.frames.find(row => row.type === "audio")?.samples, 12000,
      "the actual fixture model must return the distinct audio marker for the exact edited text");
    assert(!trace.frames.some(row => JSON.stringify(row).includes(DRAFT)),
      "tentative captions must not appear in normal call events");
    await end(page);
    assert.deepEqual(trace.errors, []);
  } finally { await page.close(); }
}

async function readErrorDoesNotLeaveAnOldDraft(browser,url){
  const page=await browser.newPage();
  const repeated=deferred();
  try{
    const trace=await watch(page,url);
    let remembered=null,failRequested=false,failed=false,repeatedOnce=false;
    await page.route("**/api/live/caption-read",async route=>{
      if(failRequested&&remembered){
        if(!failed){
          failed=true;
          return route.fulfill({status:503,json:{error:"Fixture preview refused."}});
        }
        await route.fulfill({json:remembered});
        if(!repeatedOnce){repeatedOnce=true;repeated.resolve();}
        return;
      }
      const response=await route.fetch(),data=await response.json();
      if(response.ok()&&data.caption?.stage==="partial")remembered=data;
      await route.fulfill({response});
    });
    await page.locator("#liveNoHistory").check();
    await page.locator("#liveCaptionPreview").check();
    await page.getByRole("button",{name:"Start conversation",exact:true}).click();
    await page.waitForFunction(text=>document.getElementById("liveCaptionText").textContent.trim()===text,DRAFT);
    // Keep the actual capture alive, but temporarily pause only synthetic frame
    // delivery so normal end-of-turn cannot hide the stale caption for this proof.
    await page.evaluate(()=>{window.fixturePauseFrames=true;});
    const rejection=page.waitForResponse(response=>
      response.url().endsWith("/api/live/caption-read")&&response.status()===503);
    failRequested=true;
    await rejection;
    await page.locator("#liveCaptionDraft").waitFor({state:"hidden",timeout:4000});
    const afterClear=await page.evaluate(()=>seenCaptions.length);
    await Promise.race([repeated.promise,page.waitForTimeout(4000).then(()=>{throw Error("No repeated sequence checked");})]);
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    assert(await page.locator("#liveCaptionDraft").isHidden());
    assert(!await page.evaluate(({start,text})=>seenCaptions.slice(start).includes(text),{start:afterClear,text:DRAFT}));
    assert(await page.locator("#speechReview").isHidden(),"no final was requested before the draft was cleared");
    assert.equal(trace.calls.some(row=>row.name==="confirm-review"||row.name==="text"),false);
    failRequested=false;
    await page.evaluate(()=>{window.fixturePauseFrames=false;});
    await page.waitForFunction(text=>document.getElementById("liveCaptionText").textContent.trim()===text,LATER_DRAFT);
    await page.waitForFunction(text=>document.getElementById("speechReviewText").value===text,FINAL);
    assert(await page.locator("#speechReview").isVisible(),"the fresh whole-turn review remains available");
    assert.equal(trace.frames.some(row=>row.type==="audio"),false,"no reply without confirming the final");
    await end(page);
    assert.deepEqual(trace.errors,[]);
  }finally{await page.unrouteAll({behavior:"ignoreErrors"});await page.close();}
}

async function staleResponse(browser, url, stop) {
  const page = await browser.newPage();
  const intercepted = deferred(), late = deferred(), sent = deferred();
  try {
    const trace = await watch(page, url);
    let blocked = false;
    await page.route("**/api/live/caption-read", async route => {
      const response = await route.fetch();
      const data = await response.json();
      if (!blocked && response.ok() && data.caption?.stage === "partial") {
        blocked = true;
        intercepted.resolve();
        await late.promise;
        try { await route.fulfill({response, json:{...data, caption:{...data.caption, text:STALE}}}); }
        catch { /* Aborting the obsolete fetch is also an acceptable suppression. */ }
        sent.resolve();
      } else await route.fulfill({response});
    });
    await page.locator("#liveNoHistory").check();
    await page.locator("#liveCaptionPreview").check();
    await page.getByRole("button", {name:"Start conversation", exact:true}).click();
    assert(await Promise.race([intercepted.promise.then(() => true), page.waitForTimeout(8000).then(() => false)]),
      "the test must capture a real server partial before closing its scope");
    if (stop === "hold") {
      const held = page.waitForResponse(response => action(response, "hold"));
      await page.getByRole("button", {name:"Hold conversation", exact:true}).click();
      await held;
      assert(await page.getByRole("button", {name:"Resume conversation", exact:true}).isVisible());
    } else {
      await end(page);
    }
    late.resolve();
    assert(await Promise.race([sent.promise.then(() => true), page.waitForTimeout(3000).then(() => false)]));
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    assert(await page.locator("#liveCaptionDraft").isHidden());
    assert.equal((await page.locator("#liveCaptionText").textContent()).trim(), "");
    assert(!await page.evaluate(text => seenCaptions.some(value => value.includes(text)), STALE));
    assert.equal(trace.calls.some(row => row.name === "confirm-review"), false);
    assert.equal(trace.frames.some(row => row.type === "audio"), false);
    if (stop === "hold") await end(page);
    assert.deepEqual(trace.errors, []);
  } finally { late.resolve(); await page.close(); }
}

async function muteCaptionTurn(browser,url,phase) {
  const page=await browser.newPage({viewport:{width:1280,height:820}});
  const begun=deferred(),release=deferred();
  let first=null,firstGrantRequest;
  try{
    const trace=await watch(page,url);
    await page.evaluate(()=>{window.fixturePauseFrames=true;});
    await page.route("**/api/live/caption-begin",async route=>{
      const response=await route.fetch();
      if(!first&&response.ok()){
        first=await response.json();
        firstGrantRequest=route.request();
        begun.resolve();
        if(phase!=="collecting")await release.promise;
      }
      await route.fulfill({response});
    });
    await page.locator("#liveNoHistory").check();
    await page.locator("#liveCaptionPreview").check();
    await page.getByRole("button",{name:"Start conversation",exact:true}).click();
    await page.waitForFunction(()=>typeof window.fixtureFrame==="function"&&fixtureStreams.length===1);
    const phrase=()=>page.evaluate(()=>{for(let n=0;n<84;n++)fixtureFrame(9000);});
    await phrase();
    const timeout=()=>page.waitForTimeout(6000).then(()=>{throw Error("No fixture capture grant");});
    await Promise.race([begun.promise,timeout()]);
    if(phase==="collecting")await page.locator("#liveCaptionDraft").waitFor();
    const finish=page.locator("#liveFinishTurn");
    if(phase==="sealed"){
      await finish.click();
      await page.waitForFunction(()=>document.querySelector("#liveStatus").dataset.phase==="Transcribing");
    }
    const cancelled=phase!=="sealed"?page.waitForResponse(r=>action(r,"caption-cancel")):null;
    const mute=page.locator("#liveMute");
    await mute.click();
    assert.equal(await mute.getAttribute("aria-pressed"),"true");
    assert(await page.evaluate(()=>fixtureStreams[0].getAudioTracks().every(t=>!t.enabled)));
    assert(await page.locator("#liveCaptionDraft").isHidden());
    await phrase(); // rejected while the track is muted even if frames are delivered late
    if(phase==="sealed"){
      release.resolve();
      await page.locator("#speechReviewText").waitFor();
      assert.equal(trace.calls.filter(row=>row.name==="utterance").length,1);
      assert.equal(trace.calls.find(row=>row.name==="utterance").body.capture,first.capture);
      assert(!trace.calls.some(row=>row.name==="caption-cancel"||row.name==="close"));
    }else{
      // Start a replacement even while the revoked receipt may be on the wire.
      await mute.click();
      const next=page.waitForResponse(r=>action(r,"caption-begin")&&r.request()!==firstGrantRequest);
      await phrase();
      await finish.click();
      release.resolve();
      const closed=await (await cancelled).json();
      assert.equal(closed.capture,first.capture);
      assert.equal(closed.cancelled,true);
      const fresh=await (await next).json();
      assert.notEqual(fresh.capture,first.capture);
      await page.locator("#speechReviewText").waitFor();
      const sent=trace.calls.filter(row=>row.name==="utterance");
      assert.equal(sent.length,1);
      assert.equal(sent[0].body.capture,fresh.capture);
    }
    assert.equal(await page.locator("#speechReviewText").inputValue(),FINAL);
    assert(!trace.calls.some(row=>row.name==="confirm-review"||row.name==="close"));
    if(phase==="sealed"){
      const discarded=page.waitForResponse(r=>action(r,"interrupt"));
      await page.locator("#discardSpeechReview").click();
      await discarded;
      await page.locator("#speechReviewText").waitFor({state:"hidden"});
      assert(await page.evaluate(()=>fixtureStreams[0].getAudioTracks().every(t=>!t.enabled)));
      await mute.click();
      // The server holds a 340 ms minimum between submissions. A real
      // fresh phrase takes time to speak; injecting it in one JS tick after
      // discard can otherwise hit that unrelated limit on faster runners.
      await page.evaluate(async()=>{
        for(let n=0;n<84;n++){
          fixtureFrame(9000);
          await new Promise(resolve=>setTimeout(resolve,20));
        }
      });
      const accepted=page.waitForResponse(r=>new URL(r.url()).pathname==="/api/live/utterance");
      await finish.click();
      assert((await accepted).ok(),"the realistically timed fresh utterance must be accepted");
      await page.locator("#speechReviewText").waitFor();
      const sent=trace.calls.filter(row=>row.name==="utterance");
      assert.equal(sent.length,2);
      assert.notEqual(sent[1].body.capture,first.capture);
    }
    await end(page);
    assert.deepEqual(trace.errors,[]);
  }finally{release.resolve();await page.unrouteAll({behavior:"ignoreErrors"});await page.close();}
}

(async () => {
  const root = path.resolve(__dirname, "..");
  const proc = spawn(process.env.PYTHON || "python3", ["tests/live_caption_fixture.py"], {
    cwd:root, env:{...process.env, PYTHONPATH:root}, stdio:["ignore", "pipe", "inherit"],
  });
  const lines = readline.createInterface({input:proc.stdout});
  const exits = once(proc, "exit");
  let browser;
  try {
    const fixture = await Promise.race([once(lines,"line").then(([line]) => JSON.parse(line)),
      exits.then(([code]) => { throw Error("Caption fixture exited before listening: " + code); })]);
    const helper = process.env.CHROMIUM_HELPER && require(process.env.CHROMIUM_HELPER);
    browser = await chromium.launch({
      executablePath:helper ? await helper.executablePath() : process.env.CHROMIUM,
      args:[...(helper?.args ?? []), "--no-sandbox", "--use-fake-device-for-media-stream",
        "--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required",
        "--use-file-for-fake-audio-capture=" + fixture.wav],
    });
    for(const phase of ["sealed","collecting","late grant"]){
      await muteCaptionTurn(browser,fixture.url,phase);
      console.log("PASS mute during "+phase+": exact caption receipt, fresh input, no unintended call end.");
    }
    await readErrorDoesNotLeaveAnOldDraft(browser,fixture.url);
    await optionalAndExplicit(browser, fixture.url);
    await approvedFinalOnly(browser, fixture.url);
    await staleResponse(browser, fixture.url, "hold");
    await staleResponse(browser, fixture.url, "end");
    console.log("PASS: unavailable/default-off preview; ephemeral partial; network outage and repeated part clear, fresh final review only; late caption suppressed on hold and end.");
  } finally {
    await browser?.close();
    lines.close();
    proc.kill("SIGTERM");
    await exits;
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
