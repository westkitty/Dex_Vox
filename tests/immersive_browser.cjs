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
      const page=await browser.newPage({viewport:{width,height:844},reducedMotion:"reduce"});
      page.setDefaultTimeout(8000);
      const errors=[];page.on("pageerror",e=>errors.push(e.message));
      await page.addInitScript(()=>{
        const media=navigator.mediaDevices,original=media.getUserMedia.bind(media);
        window.proof={attempts:0,streams:[],blockWorklet:false,release:null};
        media.getUserMedia=async constraints=>{
          proof.attempts++;
          const stream=await original(constraints);proof.streams.push(stream);return stream;
        };
        const worklet=window.Worklet.prototype.addModule;
        window.Worklet.prototype.addModule=function(...args){
          if(proof.blockWorklet)return new Promise(resolve=>{proof.release=resolve;});
          return worklet.apply(this,args);
        };
      });
      await page.goto(process.env.DEX_TEST_URL);
      const enter=page.getByRole("button",{name:"Focus mode",exact:true});
      const exit=page.getByRole("button",{name:"Exit focus mode",exact:true});
      const start=page.getByRole("button",{name:"Start conversation",exact:true});
      const key=name=>page.keyboard.press(name);
      const noLiveTracks=()=>page.evaluate(()=>proof.streams.every(s=>s.getTracks().every(t=>t.readyState==="ended")));
      const focused=id=>page.waitForFunction(id=>document.activeElement.id===id,id);
      await enter.waitFor();
      await key("Tab");await key("Enter");await focused("liveHeading");
      await key("Tab");await focused("enterFocus");await key("Enter");await focused("exitFocus");
      assert.equal(await page.evaluate(()=>proof.attempts),0);
      assert(await page.locator("header.mast").isHidden()&&await page.locator("#characterPicker").isHidden());
      assert(await page.getByRole("region",{name:"Conversation controls",exact:true}).isVisible());
      const stationary=await page.locator("#exitFocus").evaluate(e=>getComputedStyle(e).transitionDuration);
      assert.equal(stationary,"0s");
      await key("Control+k");
      await page.locator("#commands").waitFor();
      await key("Escape");await focused("exitFocus");
      assert(await exit.isVisible(),"Escape in Commands only dismisses that modal");
      await page.waitForFunction(()=>!document.querySelector("#liveStart").disabled);
      await key("Tab");await focused("liveStart");await key("Enter");
      await page.waitForFunction(()=>proof.streams.length===1&&proof.streams[0].getTracks().every(t=>t.readyState==="live"));
      await page.getByRole("button",{name:"End conversation",exact:true}).waitFor();
      await page.getByRole("button",{name:"Interrupt",exact:true}).waitFor();
      assert(await page.locator("#activeReadout").isVisible());
      assert.equal(await page.locator("#focusMicState").textContent(),"Mic on");
      await focused("liveEnd");
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
      if(process.env.EVIDENCE_DIR)await page.screenshot({path:`${process.env.EVIDENCE_DIR}/focus-${kind}.png`});
      await page.waitForFunction(()=>!document.querySelector("#liveInterrupt").disabled);
      await page.getByRole("button",{name:"Interrupt",exact:true}).press("Enter");
      await page.getByText("Interrupted. Listening…",{exact:true}).waitFor();
      assert.equal(await noLiveTracks(),false,"interrupt keeps the current conversation open");
      const closed=page.waitForResponse(r=>r.url().endsWith("/api/live/close")&&r.ok());
      await exit.focus();await key("Escape");await focused("enterFocus");
      assert(await noLiveTracks(),"leaving focus cuts live track immediately");
      await closed;
      await page.getByText("Focus mode ended. Microphone off.",{exact:true}).waitFor();
      assert(await page.locator("#characterPicker").isVisible()&&await page.locator("header.mast").isVisible());
      assert.equal(await page.evaluate(()=>proof.attempts),1);

      // Exit after permission gave back a live stream but before the worklet
      // completed. Releasing that delayed completion must not revive capture.
      await enter.press("Enter");
      await page.evaluate(()=>{proof.blockWorklet=true;});
      await start.press("Enter");
      await page.waitForFunction(()=>typeof proof.release==="function"&&proof.streams.length===2);
      assert.equal(await noLiveTracks(),false);
      const cancelled=page.waitForResponse(r=>r.url().endsWith("/api/live/close")&&r.ok());
      await exit.press("Enter");
      assert(await noLiveTracks(),"leaving focus cuts a not-yet-attached track immediately");
      await page.evaluate(()=>proof.release());
      await cancelled;
      await page.waitForFunction(()=>!document.querySelector("#liveStart").disabled);
      assert.equal(await page.evaluate(()=>proof.attempts),2);
      assert(await page.locator("#activeReadout").isHidden());
      assert.deepEqual(errors,[]);
      await page.close();
      console.log(`PASS ${kind}: focus is keyboard-accessible, retains controls, restores navigation, and releases both active and opening Chromium tracks.`);
    }
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
