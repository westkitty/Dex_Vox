"use strict";
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);

(async()=>{
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,args:[...(helper?.args??[]),"--no-sandbox"]});
  try {
    for(const width of [390,1280]){
      const page=await browser.newPage({viewport:{width,height:750}});
      page.setDefaultTimeout(6000);
      const errors=[], probes=[], unintended=[];
      page.on("pageerror", e=>errors.push(e.message));
      page.on("request", r=>{ if(r.method()==="POST")unintended.push(new URL(r.url()).pathname); });
      await page.addInitScript(()=>{
        window.micRequests=0;
        navigator.mediaDevices.getUserMedia=()=>{window.micRequests++;throw Error("No capture during service checks");};
      });
      await page.route("**/api/readiness", route=>new Promise(resolve=>probes.push(async (json,status=200)=>{
        try{await route.fulfill({status,json});}finally{resolve();}
      })));
      await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4316/");
      await page.getByRole("button",{name:"Live Talk",exact:true}).click();
      const panel=page.locator("#serviceReadiness"), toggle=panel.locator("summary");
      const refresh=panel.getByRole("button",{name:"Refresh checks"});
      const rows=panel.locator("#serviceResults"), limits=panel.locator("#serviceLimits");
      const english={schema:1,speech_input:{languages:["en"],automatic_language_detection:false}};
      const ok={services:{ollama:{state:"available"},asr:{state:"configured"},voice_shelf:{state:"available"}},capabilities:english};
      await toggle.click();
      await refresh.waitFor();
      await rows.getByText("Checking…",{exact:true}).waitFor();
      await waitForProbe(probes,0);
      await probes[0](ok);
      await rows.getByText("Configured; not tested with audio",{exact:true}).waitFor();
      assert.match(await limits.textContent(),/English only/);
      await refresh.click();
      await waitForProbe(probes,1);
      await rows.getByText("Checking…",{exact:true}).waitFor();
      assert(!await rows.getByText("Available",{exact:true}).count(),"old green status must not look current");
      assert(await limits.isHidden(),"stale language metadata must not look current");
      await toggle.click();
      await toggle.click();
      await waitForProbe(probes,2);
      await probes[2]({services:{ollama:{state:"model_missing"},asr:{state:"not_configured"},voice_shelf:{state:"unavailable"}}});
      await rows.getByText("Configured model not found",{exact:true}).waitFor();
      await probes[1](ok);
      await rows.getByText("Not responding",{exact:true}).waitFor();
      await refresh.click();
      await waitForProbe(probes,3);
      await probes[3]({error:"Fixture service disconnected"},503);
      await rows.getByText(/No response/).waitFor();
      await refresh.click();
      await waitForProbe(probes,4);
      await probes[4]({services:{ollama:{state:"checking"},asr:{state:"configured"},voice_shelf:{state:"available"}}});
      await waitForProbe(probes,5);
      await probes[5](ok);
      await rows.getByText("Available",{exact:true}).first().waitFor();
      assert.equal(await rows.getByText("Available",{exact:true}).count(),2);
      await refresh.click();
      await waitForProbe(probes,6);
      await probes[6]({services:{ollama:{state:"no_verified_local_models"},asr:{state:"configured"},voice_shelf:{state:"available"}}});
      await rows.getByText(/Ollama answered, but no verified local models are available/).waitFor();
      assert(!await rows.getByText("Configured model not found",{exact:true}).count());
      assert.equal(await page.evaluate(()=>window.micRequests),0);
      assert(!unintended.some(p=>/\/(start|utterance|prepare-model|translate-text)$/.test(p)),unintended);
      assert.deepEqual(errors,[]);
      await page.close();
    }
    console.log("PASS: service status is current, bounded, and passive at 390/1280 px; stale success cannot mask unavailable services.");
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});

async function waitForProbe(probes,index){
 const deadline=Date.now()+5000;
 while(!probes[index]&&Date.now()<deadline) await new Promise(resolve=>setTimeout(resolve,20));
 assert(probes[index],"missing readiness request "+index);
}
