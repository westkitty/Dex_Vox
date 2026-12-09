"use strict";
// Actual browser and localhost broker; a deterministic fixture supplies labels, not a real model.
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const {spawn}=require("node:child_process");
const {once}=require("node:events");
const {createInterface}=require("node:readline");
const {setTimeout:after}=require("node:timers/promises");

async function check(browser,base,width){
  const context=await browser.newContext({viewport:{width,height:860}}),page=await context.newPage();
  page.setDefaultTimeout(6000);
  const errors=[],sent=[],other=[];
  const path="/api/canon/advisory";
  page.on("pageerror",e=>errors.push(e.message));
  await page.addInitScript(()=>{
    window.canonMic=0;
    navigator.mediaDevices.getUserMedia=()=>{canonMic++;throw Error("No mic for text review.");};
  });
  let held=null,unblock=()=>{};
  await page.route("**/*",async route=>{
    const url=new URL(route.request().url());
    if(url.origin!==base){other.push(url.origin);return route.abort();}
    if(url.pathname!==path)return route.continue();
    sent.push(route.request().postDataJSON());
    if(!held)return route.continue();
    const current=held;held=null;
    const response=await route.fetch({timeout:5000});
    current.arrived(response.status());
    await current.wait;
    try{await route.fulfill({response});}catch{} // Browser may already have aborted the old request.
    current.done();
  });
  function hold(){
    let arrived,release,done;
    const ready=new Promise(r=>arrived=r), wait=new Promise(r=>release=r),finished=new Promise(r=>done=r);
    held={wait,arrived,done};unblock=release;
    const timeout=after(7500,null,{ref:false}).then(()=>{throw Error("Held advisory did not settle.");});
    // A bounded rejection is observed independently by whichever stage is still awaiting this hold.
    timeout.catch(()=>{});
    return {ready:()=>Promise.race([ready,timeout]),release,finished:()=>Promise.race([finished,timeout])};
  }
  const draft=page.getByLabel("Draft to check"),contract=page.getByLabel("Canon checklist JSON");
  const rules=page.getByLabel("Meaning boundaries, one per line");
  const ask=page.getByRole("button",{name:"Ask the private local model",exact:true});
  const initial="The bell sounded. The keeper lifted the seal.";
  const boundaries=["Never open the chamber while the bell rings.","Do not imply permission without clear evidence."];
  const advisoryStatus=page.locator("#canonAdvisoryStatus"), findings=page.locator("#canonAdvisoryFindings");
  const localStorageProof=()=>page.evaluate(()=>[Object.entries(localStorage),Object.entries(sessionStorage)]);
  try{
    await page.goto(base);
    const stored=await localStorageProof();
    await page.locator("#canonReview > summary").press("Enter");
    await contract.fill(JSON.stringify({version:1,rules:[{kind:"avoid",phrases:["open the chamber"]}]}));
    await draft.fill(initial);
    await context.setOffline(true);
    await page.getByRole("button",{name:"Check draft",exact:true}).press("Enter");
    await page.getByText("1 of 1 rules applied. No literal flags. Meaning and canon fidelity were not assessed.",
      {exact:true}).waitFor();
    assert.equal(sent.length,0,"literal check remains independent and offline");
    await page.locator("#canonAdvisory > summary").press("Enter");
    await rules.fill(boundaries.join("\n"));
    assert.equal(sent.length,0,"opening or typing does not request inference");

    await context.setOffline(false);
    const flagged=page.waitForResponse(r=>r.ok()&&new URL(r.url()).pathname===path);
    await ask.press("Enter");
    const first=await flagged;
    assert.equal(first.headers()["cache-control"],"no-store");
    assert.deepEqual(await first.json(),{version:1,advisory_only:true,boundaries_reviewed:2,
      findings:[{rule:1,signal:"possible_conflict"},{rule:2,signal:"uncertain"}]});
    assert.deepEqual(sent[0],{private_host_ack:true,draft:initial,boundaries});
    await page.getByText("Boundary 1: Possible conflict. Review it yourself.",{exact:true}).waitFor();
    await page.getByText("Boundary 2: Uncertain interpretation. Review it yourself.",{exact:true}).waitFor();
    assert.match(await advisoryStatus.textContent(),/does not verify meaning or approve canon/);
    assert.equal(await draft.inputValue(),initial);

    const pending=hold();
    await ask.press("Enter");
    assert.equal(await pending.ready(),200);
    await draft.fill("The room remained sealed.");
    assert(await findings.isHidden());
    assert.equal(await advisoryStatus.textContent(),"");
    const clean=page.waitForResponse(r=>r.ok()&&new URL(r.url()).pathname===path);
    await ask.press("Enter");await clean;
    await page.getByText("No advisory flags. This does not verify meaning or approve canon.",{exact:true}).waitFor();
    pending.release();await pending.finished();
    assert.equal(await findings.locator("li").count(),0,"old results cannot replace a new draft's response");

    await draft.fill("Unusable fixture response");
    await ask.press("Enter");
    await advisoryStatus.filter({hasText:"did not return a complete advisory"}).waitFor();
    assert(await findings.isHidden());
    assert.equal(sent.length,4,"there are no automatic retries");
    await page.locator("#characterPicker > summary").press("Enter");
    await page.locator('#characterOptions button[data-speaker="codec"]').press("Enter");
    assert.equal(await draft.inputValue(),"");
    assert.equal(await rules.inputValue(),"");
    assert.equal(await advisoryStatus.textContent(),"");
    assert.deepEqual(await localStorageProof(),stored);
    assert.deepEqual(other,[]);
    assert.equal(await page.evaluate(()=>canonMic),0);
    assert.deepEqual(errors,[]);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    console.log("PASS "+width+": offline literal, explicit private request, both human-review flags, no approval, malformed/late discarded, no saved data/mic.");
  }finally{unblock();await context.close();}
}

(async()=>{
  const child=spawn("python3",["tests/canon_advisory_fixture.py"],{
    stdio:["ignore","pipe","inherit"],env:{...process.env,PYTHONPATH:".",PYTHONDONTWRITEBYTECODE:"1"},
  });
  const exited=once(child,"exit"),rows=createInterface({input:child.stdout});
  let browser;
  try{
    const {url}=await Promise.race([once(rows,"line").then(([line])=>JSON.parse(line)),
      exited.then(()=>{throw Error("The synthetic advisory broker did not open.");})]);
    const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
    browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
      args:[...(helper?.args??[]),"--no-sandbox"]});
    for(const width of [390,1280])await check(browser,url,width);
  }finally{
    if(browser)await browser.close();
    child.kill("SIGTERM");rows.close();
    const [code,signal]=await exited;
    assert(code===0&&signal===null,"Fixture did not confirm an unchanged synthetic store.");
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
