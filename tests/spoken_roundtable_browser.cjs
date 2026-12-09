"use strict";
// Standalone localhost fixture: real Chromium worklet/output, synthetic audio only.
const assert=require("node:assert/strict");
const {createHash}=require("node:crypto");
const {createServer}=require("node:http");
const {once}=require("node:events");
const {readFileSync}=require("node:fs");
const {chromium}=require("playwright");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
const wav=Buffer.alloc(44+24000*4);
wav.write("RIFF");wav.writeUInt32LE(wav.length-8,4);wav.write("WAVEfmt ",8);
wav.writeUInt32LE(16,16);wav.writeUInt16LE(1,20);wav.writeUInt16LE(1,22);
wav.writeUInt32LE(24000,24);wav.writeUInt32LE(48000,28);wav.writeUInt16LE(2,32);wav.writeUInt16LE(16,34);
wav.write("data",36);wav.writeUInt32LE(wav.length-44,40);
for(let i=44;i<wav.length;i+=2)wav.writeInt16LE(Math.round(260*Math.sin(i/8)),i);
const digest=createHash("sha256").update(wav).digest("hex"), samples=(wav.length-44)/2;
const id=name=>"roundtableSpoken"+name;
const button=name=>'<button type="button" id="'+id(name)+'">'+name+'</button>';
const html='<script src="/boot.js"></script><main id="talkView"><audio id="player"></audio>'+
  '<select id="liveMicDevice"><option value="">System default</option></select>'+
  '<select id="liveOutputDevice"><option value="">System default</option></select>'+
  '<details id="spokenRoundtable" hidden><summary>Spoken roundtable</summary>'+
  '<select id="'+id("SpeakerA")+'"></select><select id="'+id("SpeakerB")+'"></select>'+
  '<select id="'+id("Limit")+'"><option>2</option></select><input type="checkbox" id="'+id("Approval")+'">'+
  ["Prepare","Record","Stop","Transcribe"].map(button).join("")+'<div id="'+id("Review")+'"><textarea id="'+id("Draft")+
  '"></textarea>'+button("Ask")+button("Render")+'</div>'+["Play","Interrupt","End"].map(button).join("")+
  '<p role="status" id="'+id("Status")+'"></p></details></main><script src="/spoken-roundtable.js"></script>';
const calls=[],errors=[],rounds=new Map();
let wrongDigest=false,expireNextStatus=false,replySupport=true,replyGate=null,wrongReplyGeneration=false;
const server=createServer(async(req,res)=>{
  const send=(value,status=200,mime="application/json")=>{
    res.writeHead(status,{"Content-Type":mime,"Cache-Control":"no-store"});
    res.end(typeof value==="string"||Buffer.isBuffer(value)?value:JSON.stringify(value));
  };
  try{
    if(req.url==="/")return send(html,200,"text/html");
    if(req.url==="/boot.js")return send("window.voxLive={hasConversation:()=>false,isCalibrating:()=>false,isLegacyMicBusy:()=>false};",200,"text/javascript");
    if(["/capture.js","/spoken-roundtable.js"].includes(req.url))
      return send(readFileSync("cast_desk"+req.url),200,"text/javascript");
    if(req.url==="/api/cast")return send({spoken_roundtable_available:true,spoken_roundtable_replies_available:replySupport,cast:[{id:"one",name:"First Voice"},{id:"two",name:"Second Voice"}]});
    if(!req.url.startsWith("/api/spoken-roundtable/"))return send({},404);
    assert.equal(req.headers["x-dex-vox"],"desk");
    const action=req.url.split("/").at(-1);
    let content="";for await(const chunk of req)content+=chunk;
    const body=JSON.parse(content);
    assert.match(body.round,/^[0-9a-f-]{36}$/);
    calls.push([action,body]);
    let r=rounds.get(body.round);
    if(action==="prepare"){
      assert.equal(body.acknowledged,true);
      assert.deepEqual(body.speakers,["one","two"]);
      r={round:body.round,state:"ready",next:"one",generation:0,played:0};
      rounds.set(body.round,r);return send(r);
    }
    assert(r);
    if(action==="cue"){
      assert.equal(r.state,"ready");assert.equal(body.speaker,r.next);
      const pcm=Buffer.from(body.pcm,"base64");
      assert(pcm.length>=8320&&pcm.length<=256000&&pcm.some(b=>b!==0));
      r.generation++;r.state="review";return send({...r,text:"Fixture cue, before edit."});
    }
    if(action==="draft-reply"){
      assert.equal(r.state,"review");assert.equal(body.generation,r.generation);
      assert.equal(body.text,"Reviewed fixture cue.");
      assert.deepEqual(Object.keys(body).sort(),["generation","round","text"]);
      const result={...r,text:"Fixture character reply, before edit."};
      if(wrongReplyGeneration){wrongReplyGeneration=false;result.generation++;}
      const hold=replyGate;replyGate=null;
      if(hold){hold.arrive();await hold.wait;}
      return send(result);
    }
    if(action==="render"){
      assert.equal(r.state,"review");assert.equal(body.generation,r.generation);
      assert(["Reviewed fixture cue.","Corrected fixture character reply."].includes(body.text));
      r.state="output_ready";return send(r);
    }
    if(action==="claim"){
      assert.equal(r.state,"output_ready");assert.equal(body.generation,r.generation);
      r.state="offered";
      return send({...r,speaker:r.next,samples,sha256:wrongDigest?"1".repeat(64):digest,wav:wav.toString("base64")});
    }
    if(action==="interrupt"){
      assert.equal(body.generation,r.generation);
      if(r.state==="offered")r.state="draining";else r.state="ready";
      return send(r);
    }
    if(action==="drained"){
      assert.equal(body.generation,r.generation);assert.equal(r.state,"draining");
      r.state="ready";return send(r);
    }
    if(action==="heard"){
      assert.equal(r.state,"offered");assert.equal(body.generation,r.generation);
      assert.equal(body.samples,samples);assert.equal(body.sha256,digest);
      r.played++;r.next="two";r.state="ready";return send(r);
    }
    if(action==="close"){r.state="closed";r.next=null;return send(r);}
    if(action==="status"){
      if(expireNextStatus){expireNextStatus=false;r.state="closed";r.next=null;}
      return send(r);
    }
    return send({},404);
  }catch(error){errors.push(error.message);return send({error:"Fixture rejected the request."},400);}
});

(async()=>{
  server.listen(0,"127.0.0.1");await once(server,"listening");
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox","--mute-audio"]});
  try{
    const page=await browser.newPage({viewport:{width:390,height:850}});
    page.setDefaultTimeout(7500);
    page.on("pageerror",e=>errors.push(e.message));
    await page.addInitScript(()=>{
      window.spokenProof={capture:0,starts:0,stops:0,streams:[],hold:false,release:null,clockShift:0,worklets:0};
      const clock=Date.now;
      Date.now=()=>clock()+spokenProof.clockShift;
      const WorkletNode=window.AudioWorkletNode;
      window.AudioWorkletNode=class extends WorkletNode{
        constructor(...args){super(...args);spokenProof.worklets++;}
      };
      const {start,stop}=AudioBufferSourceNode.prototype;
      AudioBufferSourceNode.prototype.start=function(...args){spokenProof.starts++;return start.apply(this,args);};
      AudioBufferSourceNode.prototype.stop=function(...args){spokenProof.stops++;return stop.apply(this,args);};
      // Such synthetic input is separate from the app's actual AudioWorklet.
      navigator.mediaDevices.getUserMedia=async()=>{
        spokenProof.capture++;
        if(spokenProof.hold)await new Promise(r=>{spokenProof.release=r;});
        const audio=new AudioContext(), tone=audio.createOscillator();
        await audio.resume();const destination=audio.createMediaStreamDestination();
        tone.connect(destination);tone.start();
        const track=destination.stream.getAudioTracks()[0], stop=track.stop.bind(track);
        track.stop=()=>{stop();audio.close();};
        spokenProof.streams.push(destination.stream);
        return destination.stream;
      };
    });
    const act=name=>page.locator("#"+id(name)), say=text=>act("Status").filter({hasText:text}).waitFor();
    await page.goto("http://127.0.0.1:"+server.address().port);
    const summary=page.locator("#spokenRoundtable summary");
    await summary.waitFor();await summary.press("Enter");
    assert.deepEqual(calls,[]);assert.equal(await page.evaluate(()=>spokenProof.capture),0);
    async function start(){
      await act("SpeakerA").selectOption("one");
      await act("SpeakerB").selectOption("two");
      await act("Approval").check();
      await act("Prepare").press("Enter");
      await say("Next: First Voice");
      assert(await page.evaluate(()=>spokenProof.streams.every(s=>s.getTracks().every(t=>t.readyState==="ended"))));
    }
    async function recordDraft(){
      await act("Record").press("Enter");
      await say("Microphone on for one cue");
      // The live worklet needs at least 260 ms of real browser capture.
      await page.waitForTimeout(440);
      await act("Stop").press("Enter");await say("Choose Transcribe cue");
      assert(await page.evaluate(()=>spokenProof.streams.every(s=>s.getTracks().every(t=>t.readyState==="ended"))));
      const previous=calls.length;
      await act("Transcribe").press("Enter");await act("Draft").waitFor();
      assert.equal(calls.slice(previous).filter(row=>row[0]==="cue").length,1);
      assert.equal(await act("Draft").inputValue(),"Fixture cue, before edit.");
      await act("Draft").fill("Reviewed fixture cue.");
    }
    async function renderReviewed(){
      await act("Render").press("Enter");await act("Play").waitFor();
    }
    async function recordReview(){await recordDraft();await renderReviewed();}
    const allAudio=()=>page.evaluate(()=>[spokenProof.starts,spokenProof.capture]);
    await start();await recordReview();
    assert.equal(await page.evaluate(()=>spokenProof.starts),0,"nothing plays after rendering");
    await act("Play").press("Enter");await say("Playing First Voice");
    await act("Interrupt").press("Enter");await say("Next: First Voice");
    assert.equal(await page.evaluate(()=>spokenProof.stops),1,"Interrupt must stop the exact local output");
    assert.deepEqual(calls.slice(-2).map(row=>row[0]),["interrupt","drained"]);
    assert(!calls.some(row=>row[0]==="heard"),"interrupted media cannot advance the round");
    await recordReview();
    await act("Play").press("Enter");await say("Next: Second Voice");
    assert.equal(calls.filter(row=>row[0]==="heard").length,1);
    await recordReview();wrongDigest=true;
    await act("Play").press("Enter");await say("checksum did not match");wrongDigest=false;
    assert.equal(await page.evaluate(()=>spokenProof.starts),2,"a tampered offer is never played");
    assert.equal(calls.filter(row=>row[0]==="heard").length,1);
    await start();
    await page.evaluate(()=>{spokenProof.hold=true;});
    await act("Record").press("Enter");
    await page.waitForFunction(()=>typeof spokenProof.release==="function");
    await act("End").press("Enter");await say("Spoken round ended.");
    assert(await page.evaluate(()=>window.voxLive.isRoundtableBusy()),"late permission keeps the local microphone lane reserved");
    const old=await page.evaluate(()=>spokenProof.streams.length);
    await page.evaluate(()=>{spokenProof.hold=false;spokenProof.release();});
    await page.waitForFunction(old=>spokenProof.streams.length===old+1&&
      spokenProof.streams.every(s=>s.getTracks().every(t=>t.readyState==="ended"))&&!window.voxLive.isRoundtableBusy(),old);
    assert(!calls.slice(-2).some(row=>row[0]==="cue"));
    await start();
    const initialCaptures=await page.evaluate(()=>spokenProof.capture);
    expireNextStatus=true;
    await act("Record").press("Enter");await say("expired or changed");
    assert.equal(await page.evaluate(()=>spokenProof.capture),initialCaptures,"expired host round never opens the microphone");
    await start();
    const workletsBefore=await page.evaluate(()=>spokenProof.worklets);
    await page.evaluate(()=>{spokenProof.hold=true;spokenProof.release=null;});
    await act("Record").press("Enter");
    await page.waitForFunction(()=>typeof spokenProof.release==="function");
    await page.evaluate(()=>{spokenProof.clockShift=17000;spokenProof.hold=false;spokenProof.release();});
    await say("permission took too long");
    assert.equal(await page.evaluate(()=>spokenProof.worklets),workletsBefore,
      "a late grant cannot create a PCM worklet after the short capture permit expires");
    assert(await page.evaluate(()=>spokenProof.streams.every(s=>s.getTracks().every(t=>t.readyState==="ended"))));

    // Reply drafting is optional, keeps a reviewed prompt pending, and has no
    // side effects until separate explicit actions after its editable receipt.
    await start();await recordDraft();
    assert.equal(calls.filter(row=>row[0]==="draft-reply").length,0);
    const beforeAudio=await allAudio(), beforeDraft=calls.length;
    await act("Ask").press("Enter");await say("Generated reply draft for First Voice");
    assert.deepEqual(calls.slice(beforeDraft).map(row=>row[0]),["draft-reply"]);
    assert.deepEqual(await allAudio(),beforeAudio);
    assert.equal(await act("Draft").inputValue(),"Fixture character reply, before edit.");
    assert(await act("Ask").isHidden(),"no re-drafting an already generated reply for this cue");
    assert(await act("Play").isHidden());
    await act("Draft").fill("Corrected fixture character reply.");
    await renderReviewed();
    assert.deepEqual(await allAudio(),beforeAudio,"approved render still cannot play automatically");
    await act("Play").press("Enter");await say("Next: Second Voice");
    assert.equal((await allAudio())[0],beforeAudio[0]+1);

    await recordDraft();
    let release,arrive;
    const wait=new Promise(r=>release=r), held=new Promise(r=>arrive=r);
    replyGate={wait,arrive};
    try{
      await act("Ask").press("Enter");
      const pending=AbortSignal.timeout(7500);
      await Promise.race([held,new Promise((_,reject)=>pending.addEventListener("abort",
        ()=>reject(Error("Synthetic reply request did not arrive.")),{once:true}))]);
      await say("Drafting one reply");
      assert(await act("Render").isDisabled());
      assert(await act("Draft").evaluate(e=>e.readOnly));
      assert(await act("Play").isHidden());
      const beforeStop=calls.length;
      await act("Interrupt").press("Enter");await say("round was closed");
      assert.equal(await act("Draft").inputValue(),"");
      assert.deepEqual(calls.slice(beforeStop).map(row=>row[0]),["close"]);
      await start();await recordDraft();
      release();
      assert.equal(await act("Draft").inputValue(),"Reviewed fixture cue.","a stopped reply cannot populate another round");
      assert(await act("Play").isHidden());
      wrongReplyGeneration=true;
      const invalid=calls.length;
      await act("Ask").press("Enter");await say("did not confirm this cue");
      assert.deepEqual(calls.slice(invalid).map(row=>row[0]),["draft-reply","close"]);
      assert.equal(await act("Draft").inputValue(),"");
    }finally{release();}

    // Discovery is explicit. With no capability advertisement the reviewed cue
    // can still be rendered manually, and no Ask action appears.
    replySupport=false;
    await page.reload();await summary.waitFor();await summary.press("Enter");
    await start();await recordDraft();
    assert(await act("Ask").isHidden());
    assert.equal(calls.filter(row=>row[0]==="draft-reply").length,3);
    await act("End").press("Enter");await say("Spoken round ended.");
    assert.deepEqual(errors,[]);
    console.log("PASS: explicit synthetic cue/edited render, checked WAV, one output, local Interrupt/drain, exact completion, late/expired capture teardown, host recheck before capture, and no playback on checksum mismatch; manual model draft, separate editing/render/Play, no stale reply or hidden-capability request.");
  }finally{
    await browser.close();
    await new Promise(resolve=>server.close(resolve));
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
