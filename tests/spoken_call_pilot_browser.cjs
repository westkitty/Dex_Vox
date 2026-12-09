"use strict";
// No native device is opened. Chromium receives synthetic input and fake sink IDs;
// the real browser media elements play only the fixture WAV with output muted.
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const {readFileSync}=require("node:fs");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
const root=process.env.DEX_TEST_URL;
const installedMarkup=readFileSync("cast_desk/index.html","utf8");
const needsIsolatedMarkup=!installedMarkup.includes('id="spokenCallPilot"');
if(!needsIsolatedMarkup)assert(installedMarkup.includes('src="/translation-send-route.js"')&&
  installedMarkup.indexOf('src="/translation-send-route.js"')<installedMarkup.indexOf('src="/spoken-translation.js"'),
  "Production must load the exact route classifier ahead of the controller.");
const html=needsIsolatedMarkup?installedMarkup.replace('  <audio id="spokenPlayback"',`
  <section id="spokenCallPilot" hidden>
    <select id="spokenCallBus"><option value="">Choose a call bus</option></select>
    <input type="checkbox" id="spokenCallApproval">
    <button type="button" id="spokenCallSend" disabled>Send reviewed Spanish phrase to call</button>
    <button type="button" id="spokenCallStop" hidden>Stop sending</button>
    <p id="spokenCallStatus" role="status"></p>
    <audio id="spokenCallPlayback" preload="none" hidden></audio>
  </section>
  <audio id="spokenPlayback"`).replace("</head>",'<script defer src="/call-sink-test.js"></script></head>')
  .replace('<script defer src="/spoken-translation.js"></script><script defer src="/call-sink-test.js"></script>',
    '<script defer src="/call-sink-test.js"></script><script defer src="/spoken-translation.js"></script>'):installedMarkup;
const bytes=Buffer.alloc(44+24000*2);
bytes.write("RIFF");bytes.writeUInt32LE(bytes.length-8,4);bytes.write("WAVEfmt ",8);
bytes.writeUInt32LE(16,16);bytes.writeUInt16LE(1,20);bytes.writeUInt16LE(1,22);
bytes.writeUInt32LE(24000,24);bytes.writeUInt32LE(48000,28);bytes.writeUInt16LE(2,32);
bytes.writeUInt16LE(16,34);bytes.write("data",36);bytes.writeUInt32LE(bytes.length-44,40);
for(let i=44;i<bytes.length;i+=2)bytes.writeInt16LE(Math.round(400*Math.sin(i/5)),i);
const wav=bytes.toString("base64");

(async()=>{
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox","--mute-audio","--use-fake-device-for-media-stream",
      "--use-fake-ui-for-media-stream","--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE]});
  try{
    const page=await browser.newPage({viewport:{width:390,height:850}});
    page.setDefaultTimeout(6500);
    const errors=[],requests=[],turns=new Map();
    page.on("pageerror",e=>errors.push(e.message));
    await page.addInitScript(()=>{
      const media=navigator.mediaDevices, capture=media.getUserMedia.bind(media);
      window.pilot={sent:[],preview:[],binds:[],hold:false,pending:null,denied:false,busGone:false,
        defaultMode:"virtual",captured:[],stops:0};
      media.enumerateDevices=async()=>[
        {kind:"audioinput",deviceId:"headset-mic",label:"MacBook Air Microphone",groupId:"physical-headset"},
        {kind:"audiooutput",deviceId:"headset-out",label:"External Headphones",groupId:"physical-headset"},
        ...(!pilot.busGone?[{kind:"audiooutput",deviceId:"blackhole-bus",label:"BlackHole 2ch",groupId:"virtual-bus"}]:[]),
        {kind:"audiooutput",deviceId:"default",label:pilot.defaultMode==="virtual"?"Default – BlackHole 2ch":"Default",
          groupId:pilot.defaultMode==="virtual"?"virtual-bus":""},
      ];
      const route=new WeakMap();
      Object.defineProperty(HTMLMediaElement.prototype,"sinkId",{configurable:true,get(){return route.get(this)||"";}});
      Object.defineProperty(HTMLMediaElement.prototype,"setSinkId",{configurable:true,value:async function(id){
        pilot.binds.push([this.id,id,this.getAttribute("src")]);
        if(id==="blackhole-bus"&&pilot.hold)await new Promise(r=>{pilot.pending=r;});
        if(id==="blackhole-bus"&&pilot.denied)throw new DOMException("Synthetic refused route","NotFoundError");
        route.set(this,id);
      }});
      media.getUserMedia=async({audio})=>{
        const {deviceId,...options}=audio;
        const stream=await capture({audio:options});
        for(const track of stream.getAudioTracks()){
          const report=track.getSettings.bind(track);
          if(deviceId)track.getSettings=()=>({...report(),deviceId:deviceId.exact});
        }
        pilot.captured.push(...stream.getTracks());
        return stream;
      };
      const {play,pause}=HTMLMediaElement.prototype;
      HTMLMediaElement.prototype.play=function(...args){
        if(this.id==="spokenCallOwnedOutput")pilot.sent.push([this.sinkId,this.getAttribute("src")]);
        if(this.id==="spokenPlayback")pilot.preview.push([this.sinkId,this.getAttribute("src")]);
        return play.apply(this,args);
      };
      HTMLMediaElement.prototype.pause=function(...args){
        if(this.id==="spokenCallOwnedOutput")pilot.stops++;
        return pause.apply(this,args);
      };
    });
    await page.route("**/*",async route=>{
      const path=new URL(route.request().url()).pathname;
      if(new URL(route.request().url()).origin!==new URL(root).origin)return route.abort();
      if(needsIsolatedMarkup&&path==="/")return route.fulfill({body:html,contentType:"text/html"});
      if(needsIsolatedMarkup&&path==="/call-sink-test.js")return route.fulfill({
        path:process.env.DEX_SEND_ROUTE_HELPER||"cast_desk/translation-send-route.js",contentType:"text/javascript"});
      if(!path.startsWith("/api/spoken-translation/"))return route.continue();
      const action=path.split("/").at(-1), body=route.request().postDataJSON();
      requests.push([action,body]);
      if(action==="prepare"){
        turns.set(body.request_id,body);
        return route.fulfill({json:{request_id:body.request_id,source:body.source,target:body.target,
          voice:"Fixture approved speaker",max_seconds:8,capture_lease_ms:120000}});
      }
      const t=turns.get(body.request_id);
      if(action==="cancel"){turns.delete(body.request_id);return route.fulfill({json:{cancelled:true}});}
      assert(t);
      if(action==="asr")return route.fulfill({json:{source:t.source,text:"Fixture source"}});
      if(action==="translate")return route.fulfill({json:{source:t.source,target:t.target,text:"Fixture draft"}});
      assert.equal(action,"render");
      assert.equal(body.text,"Explicitly reviewed fixture phrase.");
      return route.fulfill({json:{target:t.target,wav}});
    });
    const ui=name=>page.locator("#spoken"+name), status=text=>ui("Status").filter({hasText:text}).waitFor(),
      pilotStatus=text=>ui("CallStatus").filter({hasText:text}).waitFor();
    const paths=()=>page.evaluate(()=>[pilot.preview.length,pilot.sent.length]);
    await page.goto(root);
    async function devices(out="headset-out"){
      await page.evaluate(out=>{
        for(const [id,value] of [["liveMicDevice","headset-mic"],["liveOutputDevice",out]]){
          const menu=document.getElementById(id);
          if(!Array.from(menu.options).some(o=>o.value===value))menu.add(new Option(value,value));
          menu.value=value;
        }
      },out);
    }
    async function phrase(direction="en-es",output="headset-out"){
      await devices(output);
      await ui("Open").press("Enter");
      await ui("Direction").selectOption(direction);
      await ui("Speaker").selectOption("dexgpt");
      await ui("Approval").check();await ui("Prepare").press("Enter");
      await ui("Record").waitFor();await ui("Record").press("Enter");await status("Microphone on");
      await page.waitForTimeout(550);
      await ui("Stop").press("Enter");await ui("Asr").press("Enter");
      await ui("Source").waitFor();await ui("Translate").press("Enter");
      await ui("Target").fill("Explicitly reviewed fixture phrase.");
      await ui("Render").press("Enter");await status("Translation ready");
    }
    async function preview(){
      await ui("Play").press("Enter");
      await pilotStatus("Private preview complete");
    }
    async function arm(){
      await ui("CallBus").selectOption("blackhole-bus");
      await ui("CallApproval").check();
      assert(await ui("CallSend").isEnabled());
    }
    async function dismiss(){await ui("Close").press("Enter");await ui("Translation").waitFor({state:"hidden"});}

    await page.evaluate(()=>{pilot.reviewPending=true;window.voxLive.audioSelectionReviewPending=()=>pilot.reviewPending;});
    await devices();
    await ui("Open").press("Enter");
    await ui("Direction").selectOption("en-es");
    await ui("Speaker").selectOption("dexgpt");
    await ui("Approval").check();await ui("Prepare").press("Enter");
    await status("Audio routing needs review");
    assert.equal(requests.length,0,"an unintended default cannot contact the host or open a microphone");
    assert.equal(await page.evaluate(()=>pilot.captured.length),0);
    await dismiss();
    await page.evaluate(()=>{pilot.reviewPending=false;});
    await devices();await ui("Open").press("Enter");
    await ui("Direction").selectOption("en-es");await ui("Speaker").selectOption("dexgpt");
    await ui("Approval").check();await ui("Prepare").press("Enter");await ui("Record").waitFor();
    await page.evaluate(()=>{pilot.reviewPending=true;});
    await ui("Record").press("Enter");await status("Audio routing needs review");
    assert.equal(await page.evaluate(()=>pilot.captured.length),0,"routing must still be resolved immediately before capture");
    await dismiss();
    await page.evaluate(()=>{pilot.reviewPending=false;});
    await phrase();
    assert.deepEqual(await paths(),[0,0],"render does not play or send");
    await ui("CallBus").selectOption("blackhole-bus");
    assert(await ui("CallApproval").isDisabled(),"hearing the whole private preview is mandatory");
    await preview();await arm();
    await page.evaluate(()=>{pilot.denied=true;});
    await ui("CallSend").press("Enter");await pilotStatus("No alternate output");
    assert.deepEqual(await paths(),[1,0]);
    assert.equal(await page.locator("#spokenCallOwnedOutput").count(),0);
    assert(await ui("CallSend").isDisabled(),"a failed attempt must be explicitly acknowledged again");
    await page.evaluate(()=>{pilot.denied=false;pilot.busGone=true;});
    await arm();await ui("CallSend").press("Enter");await pilotStatus("No alternate output");
    assert.deepEqual(await paths(),[1,0],"a bus missing from fresh inventory never plays to default");
    await page.evaluate(()=>{pilot.busGone=false;pilot.hold=true;});
    await arm();await ui("CallSend").press("Enter");
    await page.waitForFunction(()=>typeof pilot.pending==="function");
    assert.equal(await page.locator("#spokenCallOwnedOutput").getAttribute("src"),null,
      "binding never sees an attached call WAV");
    await page.evaluate(()=>navigator.mediaDevices.dispatchEvent(new Event("devicechange")));
    await pilotStatus("Audio routing changed");
    assert.equal(await page.locator("#spokenCallOwnedOutput").count(),0);
    await page.evaluate(()=>{pilot.hold=false;pilot.pending();pilot.pending=null;});
    assert.deepEqual(await paths(),[1,0],"a late successful bound sink never plays an aborted clip");
    assert(await ui("CallApproval").isDisabled(),"routing changes retire private preview approval");
    await preview();await arm();await ui("CallSend").press("Enter");
    await pilotStatus("Sending this one Spanish phrase");
    assert.deepEqual(await page.evaluate(()=>pilot.sent.map(([id])=>id)),["blackhole-bus"]);
    const issued=await page.locator("#spokenCallOwnedOutput").getAttribute("src");
    assert.equal(issued,await page.evaluate(()=>pilot.preview.at(-1)[1]),"send can use only the exact heard phrase");
    await page.evaluate(()=>navigator.mediaDevices.dispatchEvent(new Event("devicechange")));
    await pilotStatus("Audio routing changed");
    assert.equal(await page.locator("#spokenCallOwnedOutput").count(),0);
    assert(await page.evaluate(()=>pilot.stops>0));
    const previews=(await paths())[0];
    await ui("Play").press("Enter");
    await page.waitForFunction(previous=>pilot.preview.length===previous+1,previews);
    assert(await ui("CallSend").isDisabled(),"a consumed phrase may be replayed privately, never sent twice");
    await dismiss();

    for(const scope of ["dialog", "background"]){
      await phrase();await preview();await arm();await ui("CallSend").press("Enter");
      await pilotStatus("Sending this one Spanish phrase");
      await page.evaluate(scope=>{
        window.lastPilotOutput=document.getElementById("spokenCallOwnedOutput");
        if(scope==="dialog")document.getElementById("spokenTranslation").close();
        else{
          Object.defineProperty(document,"hidden",{value:true,configurable:true});
          document.dispatchEvent(new Event("visibilitychange"));
          delete document.hidden;
        }
      },scope);
      await ui("Translation").waitFor({state:"hidden"});
      assert(await page.evaluate(()=>lastPilotOutput.paused&&!lastPilotOutput.getAttribute("src")&&!lastPilotOutput.isConnected),
        "native dialog closure or background must retire the current sender, never leave an output playing");
    }

    for(const [out,mode] of [["blackhole-bus","virtual"],["","virtual"],["","ambiguous"]]){
      await page.evaluate(mode=>{pilot.defaultMode=mode;},mode);
      const before=await paths();
      await phrase("en-es",out);await ui("Play").press("Enter");
      await status("Private preview won’t play through a virtual or unverified output");
      assert.deepEqual(await paths(),before);
      assert.equal(await ui("Playback").getAttribute("src"),null);
      await dismiss();
    }
    await phrase("es-en");
    assert(await ui("CallPilot").isHidden(),"only English-to-Spanish may send");
    const before=await paths();
    await ui("Play").press("Enter");
    await page.waitForFunction(before=>pilot.preview.length===before+1,before[0]);
    assert.equal((await paths())[1],before[1]);
    await dismiss();
    assert.equal(await page.locator("#spokenCallOwnedOutput").count(),0);
    assert(await page.evaluate(()=>pilot.captured.every(t=>t.readyState==="ended")));
    assert(!requests.some(([action])=>!/^(prepare|asr|translate|render|cancel)$/.test(action)));
    assert.deepEqual(errors,[]);
    console.log("PASS: BlackHole-only opt-in send, exact private preview, denied/missing routes, devicechange teardown, one send, virtual/default preview refusal, reverse preview unaffected.");
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
