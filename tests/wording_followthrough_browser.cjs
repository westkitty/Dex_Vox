"use strict";
// Loopback only, actual browser media events, and a six-second synthetic tone.
const assert=require("node:assert/strict");
const {spawn}=require("node:child_process");
const {once}=require("node:events");
const {createInterface}=require("node:readline");
const {createHash}=require("node:crypto");
const {chromium}=require("playwright");

async function check(browser,fixture,width){
  const page=await browser.newPage({viewport:{width,height:840}});
  page.setDefaultTimeout(8500);
  const requests=[],errors=[];
  page.on("pageerror",e=>errors.push(e.name));
  page.on("request",r=>requests.push({method:r.method(),path:new URL(r.url()).pathname}));
  await page.route("**/*",route=>new URL(route.request().url()).origin===fixture.url?route.continue():route.abort());
  await page.addInitScript(()=>{
    window.micOpens=0;navigator.mediaDevices.getUserMedia=()=>{micOpens++;throw Error("No microphone in a wording check.");};
  });
  try{
    await page.goto(fixture.url);
    await page.getByRole("button",{name:"Recording Desk",exact:true}).press("Enter");
    await page.locator("#scenes option").filter({hasText:"Discrepancy follow-through fixture"}).waitFor({state:"attached"});
    await page.locator("#scenes").selectOption(fixture.scene);
    await page.getByRole("heading",{name:"Discrepancy follow-through fixture",exact:true}).waitFor();
    const before=await (await page.request.get(fixture.url+"/api/scene/"+fixture.scene)).json();
    const sceneSummary=page.getByText("Check scene wording",{exact:true});
    await sceneSummary.focus();await sceneSummary.press("Enter");
    const run=page.getByRole("button",{name:"Check selected takes",exact:true});
    const report=page.getByText("Line 1 · Listen for wording differences",{exact:true});
    const takePlay=page.getByRole("button",{name:"Play this take",exact:true});
    const player=page.locator("#player");
    const audioPath="/audio/"+fixture.take;

    async function review(){
      const response=page.waitForResponse(r=>r.ok()&&new URL(r.url()).pathname==="/api/scene/check-wording"&&
        Number.isInteger(r.request().postDataJSON()?.index));
      await run.focus();await run.press("Enter");
      const value=await (await response).json();
      assert.equal(value.human_review,true);
      assert.equal(value.take_id,fixture.take);
      assert.equal(value.sha256,fixture.sha256);
      await report.waitFor();
      await report.focus();await report.press("Enter");
      await page.getByText("Recognized: Keep the lights off.",{exact:true}).waitFor();
    }
    async function playing(){
      await page.waitForFunction(audio=>{const p=document.querySelector("#player");
        return p.getAttribute("src")===audio && !p.paused && p.currentTime>.05;
      },audioPath);
    }

    await review();
    assert.equal(requests.filter(r=>r.path===audioPath).length,0,"Machine comparison must not auto-play a recording.");
    assert(await player.evaluate(p=>p.paused));
    await page.keyboard.press("Tab");
    assert(await takePlay.evaluate(b=>b===document.activeElement));
    await page.keyboard.press("Space");
    await playing();
    await report.press("Enter");
    await page.waitForTimeout(130);  // let the native details toggle event land
    assert(await player.evaluate(p=>p.paused&&!p.hasAttribute("src")),
      `${width}px: disclosed wording audio kept playing after its result was closed`);
    assert(await page.locator("#listenDock").isHidden());

    // The identical URL can also be played as an ordinary line take. Closing
    // wording must not interrupt playback it no longer owns.
    await report.press("Enter");
    await takePlay.press("Enter");await playing();
    await page.getByRole("button",{name:/^Play take · line \d+$/}).press("Enter");
    await playing();
    await sceneSummary.press("Enter");
    await page.waitForTimeout(130);
    assert(await player.evaluate(p=>!p.paused && p.hasAttribute("src")),
      "Closing wording must not stop the subsequent ordinary play of the same take.");

    await sceneSummary.press("Enter");
    await review();
    await takePlay.press("Enter");await playing();
    await page.locator("#scenes").selectOption({label:"The Empty Box"});
    await page.getByRole("heading",{name:"The Empty Box",exact:true}).waitFor();
    assert(await player.evaluate(p=>p.paused&&!p.hasAttribute("src")));
    assert(await page.locator("#listenDock").isHidden());
    assert.equal(await page.locator("#sceneWordingResults li").count(),0);

    const exact=await page.request.get(fixture.url+audioPath);
    assert.equal(createHash("sha256").update(await exact.body()).digest("hex"),fixture.sha256);
    assert.deepEqual(await (await page.request.get(fixture.url+"/api/scene/"+fixture.scene)).json(),before);
    assert(!requests.some(row=>row.method==="POST"&&/\/(?:import|start|select|edit|finish|render|bind|approve)(?:\/|$)/.test(row.path)));
    assert.equal(await page.evaluate(()=>micOpens),0);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(errors,[]);
    return {width,exactOriginalDigest:true,manualPlaybackOnly:true,collapseStoppedOwnedAudio:true,
      sceneExitStoppedOwnedAudio:true,ordinarySameTakeContinued:true,noWrites:true};
  }finally{await page.close();}
}

(async()=>{
  const fixtureProcess=spawn("python3",["tests/wording_followthrough_fixture.py"],{
    stdio:["ignore","pipe","inherit"],env:{...process.env,PYTHONPATH:".",PYTHONDONTWRITEBYTECODE:"1"},
  });
  const exited=once(fixtureProcess,"exit"),lines=createInterface({input:fixtureProcess.stdout});
  let browser;
  try{
    const fixture=await Promise.race([once(lines,"line").then(([line])=>JSON.parse(line)),
      exited.then(()=>{throw Error("The private wording fixture did not start.");})]);
    const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
    browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
      args:[...(helper?.args??[]),"--no-sandbox","--mute-audio","--autoplay-policy=no-user-gesture-required"]});
    const result=[];
    for(const width of [1120,390])result.push(await check(browser,fixture,width));
    console.log(JSON.stringify({syntheticFixtureOnly:true,wordingFollowThrough:result}));
  }finally{
    if(browser)await browser.close();
    fixtureProcess.kill("SIGTERM");lines.close();
    const [exitCode,signal]=await exited;
    assert(exitCode===0&&signal===null,"Fixture did not verify unchanged recording and store.");
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
