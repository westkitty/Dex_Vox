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
      const errors=[],posts=[];
      page.on("pageerror",e=>errors.push(e.message));
      page.on("request",request=>{if(request.method()==="POST")posts.push(new URL(request.url()).pathname);});
      await page.addInitScript(()=>{
        const media=navigator.mediaDevices,original=media.getUserMedia.bind(media);
        window.proof={calls:0,readings:0,streams:[]};
        media.getUserMedia=async options=>{
          const attempt=++proof.calls;
          const stream=await original(options);
          proof.streams.push(stream);
          const track=stream.getAudioTracks()[0];
          Object.defineProperty(track,"getSettings",{value:()=>{
            proof.readings++;
            if(attempt>=3)throw TypeError("Browser privacy restrictions");
            const data=attempt===1 ? {echoCancellation:true,noiseSuppression:false}
              :{echoCancellation:false,noiseSuppression:true,autoGainControl:false};
            return {...data,deviceId:"fixture-private-device-id",groupId:"fixture-private-group-id"};
          }});
          return stream;
        };
      });
      await page.goto(process.env.DEX_TEST_URL);
      await page.locator("#talkView").waitFor();
      await page.locator("#liveSettings > summary").press("Enter");
      const details=page.locator("#echoDiagnostics");
      const evidence=details.locator("#echoEvidence"),results=details.locator("#echoSettings");
      const state=async values=>{
        for(const [id,value] of Object.entries(values)){
          await details.locator("#"+id).filter({hasText:new RegExp("^"+value+"$")}).waitFor();
        }
      };
      await details.locator("summary").press("Enter");
      await evidence.filter({hasText:"Not checked"}).waitFor();
      assert(await results.isHidden());
      assert.equal(await page.evaluate(()=>proof.calls),0);
      await page.locator("#liveHeadphones").check();
      await details.locator("#echoHeadphones").filter({hasText:"Headphone mode is on."}).waitFor();
      await page.locator("#liveHeadphones").uncheck();
      await details.locator("#echoHeadphones").filter({hasText:"doesn’t detect connected headphones"}).waitFor();
      assert.equal(await page.evaluate(()=>proof.calls),0);
      await page.getByRole("button",{name:"Check microphone",exact:true}).press("Enter");
      await evidence.filter({hasText:"settings from the microphone check"}).waitFor();
      await state({echoSetting:"On",noiseSetting:"Off",gainSetting:"Unknown"});
      await page.locator("#inputCheckStatus").filter({hasText:"Microphone off."}).waitFor();
      assert.deepEqual(await page.evaluate(()=>[proof.calls,proof.readings]),[1,1]);
      assert(await page.evaluate(()=>proof.streams[0].getTracks().every(t=>t.readyState==="ended")));
      assert(await results.isVisible(),"completed mic check keeps only the transient settings");
      assert.deepEqual(posts.filter(path=>path.startsWith("/api/live/")),[]);
      const content=await details.textContent();
      assert(!content.includes("fixture-private-device-id")&&!content.includes("fixture-private-group-id"));
      assert.match(content,/don’t measure how much echo/);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
      if(process.env.EVIDENCE_DIR)await details.screenshot({path:`${process.env.EVIDENCE_DIR}/echo-check-${kind}.png`});

      await page.locator("#liveMicDevice").dispatchEvent("change");
      await evidence.filter({hasText:"Not checked"}).waitFor();
      assert(await results.isHidden());
      assert.equal(await page.evaluate(()=>proof.calls),1);

      if(kind==="desktop"){
        await page.getByRole("button",{name:"Start conversation",exact:true}).press("Enter");
        await evidence.filter({hasText:"current conversation"}).waitFor();
        await state({echoSetting:"Off",noiseSetting:"On",gainSetting:"Off"});
        await page.getByRole("button",{name:"Hold conversation",exact:true}).press("Enter");
        await evidence.filter({hasText:"Not checked"}).waitFor();
        assert(await results.isHidden());
        const resume=page.getByRole("button",{name:"Resume microphone",exact:true});
        await page.getByText("On hold. Microphone off. Resume within 90 seconds.",{exact:true}).waitFor();
        await resume.press("Enter");
        await evidence.filter({hasText:"current conversation"}).waitFor();
        await state({echoSetting:"Unknown",noiseSetting:"Unknown",gainSetting:"Unknown"});
        assert.deepEqual(await page.evaluate(()=>[proof.calls,proof.readings]),[3,3]);
        await page.getByRole("button",{name:"Recording Desk",exact:true}).press("Enter");
        assert(await page.evaluate(()=>proof.streams.every(s=>s.getTracks().every(t=>t.readyState==="ended"))));
        await page.getByRole("button",{name:"Live Talk",exact:true}).press("Enter");
        await evidence.filter({hasText:"Not checked"}).waitFor();
        assert(await results.isHidden());
      }
      assert.deepEqual(errors,[]);
      await page.close();
      console.log(`PASS ${kind}: explicit capture only, actual track settings, missing/false distinguished, no private IDs or acoustic claims, evidence clears and tracks stop.`);
    }
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
