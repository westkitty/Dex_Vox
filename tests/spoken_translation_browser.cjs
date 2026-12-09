"use strict";
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][a-f0-9]{3}-[0-9a-f]{12}$/;

function wav(){
  const samples=24000, bytes=Buffer.alloc(44+samples*2);
  bytes.write("RIFF");bytes.writeUInt32LE(bytes.length-8,4);bytes.write("WAVEfmt ",8);
  bytes.writeUInt32LE(16,16);bytes.writeUInt16LE(1,20);bytes.writeUInt16LE(1,22);
  bytes.writeUInt32LE(24000,24);bytes.writeUInt32LE(48000,28);bytes.writeUInt16LE(2,32);
  bytes.writeUInt16LE(16,34);bytes.write("data",36);bytes.writeUInt32LE(samples*2,40);
  for(let i=0;i<samples;i++)bytes.writeInt16LE(Math.round(300*Math.sin(i/6)),44+i*2);
  return bytes.toString("base64");
}
(async()=>{
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args||[]),"--no-sandbox","--mute-audio","--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream",
      "--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE]});
  try{
    const page=await browser.newPage({viewport:{width:320,height:844}});
    page.setDefaultTimeout(6000);
    const calls=[],errors=[],external=[],turns=new Map(),finished=new Set();
    let approved=false;
    const real=process.env.DEX_SPOKEN_REAL_PROTOCOL==="1";
    page.on("pageerror",e=>errors.push(e.message));
    page.on("request",r=>{if(/^https?:/.test(r.url())&&new URL(r.url()).origin!==new URL(process.env.DEX_TEST_URL).origin)external.push(r.url());});
    await page.addInitScript(()=>{
      const media=navigator.mediaDevices, get=media.getUserMedia.bind(media), add=Worklet.prototype.addModule;
      window.spokenProof={opened:0,tracks:[],hold:false,grant:null,modules:[],played:0};
      media.getUserMedia=async options=>{
        spokenProof.opened++;
        if(spokenProof.hold)await new Promise(resolve=>{spokenProof.grant=resolve;});
        const stream=await get(options);
        spokenProof.tracks.push(...stream.getTracks());
        return stream;
      };
      Worklet.prototype.addModule=function(path,...rest){spokenProof.modules.push(path);return add.call(this,path,...rest);};
      const play=HTMLMediaElement.prototype.play;
      HTMLMediaElement.prototype.play=function(...args){
        if(this.id==="spokenPlayback")spokenProof.played++;
        return play.apply(this,args);
      };
    });
    if(process.env.DEX_SPOKEN_TEST_STATIC_FALLBACK)
      await page.route("**/spoken-translation.js",r=>r.fulfill({path:"cast_desk/spoken-translation.js",contentType:"text/javascript"}));
    await page.route("**/api/spoken-translation/*",async route=>{
      const action=route.request().url().split("/").at(-1), body=route.request().postDataJSON();
      calls.push([action,body]);
      assert.match(body.request_id,uuid);
      if(action==="cancel"){
        turns.delete(body.request_id);
        return real?route.continue():route.fulfill({json:{cancelled:true}});
      }
      if(action==="prepare"){
        if(!approved)return route.fulfill({status:400,json:{error:"Assign an approved voice in Voice Shelf."}});
        assert.equal(body.acknowledged,true);
        assert.equal(body.speaker,real?"codec":"dexgpt");
        assert.equal(body.target,body.source==="en"?"es":"en");
        turns.set(body.request_id,body);
        return real?route.continue():route.fulfill({json:{request_id:body.request_id,source:body.source,target:body.target,voice:"Approved fixture",max_seconds:8}});
      }
      const t=turns.get(body.request_id);
      assert(t);
      if(action==="asr"){
        const bytes=Buffer.from(body.pcm,"base64");
        assert(bytes.length>=8320&&bytes.length<=256000&&bytes.length%640===0);
        assert(bytes.some(n=>n!==0),"actual worklet submitted nonzero synthetic PCM");
        assert(await page.evaluate(()=>spokenProof.tracks.every(track=>track.readyState==="ended")));
        return real?route.continue():route.fulfill({json:{source:t.source,text:t.source==="en"?"Unedited source.":"Origen sin editar."}});
      }
      if(action==="translate"){
        assert.equal(body.text,t.source==="en"?"Edited English.":"Español editado.");
        return real?route.continue():route.fulfill({json:{source:t.source,target:t.target,text:"Raw fixture draft."}});
      }
      assert.equal(action,"render");
      assert.equal(body.text,t.target==="en"?"Approved English.":"Español aprobado.");
      finished.add(t.source);
      return real?route.continue():route.fulfill({json:{target:t.target,wav:wav()}});
    });
    await page.goto(process.env.DEX_TEST_URL);
    const modal=page.getByRole("dialog",{name:"Translate one spoken turn"});
    const status=page.locator("#spokenStatus");
    const button=name=>page.getByRole("button",{name,exact:true});
    const choose=async value=>{
      await modal.getByLabel("Spoken input and output languages",{exact:true}).selectOption(value);
      await modal.getByLabel("Assigned output voice").selectOption(real?"codec":"dexgpt");
      await page.locator("#spokenApproval").check();
      await button("Check setup").press("Enter");
    };
    await button("Translate spoken turn").click();
    await modal.waitFor();
    assert(await page.locator("#spokenClose").evaluate(el=>document.activeElement===el));
    assert.equal(await page.evaluate(()=>spokenProof.opened),0);
    await choose("en-es");
    await status.filter({hasText:"Assign an approved voice"}).waitFor();
    assert.equal(await page.evaluate(()=>spokenProof.opened),0);
    approved=true;
    for(const [from,dir,edited,target] of [["en","en-es","Edited English.","Español aprobado."],
                                       ["es","es-en","Español editado.","Approved English."]]){
      await choose(dir);
      await status.filter({hasText:"Approved output voice:"}).waitFor();
      const priorAsr=calls.filter(c=>c[0]==="asr").length;
      const priorMic=await page.evaluate(()=>spokenProof.opened);
      await button("Record one turn").press("Enter");
      await status.filter({hasText:"Microphone on"}).waitFor();
      await page.waitForFunction(expected=>spokenProof.opened===expected,priorMic+1);
      await page.waitForTimeout(1250);
      assert.equal(calls.filter(c=>c[0]==="asr").length,priorAsr);
      await button("Stop recording").click();
      await status.filter({hasText:"Microphone off"}).waitFor();
      assert.equal(calls.filter(c=>c[0]==="asr").length,priorAsr);
      assert(await page.evaluate(()=>spokenProof.tracks.every(track=>track.readyState==="ended")));
      await button("Transcribe").click();
      await page.getByLabel("Source transcript").fill(edited);
      assert.equal(await page.locator("#spokenSource").getAttribute("lang"),from);
      await button("Translate edited transcript").click();
      await page.getByLabel("Translation draft").fill(target);
      const priorPlay=await page.evaluate(()=>spokenProof.played);
      await button("Render approved voice").click();
      await button("Play translation").waitFor();
      assert.equal(await page.evaluate(()=>spokenProof.played),priorPlay,"render never auto-plays");
      await button("Play translation").press("Enter");
      await page.waitForFunction(expected=>spokenProof.played===expected,priorPlay+1);
      await button("Clear turn").click();
      assert.equal(await page.locator("#spokenSource").inputValue(),"");
      assert.equal(await page.locator("#spokenTarget").inputValue(),"");
      assert.equal(await page.locator("#spokenPlayback").getAttribute("src"),null);
    }
    assert.deepEqual([...finished],["en","es"]);
    assert(await page.evaluate(()=>spokenProof.modules.every(url=>url==="/capture.js")));
    assert(await page.evaluate(()=>![...Object.values(localStorage),...Object.values(sessionStorage)].some(s=>s.includes("Español aprobado."))));
    await choose("en-es");
    await button("Record one turn").press("Enter");
    await status.filter({hasText:"Microphone on"}).waitFor();
    const backgroundCancel=page.waitForResponse(r=>r.url().endsWith("/api/spoken-translation/cancel"));
    await page.evaluate(()=>{
      Object.defineProperty(document,"hidden",{value:true,configurable:true});
      document.dispatchEvent(new Event("visibilitychange"));
      delete document.hidden;
    });
    await backgroundCancel;
    assert(await modal.isHidden());
    assert(await page.evaluate(()=>spokenProof.tracks.length===3&&spokenProof.tracks.every(track=>track.readyState==="ended")));
    await button("Translate spoken turn").click();
    await choose("en-es");
    await button("Record one turn").waitFor();
    await page.evaluate(()=>{spokenProof.hold=true;});
    await button("Record one turn").press("Enter");
    await page.waitForFunction(()=>typeof spokenProof.grant==="function");
    const cancel=page.waitForResponse(r=>r.url().endsWith("/api/spoken-translation/cancel"));
    await page.keyboard.press("Escape");
    await cancel;
    assert(await modal.isHidden());
    await page.evaluate(()=>spokenProof.grant());
    await page.waitForFunction(()=>spokenProof.tracks.length===4&&spokenProof.tracks.every(track=>track.readyState==="ended"));
    assert.equal(calls.filter(c=>c[0]==="asr").length,2,"a late granted microphone never transcribes");
    assert.deepEqual(external,[]);
    assert.deepEqual(errors,[]);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth===innerWidth));
    console.log("PASS synthetic Chromium: two directions, exact voice preflight before mic, real worklet, explicit stages, playback click and background/late-permission teardown.");
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
