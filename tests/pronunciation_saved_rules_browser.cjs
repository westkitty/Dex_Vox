"use strict";
// Browser proof: exact reviewed-fixture WAV and owner-only playback, never a model or mic.
const assert=require("node:assert/strict");
const {spawn}=require("node:child_process");
const {once}=require("node:events");
const {createInterface}=require("node:readline");
const {createHash}=require("node:crypto");
const {chromium}=require("playwright");

function gate(){
  let release,entered;
  const wait=new Promise(r=>{release=r;}),ready=new Promise(r=>{entered=r;});
  return {wait,enter:entered,release,async seen(){
    let timeout;
    try{return await Promise.race([ready,new Promise((_,reject)=>{
      timeout=setTimeout(()=>reject(Error("Expected pinned fixture response did not arrive.")),7500);
    })]);}finally{clearTimeout(timeout);}
  }};
}

async function check(browser,fixture,width,closeScope){
  const page=await browser.newPage({viewport:{width,height:850}});page.setDefaultTimeout(8500);
  const errors=[],writes=[],actualRenders=[];
  const old=gate(),oldDone=gate(),closed=gate(),closedDone=gate(),stalled=gate(),stalledDone=gate();
  const path="/api/profile/pronunciation-rehearsal";
  const line="The Qarath signal.", spokenOld="The Kah-rath signal.",spokenNew="The KAY-rath signal.";
  page.on("pageerror",e=>errors.push(e.name));
  page.on("request",r=>{
    const route=new URL(r.url()).pathname;
    if(r.method()==="POST"&&/\/(?:bind|approve|start|design|import)(?:\/|$)/.test(route))writes.push(route);
  });
  await page.route("**/*",async route=>{
    const url=new URL(route.request().url());
    if(url.origin!==fixture.url&&url.protocol!=="blob:")return route.abort();
    if(url.pathname!==path)return route.continue();
    const response=await route.fetch({timeout:7000}),take=await response.json();
    assert(response.ok());
    assert.equal(take.voice,"Ready Voice");
    assert.equal(take.written,line);
    assert.equal(createHash("sha256").update(Buffer.from(take.wav,"base64")).digest("hex"),fixture.sha256);
    actualRenders.push(take.spoken);
    const current=actualRenders.length;
    const hold=current===2?old:current===4?closed:current===6?stalled:null;
    const done=current===2?oldDone:current===4?closedDone:current===6?stalledDone:null;
    try{if(hold){hold.enter();await hold.wait;}await route.fulfill({response});}
    catch(e){if(!hold)throw e;}
    finally{done?.enter();}
  });
  await page.addInitScript(()=>{
    window.micOpens=0;window.rehearsalStarts=0;
    // Compress only the rehearsal receipt bound for this one synthetic render.
    const timeout=AbortSignal.timeout.bind(AbortSignal);
    window.shortenRehearsalDeadline=false;window.observedRehearsalDeadline=0;
    AbortSignal.timeout=ms=>{
      if(window.shortenRehearsalDeadline&&ms>=180000&&ms<=210000){
        window.shortenRehearsalDeadline=false;window.observedRehearsalDeadline=ms;
        return timeout(1250);
      }
      return timeout(ms);
    };
    navigator.mediaDevices.getUserMedia=()=>{micOpens++;throw Error("No microphone in rehearsal.");};
    document.addEventListener("play",event=>{
      if(event.target.id==="rehearsalPlayer")rehearsalStarts++;
    },true);
  });
  try{
    await page.goto(fixture.url);
    await page.locator("#talkView").waitFor();
    await page.locator("#characterPicker summary").press("Enter");
    await page.locator('button[data-speaker="codec"]').press("Enter");
    await page.locator("#liveSettings > summary").press("Enter");
    await page.getByText("Edit this character’s private profile",{exact:true}).press("Enter");
    await page.waitForFunction(()=>document.querySelector("#profilePrompt").value.length>0);
    const save=page.getByRole("button",{name:"Save character settings",exact:true});
    const terms=page.locator("#profilePronunciations");
    async function saveRule(rule){
      await terms.fill("Qarath = "+rule);
      const posted=page.waitForResponse(r=>r.ok()&&r.url().endsWith("/api/profile/update"));
      await save.focus();await save.press("Enter");
      await posted;
      await page.getByText("Character settings saved. New conversations use these changes.").waitFor();
    }
    await saveRule("Kah-rath");
    const summary=page.locator("#pronunciationRehearsal > summary");
    await summary.press("Enter");
    const input=page.locator("#rehearsalLine"),render=page.getByRole("button",{name:"Render a rehearsal",exact:true});
    const player=page.getByLabel("Pronunciation rehearsal playback");
    const ready=page.getByText("Ready to listen · Ready Voice",{exact:true});
    await input.fill(line);
    const requested=()=>page.waitForResponse(r=>r.ok()&&r.url().endsWith(path));
    const first=requested();
    await render.focus();await render.press("Enter");await first;
    await ready.waitFor();
    assert.equal(await input.inputValue(),line);
    assert(await player.evaluate(p=>p.paused));
    assert.equal(await page.evaluate(()=>rehearsalStarts),0,"Rendering may not start playback.");
    await player.scrollIntoViewIfNeeded();
    const box=await player.boundingBox();
    await page.mouse.click(box.x+16,box.y+box.height/2);
    await page.waitForFunction(()=>{const p=document.querySelector("#rehearsalPlayer");return !p.paused&&p.currentTime>.05;});
    assert.equal(await page.evaluate(()=>rehearsalStarts),1);

    // A rejected save must not change the listening source or its validity.
    const originalUrl=await player.getAttribute("src");
    await terms.fill("Qarath = ");
    const rejected=page.waitForResponse(r=>r.status()===400&&r.url().endsWith("/api/profile/update"));
    await save.focus();await save.press("Enter");
    const failure=await (await rejected).json();
    await page.getByText(failure.error,{exact:true}).waitFor();
    assert.equal(await player.getAttribute("src"),originalUrl);
    assert(await player.isVisible() && await player.evaluate(p=>!p.paused));

    // Confirmed rule save while a previous rehearsal is audible invalidates that clip.
    await saveRule("KAY-rath");
    assert(await player.evaluate(p=>p.paused&&!p.hasAttribute("src")),
      `${width}px: obsolete ready rehearsal survived the saved rule change`);
    assert(await player.isHidden());
    await render.focus();await render.press("Enter");
    await old.seen();
    assert.deepEqual(actualRenders,[spokenOld,spokenNew]);
    await saveRule("Kah-rath");
    old.release();await oldDone.seen();
    await page.waitForFunction(()=>!document.querySelector("#pronunciationRehearsal button").disabled);
    assert(await player.isHidden(),"An older delayed receipt must not install obsolete audio after saving another rule.");
    assert.deepEqual(actualRenders,[spokenOld,spokenNew],"A rule change cannot automatically queue a retry.");

    const newest=requested();
    await render.press("Enter");await newest;await ready.waitFor();
    assert.deepEqual(actualRenders,[spokenOld,spokenNew,spokenOld]);
    assert.equal(await input.inputValue(),line);
    assert.equal(await page.evaluate(()=>rehearsalStarts),1,"Saving or rendering newer audio cannot auto-play it.");
    await render.press("Enter");
    await closed.seen();
    // Native details may coalesce toggle notifications from these two real
    // activations; a previously closed render must not outlive either scope.
    const affected=closeScope==="rehearsal"?summary:closeScope==="profile"
      ? page.getByText("Edit this character’s private profile",{exact:true})
      : page.locator("#liveSettings > summary");
    const toggled=await affected.evaluate(control=>{
      const detail=control.parentElement;
      control.click();
      const closed=!detail.open;
      control.click();
      return {closed,reopened:detail.open};
    });
    assert.deepEqual(toggled,{closed:true,reopened:true});
    closed.release();await closedDone.seen();
    await page.waitForFunction(()=>!document.querySelector("#pronunciationRehearsal button").disabled);
    assert(await player.isHidden(),"A response from the closed rehearsal must not reappear.");
    assert(await player.evaluate(p=>p.paused&&!p.hasAttribute("src")));
    assert.equal(await input.inputValue(),line);
    assert.equal(actualRenders.length,4,"Reopening must not automatically retry a dismissed render.");
    const explicitLatest=requested();
    await render.press("Enter");await explicitLatest;await ready.waitFor();
    assert.deepEqual(actualRenders,[spokenOld,spokenNew,spokenOld,spokenOld,spokenOld]);
    assert(await player.evaluate(p=>p.paused&&p.hasAttribute("src")),
      "A newer explicitly requested rehearsal must survive the previous closure.");
    assert.equal(await page.evaluate(()=>rehearsalStarts),1,"New rendering may not automatically play audio.");
    await page.evaluate(()=>{shortenRehearsalDeadline=true;});
    await render.press("Enter");
    await stalled.seen();
    // The exact host render returned; hold just its browser delivery until
    // after the bounded wait and next manually requested result finishes.
    await page.waitForFunction(()=>!document.querySelector("#pronunciationRehearsal button").disabled,
      undefined,{timeout:4500});
    assert(await page.evaluate(()=>observedRehearsalDeadline>=180000));
    await page.getByText("Didn’t receive the rehearsal audio in time. No retry was sent. Check DexDiffusion Job Center before rendering again.",
      {exact:true}).waitFor();
    assert(await player.isHidden()&&await player.evaluate(p=>!p.hasAttribute("src")));
    assert.equal(actualRenders.length,6,"Browser deadline must not start a replacement job.");
    const next=requested();
    await render.press("Enter");await next;await ready.waitFor();
    const currentUrl=await player.getAttribute("src");
    stalled.release();await stalledDone.seen();
    assert.equal(await player.getAttribute("src"),currentUrl,"late receipt cannot overwrite the explicit new clip");
    assert.equal(actualRenders.length,7);
    assert.equal(await page.evaluate(()=>rehearsalStarts),1,"Neither late audio nor explicit re-render auto-plays.");
    assert.equal(await page.evaluate(()=>micOpens),0);
    assert.deepEqual(writes,[]);
    assert.deepEqual(errors,[]);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    return {width,closeScope,newerExplicitRequestSurvived:true,failedSaveKeptValidPlayback:true,oldAndNewSavedRulesUsed:true,obsoletePlayerRevoked:true,lateReceiptDiscarded:true,
      receiptDeadlineReleasesControls:true,lateCannotReplaceFreshClip:true,manualPlayOnly:true,noMicAssignmentOrApproval:true};
  }finally{old.release();closed.release();stalled.release();await page.close();}
}

(async()=>{
  const child=spawn("python3",["tests/pronunciation_saved_rules_fixture.py"],{
    stdio:["ignore","pipe","inherit"],env:{...process.env,PYTHONPATH:".:tests",PYTHONDONTWRITEBYTECODE:"1"},
  });
  const exited=once(child,"exit"),rows=createInterface({input:child.stdout});
  let browser;
  try{
    const fixture=await Promise.race([once(rows,"line").then(([line])=>JSON.parse(line)),
      exited.then(()=>{throw Error("Exact approved pronunciation fixture did not start.");})]);
    const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
    browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
      args:[...(helper?.args??[]),"--no-sandbox","--mute-audio"]});
    const result=[];
    for(const [width,scope] of [[1120,"rehearsal"],[390,"profile"],[720,"settings"]]){
      result.push(await check(browser,fixture,width,scope));
    }
    console.log(JSON.stringify({syntheticFixtureOnly:true,pronunciationRehearsal:result}));
  }finally{
    if(browser)await browser.close();
    child.kill("SIGTERM");rows.close();
    const [code,signal]=await exited;
    assert(code===0&&signal===null,"Fixture did not confirm unchanged recording/store/binding.");
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
