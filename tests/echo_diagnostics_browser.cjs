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
        window.proof={calls:0,readings:0,streams:[],micAvailable:true,extraOutput:false,holdGrant:false,readerOverride:null};
        media.enumerateDevices=async()=>[
          ...(proof.micAvailable?[{kind:"audioinput",deviceId:"fixture-mic",label:"Fixture microphone"}]:[]),
          ...(proof.extraOutput?[{kind:"audiooutput",deviceId:"fixture-unused-output",label:"Unused speaker"}]:[]),
        ];
        media.getUserMedia=async options=>{
          const attempt=++proof.calls;
          // Record the explicit logical route but use only Chromium’s simulated source.
          const stream=await original({audio:{...options.audio,deviceId:undefined}});
          proof.streams.push(stream);
          const track=stream.getAudioTracks()[0];
          Object.defineProperty(track,"getSettings",{value:()=>{
            proof.readings++;
            if(attempt>=3)throw TypeError("Browser privacy restrictions");
            const data=proof.readerOverride??(attempt===1 ? {echoCancellation:true,noiseSuppression:false}
              :{echoCancellation:false,noiseSuppression:true,autoGainControl:false});
            return {...data,deviceId:"fixture-private-device-id",groupId:"fixture-private-group-id"};
          }});
          if(proof.holdGrant)await new Promise(resolve=>{proof.releaseGrant=resolve;});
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
          await details.locator("#"+id).filter({hasText:new RegExp("^"+value+"$")}).waitFor({state:"attached"});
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
      await page.evaluate(()=>{
        proof.extraOutput=true;
        navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
      });
      await page.locator("#liveOutputDevice option[value=fixture-unused-output]").waitFor({state:"attached"});
      await evidence.filter({hasText:"settings from the microphone check"}).waitFor();
      await state({echoSetting:"On",noiseSetting:"Off",gainSetting:"Unknown"});
      await page.locator("#inputCheckStatus").filter({hasText:"Microphone off."}).waitFor();
      assert.deepEqual(await page.evaluate(()=>[proof.calls,proof.readings]),[1,2]);
      assert(await page.evaluate(()=>proof.streams[0].getTracks().every(t=>t.readyState==="ended")));
      assert(await results.isVisible(),"completed mic check keeps only the transient settings");
      assert.deepEqual(posts.filter(path=>path.startsWith("/api/live/")),[]);
      const content=await details.textContent();
      assert(!content.includes("fixture-private-device-id")&&!content.includes("fixture-private-group-id"));
      assert.match(content,/don’t measure how much echo/);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
      if(process.env.EVIDENCE_DIR)await details.screenshot({path:`${process.env.EVIDENCE_DIR}/echo-check-${kind}.png`});

      await page.evaluate(()=>{
        proof.extraOutput=false;
        navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
      });
      await page.locator("#liveOutputDevice option[value=fixture-unused-output]").waitFor({state:"detached"});
      await evidence.filter({hasText:"Not checked"}).waitFor();
      assert(await results.isHidden());
      assert.deepEqual(await page.evaluate(()=>[proof.calls,proof.readings]),[1,2]);

      if(kind==="desktop"){
        await page.locator("#liveMicDevice").selectOption("fixture-mic");
        await page.getByRole("button",{name:"Start conversation",exact:true}).press("Enter");
        await evidence.filter({hasText:"current conversation"}).waitFor({state:"attached"});
        await state({echoSetting:"Off",noiseSetting:"On",gainSetting:"Off"});
        await page.evaluate(()=>{
          proof.extraOutput=true;
          proof.readerOverride={echoCancellation:"remote-only",noiseSuppression:true,autoGainControl:false};
          navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
        });
        await page.locator("#liveOutputDevice option[value=fixture-unused-output]").waitFor({state:"attached"});
        await evidence.filter({hasText:"current conversation"}).waitFor({state:"attached"});
        await state({echoSetting:"On \\(remote audio only\\)",noiseSetting:"On",gainSetting:"Off"});
        assert.deepEqual(await page.evaluate(()=>[proof.calls,proof.readings]),[2,4]);
        assert.doesNotMatch(await details.textContent(),/fixture-private-/);
        assert.equal(await page.evaluate(()=>proof.streams[1].getAudioTracks()[0].readyState),"live");
        await page.getByRole("button",{name:"Hold conversation",exact:true}).press("Enter");
        await evidence.filter({hasText:"Not checked"}).waitFor({state:"attached"});
        assert.equal(await results.getAttribute("hidden"),"");
        const resume=page.getByRole("button",{name:"Resume conversation",exact:true});
        await page.getByText("On hold. Microphone off. Resume within 90 seconds.",{exact:true}).waitFor();
        await resume.press("Enter");
        await evidence.filter({hasText:"current conversation"}).waitFor({state:"attached"});
        await state({echoSetting:"Unknown",noiseSetting:"Unknown",gainSetting:"Unknown"});
        assert.deepEqual(await page.evaluate(()=>[proof.calls,proof.readings]),[3,5]);

        // Removing the selected mic revokes the foreground capture and must
        // not paint privacy-restricted values, another track, or a default route.
        await page.evaluate(()=>{
          proof.micAvailable=false;
          navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
        });
        await page.getByText("Microphone disconnected. Choose a device and start again.",{exact:true}).waitFor();
        await evidence.filter({hasText:"Not checked"}).waitFor({state:"attached"});
        assert.equal(await results.getAttribute("hidden"),"");
        assert.deepEqual(await page.evaluate(()=>[proof.calls,proof.readings]),[3,5]);

        // A grant returning after automatic route removal is discarded before
        // any settings read or display. Device changes do not request another mic.
        await page.evaluate(()=>{
          proof.micAvailable=true;
          proof.holdGrant=true;
          navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
        });
        await page.locator("#liveMicDevice").selectOption("fixture-mic");
        await page.getByRole("button",{name:"Start conversation",exact:true}).press("Enter");
        await page.waitForFunction(()=>!!proof.releaseGrant);
        await page.evaluate(()=>{
          proof.micAvailable=false;
          navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
        });
        await page.getByText(/Dismiss any open microphone prompt/).waitFor();
        await evidence.filter({hasText:"Not checked"}).waitFor();
        await page.evaluate(()=>proof.releaseGrant());
        await page.waitForFunction(()=>proof.streams.at(-1).getTracks().every(t=>t.readyState==="ended"));
        await page.getByText("Audio selection changed. Start again to use it.",{exact:true}).waitFor();
        assert(await results.isHidden());
        assert.deepEqual(await page.evaluate(()=>[proof.calls,proof.readings]),[4,5]);

        await page.getByRole("button",{name:"Recording Desk",exact:true}).press("Enter");
        assert(await page.evaluate(()=>proof.streams.every(s=>s.getTracks().every(t=>t.readyState==="ended"))));
        await page.getByRole("button",{name:"Live Talk",exact:true}).press("Enter");
        await evidence.filter({hasText:"Not checked"}).waitFor({state:"attached"});
        assert.equal(await results.getAttribute("hidden"),"");
      }
      assert.deepEqual(errors,[]);
      await page.close();
      console.log(`PASS ${kind}: explicit capture only, actual track settings, idle device changes hide stale values, no private IDs or acoustic claims.`);
      if(kind==="desktop")console.log("PASS foreground: unaffected live route rechecked; Hold, selected device removal and late grant clear reports and close revoked tracks.");
    }
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
