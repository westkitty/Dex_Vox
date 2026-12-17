const {chromium}=require("playwright"),assert=require("node:assert/strict");
(async()=>{
 const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
 const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM||"/usr/bin/chromium",
  args:[...(h?.args??[]),"--no-sandbox","--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream",
  "--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE,"--autoplay-policy=no-user-gesture-required"]});
 try{
 const p=await b.newPage({viewport:{width:1280,height:880}});
 const issues=[];p.on("pageerror",e=>issues.push(e.message));
 await p.addInitScript(() => {
   window.proof = {streams:[],receipts:[],scheduled:[],phases:[]};
   addEventListener("DOMContentLoaded",()=>{
     const status=document.getElementById("liveStatus"), chamber=status.closest(".channel");
     const row=()=>proof.phases.push({message:status.textContent, phase:status.dataset.phase, art:chamber.dataset.phase,
       mic:document.getElementById("focusMicState").textContent});
     new MutationObserver(row).observe(status,{attributes:true,attributeFilter:["data-phase"],childList:true,subtree:true});
     row();
   });
   const ids=new WeakMap();let serial=0;
   const start=AudioBufferSourceNode.prototype.start;
   AudioBufferSourceNode.prototype.start=function(...args){
     if(this.buffer){
       if(!ids.has(this.buffer))ids.set(this.buffer,++serial);
       proof.scheduled.push(ids.get(this.buffer));
     }
     return start.apply(this,args);
   };
   const media = navigator.mediaDevices;
   const original = media.getUserMedia.bind(media);
   media.getUserMedia = async options => {
     const stream = await original(options);
     proof.streams.push(stream);
     return stream;
   };
   window.addEventListener("vox:receipt", e => proof.receipts.push(e.detail));
 });
 const phases=async (...names)=>{
   const states=await p.evaluate(()=>proof.phases);
   assert(states.length>0);
   for(const state of states){
     assert.equal(state.phase,state.art,"chamber and accessible status must describe the same phase");
     if(["On hold","Mic off"].includes(state.phase))assert.equal(state.mic,"Mic off");
     assert(state.message.trim().length>0,"status cannot be presented only by animation");
   }
   const observed=states.map(state=>state.phase);
   for(const name of names)assert(observed.includes(name),"Missing phase "+name+": "+observed.join(", "));
 };
 const captures=process.env.CAPTURE_DIR;
 await p.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4315");
 await p.locator("#talkView").waitFor({state:"visible"});
 assert.equal(await p.locator("#talkView").getAttribute("data-character"),"dexgpt");
 assert.match(await p.locator("#liveVoiceSource").textContent(),/not approved|no approved|stand-in/i);
 await p.evaluate(()=>document.fonts.ready);
 assert.equal(await p.locator("#listenDock").isHidden(),true);
 if(captures)await p.screenshot({path:captures+"/Dex-Vox-Live-desktop.png"});
 await p.setViewportSize({width:390,height:844});
 if(captures)await p.screenshot({path:captures+"/Dex-Vox-Live-phone.png"});
 assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
 await p.locator("#liveSettings > summary").click();
 assert.equal(await p.locator("#liveTurnEnd").inputValue(),"560");
 await p.getByLabel("Wait after speaking").selectOption("300");
 assert.equal(await p.getByLabel("Wait after speaking").inputValue(),"300");
 assert.equal(await p.getByRole("combobox",{name:"Microphone",exact:true}).inputValue(),"");
 await p.locator("#liveSettings > summary").click();
 if(process.env.DEX_CHAMBER_TRANSCRIPT){
   const ack=p.waitForResponse(r=>r.url().endsWith("/api/live/heard")&&r.ok(),{timeout:22000});
   await p.getByRole("heading",{name:"Quick Settings"}).waitFor();
   await p.getByRole("button",{name:"Start conversation"}).click();
   await p.locator("#liveStatus").filter({hasText:"is speaking"}).waitFor({timeout:14000});
   assert(await p.getByRole("heading",{name:"Quick Settings"}).isHidden());
   assert(await p.locator("#liveWaveform").isVisible());
   assert(await p.locator("#callTranscript").isVisible());
   await p.waitForFunction(()=>document.getElementById("liveWaveformLine").getAttribute("points").split(" ").length>2);
   await p.getByRole("button",{name:"Mute microphone",exact:true}).click();
   assert(await p.getByRole("button",{name:"Unmute microphone",exact:true}).isVisible());
   assert(await p.evaluate(()=>proof.streams[0].getAudioTracks().every(t=>!t.enabled&&t.readyState==="live")));
   assert.equal(await p.locator("#liveStatus").getAttribute("data-phase"),"Speaking","mute leaves playback running");
   const captured=await (await ack).json();
   assert(captured.heard&&captured.dialogue.input&&captured.dialogue.reply);
   const rows=p.locator("#callTranscriptEntries li");
   await rows.nth(1).waitFor();
   assert.deepEqual(await rows.locator("strong").allTextContents(),["You","DexGPT"]);
   assert.deepEqual(await rows.locator("p").allTextContents(),[captured.dialogue.input,captured.dialogue.reply]);
   assert(await p.evaluate(()=>proof.streams[0].getAudioTracks().every(t=>!t.enabled)));
   await p.getByRole("button",{name:"Unmute microphone",exact:true}).click();
   assert(await p.evaluate(()=>proof.streams[0].getAudioTracks().every(t=>t.enabled)));
   await p.getByRole("button",{name:"End conversation"}).click();
   assert(await p.locator("#callTranscript").isHidden());
   assert.equal(await rows.count(),0,"End clears the visible dialogue");
   assert(await p.getByRole("heading",{name:"Quick Settings"}).isVisible());
   assert(await p.evaluate(()=>proof.streams[0].getAudioTracks().every(t=>t.readyState==="ended")));
   assert.deepEqual(issues,[]);
   console.log("PASS: pre-call settings/active transcript, measured waveform, mute leaves exact playback alive, End clears session.");
   return;
 }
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
 if(process.env.DEX_RECOVERY_TEST) {
   let inject = false, aborted = false, staleGeneration, recoveredGeneration;
   await p.route("**/api/live/poll", async route => {
     if (inject && !aborted) { aborted = true; await route.abort("internetdisconnected"); return; }
     const response = await route.fetch();
     const payload = await response.json();
     if (!aborted && payload.events?.some(e => e.type === "audio")) {
       staleGeneration = payload.turn;
       inject = true;
     }
     await route.fulfill({response});
   });
   p.on("response", async response => {
     if (response.ok() && response.url().endsWith("/api/live/interrupt")) recoveredGeneration = (await response.json()).turn;
   });
   await p.getByRole("button",{name:"Start conversation"}).click();
   await p.getByText("Connection restored. Speak again when ready.",{exact:true}).waitFor({timeout:14000});
   assert(aborted);
   for(let i=0;i<10&&!recoveredGeneration;i++)await p.waitForTimeout(50);
   assert(recoveredGeneration>staleGeneration,"reconnect invalidated the original reply");
   const nextAck=await p.waitForResponse(r=>r.ok()&&r.url().endsWith("/api/live/heard"),{timeout:20000});
   assert(nextAck.request().postDataJSON().turn>recoveredGeneration,"played reply must belong to fresh microphone input");
   await p.getByRole("button",{name:"End conversation"}).click();
   assert.deepEqual(issues,[]);
   console.log("PASS: connection loss invalidated an in-flight reply; fresh speech played without replay.");
   return;
 }
 if(process.env.DEX_SPEECH_REVIEW_TEST){
   await p.locator("#liveSettings > summary").click();
   await p.getByLabel("Review what was heard before sending").check();
   await p.locator("#liveSettings > summary").click();
   await p.getByRole("button",{name:"Start conversation"}).click();
   const draft=p.locator("#speechReviewText");
   await draft.waitFor({timeout:14000});
   assert.match(await draft.inputValue(),/synthetic microphone passage/);
   assert(await draft.evaluate(e=>document.activeElement===e));
   assert(await p.evaluate(()=>proof.streams[0].getAudioTracks().every(t=>!t.enabled)));
   assert.deepEqual(await p.evaluate(()=>proof.scheduled),[]);
   await p.getByRole("button",{name:"Discard and listen again"}).click();
   await p.getByText("Draft discarded. Listening…",{exact:true}).waitFor();
   assert(await draft.isHidden());
   assert.equal(await draft.inputValue(),"");
   await draft.waitFor({timeout:20000});
   await draft.fill("Corrected test phrase.");
   const heard=p.waitForResponse(r=>r.ok()&&r.url().endsWith("/api/live/heard"),{timeout:20000});
   await p.getByRole("button",{name:"Send corrected message"}).click();
   assert((await (await heard).json()).heard);
   assert(await draft.isHidden());
   assert.equal(await draft.inputValue(),"");
   assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   await p.getByRole("button",{name:"End conversation"}).click();
   assert(await p.evaluate(()=>proof.streams.every(s=>s.getTracks().every(t=>t.readyState==="ended"))));
   assert.deepEqual(issues,[]);
   await phases("Mic off","Connecting","Listening","Transcribing","Review","Thinking","Speaking");
   console.log("PASS: speech review pauses new input, discard never replies, corrected text alone reaches the model.");
   return;
 }
 if(process.env.DEX_HOLD_TEST){
   await p.getByRole("button",{name:"Start conversation"}).click();
   await p.getByText("Listening…",{exact:true}).waitFor();
   const hold=p.getByRole("button",{name:"Hold conversation"});
   const resume=p.getByRole("button",{name:"Resume conversation"});
   const firstToken=(await p.waitForFunction(()=>proof.streams.length===1));
   await firstToken.dispose();
   await hold.click();
   await p.getByText(/On hold. Microphone off. Resume within/).waitFor();
   assert(await p.evaluate(()=>proof.streams[0].getTracks().every(t=>t.readyState==="ended")));
   assert.equal(await p.evaluate(()=>proof.streams.length),1);
   assert.equal(await resume.evaluate(e=>document.activeElement===e),true);
   assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   await p.waitForTimeout(500);
   assert.equal(await p.evaluate(()=>proof.streams.length),1);
   await resume.click();
   await p.getByText("Resumed. Listening…",{exact:true}).waitFor();
   assert(await p.evaluate(()=>proof.streams.length===2&&proof.streams[1].getTracks().every(t=>t.readyState==="live")));
   await hold.click();
   await p.getByText(/On hold. Microphone off. Resume within/).waitFor();
   await p.getByRole("button",{name:"End conversation"}).click();
   assert(await p.evaluate(()=>proof.streams.every(stream=>stream.getTracks().every(t=>t.readyState==="ended"))));
   assert(await resume.isHidden());
   assert.deepEqual(issues,[]);
   await phases("Mic off","Connecting","Listening","On hold");
   console.log("PASS: hold releases microphone, explicit resume reacquires, and ending on hold leaves all tracks stopped.");
   return;
 }
 if(process.env.DEX_REPLAY_TEST){
   const mutations=[];
   p.on("request",r=>{if(/\/api\/live\/(utterance|interrupt|heard)$/.test(r.url()))mutations.push(r.url());});
   await p.getByRole("button",{name:"Start conversation"}).click();
   const replay=p.getByRole("button",{name:"Replay last reply"});
   await replay.waitFor({timeout:18000});
   const original=await p.evaluate(()=>proof.scheduled);
   assert(original.length>0);
   const before=mutations.length;
   await replay.click();
   await p.getByText(/Replaying the last reply/).waitFor();
   assert.deepEqual(await p.evaluate(()=>proof.scheduled),[...original,...original]);
   await p.getByRole("button",{name:"Interrupt",exact:true}).click();
   await p.getByText("Replay stopped. Listening…",{exact:true}).waitFor();
   assert.equal(mutations.length,before,"Replay or local interrupt must not mutate server state");
   await p.getByRole("button",{name:"End conversation"}).click();
   assert(await replay.isHidden());
   assert(await p.evaluate(()=>proof.streams.every(s=>s.getTracks().every(t=>t.readyState==="ended"))));
   assert.deepEqual(issues,[]);
   console.log("PASS: identical audio buffers replayed locally, no duplicate inference/ACK/history, local stop and cleanup.");
   return;
 }
 // Inspect the actual browser/server boundary before Chromium consumes the
 // frames. Only capture the synthetic envelope metadata for this proof.
 const wire=new Map(), wireIssues=[];
 const kinds=new Set(["transcribing","thinking","audio","drained","transcript","review","empty","error"]);
 await p.route("**/api/live/poll",async route=>{
   const response=await route.fetch();
   if(response.ok()){
     try {
       const {session,cursor}=route.request().postDataJSON();
       const data=await response.json();
       assert(Number.isSafeInteger(data.cursor)&&data.cursor>=cursor);
       assert(Number.isSafeInteger(data.turn)&&data.turn>=0);
       assert.equal(typeof data.closed,"boolean");
       if(!wire.has(session))wire.set(session,{id:null,events:new Map()});
       const track=wire.get(session);
       let seq=cursor;
       for(const frame of data.events){
         assert.equal(frame.event_version,1);
         assert.match(frame.session_id,/^[0-9a-f]{32}$/);
         assert.notEqual(frame.session_id,session);
         assert.equal(frame.session,undefined);
         if(track.id===null)track.id=frame.session_id;
         assert.equal(frame.session_id,track.id);
         assert(Number.isSafeInteger(frame.seq)&&frame.seq>seq&&frame.seq<=data.cursor);
         assert(Number.isSafeInteger(frame.turn)&&frame.turn>0&&frame.turn<=data.turn);
         assert(kinds.has(frame.type));
         if(frame.type==="audio"){
           assert(Number.isSafeInteger(frame.samples)&&frame.samples>0);
           assert.equal(typeof frame.wav,"string");
           assert.equal(Buffer.from(frame.wav,"base64").subarray(0,4).toString(),"RIFF");
         }
         if(frame.type==="drained")assert(Number.isSafeInteger(frame.samples)&&frame.samples>0);
         const meta={turn:frame.turn,type:frame.type,samples:frame.samples||0};
         if(track.events.has(frame.seq))assert.deepEqual(meta,track.events.get(frame.seq));
         track.events.set(frame.seq,meta);
         seq=frame.seq;
       }
     }catch(err){wireIssues.push(err.message);}
   }
   await route.fulfill({response});
 });
 let heard, heardRequest;
 const ack=p.waitForResponse(r=>r.url().endsWith("/api/live/heard")&&r.ok(),{timeout:25000}).then(r=>{heardRequest=r.request().postDataJSON();return r.json();}).then(v=>heard=v.heard);
 await p.getByRole("button",{name:"Start conversation"}).click();
 await p.locator("#liveStatus").filter({hasText:"is speaking"}).waitFor({timeout:14000});
 await ack;
 assert(heard,"playback completion reached the server");
 assert.deepEqual(wireIssues,[]);
 const witnessed=wire.get(heardRequest.session);
 assert(witnessed?.id);
 const firstTurn=[...witnessed.events].sort(([a],[b])=>a-b).map(([,v])=>v).filter(v=>v.turn===heardRequest.turn);
 const chunks=firstTurn.filter(v=>v.type==="audio"), drain=firstTurn.filter(v=>v.type==="drained");
 assert(chunks.length>0);
 assert.equal(drain.length,1);
 assert(firstTurn.indexOf(drain[0])>firstTurn.lastIndexOf(chunks.at(-1)));
 assert.equal(chunks.reduce((n,e)=>n+e.samples,0),heardRequest.samples);
 assert.equal(drain[0].samples,heardRequest.samples);
 await p.locator("#liveStatus").filter({hasText:"is speaking"}).waitFor({timeout:16000});
 await p.getByRole("button",{name:"Interrupt",exact:true}).click();
 await p.getByText("Interrupted. Listening…",{exact:true}).waitFor({timeout:4000});
 await p.getByRole("button",{name:"End conversation"}).click();
 await p.getByText("Conversation ended. Mic off.",{exact:true}).waitFor();
 await p.waitForFunction(() => proof.receipts.length > 0);
 await phases("Mic off","Connecting","Listening","Transcribing","Thinking","Speaking");
 const timing = await p.evaluate(() => proof.receipts[0]);
 assert.equal(timing[0].source,"synthetic");
 assert(timing.some(t=>t.kind==="turn" && t.outcome==="played" && t.mic_to_ear_ms>0),"audio output clock timing");
 assert(timing.some(t=>t.kind==="turn" && t.outcome==="interrupted"),"interrupted turn recorded without text");
 await p.getByRole("button",{name:"Start conversation"}).click();
 await p.locator("#liveStatus").filter({hasText:"Listening"}).waitFor({timeout:8000});
 await p.evaluate(() => proof.streams.at(-1).getAudioTracks()[0].dispatchEvent(new Event("ended")));
 await p.getByText("Microphone disconnected. Choose a device and start again.",{exact:true}).waitFor();
 assert.equal(await p.evaluate(() => proof.streams.at(-1).getAudioTracks()[0].readyState),"ended");
 const begin=p.waitForResponse(r=>r.ok()&&r.url().endsWith("/api/live/start"));
 await p.getByRole("button",{name:"Start conversation"}).click();
 const before=await (await begin).json();
 await p.locator("#liveStatus").filter({hasText:"Listening"}).waitFor({timeout:8000});
 const transfer=await p.evaluate(() => voxLive.toTranscript());
 assert.equal(transfer.session,before.session,"same conversation after switching to text");
 assert.equal(transfer.text_only,true);
 assert.equal(await p.evaluate(() => proof.streams.at(-1).getAudioTracks()[0].readyState),"ended");
 await p.evaluate(async token => {
   const live=(action,data)=>fetch("/api/live/"+action,{method:"POST",headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},body:JSON.stringify({session:token,...data})}).then(r=>r.json());
   const s=await live("text",{text:"Test continuity when the microphone has stopped."});
   let cursor=0;
   for(let i=0;i<8;i++){
     const p=await live("poll",{cursor});cursor=p.cursor;
     if(p.events.some(e=>e.type==="audio")) throw Error("Transcript continuation synthesized audio.");
     if(p.events.some(e=>e.event_version!==1||!e.session_id||e.session_id===token||!Number.isInteger(e.seq))) {
       throw Error("Invalid versioned live frame or exposed session token.");
     }
     if(p.events.some(e=>e.type==="transcript"&&e.turn===s.turn)) { await live("close",{});return; }
   }
   throw Error("Transcript continuation did not reply.");
 },transfer.session);
 await p.getByRole("button",{name:"Voice Shelf"}).click();
 await p.locator("#savedVoices button").first().waitFor({state:"attached"});
 if(captures)await p.screenshot({path:captures+"/Dex-Vox-Shelf-phone.png"});
 await p.getByRole("button",{name:"Recording Desk"}).click();
 if(captures)await p.screenshot({path:captures+"/Dex-Vox-Desk-phone.png"});
 assert.deepEqual(issues,[]);
 assert.deepEqual(wireIssues,[]);
 console.log("PASS: typed browser frames, exact playback samples, and real Chromium MediaStream + AudioWorklet with synthetic input; adjustable silence; playback ACK and timing; manual interruption; device loss and restart; transcript continuation; 390px fit.");
 }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
