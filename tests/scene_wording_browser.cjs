"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    const page=await browser.newPage({viewport:{width:390,height:844}});
    page.setDefaultTimeout(8000);
    const errors=[],steps=[],writes=[];
    page.on("pageerror",error=>errors.push(error.message));
    page.on("request",request=>{
      const path=new URL(request.url()).pathname;
      if(request.method()==="POST"&&["/api/import","/api/render","/api/scene/edit","/api/finish","/api/select"].includes(path))writes.push(path);
    });
    await page.addInitScript(()=>{
      window.micAttempts=0;
      navigator.mediaDevices.getUserMedia=()=>{micAttempts++;throw Error("Unexpected capture.");};
    });
    let gateResolve,arrivedResolve,hold=true,routed=false;
    const gate=new Promise(r=>gateResolve=r), arrived=new Promise(r=>arrivedResolve=r);
    await page.route("**/api/scene/check-wording",async route=>{
      const data=route.request().postDataJSON();
      if(Number.isInteger(data.index))steps.push(data.index);
      if(hold&&Number.isInteger(data.index)){
        hold=false;
        const response=await route.fetch();
        routed=response.ok();arrivedResolve();
        await gate;
        try{await route.fulfill({response});}catch{} // the explicitly canceled request may already be gone
      }else await route.continue();
    });
    await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4343");
    await page.locator("#scenes option").filter({hasText:"Timeline fixture"}).waitFor({state:"attached"});
    await page.locator("#scenes").selectOption({label:"Timeline fixture"});
    await page.getByRole("heading",{name:"Timeline fixture",exact:true}).waitFor();
    const before=await page.locator("#lines textarea").evaluateAll(a=>a.map(v=>v.value));
    await page.getByText("Check scene wording",{exact:true}).click();
    const go=page.getByRole("button",{name:"Check selected takes",exact:true});
    await go.click();
    await Promise.race([arrived,new Promise((_,reject)=>{
      AbortSignal.timeout(8000).addEventListener("abort",()=>reject(Error("The wording review did not start a take.")),{once:true});
    })]);
    assert(routed,"First request completed on the actual fixture backend");
    await page.getByRole("button",{name:"Stop wording check",exact:true}).click();
    gateResolve();
    await page.getByText("Wording check stopped. No takes were changed.",{exact:true}).waitFor();
    assert.deepEqual(steps,[0],"Cancel must not enqueue a later take.");
    assert.equal(await page.locator("#sceneWordingResults > li").count(),0);
    assert(await go.evaluate(b=>b===document.activeElement));
    await go.click();
    await page.getByText("2 checked · 1 flagged · 0 inconclusive · 0 skipped. Nothing was changed.",{exact:true}).waitFor();
    assert.deepEqual(steps,[0,0,1]);
    await page.getByText("Line 1 · Listen for wording differences",{exact:true}).click();
    await page.getByText("Recognized: Selected selected.",{exact:true}).waitFor();
    await page.getByText("Line 2 · No wording differences flagged.",{exact:true}).waitFor();
    assert.deepEqual(await page.locator("#lines textarea").evaluateAll(a=>a.map(v=>v.value)),before);
    assert.equal(await page.evaluate(()=>micAttempts),0);
    assert.deepEqual(writes,[]);
    assert.deepEqual(errors,[]);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.locator("#scenes").selectOption({label:"The Empty Box"});
    await page.getByRole("heading",{name:"The Empty Box",exact:true}).waitFor();
    assert.equal(await page.locator("#sceneWordingResults > li").count(),0,"Scene changes must clear prior wording.");
    console.log("PASS: actual selected scene-take wording, ordered scan, cancel/no late results, correct review status, no changes or microphone.");
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
