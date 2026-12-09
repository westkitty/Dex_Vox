"use strict";
const assert=require("node:assert/strict"),{chromium}=require("playwright");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
const png=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR2kAAAAASUVORK5CYII=","base64");
(async()=>{
 const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,args:[...(h?.args??[]),"--no-sandbox"]});
 try{
  const url=process.env.DEX_TEST_URL;
  for(const width of [390,1360]){
   const page=await browser.newPage({viewport:{width,height:850}});
   const errors=[];page.on("pageerror",e=>errors.push(e.message));
   await page.route("**/persona/dexgpt-magistrate.png",r=>r.fulfill(process.env.DEX_MAGISTRATE_FIXTURE_ART?
     {path:process.env.DEX_MAGISTRATE_FIXTURE_ART,contentType:"image/png"}:
     {body:png,contentType:"image/png"}));
   await page.goto(url);
   await page.locator('#magistratePortrait').waitFor();
   assert(await page.locator(".channel-art").isHidden());
   assert.equal(await page.locator("#liveIdentity").textContent(),"DexGPT");
   const rig=page.locator(".magistrate-rig"), anim=()=>rig.evaluate(e=>getComputedStyle(e).animationName);
   assert.equal(await anim(),"magistrate-hover");
   const before=await rig.evaluate(e=>getComputedStyle(e).transform);
   await page.waitForFunction(before=>getComputedStyle(document.querySelector(".magistrate-rig")).transform!==before,before);
   for(const [phase,motion] of [["Listening","listen"],["Thinking","think"],["Speaking","reply"],["Mic off","hover"]]){
    await page.locator(".channel").evaluate((e,v)=>e.dataset.phase=v,phase);
    assert.equal(await anim(),"magistrate-"+motion);
   }
   await page.emulateMedia({reducedMotion:"reduce"});assert.equal(await anim(),"none");
   await page.emulateMedia({reducedMotion:"no-preference"});assert.equal(await anim(),"magistrate-hover");
   await page.locator("#liveSettings > summary").click();
   await page.getByText("Migraine mode",{exact:true}).click();
   assert(await page.locator("#magistratePortrait").isHidden());
   await page.getByText("Migraine mode",{exact:true}).click();
   assert(await page.locator("#magistratePortrait").isVisible());
   if(process.env.DEX_MAGISTRATE_SCREENSHOT&&width===1360)await page.screenshot({path:process.env.DEX_MAGISTRATE_SCREENSHOT});
   assert(await page.evaluate(()=>document.documentElement.scrollWidth===innerWidth));
   await page.locator("#characterPicker summary").click();
   await page.locator('#characterOptions').locator('[data-speaker="codec"]').click();
   assert(await page.locator("#magistratePortrait").isHidden());
   assert(await page.locator(".channel-art").isVisible());
   assert.deepEqual(errors,[]);
   await page.close();
  }
  const missing=await browser.newPage();
  const absent=missing.waitForResponse(r=>r.url().endsWith("/persona/dexgpt-magistrate.png"));
  await missing.goto(url);assert.equal((await absent).status(),404);
  assert(await missing.locator(".channel-art").isVisible());
  assert(await missing.locator("#magistratePortrait").isHidden());
  console.log("PASS: pinned-art presentation, three distinct active motions, default/fallback, reduced motion, Migraine Mode, and cross-character isolation at 390px and 1360px.");
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
