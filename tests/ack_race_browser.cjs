"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs/promises");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
 for (const missing of [false,true]){
 const browser=await chromium.launch({
  executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
  args:[...(helper?.args??[]),"--no-sandbox","--use-fake-device-for-media-stream",
   "--use-fake-ui-for-media-stream","--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE,
   "--autoplay-policy=no-user-gesture-required"]});
 try{
   const p=await browser.newPage({acceptDownloads:true});
   await p.addInitScript(blank=>{
    const media=navigator.mediaDevices, open=media.getUserMedia.bind(media);
    window.probeTracks=[];
    media.getUserMedia=async opts=>{
     const stream=await open(opts);window.probeTracks=stream.getTracks();return stream;
    };
    if(blank)window.AudioContext.prototype.getOutputTimestamp=()=>({performanceTime:0,contextTime:0});
   },missing);
   let resolveAck, unblock;
   const ack=new Promise(resolve=>{resolveAck=resolve});
   const held=new Promise(resolve=>{unblock=resolve});
   await p.route("**/api/live/heard",async route=>{
    const request=route.request().postDataJSON();
    const response=await route.fetch();
    resolveAck({request,status:response.status(),body:await response.json()});
    await held;
    await route.fulfill({response});
   });
   await p.goto(process.env.DEX_TEST_URL);
   await p.getByRole("button",{name:"Start conversation",exact:true}).click();
   const observed=await Promise.race([ack,new Promise((_,reject)=>setTimeout(()=>reject(Error("No playback receipt")),15000).unref())]);
   assert.equal(observed.status,200);
   assert.equal(observed.body.heard,true);
   assert.equal(observed.request.ms===null,missing);
   assert.equal(typeof observed.request.stages.browser_first_decode_ms,"number");
   await p.getByRole("button",{name:"End conversation",exact:true}).click();
   assert.equal(await p.evaluate(()=>window.probeTracks.length>0&&window.probeTracks.every(t=>t.readyState==="ended")),true);
   unblock();
   await p.getByText("Audio, conversation and privacy settings",{exact:true}).click();
   await p.getByText("Call diagnostics (no conversation content)",{exact:true}).click();
   const download=p.waitForEvent("download");
   await p.getByRole("button",{name:"Download timing report",exact:true}).click();
   const rows=JSON.parse(await fs.readFile(await (await download).path(),"utf8"));
   assert.equal(rows[0].receipt_version,2);
   assert.equal(rows[1].outcome,missing?"played_unmeasured":"played");
   if(!missing)assert.equal(rows[1].mic_to_ear_ms,observed.request.ms);
   else assert.equal(Object.hasOwn(rows[1],"mic_to_ear_ms"),false);
 } finally {await browser.close();}
 }
 console.log("PASS: immediate End with held acknowledgement stops mic and preserves measured/unmeasured playback.");
})().catch(e=>{console.error(e);process.exitCode=1;});
