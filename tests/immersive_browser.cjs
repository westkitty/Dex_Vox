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
      const errors=[],startResponses=[];
      page.on("pageerror",e=>errors.push(e.message));
      page.on("response",r=>{if(r.url().endsWith("/api/live/start"))startResponses.push(r.status());});
      await page.addInitScript(()=>{
        const media=navigator.mediaDevices,original=media.getUserMedia.bind(media);
        window.proof={attempts:0,streams:[],blockWorklet:false,release:null,startBlurred:0,focusTrail:[],activation:[]};
        document.addEventListener("close",e=>{
          if(e.target.id!=="commands"||!proof.holdCommandClose)return;
          proof.holdCommandClose=false;
          e.stopImmediatePropagation();
          proof.releaseCommandClose=()=>e.target.dispatchEvent(new Event("close"));
        },true);
        document.addEventListener("focusin",e=>proof.focusTrail.push(e.target.id||e.target.tagName));
        document.addEventListener("click",e=>proof.activation.push("click:"+e.target.id));
        window.addEventListener("vox:opening",e=>proof.activation.push("opening:"+e.detail));
        // Browser engines do not all blur a focused control at the same point
        // when it is disabled. Exercise the synchronous case on every runner.
        const disabled=Object.getOwnPropertyDescriptor(HTMLButtonElement.prototype,"disabled");
        Object.defineProperty(HTMLButtonElement.prototype,"disabled",{
          ...disabled,
          set(value){
            if(value&&this.id==="liveStart"&&document.activeElement===this){
              proof.startBlurred++;this.blur();
            }
            disabled.set.call(this,value);
          },
        });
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
      const observedState=()=>page.evaluate(()=>({
        active:document.activeElement?.id||document.activeElement?.tagName,
        status:document.querySelector("#liveStatus")?.textContent,streams:proof.streams.length,
        attempts:proof.attempts,activation:proof.activation.slice(-8),trail:proof.focusTrail.slice(-12),
      }));
      const focused=async id=>{
        try{await page.waitForFunction(id=>document.activeElement.id===id,id);}
        catch(error){
          throw Error(`Expected keyboard focus on ${id}: ${JSON.stringify({...await observedState(),startResponses})}`,{cause:error});
        }
      };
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
      await page.evaluate(()=>{proof.holdCommandClose=true;});
      await key("Escape");await focused("exitFocus");
      assert(await exit.isVisible(),"Escape in Commands only dismisses that modal");
      await page.waitForFunction(()=>!document.querySelector("#liveStart").disabled);
      // The dialog close can leave the sequential navigation starting point at
      // a different native landmark on narrow Chromium. Verify reachability,
      // including real Tab presses, without assuming one fixed Tab step.
      const visited=[];
      for(let tab=0;tab<10;tab++){
        await key("Tab");
        visited.push(await page.evaluate(()=>document.activeElement.id||document.activeElement.tagName));
        if(visited.at(-1)==="liveStart")break;
      }
      assert.equal(visited.at(-1),"liveStart","Keyboard could not reach Start: "+visited.join(" → "));
      // The native dialog automatically restored focus; its queued close
      // callback can arrive only after the user has already tabbed forward.
      await page.waitForFunction(()=>typeof proof.releaseCommandClose==="function");
      await page.evaluate(()=>proof.releaseCommandClose());
      assert.equal(await page.evaluate(()=>document.activeElement.id),"liveStart",
        "A late Commands close must not steal the user’s next keyboard stop");
      await key("Enter");
      try{await page.waitForFunction(()=>proof.streams.length===1&&proof.streams[0].getTracks().every(t=>t.readyState==="live"));}
      catch(error){throw Error(`Expected one live microphone track: ${JSON.stringify({...await observedState(),startResponses})}`,{cause:error});}
      assert.deepEqual(startResponses,[200]);
      await page.getByRole("button",{name:"End conversation",exact:true}).waitFor();
      await page.getByRole("button",{name:"Interrupt",exact:true}).waitFor();
      assert(await page.locator("#activeReadout").isVisible());
      assert.equal(await page.locator("#focusMicState").textContent(),"Mic on");
      await focused("liveEnd");
      assert.equal(await page.evaluate(()=>proof.startBlurred),1);
      const clientFocus=await page.evaluate(()=>proof.focusTrail);
      assert(clientFocus.lastIndexOf("liveStatus")>clientFocus.lastIndexOf("liveStart"));
      assert(clientFocus.lastIndexOf("liveEnd")>clientFocus.lastIndexOf("liveStatus"));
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
      if(kind==="desktop"){
        // A person can also move focus deliberately while startup is waiting.
        // The automatic End shortcut must never steal that new focus.
        await page.evaluate(()=>{proof.blockWorklet=false;});
        await enter.press("Enter");
        let releaseStart;
        const allowStart=new Promise(resolve=>{releaseStart=resolve;});
        await page.route("**/api/live/start",async route=>{
          await allowStart;await route.continue();
        },{times:1});
        const startRequest=page.waitForRequest(r=>r.url().endsWith("/api/live/start"));
        await start.press("Enter");
        await startRequest;
        await focused("liveStatus");
        await exit.focus();
        releaseStart();
        await page.getByRole("button",{name:"End conversation",exact:true}).waitFor();
        await focused("exitFocus");
        const closedAgain=page.waitForResponse(r=>r.url().endsWith("/api/live/close")&&r.ok());
        await exit.press("Enter");
        await closedAgain;
        assert(await noLiveTracks());
      }
      assert.deepEqual(errors,[]);
      await page.close();
      console.log(`PASS ${kind}: focus is keyboard-accessible, retains controls, restores navigation, and releases both active and opening Chromium tracks.`);
    }
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
