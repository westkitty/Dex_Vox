"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs/promises");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
 const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
   args:[...(helper?.args??[]),"--no-sandbox"]});
 try{
  const p=await browser.newPage({viewport:{width:390,height:900},acceptDownloads:true});
  const errors=[];p.on("pageerror",error=>errors.push(error.message));
  const base=process.env.DEX_TEST_URL||"http://127.0.0.1:4343";
  await p.goto(base);
  await p.locator("#scenes").locator("option").filter({hasText:"Timeline fixture"}).waitFor({state:"attached"});
  await p.locator("#scenes").selectOption({label:"Timeline fixture"});
  await p.getByRole("heading",{name:"Timeline fixture",exact:true}).waitFor();
  await p.getByText("Timeline and captions",{exact:true}).click();
  const initial=await p.locator("#captionJson").getAttribute("href");
  const getCaption=async()=>{
   const event=p.waitForEvent("download");
   await p.getByRole("link",{name:"Exact timing JSON",exact:true}).click();
   return JSON.parse(await fs.readFile(await (await event).path(),"utf8"));
  };
  const before=await getCaption();
  const packageEvent=p.waitForEvent("download");
  const zipLink=p.getByRole("link",{name:"Download production ZIP",exact:true});
  const initialZip=await zipLink.getAttribute("href");
  await zipLink.click();
  const zip=await fs.readFile(await (await packageEvent).path());
  assert.equal(zip.readUInt32LE(0),0x04034b50);
  assert.equal(before.cues[0].caption,"Selected take.");
  assert.equal(before.cues[1].start_sample,7801);
  const mix=await p.request.get(base+(await p.locator("#export").getAttribute("href")));
  assert.equal(mix.status(),200);
  assert.equal((await mix.body()).readUInt32LE(40)/2,before.total_samples);
  await p.getByRole("button",{name:"Play scene from line 2",exact:true}).click();
  await p.waitForFunction(offset=>document.querySelector("#player").currentTime>=offset,7801/24000-.02);
  const change=p.waitForResponse(r=>r.url().includes("/api/scene/")&&r.ok());
  await p.getByLabel("Select take for line 1").selectOption({index:0});
  await change;
  await p.waitForFunction(path=>document.querySelector("#captionJson").getAttribute("href")!==path,initial);
  assert.equal((await p.request.get(base+initial)).status(),400);
  assert.equal((await p.request.get(base+initialZip)).status(),400);
  assert.equal(await p.locator("#listenDock").isVisible(),false);
  const after=await getCaption();
  assert.equal(after.cues[0].caption,"Original take.");
  assert.equal(after.cues[1].start_sample,5401);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.deepEqual(errors,[]);
  if(process.env.EVIDENCE_DIR)await p.locator("#sceneView").screenshot({path:process.env.EVIDENCE_DIR+"/timeline-390.png"});
  console.log("PASS: scene timeline and exact captions follow a selected retake, WAV sample count matches, and stale export is refused.");
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
