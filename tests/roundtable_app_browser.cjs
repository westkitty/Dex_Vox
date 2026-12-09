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
      const dialogue=page.getByRole("log",{name:"Spoken roundtable dialogue",exact:true});
      await dialogue.waitFor({state:"visible",timeout:1500});
      assert.equal(await dialogue.locator("li").count(),0);
      assert.equal(await page.evaluate(()=>roundtableProof.opens),0);
      const occupancy=async()=>{
        const r=await page.request.post(url+"/api/release-occupancy",{headers:{"X-Dex-Vox":"desk"},data:{}});
        return r.json();
      };
      assert((await occupancy()).open_sessions>0);
      let playedTurns=0;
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
        const finalWords=await byId("Draft").inputValue();
        await byId("Render").click();
        await byId("Play").waitFor();
        assert.equal(await page.evaluate(()=>roundtableProof.audio),played);
        assert.equal(await dialogue.locator("li").count(),playedTurns,"a render alone never becomes a dialogue line");
        const reply=page.waitForResponse(r=>r.url().endsWith("/heard")&&r.ok());
        const claim=page.waitForResponse(r=>r.url().endsWith("/claim")&&r.ok());
        await byId("Play").click();
        const got=await (await claim).json();
        assert.equal(got.speaker,who);
        await reply;
        const row=dialogue.getByRole("listitem").nth(playedTurns++);
        await row.waitFor();
        assert.equal(await row.getAttribute("data-speaker"),who);
        assert.equal(await row.locator("p").textContent(),finalWords,"the exact edited and played line is shown once");
        assert.equal(await dialogue.locator("li").count(),playedTurns);
      }
      assert.equal(calls.filter(([m])=>m==="type-cue").length,1);
      assert.equal(calls.filter(([m])=>m==="cue").length,1);
      assert.equal(await page.evaluate(()=>roundtableProof.opens),1);
      assert.equal(calls.filter(([m])=>m==="heard").length,2);
      assert.equal(calls.filter(([m])=>m==="render").length,2);
      assert.equal(calls.filter(([m])=>m==="draft-reply").length,1);
      assert(calls.some(([m,b])=>m==="render"&&b.text.startsWith("Edited local draft")),"explicit render uses reviewed replacement");
      assert.equal(await page.evaluate(()=>roundtableProof.audio),2);
      assert.equal(await dialogue.locator("li").count(),2,"the completed round remains readable");
      assert(await page.evaluate(()=>![...Object.values(localStorage),...Object.values(sessionStorage)].some(x=>x.includes("Edited local draft"))));
      await page.getByRole("button",{name:"Clear round dialogue",exact:true}).click();
      assert(await dialogue.isHidden());
      assert.equal(await dialogue.locator("li").count(),0);
      for(let i=0;i<20 && (await occupancy()).open_sessions>0;i++)await page.waitForTimeout(125);
      assert.equal((await occupancy()).open_sessions,0);
      if(width===390){
        // Hold the final host receipt after it counted the cue, then leave.
        // A delayed success cannot repopulate a closed dialogue panel.
        await byId("Approval").check();
        await byId("Prepare").click();
        await byId("Type").waitFor();
        await byId("Type").click();
        await byId("Draft").fill("Do not show this unconfirmed line.");
        await byId("Render").click();
        await byId("Play").waitFor();
        let release, notify;
        const held=new Promise(r=>{release=r;});
        const arrived=new Promise(r=>{notify=r;});
        await page.route("**/api/spoken-roundtable/heard",async route=>{
          const response=await route.fetch();
          notify(response.ok());await held;
          await route.fulfill({response}).catch(()=>{});
        });
        await byId("Play").click();
        assert(await arrived);
        assert.equal(await dialogue.locator("li").count(),0);
        await byId("Interrupt").click();
        assert(await dialogue.isHidden());
        release();
        await page.waitForTimeout(150);
        assert.equal(await dialogue.locator("li").count(),0);
        for(let i=0;i<20&&(await occupancy()).open_sessions>0;i++)await page.waitForTimeout(125);
        assert.equal((await occupancy()).open_sessions,0);
      }
      if(width===1280){
        await byId("Approval").check();
        await byId("SpeakerC").selectOption("codec");
        assert.equal(await byId("Approval").isChecked(),false,"changed speaker set clears consent");
        await byId("Approval").check();
        assert(await byId("Prepare").isDisabled(),"same cast member cannot occupy two slots");
        assert.equal(await byId("SetupIssue").textContent(),"Each slot needs a different character.");
        await byId("SpeakerC").selectOption("mabel");
        assert.equal(await byId("Limit").inputValue(),"3","turn cap includes every selected speaker");
        assert.equal(await byId("Approval").isChecked(),false);
        await byId("Limit").selectOption("4");
        await byId("Approval").check();
        const prepared=page.waitForResponse(r=>r.url().endsWith("/spoken-roundtable/prepare"));
        await byId("Prepare").click();
        const first=await prepared;
        assert(first.ok(),await first.text());
        await byId("Type").waitFor();
        assert.deepEqual(calls.filter(([m])=>m==="prepare").at(-1)[1].speakers,["codec","projector","mabel"]);
        const order=["codec","projector","mabel","codec"];
        for(const [i,who] of order.entries()){
          const carry=byId("UseLast");
          if(i===1){
            const captured=await page.evaluate(()=>[roundtableProof.opens,roundtableProof.audio]);
            const start=calls.length;
            const previous="Confirmed line 1 for codec.";
            await carry.waitFor({state:"visible",timeout:2000});
            await carry.focus();
            await page.keyboard.press("Enter");
            await byId("Draft").waitFor();
            assert.equal(await byId("Draft").inputValue(),previous);
            assert.equal(await page.evaluate(()=>document.activeElement.id),"roundtableSpokenDraft");
            assert.deepEqual(await page.evaluate(()=>[roundtableProof.opens,roundtableProof.audio]),captured);
            assert.equal(calls.slice(start).filter(([action])=>["draft-reply","render","cue","claim"].includes(action)).length,0);
            const prep=calls.slice(start).find(([action])=>action==="type-cue")[1];
            assert.deepEqual(Object.keys(prep).sort(),["generation","round","speaker"]);
            assert.equal(prep.speaker,"projector");
            await byId("Ask").click();
            await page.waitForFunction(()=>document.querySelector("#roundtableSpokenDraft").value==="Local draft from projector.");
            assert.equal(calls.filter(([action])=>action==="draft-reply").at(-1)[1].text,previous);
          }else{
            if(i===0)assert(await carry.isHidden(),"no line to reuse before the first confirmed play");
            await byId("Type").click();
            assert.equal(await byId("Draft").inputValue(),"","ordinary type cue starts empty");
          }
          await byId("Draft").fill("Confirmed line "+(i+1)+" for "+who+".");
          await byId("Render").click();
          await byId("Play").click();
          const row=dialogue.getByRole("listitem").nth(i);
          await row.waitFor();
          assert.equal(await row.getAttribute("data-speaker"),who);
          assert.equal(await row.locator("p").textContent(),"Confirmed line "+(i+1)+" for "+who+".");
        }
        assert.equal(await dialogue.locator("li").count(),4);
        await page.getByRole("button",{name:"Clear round dialogue",exact:true}).click();
        assert(await dialogue.isHidden());
        assert.equal(await dialogue.locator("li").count(),0);
      }
      assert.deepEqual(external,[]);
      assert.deepEqual(errors,[]);
      console.log("PASS "+width+": actual App routes, bounded capture/review, explicitly played distinct synthetic voices, no network escape.");
      await page.close();
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
