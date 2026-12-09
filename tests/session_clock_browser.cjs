"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox","--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream",
      "--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE]});
  try {
    const page=await browser.newPage({viewport:{width:390,height:780}});
    page.setDefaultTimeout(7000);
    const errors=[];
    page.on("pageerror", error=>errors.push(error.message));
    await page.goto(process.env.DEX_TEST_URL);
    const start=page.getByRole("button",{name:"Start conversation",exact:true});
    const end=page.getByRole("button",{name:"End conversation",exact:true});
    const clock=page.locator("#liveSessionClock");
    assert(await clock.isHidden());
    await start.click();
    await clock.waitFor();
    assert.equal(await clock.getAttribute("datetime"),"PT0S");
    assert.equal(await clock.textContent(),"0:00");
    await page.waitForFunction(()=>document.getElementById("liveSessionClock").dateTime==="PT1S");
    // Alter wall-clock APIs without altering the browser’s monotonic timer.
    await page.evaluate(()=>{
      const original=Date.now;
      Date.now=()=>original()-3*60*60*1000;
    });
    await page.waitForFunction(()=>document.getElementById("liveSessionClock").dateTime==="PT2S");
    assert.equal(await clock.textContent(),"0:02");
    assert.equal(await clock.getAttribute("aria-label"),"Elapsed conversation: 0 minutes, 2 seconds");
    await Promise.all([page.waitForResponse(r=>r.url().endsWith("/api/live/close")&&r.ok()),end.click()]);
    assert(await clock.isHidden());
    assert.equal(await clock.getAttribute("datetime"),"PT0S");
    await page.waitForTimeout(1100);
    assert.equal(await clock.textContent(),"0:00","a detached timer may not overwrite the cleared clock");
    await start.click();
    await clock.waitFor();
    assert.equal(await clock.getAttribute("datetime"),"PT0S");
    assert.equal(await clock.textContent(),"0:00");
    await end.click();
    assert(await clock.isHidden());
    assert.deepEqual(errors,[]);
    console.log("PASS: real browser session clock advances monotonically, resets on teardown, and exposes accessible elapsed time.");
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
