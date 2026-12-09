"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const {createHash}=require("node:crypto");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox"]});
  try{
    const width=Number(process.env.FINISH_WIDTH||390);
    const page=await browser.newPage({viewport:{width,height:900}});
    const errors=[],mutations=[];
    await page.addInitScript(()=>{
      window.finishPlayers=[];
      document.addEventListener("play",e=>window.finishPlayers.push(e.target.id),true);
    });
    page.on("pageerror",error=>errors.push(error.message));
    page.on("request",req=>{if(req.method()==="POST"&&req.url().endsWith("/api/finish"))mutations.push(req.postDataJSON());});
    const base=process.env.DEX_TEST_URL||"http://127.0.0.1:4511";
    page.setDefaultTimeout(12000);
    await page.goto(base);
    await page.locator("#scenes option").filter({hasText:"Timeline fixture"}).waitFor({state:"attached"});
    await page.locator("#scenes").selectOption({label:"Timeline fixture"});
    await page.getByRole("heading",{name:"Timeline fixture",exact:true}).waitFor();
    const row=page.locator("#lines section").first();
    const summary=row.getByText("Finish selected take",{exact:true});
    await summary.focus();await summary.press("Enter");
    const label=key=>row.getByLabel(key+" (ms)",{exact:true});
    const save=row.getByRole("button",{name:"Save finishing",exact:true});
    const reset=row.getByRole("button",{name:"Reset finishing",exact:true});
    await row.getByText(/Keeps 200\.042 ms \(4801 samples\)/).waitFor();

    const scene=await page.locator("#scenes").inputValue();
    const snapshot=await (await page.request.get(base+"/api/scene/"+scene)).json();
    const active=snapshot.lines[0].active;
    const showBytes=async route=>{
      const response=await page.request.get(base+route);assert.equal(response.status(),200);return response.body();
    };
    const original=await showBytes("/audio/"+active);
    const standardPath=await page.locator("#export").getAttribute("href");
    const originalMix=await showBytes(standardPath);
    await label("Trim end").fill("1000");
    await row.getByText("Trim less to keep at least one sample.",{exact:true}).waitFor();
    assert(await save.isDisabled());
    assert.equal(mutations.length,0);
    await label("Trim end").fill("2");
    await label("Trim start").fill("1");
    await label("Fade in").fill("100");
    await label("Fade out").fill("100");
    await row.getByText("Shorten the fades to leave at least one unfaded sample.",{exact:true}).waitFor();
    assert(await save.isDisabled());
    assert.equal(mutations.length,0);
    await label("Fade in").fill("1");
    await label("Fade out").fill("2");
    await row.getByText("Keeps 197.042 ms (4729 samples) of 200.042 ms (4801 samples).",{exact:true}).waitFor();
    await save.focus();await save.press("Enter");
    await page.getByText("Finishing saved for this take.",{exact:true}).waitFor();
    assert.equal(mutations.length,1);
    assert.deepEqual(mutations[0].settings,{trim_start:24,trim_end:48,fade_in:24,fade_out:48});
    assert.deepEqual(await showBytes("/audio/"+active),original);
    assert.deepEqual(await showBytes(standardPath),originalMix);

    await page.getByText("Timeline and captions",{exact:true}).click();
    const finishPath=async id=>page.locator("#"+id).getAttribute("href");
    const rendered=await showBytes(await finishPath("finishedWav"));
    const raw=new Int16Array(rendered.buffer,rendered.byteOffset+44,rendered.readUInt32LE(40)/2);
    assert.equal(raw.length,12528);
    assert.equal(raw[0],0);
    assert.equal(raw[11],118);
    assert.equal(raw[24],257);
    assert.equal(raw[4681],252);
    assert.equal(raw[4728],0);
    assert.equal(raw[4729],0);
    assert.equal(raw[7729],514);

    const play=page.getByRole("button",{name:"Play finished mix",exact:true});
    await play.press("Enter");
    const player=page.locator("#player");
    assert.equal(await player.getAttribute("src"),await finishPath("finishedWav"));
    await page.waitForFunction(()=>document.querySelector("#player").currentTime>0);
    assert.deepEqual(await page.evaluate(()=>window.finishPlayers),["player"]);

    await page.getByLabel("Normalize sample peak",{exact:false}).check();
    assert(await page.locator("#listenDock").isHidden());
    const normalizedPath=await finishPath("finishedWav");
    assert.match(normalizedPath,/norm=1$/);
    const normalized=await showBytes(normalizedPath);
    const finalProof=JSON.parse(await showBytes(await finishPath("finishedJson")));
    assert.equal(finalProof.normalize,true);
    assert.equal(finalProof.sample_peak,4112);
    assert.equal(finalProof.cues[0].end_sample,4729);
    assert.equal(finalProof.cues[1].start_sample,7729);
    assert.equal(normalized.readInt16LE(44+7729*2),4112);
    assert.equal(finalProof.wav_sha256,createHash("sha256").update(normalized).digest("hex"));
    await play.press("Enter");
    await page.waitForFunction(()=>document.querySelector("#player").currentTime>0);
    assert.equal(await player.getAttribute("src"),normalizedPath);
    assert.deepEqual(await page.evaluate(()=>window.finishPlayers),["player","player"]);
    await reset.press("Enter");
    await page.getByText("Finishing reset; original take unchanged.",{exact:true}).waitFor();
    assert(await page.locator("#listenDock").isHidden());
    assert.equal((await page.request.get(base+normalizedPath)).status(),400,"stale finished version cannot replay");
    assert.deepEqual(await showBytes("/audio/"+active),original);
    assert.deepEqual(await showBytes(standardPath),originalMix);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(errors,[]);
    console.log("PASS "+width+": exact finishing draft, non-destructive trim/fades, normalized WAV, one timed player, stale preview stopped.");
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
