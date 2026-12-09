"use strict";
// Real browser, synthetic audio and invented device identities; not a physical
// BlackHole/headphone or Zoom claim. Only isolated suites inject missing markup.
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const {readFileSync}=require("node:fs");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
const root=process.env.DEX_TEST_URL;
const installed=readFileSync("cast_desk/index.html","utf8");
const isolated=!installed.includes('id="spokenReceivePilot"');
const markup=isolated?installed.replace('    <div class="actions"><button id="spokenPrepare"',`
    <section id="spokenReceivePilot" hidden>
      <label><input id="spokenReceiveEnabled" type="checkbox"> Receive one phrase from a call</label>
      <label>Call input <select id="spokenReceiveBus"></select></label>
      <label><input id="spokenReceiveApproval" type="checkbox"> Participants know and consent</label>
      <button id="spokenReceiveArm" type="button">Arm one Spanish phrase</button>
      <p id="spokenReceiveStatus" role="status"></p>
    </section>
    <div class="actions"><button id="spokenPrepare"`):installed;
const wav=Buffer.alloc(44+48000);
wav.write("RIFF");wav.writeUInt32LE(wav.length-8,4);wav.write("WAVEfmt ",8);
wav.writeUInt32LE(16,16);wav.writeUInt16LE(1,20);wav.writeUInt16LE(1,22);wav.writeUInt32LE(24000,24);
wav.writeUInt32LE(48000,28);wav.writeUInt16LE(2,32);wav.writeUInt16LE(16,34);wav.write("data",36);wav.writeUInt32LE(48000,40);

(async()=>{
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox","--mute-audio","--use-fake-device-for-media-stream",
      "--use-fake-ui-for-media-stream","--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE]});
  try{
    const page=await browser.newPage({viewport:{width:390,height:840}});
    page.setDefaultTimeout(7000);
    const actions=[],errors=[];
    page.on("pageerror",error=>errors.push(error.message));
    await page.addInitScript(()=>{
      const md=navigator.mediaDevices,nativeCapture=md.getUserMedia.bind(md);
      window.receiveTest={calls:[],tracks:[],plays:[],buses:true,headphones:true,changedMonitor:false,
        hold:false,wait:null,settingsReviewed:true,sinkHeld:false,sinkWait:null,wrongTrack:false};
      const fixture=window.receiveTest;
      md.enumerateDevices=async()=>[
        {kind:"audioinput",deviceId:"headset-mic",label:"MacBook Air Microphone",groupId:"physical"},
        {kind:"audioinput",deviceId:"default",label:"Default – BlackHole 2ch",groupId:"pair"},
        ...(fixture.buses?[{kind:"audioinput",deviceId:"blackhole-input",label:"BlackHole 2ch",groupId:"pair"}]:[]),
        {kind:"audiooutput",deviceId:"default",label:"Default – BlackHole 2ch",groupId:"pair"},
        {kind:"audiooutput",deviceId:"blackhole-bus",label:"BlackHole 2ch",groupId:"pair"},
        ...(fixture.headphones?[{kind:"audiooutput",deviceId:"headset-out",label:"External Headphones",
          groupId:fixture.changedMonitor?"replacement":"physical"}]:[]),
        {kind:"audiooutput",deviceId:"speaker",label:"Built-in Speakers",groupId:"speaker"},
      ];
      md.getSupportedConstraints=()=>({deviceId:true,echoCancellation:true,noiseSuppression:true,autoGainControl:true});
      md.getUserMedia=async({audio})=>{
        const {deviceId,...rest}=audio;
        fixture.calls.push(audio);
        const stream=await nativeCapture({audio:rest});
        for(const track of stream.getAudioTracks()){
          fixture.tracks.push(track);
          const settings=track.getSettings.bind(track);
          track.getSettings=()=>({...settings(),deviceId:fixture.wrongTrack?"headset-mic":deviceId?.exact});
        }
        if(fixture.hold)await new Promise(resolve=>{fixture.wait=resolve;});
        return stream;
      };
      const sink=new WeakMap();
      Object.defineProperty(HTMLMediaElement.prototype,"sinkId",{configurable:true,get(){return sink.get(this)||"";}});
      Object.defineProperty(HTMLMediaElement.prototype,"setSinkId",{configurable:true,value:async function(id){
        if(this.id==="spokenPlayback"&&fixture.sinkHeld)await new Promise(resolve=>{fixture.sinkWait=resolve;});
        sink.set(this,id);
      }});
      const play=HTMLMediaElement.prototype.play;
      HTMLMediaElement.prototype.play=function(...args){
        if(this.id.startsWith("spoken"))fixture.plays.push([this.id,this.sinkId,this.getAttribute("src")]);
        return play.apply(this,args);
      };
    });
    const turns=new Map();
    await page.route("**/*",route=>{
      const url=new URL(route.request().url());
      if(url.origin!==new URL(root).origin)return route.abort();
      if(isolated&&url.pathname==="/")return route.fulfill({body:markup,contentType:"text/html"});
      if(process.env.DEX_SEND_ROUTE_HELPER&&url.pathname==="/translation-send-route.js")
        return route.fulfill({path:process.env.DEX_SEND_ROUTE_HELPER,contentType:"text/javascript"});
      if(!url.pathname.startsWith("/api/spoken-translation/"))return route.continue();
      const action=url.pathname.split("/").at(-1),data=route.request().postDataJSON();
      actions.push([action,data]);
      if(action==="prepare"){
        assert.equal(data.source,"es");assert.equal(data.target,"en");
        turns.set(data.request_id,data);
        return route.fulfill({json:{request_id:data.request_id,source:"es",target:"en",voice:"Fixture only",
          max_seconds:8,capture_lease_ms:120000}});
      }
      if(action==="cancel"){turns.delete(data.request_id);return route.fulfill({json:{cancelled:true}});}
      assert(turns.has(data.request_id));
      if(action==="asr"){
        const n=Buffer.from(data.pcm,"base64").length;
        assert(n>=8320&&n<=256000,"PCM must stay in the explicit finite clip");
        return route.fulfill({json:{source:"es",text:"Prueba"}});
      }
      if(action==="translate"){assert.equal(data.text,"Prueba revisada");return route.fulfill({json:{source:"es",target:"en",text:"Review fixture"}});}
      assert.equal(action,"render");assert.equal(data.text,"Edited translation");
      return route.fulfill({json:{target:"en",wav:wav.toString("base64")}});
    });
    const ui=id=>page.locator("#spoken"+id), status=text=>ui("Status").filter({hasText:text}).waitFor(),
      receiveStatus=text=>ui("ReceiveStatus").filter({hasText:text}).waitFor();
    await page.goto(root);
    await page.evaluate(()=>{window.voxLive.audioSelectionReviewPending=()=>!receiveTest.settingsReviewed;});
    async function selectors(monitor="headset-out"){
      await page.evaluate(monitor=>{
        for(const [id,value] of [["liveOutputDevice",monitor],["liveMicDevice","headset-mic"]]){
          const select=document.getElementById(id);
          if(![...select.options].some(row=>row.value===value))select.add(new Option(value,value));
          select.value=value;
        }
      },monitor);
    }
    async function setup(monitor){
      await selectors(monitor);
      await ui("Open").press("Enter");
      await ui("Direction").selectOption("en-es");
      assert(await ui("ReceivePilot").isHidden(),"return must not appear in the send direction");
      await ui("Direction").selectOption("es-en");
      await ui("ReceivePilot").waitFor();
      assert.equal(await ui("ReceiveEnabled").isChecked(),false);
      await ui("ReceiveEnabled").check();
      await receiveStatus("confirm participant consent");
      assert.deepEqual(await ui("ReceiveBus").locator("option").evaluateAll(rows=>rows.map(row=>row.value)),["","blackhole-input"]);
      await ui("ReceiveBus").selectOption("blackhole-input");
      await ui("Speaker").selectOption("dexgpt");
      await ui("Approval").check();
      assert(await ui("ReceiveArm").isDisabled(),"the separate participant consent is required");
      assert(await ui("Prepare").isDisabled(),"checked output-voice consent cannot arm call input");
      await ui("ReceiveApproval").check();
    }
    async function prepare(){
      await ui("ReceiveArm").press("Enter");await receiveStatus("Armed for one Spanish phrase");
      await ui("Prepare").press("Enter");await ui("Record").waitFor();
    }
    async function close(){await ui("Close").press("Enter");await ui("Translation").waitFor({state:"hidden"});}
    async function record(){
      await ui("Record").press("Enter");await status("Call input on");
      // Actual AudioWorklet accumulates muted synthetic browser samples.
      await page.waitForTimeout(550);
      await ui("Stop").press("Enter");await status("Call input off");
    }
    async function phrase(){
      await setup();await prepare();await record();
      assert(await page.evaluate(()=>receiveTest.tracks.every(t=>t.readyState==="ended")));
      await ui("Asr").press("Enter");await ui("Source").fill("Prueba revisada");
      await ui("Translate").press("Enter");await ui("Target").fill("Edited translation");
      await ui("Render").press("Enter");await status("Translation ready");
      assert(await ui("CallPilot").isHidden());
    }

    for(const monitor of ["","speaker","blackhole-bus"]){
      await setup(monitor);
      if(monitor){
        await ui("ReceiveArm").press("Enter");await receiveStatus("named physical headphones");
      }else assert(await ui("ReceiveArm").isDisabled());
      assert(await ui("Prepare").isDisabled());await close();
    }
    assert.equal(actions.length,0);
    assert.equal(await page.evaluate(()=>receiveTest.calls.length),0);

    await setup();await ui("ReceiveArm").press("Enter");await receiveStatus("Armed for one Spanish phrase");
    await page.evaluate(()=>{receiveTest.buses=false;});
    await ui("Prepare").press("Enter");await status("no longer verified");
    assert.equal(actions.length,0,"not even Prepare when the armed input is no longer present");
    assert.equal(await page.evaluate(()=>receiveTest.calls.length),0);
    await close();await page.evaluate(()=>{receiveTest.buses=true;});

    await setup();await prepare();await page.evaluate(()=>{receiveTest.wrongTrack=true;});
    await ui("Record").press("Enter");await status("no longer verified");
    assert(await page.evaluate(()=>receiveTest.tracks.every(t=>t.readyState==="ended")));
    assert(!actions.some(([action])=>action==="asr"));
    await close();await page.evaluate(()=>{receiveTest.wrongTrack=false;});

    await setup();await prepare();
    assert.equal(await page.evaluate(()=>receiveTest.calls.length),1,"neither Arm nor host Prepare request access");
    await page.evaluate(()=>{receiveTest.hold=true;});
    await ui("Record").press("Enter");
    await page.waitForFunction(()=>!!receiveTest.wait);
    await page.evaluate(()=>navigator.mediaDevices.dispatchEvent(new Event("devicechange")));
    await status("no longer verified");
    await page.evaluate(()=>{receiveTest.hold=false;receiveTest.wait();receiveTest.wait=null;});
    await page.waitForFunction(()=>receiveTest.tracks.every(t=>t.readyState==="ended"));
    assert(!actions.some(([action])=>action==="asr"));
    assert(await ui("Prepare").isDisabled(),"invalidated consent does not restart the capture");
    await close();

    await phrase();
    assert.deepEqual(await page.evaluate(()=>receiveTest.plays),[],"recording and rendering are silent");
    await ui("Play").press("Enter");await status("Playing English privately");
    assert.deepEqual(await page.evaluate(()=>receiveTest.plays.map(([id,sink])=>[id,sink])),[["spokenPlayback","headset-out"]]);
    assert.equal(await page.locator("#liveMicDevice").inputValue(),"headset-mic");
    assert.equal(await page.locator("#liveOutputDevice").inputValue(),"headset-out");
    await close();
    assert.equal(await ui("Playback").getAttribute("src"),null);

    await phrase();
    await page.evaluate(()=>{receiveTest.sinkHeld=true;});
    await ui("Play").press("Enter");await page.waitForFunction(()=>!!receiveTest.sinkWait);
    // Silent identity change, without a browser devicechange event: the
    // mandatory post-bind enumeration independently refuses it.
    await page.evaluate(()=>{receiveTest.changedMonitor=true;receiveTest.sinkWait();receiveTest.sinkWait=null;});
    await status("no longer verified");
    assert.equal(await ui("Playback").getAttribute("src"),null);
    assert.equal(await page.evaluate(()=>receiveTest.plays.length),1);
    await close();
    await page.evaluate(()=>{receiveTest.changedMonitor=false;receiveTest.sinkHeld=false;});

    await phrase();
    await page.evaluate(()=>{receiveTest.sinkHeld=true;});
    await ui("Play").press("Enter");await page.waitForFunction(()=>!!receiveTest.sinkWait);
    await page.evaluate(()=>{receiveTest.oldPreview=document.getElementById("spokenPlayback");});
    await close();
    await page.evaluate(()=>{receiveTest.sinkHeld=false;});
    await phrase();
    await ui("Play").press("Enter");await status("Playing English privately");
    await page.evaluate(()=>{receiveTest.sinkWait();receiveTest.sinkWait=null;});
    assert(await page.evaluate(()=>!receiveTest.oldPreview.isConnected&&
      !receiveTest.oldPreview.getAttribute("src")&&receiveTest.oldPreview!==document.getElementById("spokenPlayback")),
      "late native bind can only mutate its own empty retired player");
    assert.equal(await page.evaluate(()=>receiveTest.plays.length),2);
    await close();

    await setup();await prepare();await ui("Record").press("Enter");await status("Call input on");
    await page.evaluate(()=>{
      Object.defineProperty(document,"hidden",{value:true,configurable:true});
      document.dispatchEvent(new Event("visibilitychange"));delete document.hidden;
    });
    await ui("Translation").waitFor({state:"hidden"});
    assert(await page.evaluate(()=>receiveTest.tracks.every(t=>t.readyState==="ended")));
    assert(await page.evaluate(()=>receiveTest.calls.every(x=>x.deviceId?.exact==="blackhole-input"&&
      x.echoCancellation===false&&x.noiseSuppression===false&&x.autoGainControl===false)),"no default or physical mic requested");
    assert.deepEqual(errors,[]);
    console.log("PASS: one consented receive phrase, exact input, edited transcript and translation, muted exact physical headphone playback, refusal on stale/missing route, delayed grant and tab cleanup.");
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
