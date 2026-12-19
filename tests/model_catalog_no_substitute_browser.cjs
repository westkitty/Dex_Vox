"use strict";
const assert=require("node:assert/strict"),{chromium}=require("playwright");
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM,args:["--no-sandbox"]});
 try {
  for(const width of [390,1280]){
   const page=await browser.newPage({viewport:{width,height:844}});
   const calls=[],errors=[];let alternative=true;
   page.on("pageerror",e=>errors.push(e.message));
   if(process.env.BASELINE_SCRIPT)await page.route("**/live-settings.js",r=>r.fulfill({path:process.env.BASELINE_SCRIPT,contentType:"text/javascript"}));
   await page.addInitScript(()=>{window.mics=0;navigator.mediaDevices.getUserMedia=()=>{window.mics++;throw Error("not allowed in fixture");};});
   await page.route("**/api/live/models",r=>{
     calls.push("catalog");return r.fulfill({json:{default:"test",installed:alternative?["test:latest","second:latest"]:["test:latest"]}});
   });
   await page.route("**/api/live/prepare-model",r=>{
    const {model}=r.request().postDataJSON();calls.push("prepare "+model);
    return r.fulfill({json:{loaded:model,idle_seconds:75,inference_preset:"standard"}});
   });
   await page.route("**/api/live/start",r=>{calls.push("start");return r.abort();});
   await page.goto(process.env.DEX_TEST_URL);await page.getByRole("button",{name:"Live Talk",exact:true}).click();
   const pane=page.locator("#modelSettings");await pane.locator("summary").click();
   const model=pane.locator("#liveModel"), refresh=pane.getByRole("button",{name:"Refresh installed models"});
   const msg=pane.locator("#modelControls > p[role=status]:not([hidden])");
   await model.locator("option[value='second:latest']").waitFor({state:"attached"});
   await model.selectOption("second:latest");await msg.getByText("second:latest · Ready to talk",{exact:true}).waitFor();
   alternative=false;
   const refreshResponse=page.waitForResponse(r=>r.url().endsWith("/api/live/models"));
   await refresh.click();await refreshResponse;
   await page.waitForFunction(()=>!Array.from(document.querySelectorAll('button')).find(el=>el.textContent==="Refresh installed models")?.disabled);
   assert.equal(await model.inputValue(),"second:latest","explicit selection must not be replaced by default");
   await msg.getByText(/Choose another model before starting/).waitFor();
   const before=calls.length;
   const refused=await page.evaluate(()=>window.voxLive.waitForModel().then(()=>"resolved",e=>e.message));
   assert.match(refused,/Choose another model/);
   assert.deepEqual(calls.slice(before),[],"missing explicit model must not warm or start another model");
   alternative=true;await refresh.click();
   await msg.getByText(/Choose a model to load/).waitFor();
   assert.equal(await model.inputValue(),"second:latest");
   assert.equal(calls.at(-1),"catalog","restored alternative must not load automatically");
   alternative=false;await refresh.click();await msg.getByText(/Choose another model before starting/).waitFor();
   await model.selectOption("");
   await msg.getByText("test · Ready to talk",{exact:true}).waitFor();
   assert.equal(calls.at(-1),"prepare test");
   alternative=true;
   await refresh.click();await model.locator("option[value='second:latest']").waitFor({state:"attached"});
   await model.selectOption("second:latest");await msg.getByText("second:latest · Ready to talk",{exact:true}).waitFor();
   assert.deepEqual(errors,[]);assert(!calls.includes("start"));assert.equal(await page.evaluate(()=>window.mics),0);
   await page.close();
  }
  console.log("PASS browser 390/1280: no model substitution on disappearance; explicit default and return succeed; no mic or sessions.");
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exit(1);});
