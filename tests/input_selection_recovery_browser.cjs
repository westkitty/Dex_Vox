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
      window.proof={attempts:[],streams:[],release:null};
      media.enumerateDevices=async()=>devices.map((deviceId,i)=>({kind:"audioinput",deviceId,label:"Fixture microphone "+(i+1)}));
      media.getUserMedia=async({audio})=>{
        proof.attempts.push(audio.deviceId?.exact);
        // Delay only the first grant; each result uses Chromium's real synthetic MediaStream.
        if(proof.attempts.length===1)await new Promise(resolve=>{proof.release=resolve;});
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
    assert(!requests.some(([,body])=>body.includes("test-original-microphone")||body.includes("test-replacement-microphone")),
      "device IDs remain local to the browser");
    assert(await page.evaluate(()=>![...Object.values(localStorage),...Object.values(sessionStorage)].some(s=>s.includes("test-original-microphone")||s.includes("test-replacement-microphone"))));
    assert.deepEqual(errors,[]);
    console.log("PASS: changing input while permission is pending closes old capture and backend; restart uses only the new device.");
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
