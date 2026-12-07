const {chromium}=require("playwright"),assert=require("node:assert/strict");
(async()=>{
 const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
 const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM||"/usr/bin/chromium",
  args:[...(h?.args??[]),"--no-sandbox","--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream",
  "--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE,"--autoplay-policy=no-user-gesture-required"]});
 try{
 const p=await b.newPage({viewport:{width:1280,height:880}});
 const issues=[];p.on("pageerror",e=>issues.push(e.message));
 const captures=process.env.CAPTURE_DIR;
 await p.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4315");
 await p.locator("#talkView").waitFor({state:"visible"});
 assert.equal(await p.locator("#talkSpeaker").inputValue(),"dexgpt");
 assert.match(await p.locator("#liveVoiceSource").textContent(),/North American audition/);
 await p.evaluate(()=>document.fonts.ready);
 assert.equal(await p.locator("#listenDock").isHidden(),true);
 if(captures)await p.screenshot({path:captures+"/Dex-Vox-Live-desktop.png"});
 await p.setViewportSize({width:390,height:844});
 if(captures)await p.screenshot({path:captures+"/Dex-Vox-Live-phone.png"});
 assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
 if(process.env.DEX_LONG_REPLY){
   let micTurns=0;
   p.on("request",r=>{if(r.url().endsWith("/api/live/utterance"))micTurns++;});
   await p.locator("#liveHeadphones").check();
   const barge=p.waitForResponse(r=>r.url().endsWith("/api/live/interrupt")&&r.ok(),{timeout:26000});
   await p.getByRole("button",{name:"Start conversation"}).click();
   await p.locator("#liveStatus").filter({hasText:"is speaking"}).waitFor({timeout:14000});
   await barge;
   for(let i=0;i<40&&micTurns<2;i++)await p.waitForTimeout(150);
   assert(micTurns>=2,"speaking back started a new automatic turn");
   await p.getByRole("button",{name:"End conversation"}).click();
   assert.deepEqual(issues,[]);
   console.log("PASS: simulated headphone speech barged in and started a new microphone turn.");
   return;
 }
 let heard;
 const ack=p.waitForResponse(r=>r.url().endsWith("/api/live/heard")&&r.ok(),{timeout:25000}).then(r=>r.json()).then(v=>heard=v.heard);
 await p.getByRole("button",{name:"Start conversation"}).click();
 await p.locator("#liveStatus").filter({hasText:"is speaking"}).waitFor({timeout:14000});
 await ack;
 assert(heard,"playback completion reached the server");
 await p.locator("#liveStatus").filter({hasText:"is speaking"}).waitFor({timeout:16000});
 await p.getByRole("button",{name:"Interrupt",exact:true}).click();
 await p.getByText("Interrupted. Listening…",{exact:true}).waitFor({timeout:4000});
 await p.getByRole("button",{name:"End conversation"}).click();
 await p.getByText("Conversation ended. Mic off.",{exact:true}).waitFor();
 await p.getByRole("button",{name:"Voice Shelf"}).click();
 await p.locator("#savedVoice option").first().waitFor({state:"attached"});
 if(captures)await p.screenshot({path:captures+"/Dex-Vox-Shelf-phone.png"});
 await p.getByRole("button",{name:"Recording Desk"}).click();
 if(captures)await p.screenshot({path:captures+"/Dex-Vox-Desk-phone.png"});
 assert.deepEqual(issues,[]);
 console.log("PASS: real Chromium MediaStream + AudioWorklet using synthetic speech; automatic turns; playback ACK; interrupt; end; 390px fit.");
 }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
