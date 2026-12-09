"use strict";
// Chromium exercises the real Voice Shelf and Web Audio; both WAVs are synthetic.
const assert=require("node:assert/strict");
const {spawn}=require("node:child_process");
const {once}=require("node:events");
const {createInterface}=require("node:readline");
const {createHash}=require("node:crypto");
const {chromium}=require("playwright");

function reference() {
  const frames=96000;
  const wav=Buffer.alloc(44+frames*2);
  wav.write("RIFF");wav.writeUInt32LE(wav.length-8,4);wav.write("WAVEfmt ",8);
  wav.writeUInt32LE(16,16);wav.writeUInt16LE(1,20);wav.writeUInt16LE(1,22);
  wav.writeUInt32LE(24000,24);wav.writeUInt32LE(48000,28);
  wav.writeUInt16LE(2,32);wav.writeUInt16LE(16,34);wav.write("data",36);wav.writeUInt32LE(frames*2,40);
  for(let n=0;n<frames;n++)wav.writeInt16LE(n%80<40?3700:-3700,44+n*2);
  return wav;
}

function instrumentation() {
  window.abProof={sources:[],contexts:[],micOpens:0,maxActive:0};
  navigator.mediaDevices.getUserMedia=()=>{abProof.micOpens++;throw Error("No mic in audition fixture.");};
  const sink=new WeakMap(), live=new Set();
  const connect=AudioNode.prototype.connect;
  AudioNode.prototype.connect=function(...args){
    if(this instanceof AudioBufferSourceNode && args[0] instanceof GainNode)sink.set(this,args[0]);
    return connect.apply(this,args);
  };
  const start=AudioBufferSourceNode.prototype.start,stop=AudioBufferSourceNode.prototype.stop;
  AudioBufferSourceNode.prototype.start=function(...args) {
    const gain=sink.get(this)?.gain.value;
    if(gain!==undefined){
      const buffer=this.buffer,samples=buffer.getChannelData(0);
      let squares=0, peak=0, used=0;
      for (const sample of samples) {
        peak=Math.max(peak,Math.abs(sample));
        if(Math.abs(sample)>=.006){squares+=sample*sample;used++;}
      }
      const offset=args[1]||0;
      const proof={offset,duration:args[2]??buffer.duration-offset,clipDuration:buffer.duration,
        inputRms:Math.sqrt(squares/used),postRms:Math.sqrt(squares/used)*gain,postPeak:peak*gain,
        started:this.context.currentTime,scheduled:args[0]||0,context:this.context,stopped:false};
      abProof.sources.push(proof);
      if(!abProof.contexts.includes(this.context))abProof.contexts.push(this.context);
      live.add(this);
      abProof.maxActive=Math.max(abProof.maxActive,live.size);
      this.addEventListener("ended",()=>{live.delete(this);proof.ended=true;},{once:true});
      this._abSource=proof;
    }
    return start.apply(this,args);
  };
  AudioBufferSourceNode.prototype.stop=function(...args){
    if(this._abSource){this._abSource.stopped=true;live.delete(this);}
    return stop.apply(this,args);
  };
}

async function exercise(browser,fixture,width) {
  const page=await browser.newPage({viewport:{width,height:850}}), errors=[], posts=[];
  page.on("pageerror",e=>errors.push(e.name));
  page.on("request",r=>{if(r.method()==="POST")posts.push({path:new URL(r.url()).pathname,body:r.postData()||""});});
  await page.route("**/*",route=>new URL(route.request().url()).origin===fixture.endpoint
    ? route.continue():route.abort());
  await page.addInitScript(instrumentation);
  try {
    await page.goto(fixture.endpoint);
    const shelfTab=page.getByRole("button",{name:"Voice Shelf",exact:true});
    await shelfTab.focus();await shelfTab.press("Enter");
    const draft=page.getByRole("button",{name:/Exact test draft/});
    await draft.focus();await draft.press("Enter");
    await page.getByLabel("Audition line").fill("Synthetic comparison line.");
    await page.getByRole("button",{name:"Render two auditions"}).press("Enter");
    const exact=page.waitForResponse(r=>r.ok()&&r.url().endsWith("/shelf-audio/"+fixture.candidate_sha256));
    await page.getByRole("button",{name:"Play candidate 1",exact:true}).press("Enter");
    assert.equal(createHash("sha256").update(await (await exact).body()).digest("hex"),fixture.candidate_sha256);
    const details=page.locator("#voiceABComparison");
    await details.waitFor();
    await page.getByLabel("Your reference WAV").setInputFiles({
      name:"ab-reference-fixture.wav",mimeType:"audio/wav",buffer:reference(),
    });
    const a=page.getByRole("button",{name:"Play A · Your recording",exact:true});
    const b=page.getByRole("button",{name:"Play B · This take",exact:true});
    await page.getByLabel("Your reference WAV").focus();
    await page.keyboard.press("Tab");assert(await a.evaluate(el=>el===document.activeElement));
    await page.keyboard.press("Space");
    await page.waitForFunction(()=>abProof.sources.length===1);
    await page.waitForFunction(()=>abProof.sources[0].context.currentTime-abProof.sources[0].started>=.35);
    await page.keyboard.press("Tab");assert(await b.evaluate(el=>el===document.activeElement));
    await page.keyboard.press("Enter");
    await page.waitForFunction(()=>abProof.sources.length===2);
    await page.waitForFunction(()=>abProof.sources[1].context.currentTime-abProof.sources[1].started>=.25);
    await page.keyboard.press("Shift+Tab");assert(await a.evaluate(el=>el===document.activeElement));
    await page.keyboard.press("Space");
    await page.waitForFunction(()=>abProof.sources.length===3);
    const evidence=await page.evaluate(()=>abProof.sources.map(({context,...summary})=>summary));
    assert.equal(evidence[0].offset,0);
    assert(evidence[1].offset>=.30 && evidence[1].offset<.90,`A→B should preserve audible offset: ${evidence[1].offset}`);
    assert(evidence[2].offset>=evidence[1].offset+.20 && evidence[2].offset<1.5,
      `B→A should preserve elapsed position: ${evidence[2].offset}`);
    assert(evidence[1].inputRms>evidence[0].inputRms*2.5,"Fixture samples must have genuinely different input levels.");
    assert(Math.abs(evidence[0].postRms-evidence[1].postRms)<.001,"Post-gain active RMS should match.");
    assert(evidence.every(row=>row.postPeak<=.852),"No source may exceed the conservative normalized peak.");
    assert(evidence.every(row=>Math.abs(row.offset+row.duration-evidence[0].clipDuration)<.015),
      "Both sides must share the shorter clip's absolute endpoint.");
    assert.equal(await page.evaluate(()=>abProof.maxActive),1,"Never leave two samples playing at once.");

    await page.keyboard.press("Escape");
    assert(await details.evaluate(el=>!el.open));
    assert(await details.locator("summary").evaluate(el=>el===document.activeElement));
    await page.waitForFunction(()=>abProof.contexts[0].state==="closed"&&abProof.sources.at(-1).stopped);
    await details.locator("summary").press("Enter");
    await b.press("Enter");
    await page.waitForFunction(()=>abProof.sources.length===4);
    const close=page.getByRole("button",{name:"Live Talk",exact:true});
    await close.focus();await close.press("Enter");
    await details.waitFor({state:"detached"});
    await page.waitForFunction(()=>abProof.contexts.every(x=>x.state==="closed"));
    assert.equal(await page.evaluate(()=>abProof.micOpens),0);
    assert(await page.locator("#player").evaluate(el=>el.paused));
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    const approvedPaths=new Set(["/api/shelf/library","/api/shelf/audition","/api/shelf/round","/api/shelf/listen",
      "/api/live/voice-readiness","/api/shelf/integrity-history","/api/profile/read","/api/recovery/list"]);
    assert(!posts.some(row=>!approvedPaths.has(row.path)||row.body.includes("ab-reference-fixture.wav")
      ||row.body.includes("UklGR")),JSON.stringify(posts.map(row=>row.path)));
    assert.deepEqual(errors,[]);
    return {width,offsets:evidence.map(row=>Number(row.offset.toFixed(3))),
      normalizedRms:evidence.slice(0,2).map(row=>Number(row.postRms.toFixed(4))),
      matchedClipEnd:Math.round(evidence[0].clipDuration*1000),closedContexts:2};
  } finally {await page.close();}
}

(async()=>{
  const proc=spawn("python3",["tests/voice_audition_ab_fixture.py"],{
    stdio:["ignore","pipe","inherit"],env:{...process.env,PYTHONPATH:".:tests",PYTHONDONTWRITEBYTECODE:"1"},
  });
  const started=once(proc,"exit"),rows=createInterface({input:proc.stdout});
  let browser;
  try {
    const fixture=await Promise.race([once(rows,"line").then(([line])=>JSON.parse(line)),
      started.then(()=>{throw Error("Isolated Voice Shelf fixture did not start.");})]);
    const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
    browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
      args:[...(helper?.args??[]),"--no-sandbox","--mute-audio","--autoplay-policy=no-user-gesture-required"]});
    const evidence=[];
    for(const width of [1120,390])evidence.push(await exercise(browser,fixture,width));
    console.log(JSON.stringify({fixtureOnly:true,actualAudioGraph:evidence}));
  } finally {
    if(browser)await browser.close();
    proc.kill("SIGTERM");rows.close();
    const [code,signal]=await started;
    assert(code===0&&signal===null,"Fixture cleanup or absence of voice assignment was not verified.");
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
