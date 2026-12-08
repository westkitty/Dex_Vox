"use strict";
const assert=require("node:assert/strict");
const {readFile}=require("node:fs/promises");
const {chromium}=require("playwright");
(async()=>{
  const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,args:[...(h?.args??[]),"--no-sandbox"]});
  try {
    const page=await b.newPage({viewport:{width:390,height:844},acceptDownloads:true});
    page.setDefaultTimeout(8000);
    const errors=[];page.on("pageerror",e=>errors.push(e.message));page.on("dialog",d=>d.accept());
    const base=process.env.DEX_TEST_URL, headers={"content-type":"application/json","X-Dex-Vox":"desk"};
    await page.goto(base);
    await page.locator("#talkView").waitFor({state:"visible"});
    await page.locator("#liveSettings > summary").click();
    await page.getByText("Edit this character’s private profile",{exact:true}).click();
    await page.waitForFunction(()=>document.querySelector("#profilePrompt").value.length>0);
    const panel=page.locator("#portableSettings");
    await panel.locator("summary").click();
    const download=async()=>{
      const promise=page.waitForEvent("download");
      await panel.getByRole("button",{name:"Download settings JSON",exact:true}).click();
      const result=await promise;
      return JSON.parse(await readFile(await result.path(),"utf8"));
    };
    const minimum=await download();
    assert.deepEqual(minimum,{format:"dex-vox-character-settings",version:1,settings:{response_policy:"standard"}});
    await page.locator("#portablePrompt").check();
    const withPrompt=await download();
    assert.deepEqual(Object.keys(withPrompt.settings).sort(),["prompt","response_policy"]);
    assert.notEqual(withPrompt.settings.prompt,"");
    const original=await page.locator("#profilePrompt").inputValue();
    const before=await page.locator("#profileNoHistory").isChecked();
    const incoming={...minimum,settings:{response_policy:"brief",prompt:"Synthetic imported instructions."}};
    const file=page.locator("#portableFile");
    await file.setInputFiles({name:"incoming.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(incoming))});
    await panel.getByRole("button",{name:"Preview settings file",exact:true}).click();
    await panel.getByText("Review the change before applying. The current voice and privacy stay the same.").waitFor();
    assert.equal(await page.locator("#profilePrompt").inputValue(),original);
    assert.match(await page.locator("#portableIncoming").inputValue(),/Brief and direct[\s\S]*Synthetic imported/);
    if(process.env.DEX_REVIEW_DIR){
      await panel.screenshot({path:process.env.DEX_REVIEW_DIR+"/portable-narrow.png"});
      await page.setViewportSize({width:1440,height:960});
      await panel.screenshot({path:process.env.DEX_REVIEW_DIR+"/portable-desktop.png"});
      await page.setViewportSize({width:390,height:844});
    }
    await panel.getByRole("button",{name:"Apply to this character",exact:true}).click();
    await panel.getByText("Settings applied. New conversations use them.").waitFor();
    assert.equal(await page.locator("#responsePolicy").inputValue(),"brief");
    assert.equal(await page.locator("#profilePrompt").inputValue(),incoming.settings.prompt);
    assert.equal(await page.locator("#profileNoHistory").isChecked(),before);
    const codec=await (await page.request.post(base+"/api/profile/read",{headers,data:{speaker:"codec"}})).json();
    assert.equal(codec.settings.response_policy,"standard");
    assert.notEqual(codec.settings.prompt,incoming.settings.prompt);
    assert.deepEqual(errors,[]);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    console.log("PASS: private-minimum file, explicit content opt-in, read-only preview, and guarded application to one character.");
  }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
