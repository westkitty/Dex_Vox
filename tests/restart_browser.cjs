"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
 const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
  args:[...(helper?.args??[]),"--no-sandbox"]});
 try{
  const p=await browser.newPage({viewport:{width:390,height:900}});
  const errors=[];p.on("pageerror",e=>errors.push(e.message));
  await p.goto(process.env.DEX_TEST_URL);
  await p.getByRole("button",{name:"Recording Desk",exact:true}).click();
  await p.getByRole("heading",{name:"Interrupted renders",exact:true}).waitFor();
  await p.getByRole("button",{name:"Retry line 2 · Codec",exact:true}).click();
  await p.getByText("Retry complete. Previous takes are preserved.",{exact:true}).waitFor();
  await p.locator("#interruptedRenders").waitFor({state:"hidden"});
  assert.equal(await p.getByLabel("Select take for line 2").locator("option").count(),2);
  assert.deepEqual(errors,[]);
  console.log("PASS: interrupted render is listed, explicit retry completes, previous take remains selectable.");
 } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
