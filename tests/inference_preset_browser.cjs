"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const {setTimeout:after}=require("node:timers/promises");

(async()=>{
  const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox"]});
  try{
    const page=await browser.newPage({viewport:{width:390,height:844}});
    const errors=[], preparation=[];
    page.setDefaultTimeout(5000);
    // Delay only the browser's receipt: the full loopback host operation is real.
    let holdExtended, releaseExtended;
    const extendedReceived=new Promise(resolve=>{holdExtended=resolve;});
    const allowExtended=new Promise(resolve=>{releaseExtended=resolve;});
    let holdOnce=true, shortLease=false, changedStandardReceipt="";
    await page.route("**/api/live/prepare-model",async route=>{
      const body=route.request().postDataJSON();
      preparation.push([body.model,body.inference_preset||"standard"]);
      if(holdOnce&&body.model==="test"&&body.inference_preset==="extended"){
        holdOnce=false;
        const result=await route.fetch({timeout:5000});
        holdExtended(result.status());
        await allowExtended;
        return route.fulfill({response:result});
      }
      if(changedStandardReceipt && !body.inference_preset){
        const change=changedStandardReceipt;
        changedStandardReceipt="";
        const response=await route.fetch({timeout:5000});
        assert.equal(response.status(),200);
        const payload=await response.json();
        assert.equal(payload.inference_preset,"standard");
        if(change==="missing")delete payload.inference_preset;
        else payload.inference_preset=change;
        return route.fulfill({response,json:payload});
      }
      if(shortLease){
        shortLease=false;
        const receipt=await route.fetch({timeout:5000});
        assert.equal(receipt.status(),200);
        const payload=await receipt.json();
        await after(1100);
        return route.fulfill({response:receipt,json:{...payload,idle_seconds:1}});
      }
      return route.continue();
    });
    page.on("pageerror",error=>errors.push(error.message));
    await page.addInitScript(()=>{
      window.micRequests=0;
      navigator.mediaDevices.getUserMedia=()=>{window.micRequests++;throw Error("Unexpected microphone.");};
    });
    await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:44322");
    await page.locator("#modelSettings summary").click();
    await page.getByRole("option",{name:"embed:latest",exact:true}).waitFor({state:"attached"});
    const rejection=await page.evaluate(async()=>{
      const result=[];
      for(const inference_preset of ["standard","quick","extended"]){
        for(const mode of [{path:"start",text_only:false},{path:"start",text_only:true},{path:"prepare-model"}]){
          const r=await fetch("/api/live/"+mode.path,{method:"POST",headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},
            body:JSON.stringify({speaker:"dexgpt",model:"alias:latest",text_only:mode.text_only,inference_preset})});
          result.push([r.status,(await r.json()).error]);
        }
      }
      return result;
    });
    assert(rejection.every(([status,reason])=>status===400&&/verified local model/.test(reason)));
    assert.equal(await page.locator("#liveModel option[value='alias:latest'],#liveModel option[value='unknown:cloud'],#liveModel option[value='missing-digest:latest']").count(),0);
    const model=page.locator("#liveModel"),preset=page.locator("#liveInferencePreset");
    assert.equal(await preset.inputValue(),"standard");
    await preset.selectOption("quick");
    await page.getByText("test · Ready to talk · Quick",{exact:true}).waitFor();
    await preset.selectOption("extended");
    assert.equal(await Promise.race([extendedReceived,after(6000,"timed out",{ref:false})]),200);
    await preset.selectOption("quick");
    releaseExtended();
    await page.getByText("test · Ready to talk · Quick",{exact:true}).waitFor();
    assert.deepEqual(preparation.slice(-3),[["test","quick"],["test","extended"],["test","quick"]],
      "an obsolete in-flight budget cannot strand the last choice");
    await page.getByRole("button",{name:"Chat by text",exact:true}).click();
    await page.getByText("Active model: test:latest. Reply length: Quick (up to about 42 words).",{exact:true}).waitFor();
    assert.equal(await preset.isDisabled(),true);
    await page.locator("#liveTranscriptInput").fill("Fixture question.");
    await page.getByRole("button",{name:"Send text",exact:true}).click();
    await page.getByText("Actual fixture reply budget: 56 tokens.",{exact:true}).waitFor();
    await page.getByRole("button",{name:"End text chat",exact:true}).click();
    await page.getByText("Text conversation closed.",{exact:true}).waitFor();
    assert.equal(await preset.isDisabled(),false);
    await preset.selectOption("extended");
    await page.getByText("test · Ready to talk · More room",{exact:true}).waitFor();
    await model.selectOption("embed:latest");
    await page.getByText(/did not confirm conversation support/).waitFor();
    await model.selectOption("");
    await page.getByText("test · Ready to talk · More room",{exact:true}).waitFor();
    assert.deepEqual(preparation.slice(-2),[["embed:latest","extended"],["test","extended"]],
      "a failed alternate model must not leave a stale error/receipt on the original model");
    await model.selectOption("second:latest");
    await page.getByText("second:latest · Ready to talk · More room",{exact:true}).waitFor();
    await page.getByRole("button",{name:"Chat by text",exact:true}).click();
    await page.getByText("Active model: second:latest. Reply length: More room (up to about 120 words).",{exact:true}).waitFor();
    await page.locator("#liveTranscriptInput").fill("Second fixture question.");
    await page.getByRole("button",{name:"Send text",exact:true}).click();
    await page.getByText("Actual fixture reply budget: 160 tokens.",{exact:true}).waitFor();
    await page.getByRole("button",{name:"End text chat",exact:true}).click();
    await page.getByText("Text conversation closed.",{exact:true}).waitFor();
    assert.equal(await page.evaluate(()=>window.micRequests),0);
    const preparationsBeforeReload=preparation.length;
    await page.reload();
    await page.locator("#modelSettings summary").click();
    await page.getByRole("option",{name:"second:latest",exact:true}).waitFor({state:"attached"});
    assert.equal(await model.inputValue(),"","reloading must not replace the configured default");
    assert.equal(await preset.inputValue(),"standard","reply budget is a next-conversation choice, not a saved account setting");
    assert.equal(preparation.length,preparationsBeforeReload,"reloading or opening settings doesn't warm a model");
    shortLease=true;
    await page.getByRole("button",{name:"Load selected model",exact:true}).click();
    await page.getByRole("status").filter({hasText:"The model may be idle. Load it again, or start a conversation."}).waitFor();
    assert.equal(preparation.length,preparationsBeforeReload+1,"expired preparation does not automatically retry");
    assert.equal(await page.getByText("test · Ready to talk",{exact:true}).count(),0);
    await page.getByRole("button",{name:"Load selected model",exact:true}).click();
    await page.getByText("test · Ready to talk",{exact:true}).waitFor();
    assert.equal(preparation.length,preparationsBeforeReload+2,"explicit retry obtains a new verified ready window");
    for(const faulty of ["quick","missing"]){
      changedStandardReceipt=faulty;
      await page.getByRole("button",{name:"Load selected model",exact:true}).click();
      await page.getByText("Couldn’t load test. The reply length was not confirmed.",{exact:true}).waitFor();
      assert.equal(await page.getByText("test · Ready to talk",{exact:true}).count(),0);
      await page.getByRole("button",{name:"Load selected model",exact:true}).click();
      await page.getByText("test · Ready to talk",{exact:true}).waitFor();
    }


    assert.equal(await page.evaluate(()=>window.micRequests),0);
    assert.deepEqual(errors,[]);
    console.log("Inference presets: two installed fixture models; exact 56/160-token payloads, in-flight and failed re-selection, reload defaults, active lock, no capture.");
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
