"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");

(async()=>{
  const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox"]});
  try{
    const page=await browser.newPage({viewport:{width:390,height:844}});
    const errors=[];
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
    const model=page.locator("#liveModel"),preset=page.getByRole("combobox",{name:"Reply budget"});
    assert.equal(await preset.inputValue(),"standard");
    await preset.selectOption("quick");
    await page.getByText("test · Ready to talk · Quick",{exact:true}).waitFor();
    await page.getByRole("button",{name:"Chat by text",exact:true}).click();
    await page.getByText("Active model: test:latest. Reply budget: Quick (56 output tokens).",{exact:true}).waitFor();
    assert.equal(await preset.isDisabled(),true);
    await page.locator("#liveTranscriptInput").fill("Fixture question.");
    await page.getByRole("button",{name:"Send text",exact:true}).click();
    await page.getByText("Actual fixture reply budget: 56 tokens.",{exact:true}).waitFor();
    await page.getByRole("button",{name:"End text conversation",exact:true}).click();
    await page.getByText("Text conversation closed.",{exact:true}).waitFor();
    assert.equal(await preset.isDisabled(),false);
    await preset.selectOption("extended");
    await page.getByText("test · Ready to talk · More room",{exact:true}).waitFor();
    await model.selectOption("embed:latest");
    await page.getByText(/did not confirm conversation support/).waitFor();
    assert.equal(await page.evaluate(()=>window.micRequests),0);
    assert.deepEqual(errors,[]);
    console.log("Inference presets: installed chat verified, exact 56-token payload, active lock, unsupported tag refused, mic untouched.");
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
