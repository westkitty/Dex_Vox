"use strict";
// Local consent lifecycle proof with actual browser media and exact synthetic fixture WAVs.
const assert=require("node:assert/strict");
const {spawn}=require("node:child_process");
const {once}=require("node:events");
const {createInterface}=require("node:readline");
const {createHash}=require("node:crypto");
const {chromium}=require("playwright");

function gate(){
  let release,arrive;
  const wait=new Promise(resolve=>{release=resolve;});
  const entered=new Promise(resolve=>{arrive=resolve;});
  return {wait,release,arrive,async seen() {
    let timer;
    try{
      return await Promise.race([entered,new Promise((_,reject)=>{
        timer=setTimeout(()=>reject(Error("The fixture response was not held.")),7500);
      })]);
    }finally{clearTimeout(timer);}
  }};
}

async function check(browser,origin,width){
  const page=await browser.newPage({viewport:{width,height:900}});
  page.setDefaultTimeout(8000);
  const errors=[],requests=[],preview=gate(),playedEnd=gate();
  const recoveredTickets=new Set(),apiPath="/api/signature/";
  let previews=0,ends=0;
  page.on("pageerror",e=>errors.push(e.name));
  page.on("request",request=>{
    const {pathname}=new URL(request.url());
    if(request.method()==="POST")requests.push(pathname);
  });
  await page.addInitScript(()=>{
    window.micOpens=0;window.signaturePlays=0;
    navigator.mediaDevices.getUserMedia=()=>{micOpens++;throw Error("This fixture is not a recording path.");};
    document.addEventListener("play",event=>{
      if(event.target.id==="signatureAudio")signaturePlays++;
    },true);
  });
  await page.route("**/*",async route=>{
    const url=new URL(route.request().url());
    if(url.origin!==origin&&url.protocol!=="blob:")return route.abort();
    if(url.pathname===apiPath+"cancel"){
      const response=await route.fetch();
      if(response.ok())recoveredTickets.add(route.request().postDataJSON().ticket);
      return route.fulfill({response});
    }
    if(url.pathname===apiPath+"preview"){
      const result=await route.fetch(),body=await result.json();
      assert(result.ok());
      assert.equal(body.sha256,route.request().postDataJSON().sha256);
      assert.equal(createHash("sha256").update(Buffer.from(body.wav,"base64")).digest("hex"),body.sha256);
      if(++previews===1){preview.arrive(body.ticket);await preview.wait;}
      try{await route.fulfill({response:result});}catch(e){if(previews!==1)throw e;}
      return;
    }
    if(url.pathname===apiPath+"ended"&&++ends===1){
      const result=await route.fetch();
      assert(result.ok()&&(await result.json()).ready===true);
      playedEnd.arrive(route.request().postDataJSON().ticket);
      await playedEnd.wait;
      try{await route.fulfill({response:result});}catch{/* UI cancels the obsolete consent receipt */}
      return;
    }
    return route.continue();
  });

  try{
    await page.goto(origin);
    const panel=page.locator("#signatureReferences");
    const selector=panel.getByLabel("Character",{exact:true});
    const play=panel.getByRole("button",{name:"Play exact take",exact:true});
    const audio=page.locator("#signatureAudio"),save=panel.getByRole("button",{name:"Save reference",exact:true});
    const heard=panel.getByRole("checkbox");
    const ready=panel.getByText("Playback finished. Name the reference and confirm that you listened.",{exact:true});
    const direct=(action,data)=>page.request.post(origin+apiPath+action,{
      headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},data,
    });
    async function isRetired(token){
      const response=await direct("ended",{ticket:token});
      return response.status()===400&&/expired or changed/.test((await response.json()).error);
    }

    await panel.getByText("Signature references",{exact:true}).press("Enter");
    await selector.selectOption("codec");
    await panel.locator("#signatureTake option").filter({hasText:"Reference fixture · Line 1"}).waitFor({state:"attached"});
    await play.focus();await play.press("Enter");
    const oldTicket=await preview.seen();
    const leaveScope=width===390;
    if(leaveScope){
      await panel.getByText("Signature references",{exact:true}).press("Enter");
      await page.waitForFunction(()=>!document.getElementById("signatureReferences").open);
    }else{
      await selector.selectOption("mabel");
      await panel.locator("#signatureTake option").filter({hasText:"Reference fixture · Line 2"}).waitFor({state:"attached"});
    }
    const canceled=page.waitForResponse(response=>response.ok()&&response.url().endsWith(apiPath+"cancel")&&
      response.request().postDataJSON().ticket===oldTicket,{timeout:1800}).then(()=>true,()=>false);
    preview.release();
    const acknowledged=await canceled;
    if(!acknowledged)assert(await isRetired(oldTicket),
      "Switching character orphaned a server-issued preview ticket when fetch was aborted.");
    assert(acknowledged&&recoveredTickets.has(oldTicket));
    assert(await isRetired(oldTicket),"The exact obsolete preview ticket must be canceled at the host.");
    assert.equal(await page.evaluate(()=>signaturePlays),0,"Obsolete preview may never attach or play.");
    assert(await audio.evaluate(a=>a.paused&&!a.hasAttribute("src")));
    assert(await save.isHidden());
    if(leaveScope){
      await panel.getByText("Signature references",{exact:true}).press("Enter");
      await selector.selectOption("mabel");
      await panel.locator("#signatureTake option").filter({hasText:"Reference fixture · Line 2"}).waitFor({state:"attached"});
    }

    // A genuine natural playback result is also scoped to its own selection.
    await play.focus();await play.press("Enter");
    const oldConsent=await playedEnd.seen();
    assert.equal(await page.evaluate(()=>signaturePlays),1,"New audio starts only after the explicit Play action.");
    assert(await save.isHidden(),"A network-held playback receipt is not owner consent.");
    const cancelEnded=page.waitForResponse(r=>r.ok()&&r.url().endsWith(apiPath+"cancel")&&
      r.request().postDataJSON().ticket===oldConsent);
    await selector.selectOption("codec");
    await cancelEnded;
    await panel.locator("#signatureTake option").filter({hasText:"Reference fixture · Line 1"}).waitFor({state:"attached"});
    playedEnd.release();
    assert(await audio.evaluate(a=>a.paused&&!a.hasAttribute("src")));
    assert(await save.isHidden() && await ready.isHidden());
    assert(await isRetired(oldConsent));
    // A new explicit review still works, but no owner approval has been given.
    await play.press("Enter");await ready.waitFor();
    assert.equal(await page.evaluate(()=>signaturePlays),2);
    assert.equal(await heard.isChecked(),false);
    assert(await save.isDisabled());
    await panel.getByText("Signature references",{exact:true}).press("Enter");
    await page.waitForFunction(()=>!document.getElementById("signatureAudio").hasAttribute("src"));
    assert.equal(await page.evaluate(()=>micOpens),0);
    assert(!requests.some(path=>/\/(?:save|approve|bind|record|import|start|render|remove)(?:\/|$)/.test(path)));
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(errors,[]);
    return {width,scope:leaveScope?"panel closed":"character changed",exactFixtureChecksum:true,obsoleteTicketCanceled:true,obsoleteConsentRejected:true,
      noAutomaticPlaybackOrSave:true,newExplicitReviewWorks:true,noMicOrAssignment:true};
  }finally{
    preview.release();playedEnd.release();await page.close();
  }
}

(async()=>{
  const proc=spawn("python3",["tests/signature_fixture_server.py"],{
    stdio:["ignore","pipe","inherit"],env:{...process.env,PYTHONPATH:".",PYTHONDONTWRITEBYTECODE:"1"},
  });
  const exited=once(proc,"exit"),lines=createInterface({input:proc.stdout});
  let browser;
  try{
    const [port]=await Promise.race([once(lines,"line"),
      exited.then(()=>{throw Error("The private signature fixture did not start.");})]);
    assert.match(port,/^\d+$/);
    const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
    browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
      args:[...(helper?.args??[]),"--no-sandbox","--mute-audio"]});
    const receipts=[];
    for(const width of [1120,390])receipts.push(await check(browser,"http://127.0.0.1:"+port,width));
    console.log(JSON.stringify({syntheticFixtureOnly:true,signatureRetirement:receipts}));
  }finally{
    if(browser)await browser.close();
    proc.kill("SIGTERM");lines.close();await exited;
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
