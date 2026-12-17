"use strict";
// Keyboard and live-region proof against the existing localhost synthetic host.
const assert=require("node:assert/strict");
const {setTimeout:after}=require("node:timers/promises");
const {chromium}=require("playwright");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);

async function check(browser,width){
  const page=await browser.newPage({viewport:{width,height:760},reducedMotion:"reduce"});
  page.setDefaultTimeout(6000);
  const errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  await page.addInitScript(()=>{
    const open=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    window.focusFixtureStreams=[];window.focusFixtureRequests=0;window.focusFixtureDenied=false;
    navigator.mediaDevices.getUserMedia=async options=>{
      focusFixtureRequests++;
      if(focusFixtureDenied)throw new DOMException("Synthetic permission denial","NotAllowedError");
      const stream=await open(options);
      focusFixtureStreams.push(stream);return stream;
    };
  });
  const status=page.locator("#liveStatus"),start=page.locator("#liveStart"),end=page.locator("#liveEnd");
  const focused=id=>page.waitForFunction(id=>document.activeElement?.id===id,id,{timeout:3000});
  const selector=page.locator("#characterPicker > summary");
  const startPath="/api/live/start",closePath="/api/live/close";
  const nextClose=()=>page.waitForResponse(r=>r.ok()&&new URL(r.url()).pathname===closePath);
  let held=null,releaseGate=()=>{};
  await page.route("**"+startPath,async route=>{
    if(!held)return route.continue();
    const current=held;held=null;
    const actual=await route.fetch({timeout:5000});
    current.enter(actual.status());
    await current.wait;
    return route.fulfill({response:actual});
  });
  function hold(){
    let enter,release;
    const ready=new Promise(r=>{enter=r;}),wait=new Promise(r=>{release=r;});
    releaseGate=release;
    held={enter,wait};
    return {release,ready:()=>Promise.race([ready,after(6500,null,{ref:false})])};
  }
  try{
    await page.goto(process.env.DEX_TEST_URL);
    assert.equal(await status.getAttribute("role"),"status");
    assert.equal(await status.getAttribute("aria-live"),"polite");
    await page.keyboard.press("Tab");await page.keyboard.press("Enter");await focused("liveHeading");
    await page.keyboard.press("Tab");await focused("enterFocus");
    await page.keyboard.press("Tab");
    assert(await selector.evaluate(el=>el===document.activeElement));
    await page.keyboard.press("Tab");await focused("liveHeadphones");
    await page.keyboard.press("Tab");await focused("liveStart");

    const opening=hold();
    await page.keyboard.press("Enter");
    assert.equal(await opening.ready(),200,"an actual synthetic host Start returned before browser delivery");
    assert.equal(await page.evaluate(()=>document.activeElement?.id),"liveStatus",
      "ordinary keyboard Start must keep focus in the chamber while its button is unavailable");
    assert(await status.evaluate(el=>el.tabIndex===-1));
    assert.match(await status.textContent(),/Opening a local conversation/);
    assert.equal(await page.evaluate(()=>focusFixtureRequests),0,"capture waits for verified host receipt");
    opening.release();await focused("liveEnd");
    await status.filter({hasText:"Listening"}).waitFor();
    assert.equal(await status.getAttribute("tabindex"),null,"programmatic status target never becomes a tab stop");
    const closed=nextClose();await page.keyboard.press("Enter");await closed;
    await focused("liveStart");
    assert.match(await status.textContent(),/Conversation ended.*Mic off/);

    const another=hold();
    await page.keyboard.press("Space");
    assert.equal(await another.ready(),200);
    await focused("liveStatus");
    const persistent=page.locator("#enterFocus"), keepFocus=width>700;
    await (keepFocus?persistent:selector).focus();
    another.release();await end.waitFor();
    assert(await selector.isHidden(),"character selection is pre-call only");
    if(keepFocus)assert(await persistent.evaluate(el=>document.activeElement===el),
      "a late receipt cannot take focus from a still-visible control");
    else await focused("liveEnd");
    assert.equal(await status.getAttribute("tabindex"),null);
    const next=nextClose();await end.evaluate(button=>button.click());await next;
    if(keepFocus)assert(await persistent.evaluate(el=>document.activeElement===el),
      "End from outside the toolbar must not move another active target");
    else await focused("liveStart");
    await start.focus();await focused("liveStart");

    await page.evaluate(()=>{focusFixtureDenied=true;});
    const denied=nextClose();await page.keyboard.press("Enter");await denied;
    await focused("liveStart");
    await status.filter({hasText:"Microphone access was denied"}).waitFor();
    assert.equal(await start.getAttribute("aria-describedby"),"liveStatus conversationPrivacy");
    assert.equal(await page.evaluate(()=>focusFixtureRequests),3,"no retry or permission request occurs automatically");
    assert(await page.evaluate(()=>focusFixtureStreams.length===2&&focusFixtureStreams.every(
      stream=>stream.getTracks().every(track=>track.readyState==="ended"))));
    await page.evaluate(()=>{focusFixtureDenied=false;});
    await page.locator("#enterFocus").press("Enter");await focused("exitFocus");
    await page.keyboard.press("Tab");await focused("liveStart");
    await page.keyboard.press("Enter");await focused("liveEnd");
    const focusedClose=nextClose();await page.keyboard.press("Enter");await focusedClose;
    await focused("exitFocus");
    await page.keyboard.press("Escape");await focused("enterFocus");
    assert(await page.evaluate(()=>focusFixtureStreams.length===3&&focusFixtureStreams[2].getTracks().every(t=>t.readyState==="ended")));
    assert.deepEqual(errors,[]);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    console.log("PASS "+width+": ordinary keyboard Start → status → End → Start; no focus theft; denied input retains retry focus; Focus mode unchanged.");
  }finally{releaseGate();await page.close();}
}

(async()=>{
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox","--mute-audio","--use-fake-device-for-media-stream",
      "--use-fake-ui-for-media-stream","--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE]});
  try{for(const width of [390,1280])await check(browser,width);}
  finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
