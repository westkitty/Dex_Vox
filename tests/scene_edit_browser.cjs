"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);

(async()=>{
 const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
   args:[...(helper?.args??[]),"--no-sandbox"]});
 try{
  const p=await browser.newPage({viewport:{width:390,height:900}});
  const errors=[];p.on("pageerror",error=>errors.push(error.message));
  await p.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4343");
  await p.locator("#scenes option").filter({hasText:"Timeline fixture"}).waitFor({state:"attached"});
  await p.locator("#scenes").selectOption({label:"Timeline fixture"});
  await p.getByRole("heading",{name:"Timeline fixture",exact:true}).waitFor();
  const lines=p.locator("#lines section");
  const snapshot=()=>lines.locator("textarea").evaluateAll(els=>els.map(e=>e.value));
  const initial=await p.locator("#export").getAttribute("href");
  const change=async action=>{
   const result=p.waitForResponse(r=>r.url().endsWith("/api/scene/edit")&&r.ok());
   await action();
   await result;
   await p.waitForFunction(()=>document.activeElement?.matches("#lines summary, #undoSceneEdit, #scenes"));
  };
  await lines.first().getByText("Edit script",{exact:true}).click();
  await change(()=>p.getByRole("button",{name:"Move later",exact:true}).click());
  assert.deepEqual(await snapshot(),["Second take.","Selected take."]);
  assert.equal((await p.request.get(new URL(initial,p.url()).href)).status(),400);
  await change(()=>p.getByRole("button",{name:"Undo last script edit",exact:true}).click());
  assert.deepEqual(await snapshot(),["Selected take.","Second take."]);
  await lines.first().getByText("Edit script",{exact:true}).click();
  await change(()=>p.getByRole("button",{name:"Duplicate script only",exact:true}).click());
  assert.deepEqual(await snapshot(),["Selected take.","Selected take.","Second take."]);
  assert.equal(await lines.nth(1).getByRole("button",{name:"Play take",exact:true}).count(),0);
  await change(()=>p.getByRole("button",{name:"Undo last script edit",exact:true}).click());
  await lines.first().getByText("Edit script",{exact:true}).click();
  await lines.first().getByRole("textbox",{name:"Dialogue for line 1"}).fill("Updated text.");
  await change(()=>p.getByRole("button",{name:"Save dialogue and pause",exact:true}).click());
  assert.equal(await lines.first().getByRole("button",{name:"Play take",exact:true}).count(),0);
  await change(()=>p.getByRole("button",{name:"Undo last script edit",exact:true}).click());
  assert.equal(await lines.first().getByRole("button",{name:"Play take",exact:true}).count(),1);
  await lines.first().getByText("Edit script",{exact:true}).click();
  if(process.env.EVIDENCE_DIR)await lines.first().screenshot({path:process.env.EVIDENCE_DIR+"/scene-edit-390.png"});
  await change(()=>p.getByRole("button",{name:"Remove from scene",exact:true}).click());
  assert.deepEqual(await snapshot(),["Second take."]);
  await change(()=>p.getByRole("button",{name:"Undo last script edit",exact:true}).click());
  assert.deepEqual(await snapshot(),["Selected take.","Second take."]);
  assert.equal(await p.locator("#export").getAttribute("href"),initial);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.deepEqual(errors,[]);
  console.log("PASS: scene edit, exact timing invalidation, take preservation, and undo at 390px.");
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
