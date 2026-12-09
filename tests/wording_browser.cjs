"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const {createHash}=require("node:crypto");
const {setTimeout:after}=require("node:timers/promises");
(async()=>{
  const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    const page=await b.newPage({viewport:{width:Number(process.env.DEX_WORDING_VIEWPORT||390),height:844}});
    const base=process.env.DEX_TEST_URL||"http://127.0.0.1:4343";
    const errors=[],audio=[],writes=[],checks=[];
    page.on("pageerror",e=>errors.push(e.message));
    page.on("request",r=>{
      const path=new URL(r.url()).pathname;
      if(path.startsWith("/audio/"))audio.push(path);
      if(r.method()==="POST"&&/\/api\/(select|import|render|finish|scene\/edit|live\/start)$/.test(path))writes.push(path);
      if(path==="/api/take/check-wording")checks.push(r.postDataJSON());
    });
    await page.addInitScript(()=>{
      window.wordingMicCalls=0;
      navigator.mediaDevices.getUserMedia=()=>{wordingMicCalls++;throw Error("No mic for a saved take check.");};
    });
    const held=new Map();
    async function intercept(path){
      await page.route("**"+path,async route=>{
        const pending=held.get(path);
        if(!pending)return route.continue();
        held.delete(path);
        const response=pending.fail?null:await route.fetch({timeout:5000});
        pending.arrive(response?.status());
        await pending.whenReleased;
        try{
          if(response)await route.fulfill({response});
          else await route.fulfill({status:409,json:{error:"Fixture selection could not be saved."}});
        }catch{}  // Closed panel may abort delivery after the actual synthetic response.
        pending.finish();
      });
    }
    const bounded=(p,label)=>Promise.race([p,after(7000,null,{ref:false}).then(()=>{throw Error(label);})]);
    function hold(path,fail=false){
      let arrive,release,finish;
      const p={fail,arrived:new Promise(r=>arrive=r),whenReleased:new Promise(r=>release=r),
        done:new Promise(r=>finish=r)};
      Object.assign(p,{arrive,release,finish});held.set(path,p);return p;
    }
    const wording="/api/take/check-wording",select="/api/select";
    await intercept(wording);await intercept(select);
    page.setDefaultTimeout(8000);
    await page.goto(base);
    await page.locator("#scenes option").filter({hasText:"Timeline fixture"}).waitFor({state:"attached"});
    await page.locator("#scenes").selectOption({label:"Timeline fixture"});
    await page.getByRole("heading",{name:"Timeline fixture",exact:true}).waitFor();
    const panel=page.locator("#lines section").first();
    const first=panel.getByRole("textbox",{name:"Dialogue for line 1"});
    await first.waitFor();const before=await first.inputValue();
    const summary=panel.getByText("Check recorded wording",{exact:true});
    const review=panel.getByRole("button",{name:"Check this take’s wording",exact:true});
    const takePicker=panel.getByRole("combobox",{name:"Select take for line 1"});
    const desk=page.getByRole("button",{name:"Recording Desk",exact:true});
    const talk=page.locator("#talkTab");
    const scene=await page.locator("#scenes").inputValue();
    const original=await takePicker.inputValue();
    const alternate=(await takePicker.locator("option").evaluateAll(options=>options.map(o=>o.value))).find(v=>v!==original);
    const baseline=await (await page.request.get(base+"/api/scene/"+scene)).json();
    const files=async()=>Promise.all([original,alternate].map(async id=>
      createHash("sha256").update(await (await page.request.get(base+"/audio/"+id)).body()).digest("hex")));
    const digests=await files();
    await summary.press("Enter");
    await review.press("Enter");
    await panel.getByText("Recognized: Selected selected.",{exact:true}).waitFor();
    assert.match(await panel.locator("li").allTextContents().then(v=>v.join(" ")),/Possibl/);
    assert.equal(await first.inputValue(),before);

    const closing=hold(wording);
    await review.press("Enter");
    assert.equal(await bounded(closing.arrived,"wording request did not reach the fixture"),200);
    await summary.evaluate(el=>{el.click();el.click();});
    assert.equal(await review.isDisabled(),false,"a quick close/reopen retires a pending individual report");
    closing.release();await bounded(closing.done,"closed review failed to drain");
    assert.equal(await panel.getByText("Recognized:",{exact:false}).count(),0);
    const leaving=hold(wording);
    await review.press("Enter");
    assert.equal(await bounded(leaving.arrived,"the next explicit review was not sent"),200);
    await talk.press("Enter");await desk.press("Enter");
    leaving.release();await bounded(leaving.done,"old workspace review did not finish");
    assert.equal(await review.isDisabled(),false);
    assert.equal(await panel.getByText("Recognized:",{exact:false}).count(),0);
    await review.press("Enter");
    await panel.getByText("Recognized: Selected selected.",{exact:true}).waitFor();
    const olderTake=hold(wording);
    await review.press("Enter");
    assert.equal(await bounded(olderTake.arrived,"current recording review did not reach the host"),200);
    const switching=hold(select);
    await takePicker.selectOption(alternate);
    assert.equal(await bounded(switching.arrived,"actual take selection did not complete"),200);
    assert(await review.isDisabled());
    assert.equal(await panel.getByText("Recognized:",{exact:false}).count(),0);
    switching.release();await bounded(switching.done,"take selection delivery did not finish");
    await panel.locator(".line-meta").filter({hasText:"SHA "+digests[1].slice(0,12)}).waitFor();
    await summary.press("Enter");
    olderTake.release();await bounded(olderTake.done,"previous take review did not drain");
    assert.equal(await panel.getByText("Recognized:",{exact:false}).count(),0,"new take must start with no earlier result");
    await review.press("Enter");
    await panel.getByText("Recognized: Original fixture wording.",{exact:true}).waitFor();
    assert.equal(checks.at(-1).take_id,alternate);
    assert.equal(checks.at(-1).sha256,digests[1]);

    await takePicker.selectOption(original);
    await panel.locator(".line-meta").filter({hasText:"SHA "+digests[0].slice(0,12)}).waitFor();
    await page.waitForFunction(text=>document.querySelector("#lines textarea").value===text,before);
    await summary.press("Enter");
    await review.press("Enter");
    await panel.getByText("Recognized: Selected selected.",{exact:true}).waitFor();
    const fails=hold(select,true);
    await takePicker.selectOption(alternate);
    await bounded(fails.arrived,"failed selection did not reach the fixture gate");
    fails.release();await bounded(fails.done,"failed selection did not return");
    await panel.getByText("Refresh the scene before checking this selection.",{exact:true}).waitFor();
    assert(await review.isDisabled());
    assert.equal(await panel.getByText("Recognized:",{exact:false}).count(),0);

    assert.deepEqual(await files(),digests,"both original synthetic WAV digests remain unchanged");
    assert.deepEqual(await (await page.request.get(base+"/api/scene/"+scene)).json(),baseline);
    assert(writes.length===3&&writes.every(path=>path===select),"only three explicit selection requests and no background writes");
    assert.deepEqual(audio,[],"review never plays either original automatically");
    assert.equal(await page.evaluate(()=>wordingMicCalls),0);
    assert.deepEqual(errors,[]);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    console.log("PASS: individual reports clear across rapid close/reopen, workspace exit, and pending/failed take selection; new exact take requires explicit review; no playback, capture, or file changes.");
  }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
