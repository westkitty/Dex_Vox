"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    for(const width of [390,1280]){
      const context=await browser.newContext({viewport:{width,height:844}}), page=await context.newPage();
      const requests=[], errors=[];
      page.on("pageerror",e=>errors.push(e.message));
      page.on("request",req=>requests.push([req.url(),req.postData()]));
      await page.addInitScript(()=>{
        window.micAttempts=0;
        navigator.mediaDevices.getUserMedia=()=>{micAttempts++;throw Error("Canon review requested the microphone.");};
      });
      const loaded=page.waitForResponse(r=>r.url().endsWith("/canon-review.js"));
      await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4510/");
      assert((await loaded).ok());
      const store=()=>page.evaluate(()=>[Object.entries(localStorage),Object.entries(sessionStorage)]);
      const baseline=await store();
      await context.setOffline(true);
      const panel=page.locator("#canonReview"), summary=panel.locator(":scope > summary"),
        contract=page.getByLabel("Canon checklist JSON"), draft=page.getByLabel("Draft to check"),
        run=page.getByRole("button",{name:"Check draft",exact:true}), result=page.locator("#canonResult");
      assert.equal(await panel.getAttribute("open"),null);
      await summary.focus();await summary.press("Enter");
      await panel.getByText("Checklist format",{exact:true}).press("Enter");
      assert.equal(await panel.locator(".canon-example").evaluate(e=>getComputedStyle(e).overflowWrap),"anywhere");
      const fixture={"version":1,"rules":[
        {"kind":"avoid","phrases":["synthetic privacy marker 9275"]},
        {"kind":"require","phrases":["correct wording"],"when":"unrelated cue"}
      ]};
      await contract.fill(JSON.stringify(fixture));await draft.fill("Synthetic privacy marker 9275.");
      assert.equal(await result.textContent(),"","pasting owner text must not automatically review");
      await run.focus();await run.press("Enter");
      await page.getByText("1 of 2 rules applied. 1 rule flagged. Meaning and canon fidelity were not assessed.",
        {exact:true}).waitFor();
      assert.equal(await page.locator("#canonFindings").textContent(),"Rule 1: avoid phrases found (1).");
      assert(!await result.textContent().then(text=>text.includes("privacy marker")));
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      if(process.env.EVIDENCE_DIR)await panel.screenshot({path:process.env.EVIDENCE_DIR+"/canon-"+width+".png"});
      await summary.press("Enter");
      await summary.press("Enter");
      assert.equal(await contract.inputValue(),"");
      assert.equal(await draft.inputValue(),"");
      assert.equal(await result.textContent(),"");
      await contract.fill(JSON.stringify(fixture));await draft.fill("Plain example.");
      await run.press("Enter");
      await page.getByText("1 of 2 rules applied. No literal flags. Meaning and canon fidelity were not assessed.",
        {exact:true}).waitFor();
      await contract.fill(JSON.stringify({version:1,rules:[{kind:"require",phrases:["later"],when:"unrelated cue"}]}));
      await run.press("Enter");
      await page.getByText("0 of 1 rules applied. No applicable rules. Meaning and canon fidelity were not assessed.",
        {exact:true}).waitFor();
      await page.getByRole("button",{name:"Clear draft and checklist",exact:true}).press("Enter");
      assert.equal(await draft.inputValue(),"");
      assert.equal(await contract.inputValue(),"");
      await draft.fill("Second synthetic privacy marker 9275.");
      await page.locator("#sceneTab").press("Enter");
      assert.equal(await draft.inputValue(),"");
      assert.equal(await panel.getAttribute("open"),null);
      assert.equal(await page.evaluate(()=>micAttempts),0);
      assert.deepEqual(await store(),baseline);
      assert(!requests.some(([url,body])=>/privacy(?:%20|\+| )marker/i.test(url+" "+(body||""))));
      assert.deepEqual(errors,[]);
      await context.close();
      console.log("PASS "+width+": loaded local asset, literal feedback offline, erased on close/clear/away, no private storage or mic.");
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
