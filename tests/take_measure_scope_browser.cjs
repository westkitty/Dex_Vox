"use strict";
const assert=require("node:assert/strict");
const {spawn}=require("node:child_process");
const {once}=require("node:events");
const {createInterface}=require("node:readline");
const {createHash}=require("node:crypto");
const {chromium}=require("playwright");

function gate(){
  let release,entered;
  const wait=new Promise(r=>{release=r;}),ready=new Promise(r=>{entered=r;});
  return {wait,async reached(label){
    let timer;
    try{
      return await Promise.race([ready,new Promise((_,reject)=>{
        timer=setTimeout(()=>reject(Error("Fixture did not reach "+label)),7500);
      })]);
    }finally{clearTimeout(timer);}
  },release:()=>release(),entered:()=>entered()};
}

async function exercise(browser,fixture,width){
  const page=await browser.newPage({viewport:{width,height:850}});page.setDefaultTimeout(7500);
  const errors=[],posts=[],measured=[];
  page.on("pageerror",e=>errors.push(e.name));
  page.on("request",r=>{
    if(r.method()==="POST")posts.push(new URL(r.url()).pathname);
    if(r.method()==="POST"&&new URL(r.url()).pathname==="/api/take/measure")measured.push(r.postDataJSON());
  });
  await page.addInitScript(()=>{
    window.micOpens=0;navigator.mediaDevices.getUserMedia=()=>{micOpens++;throw Error("No microphone in the fixture.");};
  });
  const delayed=gate(), selection=gate(), delivery=gate();
  let measureRequests=0;
  await page.route("**/*",async route=>{
    const url=new URL(route.request().url());
    if(url.origin!==fixture.url)return route.abort();
    if(url.pathname==="/api/select"){
      selection.entered();await selection.wait;
    }
    if(url.pathname==="/api/take/measure"&&++measureRequests===2){
      let exact;
      try{
        exact=await route.fetch();
        delayed.entered();
        await delayed.wait;
        await route.fulfill({response:exact});
      }catch(e){if(!exact)throw e;}
      finally{delivery.entered();}
      return;
    }
    return route.continue();
  });
  try{
    await page.goto(fixture.url);
    const scenes=page.locator("#scenes");
    await scenes.locator("option").filter({hasText:"Exact measurement fixture"}).waitFor({state:"attached"});
    await scenes.selectOption(fixture.scene);
    await page.getByRole("heading",{name:"Exact measurement fixture",exact:true}).waitFor();
    const row=page.locator("#lines section.line").first();
    const summary=row.getByText("Check selected audio",{exact:true});
    const button=row.getByRole("button",{name:"Measure this take",exact:true});
    const report=row.locator("details").filter({has:page.getByText("Check selected audio",{exact:true})});
    const status=report.getByRole("status");
    const before=await (await page.request.get(fixture.url+"/api/scene/"+fixture.scene)).json();
    const raw=await page.request.get(fixture.url+"/audio/"+fixture.takes.clipped.id);
    assert.equal(createHash("sha256").update(await raw.body()).digest("hex"),fixture.takes.clipped.sha256);
    await summary.focus();await summary.press("Enter");
    await page.keyboard.press("Tab");
    assert(await button.evaluate(el=>el===document.activeElement));
    await page.keyboard.press("Space");
    await report.getByText("0.040 s",{exact:true}).waitFor();
    assert.deepEqual(await report.locator("dd").allTextContents(),
      ["0.040 s","0.00 dBFS","-6.02 dBFS","240","10 ms","20 ms","20 ms","30 ms"]);
    assert.deepEqual(await (await page.request.get(fixture.url+"/api/scene/"+fixture.scene)).json(),before,
      "Measurement must not mutate the scene or current selection.");

    await button.press("Enter");
    await delayed.reached("the late exact measurement");
    const select=page.getByLabel("Select take for line 1",{exact:true});
    await select.focus();await select.press("Home");
    await selection.reached("the pending take selection");
    assert.equal(await select.inputValue(),fixture.takes.moderate.id);
    delayed.release();await delivery.reached("the late measurement delivery");
    // Read while the new selection request is intentionally still pending
    // and the old DOM is connected. Baseline used to disclose the wrong take.
    const stale=await status.filter({hasText:"Measured original take"}).waitFor({timeout:600})
      .then(()=>true,()=>false);
    assert.equal(stale,false,`${width}px: stale take result displayed under the pending selection`);
    assert(await report.locator("dl").isHidden());
    selection.release();

    await page.waitForFunction(sha=>document.querySelector("#lines .line-meta")?.textContent.includes(sha),
      fixture.takes.moderate.sha256.slice(0,12));
    await summary.focus();await summary.press("Enter");
    await page.keyboard.press("Tab");assert(await button.evaluate(el=>el===document.activeElement));
    await page.keyboard.press("Enter");
    await report.getByText("0.050 s",{exact:true}).waitFor();
    assert.deepEqual(await report.locator("dd").allTextContents(),
      ["0.050 s","-12.04 dBFS","-16.02 dBFS","0","10 ms","20 ms","20 ms","30 ms"]);
    const second=await page.request.get(fixture.url+"/audio/"+fixture.takes.moderate.id);
    assert.equal(createHash("sha256").update(await second.body()).digest("hex"),fixture.takes.moderate.sha256);
    assert.deepEqual(measured,[fixture.takes.clipped,fixture.takes.clipped,fixture.takes.moderate]
      .map(({id,sha256})=>({take_id:id,sha256})));
    assert.equal(posts.filter(route=>route==="/api/select").length,1);
    assert(!posts.some(route=>/\/(?:import|start|finish|render|bind|approve)(?:\/|$)/.test(route)),posts);
    assert.equal(await page.evaluate(()=>micOpens),0);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(errors,[]);
    return {width,staleTakeRejected:true,measuredClippedSamples:240,measuredQuietMs:30,noAudioWrites:true};
  }finally{delayed.release();selection.release();await page.close();}
}

(async()=>{
  const proc=spawn("python3",["tests/take_measure_scope_fixture.py"],{
    stdio:["ignore","pipe","inherit"],env:{...process.env,PYTHONPATH:".",PYTHONDONTWRITEBYTECODE:"1"},
  });
  const exited=once(proc,"exit"),lines=createInterface({input:proc.stdout});
  let browser;
  try{
    const fixture=await Promise.race([once(lines,"line").then(([line])=>JSON.parse(line)),
      exited.then(()=>{throw Error("Private measurement fixture did not start.");})]);
    const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
    browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
      args:[...(helper?.args??[]),"--no-sandbox","--mute-audio"]});
    const receipts=[];
    // Each browser context resets the fixture's selected take explicitly.
    for(const width of [1120,390]){
      const client=await browser.newContext(),page=await client.newPage();
      await page.goto(fixture.url);
      const first=await (await page.request.get(fixture.url+"/api/scene/"+fixture.scene)).json();
      const line=first.lines[0];
      if(line.active!==fixture.takes.clipped.id){
        const restored=await page.request.post(fixture.url+"/api/select",{headers:{"X-Dex-Vox":"desk"},
          data:{line_id:line.id,take_id:fixture.takes.clipped.id}});
        assert(restored.ok(),"Fixture must restore its selected clipped take between contexts.");
      }
      await client.close();
      receipts.push(await exercise(browser,fixture,width));
    }
    console.log(JSON.stringify({syntheticOnly:true,recordingDeskAnalysis:receipts}));
  }finally{
    if(browser)await browser.close();
    proc.kill("SIGTERM");lines.close();
    const [code,signal]=await exited;
    assert(code===0&&signal===null,"Measurement fixture did not verify unchanged original bytes/store.");
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
