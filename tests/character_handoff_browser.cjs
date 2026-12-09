"use strict";
const {chromium}=require("playwright"),assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
function gate(){
  let release;
  const promise=new Promise(resolve=>{release=resolve;});
  return {promise,release};
}
function within(promise,message){
  let timer;
  return Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error(message)),12000);})])
    .finally(()=>clearTimeout(timer));
}

(async()=>{
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox","--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream",
      "--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE]});
  try{
    for(const [name,width] of [["desktop",1200],["narrow",390]]){
      const page=await browser.newPage({viewport:{width,height:844}});
      page.setDefaultTimeout(12000);
      const errors=[],starts=[];
      page.on("pageerror",e=>errors.push(e.message));
      page.on("request",r=>{if(r.url().endsWith("/api/live/start"))starts.push(r.postDataJSON());});
      await page.addInitScript(()=>{
        const media=navigator.mediaDevices,original=media.getUserMedia.bind(media);
        window.proof={requests:0,streams:[],scheduled:0,delay:false,release:null};
        media.getUserMedia=async options=>{
          proof.requests++;
          if(proof.delay)await new Promise(resolve=>{proof.release=resolve;});
          const stream=await original(options);proof.streams.push(stream);return stream;
        };
        const start=AudioBufferSourceNode.prototype.start;
        AudioBufferSourceNode.prototype.start=function(...args){proof.scheduled++;return start.apply(this,args);};
      });
      await page.route("**/api/cast",async route=>{
        const response=await route.fetch(),json=await response.json();
        await route.fulfill({response,json:{...json,mic_enabled:true}});
      });
      let tigerChecks=0;
      const staleTiger=gate(),tigerReadyArrived=gate(),tigerReadyDelivered=gate();
      await page.route("**/api/live/voice-readiness",async route=>{
        const {speaker}=route.request().postDataJSON();
        if(speaker==="tiger"&&++tigerChecks===1){
          tigerReadyArrived.release();
          await staleTiger.promise;
          await route.fulfill({json:{state:"ready",name:"Fixture stale Tiger voice"}});
          tigerReadyDelivered.release();
          return;
        }
        await route.fulfill({json:{state:"unassigned"}});
      });
      const heldAudio=gate(),audioCaptured=gate(),audioDelivered=gate();
      let oldAudioHeld=false;
      await page.route("**/api/live/poll",async route=>{
        const response=await route.fetch();
        const payload=await response.json();
        if(!oldAudioHeld&&payload.events?.some(e=>e.type==="audio")){
          oldAudioHeld=true;audioCaptured.release();await heldAudio.promise;
          await route.fulfill({response});audioDelivered.release();return;
        }
        await route.fulfill({response});
      });
      await page.goto(process.env.DEX_TEST_URL);
      const summary=page.locator("#characterPicker summary"),start=page.locator("#liveStart");
      const choose=async id=>{
        await summary.press("Enter");
        await page.locator(`#characterOptions [data-speaker="${id}"]`).press("Enter");
        assert(await summary.evaluate(el=>el===document.activeElement));
        assert.equal(await page.locator("#talkView").getAttribute("data-character"),id);
      };
      const noTracks=()=>page.evaluate(()=>proof.streams.every(s=>s.getTracks().every(t=>t.readyState==="ended")));
      await page.locator("#talkView[data-character=dexgpt]").waitFor();
      await summary.press("Enter");
      await page.getByText(/Choosing a different character ends the current conversation/).waitFor();
      await summary.press("Escape");
      const ready=page.waitForResponse(r=>r.ok()&&r.url().endsWith("/api/live/start"));
      await start.press("Enter");
      const active=(await (await ready).json()).session;
      await page.locator("#liveEnd").waitFor();
      // Await an actual synthesized fixture audio frame still held at the poll
      // boundary. It must not cue any playback after a character handoff.
      await within(audioCaptured.promise,"Fixture reply did not reach browser poll");
      assert.equal(await page.evaluate(()=>proof.scheduled),0);
      assert(await summary.isHidden(),"pre-call settings do not appear over the live dialogue");
      // Exercise the existing handler directly to preserve the stale poll race
      // test even though the ordinary UI now requires End before choosing.
      await page.locator('#characterOptions [data-speaker="dexgpt"]').evaluate(button=>button.click());
      assert.equal(await noTracks(),false,"re-selecting the same character does not stop the call");
      const closed=page.waitForResponse(r=>r.ok()&&r.url().endsWith("/api/live/close")&&r.request().postDataJSON().session===active);
      await page.locator('#characterOptions [data-speaker="tiger"]').evaluate(button=>button.click());
      assert(await noTracks());
      await page.locator("#notice").filter({hasText:"Ended the session with DexGPT. Shard-God Tiger selected."}).waitFor();
      await within(tigerReadyArrived.promise,"Tiger readiness request did not arrive");
      await choose("codec");
      heldAudio.release();
      staleTiger.release();
      await closed;
      await within(audioDelivered.promise,"Stale audio poll was not delivered");
      await within(tigerReadyDelivered.promise,"Stale Tiger readiness was not delivered");
      await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
      await page.locator("#liveIdentity").filter({hasText:"Codec"}).waitFor();
      assert(!((await page.locator("#liveVoiceSource").textContent()).includes("Fixture stale Tiger voice")));
      assert.equal(await page.evaluate(()=>proof.scheduled),0);
      assert.equal(await page.evaluate(()=>proof.requests),1);
      assert.equal(starts.length,1);
      await choose("tiger");
      await page.getByRole("button",{name:"Set up voice",exact:true}).waitFor();
      assert(await start.isDisabled(),"unassigned Tiger stays gated");
      assert.equal(await page.evaluate(()=>proof.requests),1);

      if(name==="desktop"){
        await choose("dexgpt");
        // Text A→B→A must close a delayed start for the first A, not reopen it.
        const allowText=gate(),textHeld=gate();
        let heldTextToken;
        await page.route("**/api/live/start",async route=>{
          const response=await route.fetch();
          heldTextToken=(await response.json()).session;
          textHeld.release();await allowText.promise;await route.fulfill({response});
        },{times:1});
        await page.locator("#openLiveText").press("Enter");
        await within(textHeld.promise,"Text start response did not reach browser");
        await choose("codec");await choose("dexgpt");
        const oldTextClosed=page.waitForResponse(r=>r.ok()&&r.url().endsWith("/api/live/close")&&r.request().postDataJSON().session===heldTextToken);
        allowText.release();await oldTextClosed;
        assert(await page.locator("#textConversation form").isHidden());
        assert.equal(await page.evaluate(()=>proof.requests),1);

        // Reject a microphone permission reply from a previous legacy A even
        // if A is selected again while permission is outstanding.
        await page.evaluate(()=>{proof.delay=true;});
        await page.locator("#spokenText > summary").press("Enter");
        await page.locator("#mic").press("Enter");
        await page.waitForFunction(()=>typeof proof.release==="function");
        await choose("codec");await choose("dexgpt");
        await page.evaluate(()=>proof.release());
        await page.waitForFunction(()=>proof.streams.length===2&&proof.streams.at(-1).getTracks().every(t=>t.readyState==="ended"));
        assert(await noTracks());
        assert.equal(await page.locator("#talkText").inputValue(),"");
        assert(!((await page.locator("#mic").textContent()).includes("Stop recording")));

        // A pending Live Talk microphone grant is no more authoritative than
        // a legacy dictation grant. The new character must not inherit it.
        await page.evaluate(()=>{proof.release=null;});
        const startPending=page.waitForResponse(r=>r.ok()&&r.url().endsWith("/api/live/start"));
        await start.press("Enter");
        const pendingVoice=(await (await startPending).json()).session;
        await page.waitForFunction(()=>typeof proof.release==="function");
        await choose("codec");
        const errClose=page.waitForResponse(r=>r.ok()&&r.url().endsWith("/api/live/close")&&r.request().postDataJSON().session===pendingVoice);
        await page.evaluate(()=>proof.release());
        await errClose;
        assert(await noTracks());
        await page.locator("#notice").filter({hasText:"Ended the session with DexGPT. Codec selected."}).waitFor();
        assert(await page.locator("#liveEnd").isHidden());
      }
      assert.deepEqual(errors,[]);
      await page.close();
      console.log(`PASS ${name}: explicit handoff, old audio and readiness dropped, no new mic, and gated voice.`);
    }
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
