"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,args:[...(helper?.args??[]),"--no-sandbox"]});
  try{
    const page=await browser.newPage({viewport:{width:390,height:844}});
    const errors=[];
    page.on("pageerror",e=>errors.push(e.message));
    await page.addInitScript(()=>{window.fixtureMic=0;navigator.mediaDevices.getUserMedia=()=>{fixtureMic++;throw Error("No capture");};});
    await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4519/");
    const panel=page.locator("#translateTextPanel");
    await panel.locator("summary").press("Enter");
    const direction=panel.getByLabel("Translation direction",{exact:true}), output=page.getByLabel("Draft translation");
    for(const [arrow,src,answer] of [
      ["en-es","The letter is ready.","La carta está lista."],["es-en","La carta está lista.","The letter is ready."]
    ]){
      await direction.selectOption(arrow);
      await page.getByLabel("Text to translate").fill(src);
      const receipt=page.waitForResponse(r=>r.url().endsWith("/api/translate-text"));
      await page.getByRole("button",{name:"Translate",exact:true}).press("Enter");
      const response=await receipt;
      assert.equal(response.status(),200);
      assert.equal(response.headers()["cache-control"],"no-store");
      await page.waitForFunction(expected=>document.querySelector("#translationOutput").value===expected,answer);
      assert.equal(await output.inputValue(),answer);
    }
    if(process.env.EVIDENCE_DIR)await panel.screenshot({path:process.env.EVIDENCE_DIR+"/translate-390.png"});
    assert.equal(await page.evaluate(()=>fixtureMic),0);
    assert.deepEqual(errors,[]);
    console.log("PASS: browser → actual bounded local HTTP route → synthetic pinned model in both directions.");
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
