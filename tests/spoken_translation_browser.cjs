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
    const callPilot=process.env.DEX_CALL_SEND_REAL_PROTOCOL==="1";
    const receivePilot=process.env.DEX_CALL_RECEIVE_REAL_PROTOCOL==="1";
    await page.addInitScript(pilot=>{
      const media=navigator.mediaDevices, get=media.getUserMedia.bind(media),
        enumerate=media.enumerateDevices.bind(media), add=Worklet.prototype.addModule;
      const dateNow=Date.now;
      window.spokenProof={opened:0,tracks:[],hold:false,grant:null,modules:[],played:0,
        constraints:[],renderRoute:[],sinkCalls:[],outputBlocked:false,outputMissing:false,inputMismatch:false,offset:0,
        callRoute:[],blackhole:pilot};
      media.enumerateDevices=async()=>[...(await enumerate()),...[
        {kind:"audioinput",deviceId:"usb-headset-mic",label:pilot?"MacBook Air Microphone":"Headset microphone",groupId:"physical-mic"},
        {kind:"audioinput",deviceId:"replacement-mic",label:"Replacement microphone",groupId:"physical-replacement"},
        ...(!spokenProof.outputMissing?[{kind:"audiooutput",deviceId:"usb-headset-output",label:pilot?"External Headphones":"Headset playback",groupId:"physical-monitor"}]:[]),
        ...(spokenProof.blackhole?[
          {kind:"audioinput",deviceId:"call-bus-input",label:"BlackHole 2ch",groupId:"virtual-bus"},
          {kind:"audiooutput",deviceId:"call-bus",label:"BlackHole 2ch",groupId:"virtual-bus"},
        ]:[])
      ]];
      Date.now=()=>dateNow()+spokenProof.offset;
      const sink=new WeakMap();
      Object.defineProperty(HTMLMediaElement.prototype,"sinkId",{configurable:true,get(){return sink.get(this)||"";}});
      Object.defineProperty(HTMLMediaElement.prototype,"setSinkId",{configurable:true,value:async function(id){
        spokenProof.sinkCalls.push(id);
        if(spokenProof.outputBlocked)throw new DOMException("synthetic output missing","NotFoundError");
        sink.set(this,id);
      }});
      media.getUserMedia=async options=>{
        spokenProof.opened++;
        if(spokenProof.hold)await new Promise(resolve=>{spokenProof.grant=resolve;});
        const exact=options.audio?.deviceId?.exact;
        spokenProof.constraints.push(exact||"");
        const stream=await get(exact?{audio:{...options.audio,deviceId:undefined}}:options);
        if(exact)for(const track of stream.getAudioTracks()){
          const settings=track.getSettings.bind(track);
          track.getSettings=()=>({...settings(),deviceId:spokenProof.inputMismatch?"unexpected-device":exact});
        }
        spokenProof.tracks.push(...stream.getTracks());
        return stream;
      };
      Worklet.prototype.addModule=function(path,...rest){spokenProof.modules.push(path);return add.call(this,path,...rest);};
      const play=HTMLMediaElement.prototype.play;
      HTMLMediaElement.prototype.play=function(...args){
        if(this.id==="spokenPlayback"){
          spokenProof.played++;
          spokenProof.renderRoute.push(this.sinkId);
        }
        if(this.sinkId==="call-bus")spokenProof.callRoute.push({id:this.id,source:this.src.startsWith("blob:")});
        return play.apply(this,args);
      };
    },callPilot||receivePilot);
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
        return real?route.continue():route.fulfill({json:{request_id:body.request_id,source:body.source,target:body.target,voice:"Approved fixture",max_seconds:8,capture_lease_ms:120000}});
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
    const selectDevices=async (input="usb-headset-mic",output="usb-headset-output",event=true)=>{
      await page.evaluate(({input,output,event})=>{
        for(const [id,value] of [["liveMicDevice",input],["liveOutputDevice",output]]){
          const select=document.getElementById(id);
          if(!Array.from(select.options).some(option=>option.value===value))select.add(new Option(value,value));
          const before=select.value;
          select.value=value;
          if(event&&before!==value)select.dispatchEvent(new Event("change",{bubbles:true}));
        }
      },{input,output,event});
    };
    await selectDevices();
    await button("Translate spoken turn").click();
    await modal.waitFor();
    assert(await page.locator("#spokenClose").evaluate(el=>document.activeElement===el));
    assert.equal(await page.evaluate(()=>spokenProof.opened),0);
    await choose("en-es");
    await status.filter({hasText:"Assign an approved voice"}).waitFor();
    assert.equal(await page.evaluate(()=>spokenProof.opened),0);
    approved=true;
    const direction=modal.getByLabel("Spoken input and output languages",{exact:true});
    const speaker=modal.getByLabel("Assigned output voice");
    const acceptance=page.locator("#spokenApproval"), check=button("Check setup");
    const intendedSpeaker=real?"codec":"dexgpt";
    const otherSpeaker=(await speaker.locator("option").evaluateAll(options=>
      options.map(option=>option.value))).find(value=>value&&value!==intendedSpeaker);
    assert(otherSpeaker,"fixture cast includes another character");
    await direction.selectOption("en-es");
    await speaker.selectOption(intendedSpeaker);
    await acceptance.check();
    const preflights=calls.filter(c=>c[0]==="prepare").length;
    await selectDevices("replacement-mic");
    assert(await acceptance.isChecked(),"selecting an unrelated microphone does not revoke language/voice review");
    await selectDevices();
    await direction.press("End");
    assert.equal(await direction.inputValue(),"es-en","keyboard selected the opposite language");
    assert.equal(await acceptance.isChecked(),false,"the old English-to-Spanish consent cannot authorize a Spanish-to-English preflight");
    assert(await check.isDisabled());
    await acceptance.check();
    await speaker.selectOption(otherSpeaker);
    assert.equal(await acceptance.isChecked(),false,"consent for one character does not authorize another");
    assert(await check.isDisabled());
    await speaker.selectOption(intendedSpeaker);
    assert.equal(await acceptance.isChecked(),false,"returning to a former choice cannot revive retired consent");
    // The actual browser must also guard a submit between a value mutation and its
    // normal DOM event; changing inputs never itself opens the mic or issues a token.
    await acceptance.check();
    await direction.evaluate(el=>{el.value="en-es";});
    await check.press("Enter");
    assert(await check.isDisabled());
    assert.equal(await acceptance.isChecked(),false);
    assert.equal(calls.filter(c=>c[0]==="prepare").length,preflights,"retired combinations own no issued preflight ticket");
    assert.equal(await page.evaluate(()=>spokenProof.opened),0);
    assert.equal(await page.evaluate(()=>spokenProof.played),0);
    for(const [from,dir,edited,target] of [["en","en-es","Edited English.","Español aprobado."],
                                       ["es","es-en","Español editado.","Approved English."]]){
      if(receivePilot&&from==="es"){
        await direction.selectOption(dir);
        await speaker.selectOption(intendedSpeaker);
        const before=await page.evaluate(()=>spokenProof.opened);
        await page.locator("#spokenReceiveEnabled").check();
        await page.locator("#spokenReceiveBus").selectOption("call-bus-input");
        await page.locator("#spokenReceiveApproval").check();
        await page.locator("#spokenReceiveArm").click();
        assert.equal(await page.evaluate(()=>spokenProof.opened),before,"arming never opens a capture device");
        await acceptance.check();
        await check.press("Enter");
      }else await choose(dir);
      await status.filter({hasText:"Approved output voice:"}).waitFor();
      const priorAsr=calls.filter(c=>c[0]==="asr").length;
      const priorMic=await page.evaluate(()=>spokenProof.opened);
      await button("Record one turn").press("Enter");
      await status.filter({hasText:receivePilot&&from==="es"?"Call input on":"Microphone on"}).waitFor();
      await page.waitForFunction(expected=>spokenProof.opened===expected,priorMic+1);
      assert.equal(await page.evaluate(()=>spokenProof.constraints.at(-1)),
        receivePilot&&from==="es"?"call-bus-input":"usb-headset-mic","uses the exact chosen input, never default");
      await page.waitForTimeout(1250);
      assert.equal(calls.filter(c=>c[0]==="asr").length,priorAsr);
      await button("Stop recording").click();
      await status.filter({hasText:receivePilot&&from==="es"?"Call input off":"Microphone off"}).waitFor();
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
      if(from==="en"){
        await page.evaluate(()=>Object.defineProperty(document.getElementById("spokenPlayback"),"setSinkId",
          {configurable:true,value:undefined}));
        await button("Play translation").press("Enter");
        await status.filter({hasText:"cannot select that playback device"}).waitFor();
        assert.equal(await page.evaluate(()=>spokenProof.played),priorPlay);
        await page.evaluate(()=>{delete document.getElementById("spokenPlayback").setSinkId;spokenProof.outputBlocked=true;});
        await button("Play translation").press("Enter");
        await status.filter({hasText:"selected playback device"}).waitFor();
        assert.equal(await page.evaluate(()=>spokenProof.played),priorPlay,"no fallback if the chosen output cannot open");
        await page.evaluate(()=>{spokenProof.outputBlocked=false;});
      } else if(!receivePilot) {
        await page.evaluate(()=>{spokenProof.outputMissing=true;});
        await button("Play translation").press("Enter");
        await status.filter({hasText:"selected playback device"}).waitFor();
        assert.equal(await page.evaluate(()=>spokenProof.played),priorPlay,"an already-bound sink that vanished never falls back");
        await page.evaluate(()=>{spokenProof.outputMissing=false;});
      }
      await button("Play translation").press("Enter");
      await page.waitForFunction(expected=>spokenProof.played===expected,priorPlay+1);
      assert.equal(await page.evaluate(()=>spokenProof.renderRoute.at(-1)),"usb-headset-output","sink set before calling play");
      if(callPilot&&from==="en"){
        const send=page.locator("#spokenCallSend");
        await page.waitForFunction(()=>document.getElementById("spokenPlayback").paused);
        await page.locator("#spokenCallPilot").waitFor();
        assert.equal(await page.evaluate(()=>spokenProof.callRoute.length),0,"private preview never routes to the call");
        assert.equal(await send.isDisabled(),true,"no send without explicit route and authorization");
        await page.locator("#spokenCallBus").selectOption("call-bus");
        await page.locator("#spokenCallApproval").check();
        assert.equal(await page.evaluate(()=>spokenProof.callRoute.length),0,"authorization is not playback");
        await send.click();
        await page.waitForFunction(()=>spokenProof.callRoute.length===1);
        assert.equal(await page.evaluate(()=>spokenProof.callRoute[0].source),true);
        assert.equal(await page.evaluate(()=>spokenProof.tracks.every(t=>t.readyState==="ended")),true);
      }else if(callPilot||receivePilot){
        assert.equal(await page.locator("#spokenCallPilot").isHidden(),true,"reverse direction cannot send to the bus");
      }
      await button("Clear turn").click();
      assert.equal(await page.locator("#spokenSource").inputValue(),"");
      assert.equal(await page.locator("#spokenTarget").inputValue(),"");
      assert.equal(await page.locator("#spokenPlayback").getAttribute("src"),null);
    }
    assert.deepEqual([...finished],["en","es"]);
    assert(await page.evaluate(()=>spokenProof.modules.every(url=>url==="/capture.js")));
    assert(await page.evaluate(()=>![...Object.values(localStorage),...Object.values(sessionStorage)].some(s=>s.includes("Español aprobado."))));
    await selectDevices("","");
    await choose("en-es");
    await button("Record one turn").press("Enter");
    await status.filter({hasText:"Microphone on"}).waitFor();
    assert.equal(await page.evaluate(()=>spokenProof.constraints.at(-1)),"","explicit System default still works");
    const backgroundCancel=page.waitForResponse(r=>r.url().endsWith("/api/spoken-translation/cancel"));
    await page.evaluate(()=>{
      Object.defineProperty(document,"hidden",{value:true,configurable:true});
      document.dispatchEvent(new Event("visibilitychange"));
      delete document.hidden;
    });
    await backgroundCancel;
    assert(await modal.isHidden());
    const returnNote=page.locator("#spokenReturnNote");
    await returnNote.filter({hasText:"separate visible window"}).waitFor({state:"visible",timeout:1500});
    assert.match(await returnNote.textContent(),/local phrase was cleared/);
    assert(await page.evaluate(()=>spokenProof.tracks.length===3&&spokenProof.tracks.every(track=>track.readyState==="ended")));
    await selectDevices();
    await button("Translate spoken turn").click();
    assert.equal(await returnNote.textContent(),"","acknowledging by reopening clears the notice");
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
    await page.evaluate(()=>{spokenProof.hold=false;});
    await button("Translate spoken turn").click();
    await choose("en-es");
    await button("Record one turn").waitFor();
    await page.evaluate(()=>{spokenProof.offset=121000;});
    await button("Record one turn").press("Enter");
    await status.filter({hasText:"setup expired"}).waitFor();
    assert.equal(await page.evaluate(()=>spokenProof.opened),4,"expired setup never calls getUserMedia");
    await page.evaluate(()=>{spokenProof.offset=0;spokenProof.hold=true;spokenProof.grant=null;});
    await choose("en-es");
    await button("Record one turn").press("Enter");
    await page.waitForFunction(()=>typeof spokenProof.grant==="function");
    await page.evaluate(()=>{spokenProof.offset=121000;spokenProof.grant();});
    await status.filter({hasText:"setup expired"}).waitFor();
    await page.waitForFunction(()=>spokenProof.tracks.length===5&&spokenProof.tracks.every(t=>t.readyState==="ended"));
    await page.evaluate(()=>{spokenProof.offset=0;spokenProof.hold=true;spokenProof.grant=null;});
    await choose("en-es");
    await button("Record one turn").press("Enter");
    await page.waitForFunction(()=>typeof spokenProof.grant==="function");
    await selectDevices("replacement-mic");
    await status.filter({hasText:"Audio device selection changed"}).waitFor();
    await page.evaluate(()=>spokenProof.grant());
    await page.waitForFunction(()=>spokenProof.tracks.length===6&&spokenProof.tracks.every(t=>t.readyState==="ended"));
    await page.evaluate(()=>{spokenProof.hold=false;spokenProof.inputMismatch=true;});
    await choose("en-es");
    await button("Record one turn").press("Enter");
    await status.filter({hasText:"selected microphone"}).waitFor();
    await page.waitForFunction(()=>spokenProof.tracks.length===7&&spokenProof.tracks.every(t=>t.readyState==="ended"));
    await page.evaluate(()=>{spokenProof.inputMismatch=false;spokenProof.hold=true;spokenProof.grant=null;});
    await choose("en-es");
    await button("Record one turn").press("Enter");
    await page.waitForFunction(()=>typeof spokenProof.grant==="function");
    // A topology notification can precede the asynchronous device list refresh.
    await page.evaluate(()=>navigator.mediaDevices.dispatchEvent(new Event("devicechange")));
    await status.filter({hasText:"Audio devices changed during recording setup"}).waitFor({timeout:2500});
    await page.evaluate(()=>spokenProof.grant());
    await page.waitForFunction(()=>spokenProof.tracks.length===8&&spokenProof.tracks.every(track=>track.readyState==="ended"));
    await page.evaluate(()=>{spokenProof.hold=false;});
    await choose("en-es");
    await button("Record one turn").waitFor();
    await button("Record one turn").press("Enter");
    await button("Stop recording").waitFor();
    await page.evaluate(()=>navigator.mediaDevices.dispatchEvent(new Event("devicechange")));
    await status.filter({hasText:"Audio devices changed during recording."}).waitFor({timeout:2500});
    await page.waitForFunction(()=>spokenProof.tracks.length===9&&spokenProof.tracks.every(track=>track.readyState==="ended"));
    await choose("en-es");
    await button("Record one turn").waitFor();
    await page.evaluate(()=>{
      spokenProof.outputMissing=true;
      navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
    });
    await status.filter({hasText:/Audio device selection changed|disconnected|needs review/}).waitFor();
    assert.equal(await page.evaluate(()=>spokenProof.opened),9,"automatically reset routing invalidates setup before a mic can open");
    await button("Close").click();
    assert(await modal.isHidden());
    await button("Translate spoken turn").click();
    const prepares=calls.filter(c=>c[0]==="prepare").length;
    await direction.selectOption("en-es");
    await speaker.selectOption(intendedSpeaker);
    if(await acceptance.isEnabled())await acceptance.check();
    if(await check.isEnabled()){
      await check.click();
      await status.filter({hasText:/disconnected|review.*audio|confirm.*default/i}).waitFor();
    }
    assert.equal(calls.filter(c=>c[0]==="prepare").length,prepares);
    assert.equal(await page.evaluate(()=>spokenProof.opened),9);
    await button("Close").click();
    if(!await page.locator("#liveSettings").evaluate(el=>el.open))await page.locator("#liveSettings > summary").click();
    const useDefault=page.getByRole("button",{name:"Use System default for disconnected devices"});
    await useDefault.click();
    assert.equal(await page.evaluate(()=>window.voxLive.audioSelectionReviewPending()),false);
    await button("Translate spoken turn").click();
    await choose("en-es");
    await button("Record one turn").waitFor();
    await button("Close").click();
    assert.equal(calls.filter(c=>c[0]==="asr").length,2,"changed, expired or mismatched capture never transcribes");
    assert(calls.every(([,body])=>!("inputId" in body)&&!("outputId" in body)&&!JSON.stringify(body).includes("call-bus-input")),
      "device IDs stay inside the browser");
    assert.deepEqual(external,[]);
    assert.deepEqual(errors,[]);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth===innerWidth));
    console.log("PASS synthetic Chromium: two directions, exact voice preflight before mic, real worklet, explicit stages and playback, exact device routing, no fallback, and cancellation/lease expiry.");
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
