"use strict";
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
const url=process.env.DEX_ROUNDTABLE_URL;
assert(url,"point at the isolated roundtable App fixture");
(async()=>{
  const browser=await chromium.launch({
    executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args||[]),"--no-sandbox","--mute-audio",
      "--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream",
      ...(process.env.MIC_FIXTURE?["--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE]:[])],
  });
  try{
    for(const width of [390,1280]){
      const page=await browser.newPage({viewport:{width,height:900}});
      page.setDefaultTimeout(9500);
      const errors=[], calls=[], external=[];
      page.on("pageerror",e=>errors.push(e.message));
      page.on("request",r=>{if(/^https?:/.test(r.url())&&new URL(r.url()).origin!==new URL(url).origin)external.push(r.url());});
      await page.addInitScript(()=>{
        const gum=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
        const start=AudioBufferSourceNode.prototype.start;
        window.roundtableProof={opens:0,tracks:[],audio:0};
        navigator.mediaDevices.getUserMedia=async(...a)=>{
          roundtableProof.opens++;
          const stream=await gum(...a);
          roundtableProof.tracks.push(...stream.getTracks());
          return stream;
        };
        AudioBufferSourceNode.prototype.start=function(...a){
          roundtableProof.audio++;
          return start.apply(this,a);
        };
      });
      await page.route("**/api/spoken-roundtable/*",async r=>{
        const action=r.request().url().split("/").at(-1), body=r.request().postDataJSON();
        calls.push([action,body]);
        if(action==="cue"){
          assert(await page.evaluate(()=>roundtableProof.tracks.length>0&&roundtableProof.tracks.every(t=>t.readyState==="ended")));
        }
        return r.continue();
      });
      await page.goto(url);
      const panel=page.locator("#spokenRoundtable"),byId=id=>page.locator("#roundtableSpoken"+id);
      await panel.locator("summary").click();
      await byId("SpeakerA").selectOption("codec");
      await byId("SpeakerB").selectOption("projector");
      await byId("Approval").check();
      assert.deepEqual(calls,[]);
      await byId("Prepare").click();
      await byId("Record").waitFor();
      assert.equal(await page.evaluate(()=>roundtableProof.opens),0);
      const occupancy=async()=>{
        const r=await page.request.post(url+"/api/release-occupancy",{headers:{"X-Dex-Vox":"desk"},data:{}});
        return r.json();
      };
      assert((await occupancy()).open_sessions>0);
      for(const who of ["codec","projector"]){
        const opened=await page.evaluate(()=>roundtableProof.opens);
        const played=await page.evaluate(()=>roundtableProof.audio);
        const typed=(width===390&&who==="codec")||(width===1280&&who==="projector");
        if(typed){
          const got=page.waitForResponse(r=>r.url().endsWith("/type-cue")&&r.ok());
          await byId("Type").click();
          await got;
          await byId("Review").waitFor();
          assert.equal(await byId("Draft").inputValue(),"");
          assert.equal(await page.evaluate(()=>document.activeElement.id),"roundtableSpokenDraft");
          assert.equal(await page.evaluate(()=>roundtableProof.opens),opened);
          const payload=calls.filter(([action])=>action==="type-cue").at(-1)[1];
          assert.deepEqual(Object.keys(payload).sort(),["generation","round","speaker"]);
        }else{
          await byId("Record").click();
          await page.waitForFunction(n=>roundtableProof.tracks.length>n,opened);
          await page.waitForTimeout(850);
          await byId("Stop").click();
          await byId("Transcribe").click();
          await byId("Review").waitFor();
          assert.equal(await byId("Draft").inputValue(),"Unreviewed fixture words.");
        }
        await byId("Draft").fill("Reviewed words for "+who+".");
        if((width===390&&who==="codec")||(width===1280&&who==="projector")){
          const before=calls.filter(([action])=>action==="render").length;
          await byId("Ask").click();
          await page.waitForFunction(value=>document.getElementById("roundtableSpokenDraft").value===value,"Local draft from "+who+".");
          assert.equal(calls.filter(([action])=>action==="render").length,before,"a reply remains an unspoken draft");
          assert.equal(await page.evaluate(()=>roundtableProof.audio),played);
          await byId("Draft").fill("Edited local draft from "+who+".");
        }
        await byId("Render").click();
        await byId("Play").waitFor();
        assert.equal(await page.evaluate(()=>roundtableProof.audio),played);
        const reply=page.waitForResponse(r=>r.url().endsWith("/heard")&&r.ok());
        const claim=page.waitForResponse(r=>r.url().endsWith("/claim")&&r.ok());
        await byId("Play").click();
        const got=await (await claim).json();
        assert.equal(got.speaker,who);
        await reply;
      }
      assert.equal(calls.filter(([m])=>m==="type-cue").length,1);
      assert.equal(calls.filter(([m])=>m==="cue").length,1);
      assert.equal(await page.evaluate(()=>roundtableProof.opens),1);
      assert.equal(calls.filter(([m])=>m==="heard").length,2);
      assert.equal(calls.filter(([m])=>m==="render").length,2);
      assert.equal(calls.filter(([m])=>m==="draft-reply").length,1);
      assert(calls.some(([m,b])=>m==="render"&&b.text.startsWith("Edited local draft")),"explicit render uses reviewed replacement");
      assert.equal(await page.evaluate(()=>roundtableProof.audio),2);
      if(await byId("End").isVisible())await byId("End").click();
      for(let i=0;i<20 && (await occupancy()).open_sessions>0;i++)await page.waitForTimeout(125);
      assert.equal((await occupancy()).open_sessions,0);
      assert.deepEqual(external,[]);
      assert.deepEqual(errors,[]);
      console.log("PASS "+width+": actual App routes, bounded capture/review, explicitly played distinct synthetic voices, no network escape.");
      await page.close();
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
