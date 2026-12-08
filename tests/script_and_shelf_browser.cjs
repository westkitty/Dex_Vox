"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
 const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
  args:[...(h?.args??[]),"--no-sandbox"]});
 try{
  const p=await b.newPage({viewport:{width:390,height:880}});
  const errors=[];p.on("pageerror",e=>errors.push(e.message));
  await p.addInitScript(()=>{
   window.mic=0;navigator.mediaDevices.getUserMedia=()=>{window.mic++;throw Error("Unexpected capture");};
  });
  await p.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4316/");
  await p.locator("#talkView").waitFor({state:"visible"});
  await p.getByRole("button",{name:"Commands",exact:true}).focus();
  await p.keyboard.press("Enter");
  await p.locator("#commandSearch").fill("script");
  await p.keyboard.press("ArrowDown");await p.keyboard.press("Enter");
  await p.waitForFunction(()=>document.activeElement?.id==="scriptSource");
  await p.locator("#scriptSource").fill("{");
  await p.getByRole("button",{name:"Preview script",exact:true}).click();
  await p.getByText("Invalid JSON.",{exact:false}).waitFor();
  assert.equal(await p.locator("#createScript").isDisabled(),true);
  const script={version:1,title:"Fixture import",lines:[{speaker:"dexgpt",text:"The receipt is intact.",gap_ms:600}]};
  await p.locator("#scriptSource").fill(JSON.stringify(script));
  await p.getByRole("button",{name:"Preview script",exact:true}).click();
  await p.getByText("Fixture import: 1 line.",{exact:false}).waitFor();
  assert(!await p.locator("#scenes option").allTextContents().then(x=>x.includes("Fixture import")));
  await p.getByRole("button",{name:"Create scene from preview",exact:true}).click();
  await p.getByText("Scene imported. No audio was rendered.",{exact:true}).waitFor();
  assert.equal(await p.locator("#sceneName").textContent(),"Fixture import");
  assert.equal(await p.locator("#lines .line").count(),1);
  await p.getByRole("button",{name:"Voice Shelf",exact:true}).click();
  await p.getByText("1 saved voice",{exact:true}).waitFor();
  await p.locator("#voiceSearch").fill("no result here");
  await p.getByText("No matching saved voices.",{exact:true}).waitFor();
  assert.equal(await p.getByRole("button",{name:"Assign to cast",exact:true}).isDisabled(),true);
  await p.locator("#voiceSearch").fill("Ready Voice");
  await p.getByText("1 saved voice",{exact:true}).waitFor();
  await p.locator('#savedVoices button[data-voice="ready-voice"]').click();
  await p.getByText("Ready Voice · Listen and confirm before assigning.",{exact:true}).waitFor();
  assert.equal(await p.locator("#manualReview").isChecked(),false);
  assert.equal(await p.evaluate(()=>window.mic),0);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  if(process.env.EVIDENCE_DIR)await p.screenshot({path:process.env.EVIDENCE_DIR+"/shelf-390.png",fullPage:true});
  assert.deepEqual(errors,[]);
  console.log("PASS: keyboard palette, read-only preview, atomic script creation, exact voice filter and manual approval.");
 }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
