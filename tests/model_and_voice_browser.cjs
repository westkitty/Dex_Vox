"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");

(async()=>{
  const b=await chromium.launch({executablePath:process.env.CHROMIUM,args:["--no-sandbox"]});
  try{
    const p=await b.newPage({viewport:{width:390,height:844}});
    const errors=[],prepared=[],finished=[],starts=[],binds=[];
    let refuseFirst=true;
    p.on("pageerror",e=>errors.push(e.message));
    await p.addInitScript(()=>{
      window.micRequests=0;
      navigator.mediaDevices.getUserMedia=()=>{window.micRequests++;throw Error("Unexpected microphone");};
    });
    await p.route("**/api/live/prepare-model",async r=>{
      const model=r.request().postDataJSON().model;
      prepared.push(model);
      if(refuseFirst){
        refuseFirst=false;
        return r.fulfill({status:400,json:{error:"Fixture host is still loading."}});
      }
      const response=await r.fetch();
      assert(response.ok(),"preparation must finish successfully before text chat");
      finished.push(model);
      await r.fulfill({response});
    });
    await p.route("**/api/live/start",async r=>{
      assert.equal(await p.getByText("Opening local text chat…",{exact:true}).count(),1,
        "announce the host opening phase after preparing the model");
      starts.push({model:r.request().postDataJSON().model,prepared:[...finished]});
      await r.continue();
    });
    await p.route("**/api/shelf/library",r=>r.fulfill({json:{
      profiles:[
        {id:"fixture-draft",name:"Tiger : the Shard-god",type:"designed",ready:true,approval:"draft",fingerprint:"b".repeat(16)},
        {id:"fixture-shard",name:"Shard-god Tiger",type:"designed",ready:true,approval:"approved",fingerprint:"a".repeat(16)},
        {id:"fixture-other",name:"Another Approved Voice",ready:true,approval:"approved",fingerprint:"c".repeat(16)},
      ],
      bindings:{},readiness:{},
    }}));
    await p.route("**/api/shelf/tiger-bind",r=>{binds.push(r.request().postDataJSON());return r.fulfill({json:{}});});
    await p.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4316");
    const textStart=p.getByRole("button",{name:"Chat by text",exact:true});
    await textStart.click();
    await p.waitForFunction(()=>document.querySelector("#textConversation")?.textContent.includes("Fixture host is still loading.")||
      document.body.innerText.includes("Fixture host is still loading."),{},{timeout:4000});
    assert.deepEqual(prepared,["test"],"cold default must be prepared without opening settings");
    assert.deepEqual(starts,[],"no session may start after preparation was declined");
    assert.equal(await p.evaluate(()=>window.micRequests),0);
    await textStart.click();
    await p.locator("#liveTranscriptInput").waitFor();
    assert.deepEqual(prepared,["test","test"]);
    assert.deepEqual(starts,[{model:"test",prepared:["test"]}]);
    await p.getByRole("button",{name:"End text conversation",exact:true}).click();
    await p.getByText("Text conversation closed.",{exact:true}).waitFor();
    prepared.length=finished.length=starts.length=0;
    await p.locator("#modelSettings summary").click();
    await p.locator('#liveModel option[value="second:latest"]').waitFor({state:"attached"});
    await p.locator("#liveModel").selectOption("second:latest");
    await p.getByText("Preparing second:latest…",{exact:true}).waitFor();
    await p.locator("#liveModel").selectOption("third:latest");
    await p.getByRole("button",{name:"Chat by text",exact:true}).click();
    await p.locator("#liveTranscriptInput").waitFor();
    assert.deepEqual(prepared,["second:latest","third:latest"]);
    assert.deepEqual(starts,[{model:"third:latest",prepared:["second:latest","third:latest"]}]);
    await p.getByText(/^Active model: third:latest\./).waitFor();
    assert(await p.locator("#liveModel").isDisabled());
    await p.getByRole("button",{name:"End text conversation",exact:true}).click();
    await p.locator("#characterPicker summary").click();
    await p.locator('#characterOptions button[data-speaker="tiger"]').click();
    await p.getByRole("button",{name:"Set up voice",exact:true}).click();
    const matches=p.locator("#savedVoices button");
    await matches.first().waitFor();
    assert.equal(await matches.first().getAttribute("data-voice"),"fixture-shard");
    assert.equal(await matches.first().getAttribute("aria-pressed"),"true");
    assert.equal(await p.locator("#voiceSearch").inputValue(),"");
    assert.equal(await p.locator("#manualReview").isChecked(),false);
    assert.deepEqual(binds,[]);
    await p.getByRole("button",{name:"Tiger : the Shard-god Draft",exact:true}).click();
    assert(await p.getByRole("button",{name:/^Assign voice to /}).isDisabled());
    assert.equal(await p.evaluate(()=>window.micRequests),0);
    assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
    assert.deepEqual(errors,[]);
    console.log("PASS: Warm latest selected local model before starting, show approved Tiger by name, block draft and require listening approval.");
  }finally{await b.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
