"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);

(async()=>{
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox","--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream",
          "--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE]});
  try{
    for(const [kind,width] of [["desktop",1280],["narrow",390]]){
      const page=await browser.newPage({viewport:{width,height:844}});
      page.setDefaultTimeout(10000);
      const errors=[],requests=[];
      page.on("pageerror",e=>errors.push(e.message));
      page.on("request",request=>requests.push([request.method(),new URL(request.url()).pathname]));
      await page.addInitScript(()=>{
        const media=navigator.mediaDevices,original=media.getUserMedia.bind(media);
        window.proof={attempts:[],streams:[],pending:false,release:null,playback:0,worklets:[],devicePresent:true};
        media.getUserMedia=async constraints=>{
          proof.attempts.push(constraints);
          const open=async()=>{
            // Keep the browser's actual fake MediaStream; only stand in for a named device ID.
            const stream=await original({audio:{...constraints.audio,deviceId:undefined}});
            proof.streams.push(stream);return stream;
          };
          if(proof.pending)await new Promise(resolve=>{proof.release=resolve;});
          return open();
        };
        media.enumerateDevices=async()=>proof.devicePresent
          ?[{kind:"audioinput",deviceId:"test-calibration-mic",label:"Fixture microphone"}]:[];
        const addModule=Worklet.prototype.addModule;
        Worklet.prototype.addModule=function(url,...args){proof.worklets.push(url);return addModule.call(this,url,...args);};
        const start=AudioBufferSourceNode.prototype.start;
        AudioBufferSourceNode.prototype.start=function(...args){proof.playback++;return start.call(this,...args);};
      });
      await page.goto(process.env.DEX_TEST_URL);
      const check=page.locator("#startInputCheck"),cancel=page.getByRole("button",{name:"Cancel check",exact:true});
      const status=page.locator("#inputCheckStatus");
      const paused=()=>page.evaluate(()=>proof.streams.every(s=>s.getTracks().every(track=>track.readyState==="ended")));
      const waitStatus=text=>status.filter({hasText:text}).waitFor();
      await page.locator("#liveSettings > summary").press("Enter");
      await check.waitFor();
      await page.locator("#liveMicDevice").selectOption("test-calibration-mic");
      assert.deepEqual(await page.evaluate(()=>proof.attempts),[]);
      const startIndex=requests.length;
      const browserState=await page.evaluate(()=>[Object.entries(localStorage),Object.entries(sessionStorage)]);
      await check.press("Enter");
      await waitStatus("Keep quiet");
      assert(await page.getByRole("button",{name:"Start conversation",exact:true}).isDisabled());
      await waitStatus("Speak normally");
      await waitStatus("Microphone off.");
      assert(await paused(),"normal completion stops every track");
      assert(await page.locator("#inputCheckResults").isVisible());
      assert.match(await page.locator("#inputSpeech").textContent(),/^-\d+ dBFS$/);
      assert.match(await page.locator("#inputPeak").textContent(),/^(?:-\d+|0) dBFS$/);
      const clipped=Number(await page.locator("#inputClip").textContent());
      assert(Number.isInteger(clipped)&&clipped>=0&&clipped<=64000);
      if(clipped)assert.match(await status.textContent(),/Clipping detected/);
      assert.equal(await page.evaluate(()=>proof.attempts[0].audio.deviceId.exact),"test-calibration-mic");
      assert.equal(await page.evaluate(()=>proof.playback),0);
      assert.deepEqual(await page.evaluate(()=>[Object.entries(localStorage),Object.entries(sessionStorage)]),browserState);
      assert.deepEqual(await page.evaluate(()=>proof.worklets),["/capture.js"]);
      assert.deepEqual(requests.slice(startIndex).filter(([method,path])=>method!=="GET"||path!=="/capture.js"),[],
        "local level check may fetch the existing worklet but never sends audio or any API request");
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
      if(process.env.EVIDENCE_DIR)await page.screenshot({path:`${process.env.EVIDENCE_DIR}/input-check-${kind}.png`});

      const input=page.locator("#liveMicDevice");
      const changeDevice=present=>page.evaluate(value=>{
        proof.devicePresent=value;
        navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
      },present);
      async function selectReturnedDevice(){
        await changeDevice(true);
        await input.locator('option[value="test-calibration-mic"]').waitFor({state:"attached"});
        assert.equal(await input.inputValue(),"","a returned microphone is not silently selected");
        await input.selectOption("test-calibration-mic");
      }
      const beforeRemoval=requests.length;
      await changeDevice(false);
      await page.waitForFunction(()=>document.getElementById("liveMicDevice").value==="");
      assert(await page.locator("#inputCheckResults").isHidden(),"obsolete levels must not look like measurements of System default");
      await waitStatus("Selected microphone is unavailable");
      await selectReturnedDevice();

      await page.evaluate(()=>{proof.pending=true;proof.release=null;});
      await check.press("Enter");
      await page.waitForFunction(()=>typeof proof.release==="function");
      await changeDevice(false);
      await waitStatus(/Selected microphone is unavailable.*Close the browser permission prompt/);
      assert(await check.isDisabled()&&await page.locator("#liveStart").isDisabled());
      await page.evaluate(()=>proof.release());
      await waitStatus(/Selected microphone is unavailable.*Choose an input and run a new check/);
      await page.waitForFunction(()=>proof.streams.length===2&&
        proof.streams.every(s=>s.getTracks().every(t=>t.readyState==="ended")));
      assert(await page.locator("#inputCheckResults").isHidden());
      assert.deepEqual(await page.evaluate(()=>proof.worklets),["/capture.js"],"late stale capture never starts another worklet");
      assert.deepEqual(requests.slice(beforeRemoval),[],"simulated input removal and late release never make a request");
      await selectReturnedDevice();

      await page.evaluate(()=>{proof.pending=false;});
      await check.press("Enter");
      await waitStatus("Keep quiet");
      await changeDevice(false);
      await waitStatus(/Selected microphone is unavailable.*Choose an input and run a new check/);
      assert(await paused(),"removing an input during the measurement stops active capture");
      assert(await page.locator("#inputCheckResults").isHidden());
      assert.equal(await page.locator("#echoSettings").isVisible(),false);
      await selectReturnedDevice();

      await page.evaluate(()=>{proof.pending=true;proof.release=null;});
      await check.press("Enter");
      await page.waitForFunction(()=>typeof proof.release==="function");
      await cancel.press("Enter");
      await waitStatus("Close the browser permission prompt to retry.");
      assert(await check.isDisabled(),"retry stays blocked until the first pending request drains");
      assert(await page.locator("#liveStart").isDisabled(),"call cannot overlap pending permission");
      await page.evaluate(()=>proof.release());
      await waitStatus("Microphone off. Check canceled.");
      assert(await paused(),"late pending stream is stopped");
      await page.evaluate(()=>{proof.pending=false;});
      await check.press("Enter");
      await waitStatus("Keep quiet");
      assert.deepEqual(await page.evaluate(()=>[Object.entries(localStorage),Object.entries(sessionStorage)]),browserState);
      assert.deepEqual(requests.slice(startIndex).filter(([method,path])=>method!=="GET"||
        !["/capture.js"].includes(path)),[], "every calibration branch stays local");

      await page.getByRole("button",{name:"Recording Desk",exact:true}).press("Enter");
      assert(await paused(),"changing workspaces stops capture before rendering the desk");
      await page.getByRole("button",{name:"Live Talk",exact:true}).press("Enter");
      await waitStatus("Microphone check canceled.");
      assert.equal(await page.evaluate(()=>proof.attempts.length),5);
      assert.equal(await page.evaluate(()=>proof.playback),0);
      if(kind==="desktop"){
        await check.press("Enter");
        await waitStatus("Keep quiet");
        await page.evaluate(()=>window.dispatchEvent(new PageTransitionEvent("pagehide")));
        assert(await paused(),"pagehide stops tracks");
        await waitStatus("Microphone check canceled.");
        await page.getByRole("button",{name:"Start conversation",exact:true}).press("Enter");
        await page.getByRole("button",{name:"End conversation",exact:true}).waitFor();
        assert(await check.isHidden(),"a running call hides pre-call calibration");
        assert(await check.isDisabled(),"a running call blocks calibration");
        const prior=await page.evaluate(()=>proof.attempts.length);
        await check.evaluate(b=>b.click());
        assert.equal(await page.evaluate(()=>proof.attempts.length),prior);
        await page.getByRole("button",{name:"End conversation",exact:true}).press("Enter");
        assert(await paused(),"end leaves no outstanding capture");
      }
      assert.deepEqual(errors,[]);
      await page.close();
      console.log(`PASS ${kind}: calibrated named input, invalidated completed/active/pending routes; no audio payload, storage, playback, or overlap with Live Talk.`);
    }
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
