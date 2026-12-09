"use strict";
const {chromium}=require("playwright"),assert=require("node:assert/strict"),path=require("node:path");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
function bounded(promise,message){
  let timeout;
  return Promise.race([promise,new Promise((_,reject)=>{timeout=setTimeout(()=>reject(Error(message)),10000);})])
    .finally(()=>clearTimeout(timeout));
}

(async()=>{
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    for(const [name,width] of [["desktop",1250],["narrow",390]]){
      const page=await browser.newPage({viewport:{width,height:850},reducedMotion:"reduce"});
      page.setDefaultTimeout(10000);
      const errors=[],calls=[];
      page.on("pageerror",error=>errors.push(error.message));
      await page.addInitScript(()=>{
        window.micAttempts=0;
        navigator.mediaDevices.getUserMedia=()=>{window.micAttempts++;throw Error("Director requested microphone");};
      });
      // Isolated browser lane: exercise rendered app/DOM with a deterministic
      // service contract. Production routing and inference have separate tests.
      await page.route("**/director.js",route=>route.fulfill({
        contentType:"text/javascript",path:path.join(__dirname,"../cast_desk/director.js"),
      }));
      let stage="ready",completed=0,round="fixture-round",limit=2,order=[],result=null,attempts=0,pollRelease,pollHeld,cancelGate;
      const names={mabel:"Mabel",codec:"Codec",projector:"Projector Narrator"};
      await page.route("**/api/director/*",async route=>{
        const action=new URL(route.request().url()).pathname.split("/").at(-1),args=route.request().postDataJSON();
        calls.push([action,args]);
        if(action==="start"){
          order=args.speakers;limit=args.limit;stage="ready";completed=0;result=null;attempts=0;
        }else{
          assert.equal(args.round,round);
          if(action==="turn"){assert.equal(args.speaker,order[completed%order.length]);stage="thinking";attempts++;}
          if(action==="pause")stage="paused";
          if(action==="resume")stage="ready";
          if(action==="cancel"){stage="cancelled";if(cancelGate)await cancelGate;}
          if(action==="poll"&&stage==="thinking"){
            if(attempts===1){
              await new Promise(resolve=>{pollRelease=resolve;pollHeld?.();});
              if(stage==="paused")return route.abort().catch(()=>{});
            }else{
              result={index:++completed,speaker:order[(completed-1)%order.length],text:`Fixture reply ${completed}.`};
              stage=completed>=limit?"complete":"ready";
            }
          }
        }
        const response={schema:1,round,state:stage,busy:stage==="thinking",text_only:true,no_history:true,
          speakers:order.map(id=>({id,name:names[id]})),limit,completed,
          next_speaker:completed>=limit?null:order[completed%order.length],result,error:null};
        await route.fulfill({json:response});
      });
      await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4316/");
      await page.locator("#talkView").waitFor();
      const summary=page.locator("#directorMode > summary"),setup=page.locator("#directorStart"),status=page.locator("#directorStatus");
      const startText=page.locator("#openLiveText"),send=page.locator("#directorSend"),prompt=page.locator("#directorPrompt");
      await summary.press("Enter");
      await startText.press("Enter");
      await page.getByText("Text only. Microphone and voice playback are off.",{exact:true}).waitFor();
      assert(await summary.isHidden(),"the active call only shows its own tools");
      assert(await setup.isDisabled(),"Director cannot start while a text chat is active");
      assert.deepEqual(calls,[]);
      let releaseTextClose;
      const holdTextClose=new Promise(resolve=>{releaseTextClose=resolve;});
      await page.route("**/api/live/close",async route=>{await holdTextClose;await route.continue();},{times:1});
      const textClose=page.waitForRequest(request=>request.url().endsWith("/api/live/close"));
      await page.getByRole("button",{name:"End text conversation",exact:true}).press("Enter");
      await textClose;
      assert(await setup.isDisabled(),"Director remains locked until the host actually closes the text chat");
      assert.deepEqual(calls,[]);
      const textClosed=page.waitForResponse(response=>response.url().endsWith("/api/live/close")&&response.ok());
      releaseTextClose();
      await textClosed;
      await page.waitForFunction(()=>!document.getElementById("directorStart").disabled);
      assert(await page.locator("#directorMode").evaluate(panel=>panel.open),"Director becomes ready without toggling it");
      await page.locator("#directorFirst").selectOption("mabel");
      await page.locator("#directorSecond").selectOption("mabel");
      await setup.press("Enter");
      await status.filter({hasText:"different characters"}).waitFor();
      assert.deepEqual(calls,[]);
      await page.locator("#directorSecond").selectOption("codec");
      await page.locator("#directorLimit").fill("2");
      await setup.press("Enter");
      await page.waitForFunction(()=>document.activeElement?.id==="directorPrompt");
      assert.equal(calls[0][0],"start");
      assert.deepEqual(calls[0][1],{speakers:["mabel","codec"],limit:2});
      assert.equal(calls.length,1,"setup configures only, never generates a reply");
      await prompt.fill("First deliberate cue.");
      const sawBlockedPoll=new Promise(resolve=>{pollHeld=resolve;});
      await send.press("Enter");
      await status.filter({hasText:"preparing one text reply"}).waitFor();
      await bounded(sawBlockedPoll,"Text turn did not remain pending long enough to pause");
      await page.locator("#directorPause").press("Enter");
      await status.filter({hasText:"Resume does not send a turn."}).waitFor();
      pollRelease();
      await page.locator("#directorPause").press("Enter");
      await status.filter({hasText:"Cue Mabel"}).waitFor();
      assert.equal(calls.filter(([action])=>action==="turn").length,1,"resume did not send");
      await prompt.fill("Second deliberate cue.");
      await send.press("Enter");
      await page.waitForFunction(()=>document.getElementById("directorEdit").value==="Fixture reply 1.");
      await page.locator("#directorEdit").fill("Reviewed Mabel reply.");
      await page.locator("#directorReuse").press("Enter");
      assert.equal(await prompt.inputValue(),"Reviewed Mabel reply.");
      assert.equal(calls.filter(([action])=>action==="turn").length,2,"reusing text never sends it");
      if(process.env.EVIDENCE_DIR)await page.locator("#directorMode").screenshot({path:`${process.env.EVIDENCE_DIR}/director-${name}.png`});
      await send.press("Enter");
      await status.filter({hasText:"Turn limit reached"}).waitFor();
      assert.deepEqual(calls.filter(([action])=>action==="turn").map(([,args])=>[args.speaker,args.text]),
        [["mabel","First deliberate cue."],["mabel","Second deliberate cue."],["codec","Reviewed Mabel reply."]]);
      assert(await send.isHidden());
      await page.locator("#directorDiscard").press("Enter");
      assert(await page.locator("#directorReply").isHidden());
      let releaseCancel;
      cancelGate=new Promise(resolve=>{releaseCancel=resolve;});
      const cancellation=page.waitForRequest(r=>r.url().endsWith("/api/director/cancel"));
      await page.locator("#directorEnd").press("Enter");
      await cancellation;
      assert.equal(await page.locator("#directorEdit").inputValue(),"");
      await page.waitForFunction(()=>document.activeElement===document.querySelector("#directorMode summary"));
      assert(await setup.isDisabled(),"New rounds are locked until the host acknowledges cancellation");
      releaseCancel();cancelGate=null;
      await page.waitForFunction(()=>!document.getElementById("directorStart").disabled);
      if(name==="desktop"){
        await page.locator("#directorFirst").selectOption("codec");
        await page.locator("#directorSecond").selectOption("mabel");
        await setup.press("Enter");
        await prompt.waitFor();
        await prompt.fill("Unsent Director draft.");
        const away=page.waitForRequest(r=>r.url().endsWith("/api/director/cancel"));
        await page.locator("#sceneTab").press("Enter");
        await away;
        assert.equal(await prompt.inputValue(),"");
        assert(await page.locator("#directorRound").isHidden());
      }
      assert.equal(await page.evaluate(()=>window.micAttempts),0);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
      assert.deepEqual(errors,[]);
      await page.close();
      console.log(`PASS ${name}: explicit local-only turns, pause/resume without replay, edit/reuse without sending, bounded cap, clear and no microphone.`);
    }
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
