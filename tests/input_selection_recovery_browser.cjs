"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);

(async()=>{
  const browser=await chromium.launch({
    executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox","--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream",
      "--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE]
  });
  try{
    const page=await browser.newPage();
    page.setDefaultTimeout(6000);
    const errors=[],requests=[],closes=[];
    page.on("pageerror",error=>errors.push(error.message));
    page.on("request",request=>{
      const path=new URL(request.url()).pathname;
      if(path.startsWith("/api/live/"))requests.push([path,request.postData()||""]);
    });
    page.on("response",response=>{if(new URL(response.url()).pathname==="/api/live/close")closes.push(response.ok());});
    await page.addInitScript(()=>{
      const media=navigator.mediaDevices,open=media.getUserMedia.bind(media);
      const devices=["test-original-microphone","test-replacement-microphone"];
      window.proof={attempts:[],streams:[],release:null,devices,hold:false,denied:false};
      media.enumerateDevices=async()=>proof.devices.map((deviceId,i)=>({kind:"audioinput",deviceId,label:"Fixture microphone "+(i+1)}));
      media.getUserMedia=async({audio})=>{
        proof.attempts.push(audio.deviceId?.exact);
        // Delay only the first grant; each result uses Chromium's real synthetic MediaStream.
        if(proof.attempts.length===1||proof.hold)await new Promise(resolve=>{proof.release=resolve;});
        if(proof.denied)throw new DOMException("private fixture driver details",proof.failureType||"NotReadableError");
        const {deviceId,...constraints}=audio;
        const stream=await open({audio:constraints});
        proof.streams.push(stream);
        return stream;
      };
    });
    await page.goto(process.env.DEX_TEST_URL);
    const start=page.getByRole("button",{name:"Start conversation",exact:true});
    const end=page.getByRole("button",{name:"End conversation",exact:true});
    const select=page.locator("#liveMicDevice");
    const status=page.locator("#liveStatus");
    await page.locator("#liveSettings > summary").click();
    await select.selectOption("test-original-microphone");
    await start.click();
    await page.waitForFunction(()=>typeof proof.release==="function");
    await select.selectOption("test-replacement-microphone");
    assert(await start.isDisabled(),"retry must not overlap the pending browser permission request");
    assert(await end.isHidden());
    await page.evaluate(()=>proof.release());
    await page.waitForFunction(()=>document.getElementById("liveStatus").dataset.phase!=="Connecting"&&
      proof.streams.length===1&&!document.getElementById("liveStart").disabled);
    assert.equal(await page.evaluate(()=>proof.streams[0].getAudioTracks()[0].readyState),"ended",
      "late permission must not activate the original mic after changing input");
    assert.deepEqual(closes,[true],"the abandoned backend session is closed before retry");
    assert.match(await status.textContent(),/Audio selection changed.*start again/i);
    assert(await end.isHidden());
    assert.deepEqual(await page.evaluate(()=>proof.attempts),["test-original-microphone"]);
    assert.equal(requests.filter(([path])=>path==="/api/live/start").length,1);
    assert(!requests.some(([path])=>path==="/api/live/utterance"||path==="/api/live/poll"),
      "the abandoned session never starts its audio transport");

    await start.click();
    await end.waitFor();
    assert.deepEqual(await page.evaluate(()=>proof.attempts),["test-original-microphone","test-replacement-microphone"]);
    assert.equal(await page.evaluate(()=>proof.streams[1].getAudioTracks()[0].readyState),"live");
    await Promise.all([page.waitForResponse(response=>new URL(response.url()).pathname==="/api/live/close"&&response.ok()),end.click()]);
    assert(await page.evaluate(()=>proof.streams.every(stream=>stream.getTracks().every(track=>track.readyState==="ended"))));
    await select.selectOption("test-original-microphone");
    await page.evaluate(()=>{proof.hold=true;proof.release=null;});
    const beforeUnplug=requests.length;
    await start.click();
    await page.waitForFunction(()=>typeof proof.release==="function");
    const disconnectedClosed=page.waitForResponse(response=>new URL(response.url()).pathname==="/api/live/close"&&response.ok());
    await page.evaluate(()=>{
      proof.devices=proof.devices.filter(id=>id!=="test-original-microphone");
      navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
    });
    await page.waitForFunction(()=>document.getElementById("liveMicDevice").value==="");
    assert(await start.isDisabled(),"an automatically removed selection keeps Start locked until the prompt drains");
    await page.evaluate(()=>proof.release());
    await page.waitForFunction(()=>proof.streams.length===3&&proof.streams[2].getAudioTracks()[0].readyState==="ended",null,{timeout:4000});
    await disconnectedClosed;
    assert(await end.isHidden(),"an unplugged selected mic must never attach from a late grant");
    assert(!requests.slice(beforeUnplug).some(([path])=>path==="/api/live/utterance"||path==="/api/live/poll"),
      "an automatic removal must cancel the old session before its audio transport opens");
    assert.match(await status.textContent(),/Audio selection changed.*start again/i);

    await page.waitForFunction(()=>!document.getElementById("liveStart").disabled);
    const beforeUnconfirmed=requests.filter(([path])=>path==="/api/live/start").length;
    await start.click();
    await status.filter({hasText:"selected audio device disconnected"}).waitFor();
    assert.equal(requests.filter(([path])=>path==="/api/live/start").length,beforeUnconfirmed);
    assert.equal(await page.evaluate(()=>proof.attempts.length),3);
    const explicitDefault=page.getByRole("button",{name:"Use System default for disconnected devices"});
    await explicitDefault.click();
    assert(await explicitDefault.isHidden());
    assert.equal(await page.evaluate(()=>window.voxLive.audioSelectionReviewPending()),false);

    // A host-side close deliberately takes time after a local OS input failure. The UI
    // must explain the failure without raw driver details and must not re-open a session.
    let releaseClose;
    await page.route("**/api/live/close",async route=>{
      await new Promise(resolve=>{releaseClose=resolve;});
      await route.continue();
    },{times:1});
    await select.selectOption("test-replacement-microphone");
    await page.evaluate(()=>{proof.hold=false;proof.denied=true;});
    const closeAttempt=page.waitForRequest(request=>new URL(request.url()).pathname==="/api/live/close");
    await start.press("Enter");
    await closeAttempt;
    await status.filter({hasText:"selected microphone could not open"}).waitFor();
    assert.equal(await status.getAttribute("role"),"status");
    assert.match(await status.textContent(),/Microphone off.*close other apps.*choose another/i);
    assert(!String(await status.textContent()).includes("private fixture driver details"));
    assert(await start.isDisabled(),"wait for the abandoned service session to close before allowing retry");
    const priorStarts=requests.filter(([path])=>path==="/api/live/start").length;
    await start.evaluate(button=>button.click());
    assert.equal(requests.filter(([path])=>path==="/api/live/start").length,priorStarts);
    const drained=page.waitForResponse(response=>new URL(response.url()).pathname==="/api/live/close"&&response.ok());
    releaseClose();await drained;
    await page.waitForFunction(()=>!document.getElementById("liveStart").disabled);
    await page.evaluate(()=>{proof.denied=false;});
    await start.press("Enter");
    await end.waitFor();
    assert.equal(await page.evaluate(()=>proof.attempts.at(-1)),"test-replacement-microphone");
    await Promise.all([page.waitForResponse(response=>new URL(response.url()).pathname==="/api/live/close"&&response.ok()),end.click()]);
    assert(await page.evaluate(()=>proof.streams.every(stream=>stream.getTracks().every(track=>track.readyState==="ended"))));
    const hold=page.getByRole("button",{name:"Hold conversation",exact:true});
    const resume=page.getByRole("button",{name:"Resume conversation",exact:true});
    const enterHold=async()=>{
      await start.press("Enter");await end.waitFor();
      await hold.press("Enter");
      await status.filter({hasText:"Resume within"}).waitFor();
    };
    await enterHold();
    await page.evaluate(()=>{proof.denied=true;proof.failureType="NotAllowedError";});
    let finishDeniedClose;
    await page.route("**/api/live/close",async route=>{
      await new Promise(resolve=>{finishDeniedClose=resolve;});
      await route.continue();
    },{times:1});
    const failedResumeClose=page.waitForRequest(request=>request.url().endsWith("/api/live/close"));
    await resume.press("Enter");await failedResumeClose;
    assert(await start.isDisabled(),"failed resume must not allow Start before its abandoned host session closes");
    assert.match(await status.textContent(),/Microphone off.*site settings.*start a new conversation/i);
    assert(!String(await status.textContent()).includes("private fixture driver details"));
    const denialDrained=page.waitForResponse(response=>response.url().endsWith("/api/live/close")&&response.ok());
    finishDeniedClose();await denialDrained;
    await page.waitForFunction(()=>!document.getElementById("liveStart").disabled);
    await page.evaluate(()=>{proof.denied=false;});

    await enterHold();
    await page.evaluate(()=>{proof.hold=true;proof.release=null;});
    await resume.press("Enter");await page.waitForFunction(()=>typeof proof.release==="function");
    const oldGranted=await page.evaluate(()=>proof.streams.length);
    const closePendingResume=page.waitForResponse(response=>response.url().endsWith("/api/live/close")&&response.ok());
    await end.press("Enter");await closePendingResume;
    assert(await start.isDisabled(),"End during Resume cannot open another permission prompt");
    assert.match(await status.textContent(),/dismiss the browser microphone prompt/i);
    const startsWhilePrompt=requests.filter(([path])=>path==="/api/live/start").length;
    await start.evaluate(button=>button.click());
    assert.equal(requests.filter(([path])=>path==="/api/live/start").length,startsWhilePrompt);
    await page.evaluate(()=>{proof.hold=false;proof.release();});
    await page.waitForFunction(previous=>proof.streams.length===previous+1&&
      proof.streams.every(stream=>stream.getTracks().every(track=>track.readyState==="ended")),oldGranted);
    await page.waitForFunction(()=>!document.getElementById("liveStart").disabled);
    assert.match(await status.textContent(),/start a new conversation/i);
    await start.press("Enter");await end.waitFor();
    assert.equal(requests.filter(([path])=>path==="/api/live/start").length,startsWhilePrompt+1,"a fresh call needs a separate explicit Start");
    await Promise.all([page.waitForResponse(response=>response.url().endsWith("/api/live/close")&&response.ok()),end.press("Enter")]);
    const beforeHostLoss=await page.evaluate(()=>proof.attempts.length);
    const priorSessionRequests=requests.length;
    for(const failure of [
      route=>route.abort("connectionrefused"),
      route=>route.fulfill({status:502,contentType:"text/html",body:"<h1>private fixture gateway response</h1>"}),
      route=>route.fulfill({status:200,json:{unexpected:"private fixture receipt"}}),
      route=>route.fulfill({status:200,json:{session:"private fixture invalid receipt"}}),
    ]){
      await page.route("**/api/live/start",failure,{times:1});
      await start.press("Enter");
      await page.waitForFunction(()=>!document.getElementById("liveStart").disabled);
      assert.match(await status.textContent(),/Couldn’t reach or verify the local conversation service.*Microphone off.*Check local services.*start again/i);
      assert.doesNotMatch(await status.textContent(),/Failed to fetch|JSON|private fixture/);
      assert(await end.isHidden());
      assert.equal(await page.evaluate(()=>proof.attempts.length),beforeHostLoss);
    }
    assert.deepEqual(requests.slice(priorSessionRequests).map(([path])=>path),Array(4).fill("/api/live/start"),
      "unverified Start responses never auto-retry or start microphone transport");

    await page.route("**/api/live/start",route=>route.fulfill({
      status:400,json:{error:"Choose an installed local Ollama model."},
    }),{times:1});
    await start.press("Enter");
    await status.filter({hasText:"Choose an installed local Ollama model."}).waitFor();
    assert.equal(await page.evaluate(()=>proof.attempts.length),beforeHostLoss);
    await page.waitForFunction(()=>!document.getElementById("liveStart").disabled);

    await start.press("Enter");await end.waitFor();
    assert.equal(await page.evaluate(()=>proof.attempts.length),beforeHostLoss+1,
      "only an explicit retry after a verified service response opens the microphone");
    await Promise.all([page.waitForResponse(response=>response.url().endsWith("/api/live/close")&&response.ok()),end.press("Enter")]);
    assert(await page.evaluate(()=>proof.streams.every(stream=>stream.getTracks().every(track=>track.readyState==="ended"))));
    assert(!requests.some(([,body])=>body.includes("test-original-microphone")||body.includes("test-replacement-microphone")),
      "device IDs remain local to the browser");
    assert(await page.evaluate(()=>![...Object.values(localStorage),...Object.values(sessionStorage)].some(s=>s.includes("test-original-microphone")||s.includes("test-replacement-microphone"))));
    assert.deepEqual(errors,[]);
    console.log("PASS: manual and automatic device changes close the late grant; Start/Resume failures are actionable; old permissions and host closes drain before retry; transport loss or malformed Start never opens the microphone.");
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
