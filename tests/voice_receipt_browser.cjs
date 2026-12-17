const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const {spawnSync} = require("node:child_process");

(async () => {
  const helper = process.env.CHROMIUM_HELPER && require(process.env.CHROMIUM_HELPER);
  const browser = await chromium.launch({
    executablePath: helper ? await helper.executablePath() : process.env.CHROMIUM || "/usr/bin/chromium",
    args: [...(helper?.args ?? []), "--no-sandbox", "--use-fake-device-for-media-stream",
      "--use-fake-ui-for-media-stream", "--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE,
      "--autoplay-policy=no-user-gesture-required"]
  });
  try {
    const page = await browser.newPage({acceptDownloads:true});
    const url = process.env.DEX_TEST_URL || "http://127.0.0.1:4315";
    const issues = [];
    page.on("pageerror", error => issues.push(error.message));
    await page.addInitScript(()=>{
      // Simulate elapsed monotonic time during only the first Web Audio decode.
      // Keep the actual browser worklet, audio buffer, output clock, and PCM fixture.
      window.receiptClockTest={armed:false,injected:0};
      const actualNow=performance.now.bind(performance);
      Object.defineProperty(performance,"now",{configurable:true,value:()=>{
        if(receiptClockTest.armed&&new Error().stack.includes("processEvent")){
          receiptClockTest.armed=false;
          receiptClockTest.injected++;
          return actualNow()+61001;
        }
        return actualNow();
      }});
      const realDecode=AudioContext.prototype.decodeAudioData;
      AudioContext.prototype.decodeAudioData=async function(...args){
        const result=await realDecode.apply(this,args);
        if(!receiptClockTest.injected)receiptClockTest.armed=true;
        return result;
      };
    });
    await page.goto(url);
    const firstMeasurement=page.waitForResponse(r=>r.url().endsWith("/api/live/heard"),{timeout:20000});
    await page.getByRole("button",{name:"Start conversation"}).click();
    const measurement=await firstMeasurement, request=measurement.request().postDataJSON();
    assert.equal(await page.evaluate(()=>receiptClockTest.injected),1,"the decode measurement really crossed the stage bound");
    assert.equal(measurement.status(),200,JSON.stringify(await measurement.json()));
    assert.equal((await measurement.json()).heard,true);
    assert(!("browser_first_decode_ms" in request.stages),"outlier optional decode timing must be omitted");
    for(const key of ["browser_first_audio_poll_ms","browser_schedule_lead_ms"]){
      assert(Number.isInteger(request.stages[key])&&request.stages[key]>=0&&request.stages[key]<=60000);
    }
    const api=(path,data)=>page.request.post(new URL("/api/live/"+path,url).href,{
      data,headers:{"X-Dex-Vox":"desk","Content-Type":"application/json"},
    });
    const firstTurn=async()=>{
      const result=await api("diagnostics",{session:request.session});
      assert(result.ok());
      return (await result.json()).timings.find(row=>row.turn===request.turn);
    };
    const observed=await firstTurn();
    assert.equal(observed.outcome,"played","ordinary acknowledged playback survived");
    assert(!("browser_first_decode_ms" in observed));
    assert.equal(observed.browser_first_audio_poll_ms,request.stages.browser_first_audio_poll_ms);
    assert.equal(observed.browser_schedule_lead_ms,request.stages.browser_schedule_lead_ms);
    assert(Number.isInteger(request.ms)&&request.ms>0);
    assert.equal(observed.mic_to_ear_ms,request.ms,"valid browser estimate still reaches the receipt");
    const invalid=await api("measurement",{session:request.session,turn:request.turn,ms:100,
      stages:{browser_first_decode_ms:60001}});
    assert.equal(invalid.status(),400,"the server still rejects invalid direct timing metadata");
    const wrongSamples=await api("heard",{session:request.session,turn:request.turn,samples:request.samples+1});
    assert.equal((await wrongSamples.json()).heard,false,"an incorrect played-sample count is still refused");
    assert.deepEqual(await firstTurn(),observed);
    await page.locator("#liveStatus").filter({hasText:"is speaking"}).waitFor({timeout:16000});
    await page.getByRole("button", {name:"Interrupt", exact:true}).click();
    await page.getByText("Interrupted. Listening…", {exact:true}).waitFor();
    await page.getByRole("button", {name:"End conversation"}).click();
    await page.getByText("Audio, conversation and privacy settings", {exact:true}).click();
    await page.getByText("Timing diagnostics (no conversation content)", {exact:true}).click();
    // The download becomes available only after the completed call receipt returns.
    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("button", {name:"Download timing report"}).click();
    const download = await downloadPromise;
    assert.equal(download.suggestedFilename(),"dex-vox-timing.json");
    const path = await download.path();
    const validation = spawnSync("python3",["-c",[
      "import sys",
      "from pathlib import Path",
      "from scripts.voice_release_gate import load_records,validate_records",
      "session,turns=validate_records(load_records(Path(sys.argv[1])))",
      "assert session['source']=='synthetic' and session['audio_path']=='fixture' and session['measurement']=='fixture'",
      "assert any(r['outcome']=='played' and r['mic_to_ear_ms']>0 for r in turns)",
      "assert any(r['outcome']=='interrupted' for r in turns)",
    ].join("\n"),path], {encoding:"utf8"});
    assert.equal(validation.status,0,validation.stderr);
    assert.deepEqual(issues,[]);
    console.log("PASS: Chromium exported a redacted synthetic timing receipt; overlong stage omitted, valid timings and exact ACK preserved.");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
