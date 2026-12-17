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
  const firstBox=()=>lines.first().getByRole("textbox",{name:"Dialogue for line 1"});
  await firstBox().fill("Unfinished dictation.");
  await p.locator("#scenes").selectOption({label:"The Empty Box"});
  await p.getByRole("heading",{name:"The Empty Box",exact:true}).waitFor();
  assert.notEqual(await firstBox().inputValue(),"Unfinished dictation.");
  await p.locator("#scenes").selectOption({label:"Timeline fixture"});
  await p.getByRole("heading",{name:"Timeline fixture",exact:true}).waitFor();
  assert.equal(await firstBox().inputValue(),"Unfinished dictation.");
  if(!await lines.first().locator(".script-edit").evaluate(e=>e.open))await lines.first().getByText("Edit script",{exact:true}).click();
  const draftPause=lines.first().getByRole("spinbutton",{name:"Pause after line 1 (ms)"});
  await draftPause.fill("321");
  await lines.nth(1).getByText("Edit script",{exact:true}).click();
  const anotherChange=p.waitForResponse(r=>r.url().endsWith("/api/scene/edit")&&r.ok());
  await lines.nth(1).getByRole("button",{name:"Move earlier"}).click();
  await anotherChange;
  await p.waitForFunction(()=>document.querySelector("#lines textarea")?.value==="Second take.");
  assert.equal(await lines.nth(1).locator("textarea").inputValue(),"Unfinished dictation.");
  assert.equal(await lines.nth(1).getByRole("spinbutton",{name:"Pause after line 2 (ms)",exact:true}).inputValue(),"321");
  await p.getByRole("button",{name:"Undo last script edit",exact:true}).click();
  await p.waitForFunction(()=>document.querySelector("#lines textarea")?.value==="Unfinished dictation.");
  await lines.first().getByRole("button",{name:/^Discard draft · line \d+$/}).click();
  assert.equal(await firstBox().inputValue(),"Selected take.");
  if(await lines.first().locator(".script-edit").evaluate(e=>e.open)){
    await lines.first().getByText("Edit script",{exact:true}).click();
  }
  const initial=await p.locator("#export").getAttribute("href");
  const change=async action=>{
   const previous=await lines.first().elementHandle();
   const result=p.waitForResponse(r=>r.url().endsWith("/api/scene/edit")&&r.ok());
   await action();
   await result;
   await p.waitForFunction(el=>!el.isConnected,previous);
   await previous.dispose();
  };
  await lines.first().getByText("Edit script",{exact:true}).click();
  await change(()=>p.getByRole("button",{name:/^Move later · line \d+$/}).click());
  assert.deepEqual(await snapshot(),["Second take.","Selected take."]);
  assert.equal((await p.request.get(new URL(initial,p.url()).href)).status(),400);
  await change(()=>p.getByRole("button",{name:"Undo last script edit",exact:true}).click());
  assert.deepEqual(await snapshot(),["Selected take.","Second take."]);
  await lines.first().getByText("Edit script",{exact:true}).click();
  await change(()=>p.getByRole("button",{name:/^Duplicate script only · line \d+$/}).click());
  assert.deepEqual(await snapshot(),["Selected take.","Selected take.","Second take."]);
  assert.equal(await lines.nth(1).getByRole("button",{name:/^Play take · line \d+$/}).count(),0);
  await change(()=>p.getByRole("button",{name:"Undo last script edit",exact:true}).click());
  await lines.first().getByText("Edit script",{exact:true}).click();
  await lines.first().getByRole("textbox",{name:"Dialogue for line 1"}).fill("Updated text.");
  await change(()=>p.getByRole("button",{name:/^Save dialogue and pause · line \d+$/}).click());
  assert.equal(await lines.first().getByRole("button",{name:/^Play take · line \d+$/}).count(),0);
  await change(()=>p.getByRole("button",{name:"Undo last script edit",exact:true}).click());
  assert.equal(await lines.first().getByRole("button",{name:/^Play take · line \d+$/}).count(),1);
  await lines.first().getByText("Edit script",{exact:true}).click();
  if(process.env.EVIDENCE_DIR)await lines.first().screenshot({path:process.env.EVIDENCE_DIR+"/scene-edit-390.png"});
  await change(()=>p.getByRole("button",{name:/^Remove from scene · line \d+$/}).click());
  assert.deepEqual(await snapshot(),["Second take."]);
  await change(()=>p.getByRole("button",{name:"Undo last script edit",exact:true}).click());
  assert.deepEqual(await snapshot(),["Selected take.","Second take."]);
  assert.equal(await p.locator("#export").getAttribute("href"),initial);
  // Hold the response, not the database write. New typing (even the old
  // server value) must remain when an earlier save is acknowledged.
  await lines.first().getByText("Edit script",{exact:true}).click();
  await firstBox().fill("Submitted wording.");
  await p.evaluate(()=>{
   const fetchOriginal=window.fetch;
   window.fetch=async(...args)=>{
    const response=await fetchOriginal(...args);
    if(args[0]!=="/api/scene/edit")return response;
    window.fetch=fetchOriginal;
    await new Promise(resolve=>{window.releaseDraftAck=resolve;});
    return response;
   };
  });
  await lines.first().getByRole("button",{name:"Save dialogue and pause"}).click();
  await p.waitForFunction(()=>typeof window.releaseDraftAck==="function");
  await firstBox().fill("Selected take.");
  await p.evaluate(()=>window.releaseDraftAck());
  await p.waitForFunction(()=>document.querySelector("#lines p[role=status]")?.textContent.startsWith("Unsaved"));
  assert.equal(await firstBox().inputValue(),"Selected take.");
  await change(()=>p.getByRole("button",{name:"Undo last script edit",exact:true}).click());
  assert.equal(await p.locator("#export").getAttribute("href"),initial);
  await firstBox().fill("Keep this draft.");
  await p.getByLabel("Select take for line 1").selectOption({index:0});
  const conflict=lines.first().getByText("Saved text or pause changed elsewhere.",{exact:false});
  await conflict.waitFor();
  assert.equal(await firstBox().inputValue(),"Keep this draft.");
  assert.equal(await lines.first().getByRole("button",{name:"Save dialogue and pause"}).isDisabled(),true);
  await lines.first().getByRole("button",{name:"Keep my draft"}).click();
  assert.equal(await lines.first().getByRole("button",{name:"Save dialogue and pause"}).isEnabled(),true);
  await lines.first().getByRole("button",{name:"Discard draft"}).click();
  assert.equal(await firstBox().inputValue(),"Original take.");
  await p.getByLabel("Select take for line 1").selectOption({index:1});
  await p.waitForFunction(path=>document.querySelector("#export").getAttribute("href")===path,initial);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.deepEqual(errors,[]);
  console.log("PASS: scene edit, draft isolation, delayed save, conflict, exact timing, take preservation, and undo at 390px.");
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
