"use strict";
const assert=require("node:assert/strict");
const {chromium}=require("playwright");

(async()=>{
  const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    for(const lostAcceptance of [true,false])await exercise(lostAcceptance);
  }finally{await browser.close();}
  async function exercise(lostAcceptance){
    const p=await browser.newPage({viewport:{width:lostAcceptance?1250:390,height:844}}), errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    await p.addInitScript(()=>{navigator.mediaDevices.getUserMedia=()=>{throw Error("Text must not request a microphone.");};});
    await p.goto(process.env.DEX_TEST_URL);
    const start=p.getByRole("button",{name:"Chat by text",exact:true});
    const send=p.getByRole("button",{name:"Send text",exact:true});
    const field=p.locator("#liveTranscriptInput"), transcript=p.locator("#callTextTranscriptLog");
    if(lostAcceptance){
      await start.click();
      await field.waitFor();
      await p.route("**/api/live/text", route=>route.fulfill({status:400,json:{error:"Text rejected by the fixture."}}),{times:1});
      await field.fill("Definitely rejected draft");await send.click();
      await p.getByText(/Text rejected by the fixture/).waitFor();
      assert.equal(await field.inputValue(),"Definitely rejected draft");
      assert.equal(await send.isEnabled(),true);
      let sent=0, accepted, release;
      const received=new Promise(resolve=>{accepted=resolve;}), delivery=new Promise(resolve=>{release=resolve;});
      const handler=async route=>{
        sent++;
        const actual=await route.fetch();
        assert.equal(actual.status(),200);
        assert.equal((await actual.json()).turn,1);
        accepted();await delivery;await route.abort();
      };
      await p.route("**/api/live/text",handler);
      await field.fill("Accepted without a receipt");await send.click();await received;
      await field.fill("A newer, unsent draft");
      release();
      await p.getByText(/The message may have reached the paired host/).waitFor({timeout:3000});
      assert.equal(await send.isVisible(),false);
      assert.equal(await transcript.textContent(),"");
      assert.equal(sent,1,"No automatic retry after the host accepted a message");
      await p.unroute("**/api/live/text",handler);
      await p.waitForFunction(()=>!window.voxLive.isTextStarting());
      await start.click();await field.waitFor();
      assert.equal(await field.inputValue(),"A newer, unsent draft");
      assert.equal(await transcript.textContent(),"");
      await p.getByRole("button",{name:"End text conversation",exact:true}).click();
      await p.getByText("Text conversation closed.",{exact:true}).waitFor();
    }else{
      await p.locator("#liveSettings > summary").click();
      await p.locator("#liveNoHistory").check();
      await p.route("**/api/live/start",async route=>{
        assert.equal(route.request().postDataJSON().no_history,true);
        const actual=await route.fetch(), json=await actual.json();
        assert.equal(actual.status(),200);
        assert.equal(json.no_history,true);
        delete json.no_history;
        await route.fulfill({response:actual,json});
      },{times:1});
      await start.click();await field.waitFor();
      await p.getByText(/privacy mode could not be confirmed/).waitFor();
      await field.fill("Private text to clear when leaving the page");await send.click();
      await p.getByText(/You: Private text to clear/).waitFor();
      await field.fill("Private unsent draft");
      const close=p.waitForResponse(r=>r.ok()&&r.url().endsWith("/api/live/close"));
      const cached=p.evaluate(()=>{
        window.dispatchEvent(new PageTransitionEvent("pagehide",{persisted:true}));
        const field=document.querySelector("#liveTranscriptInput");
        return {draft:field.value, hidden:field.form.hidden, transcript:document.querySelector("#callTextTranscriptLog").textContent};
      });
      await close;
      assert.deepEqual(await cached,{draft:"",hidden:true,transcript:""},"The document snapshot must be cleared before network cleanup returns");
    }
    assert.deepEqual(errors,[]);
    console.log("PASS: "+(lostAcceptance?"uncertain send retires host session without resubmission and preserves newer draft":"pagehide clears active text even if privacy metadata was unavailable"));
    await p.close();
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
