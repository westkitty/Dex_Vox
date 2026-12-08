"use strict";
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
(async()=>{
  const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,args:[...(h?.args??[]),"--no-sandbox"]});
  try {
    const page=await b.newPage({viewport:{width:390,height:844}});
    page.setDefaultTimeout(8000);
    const errors=[];page.on("pageerror",e=>errors.push(e.message));page.on("dialog",d=>d.accept());
    const base=process.env.DEX_TEST_URL||"http://127.0.0.1:4343";
    await page.goto(base);
    const panel=page.locator("#productionGroups"),list=page.locator("#productionScenes");
    const scene=page.locator("#productionSceneChoice"),pick=page.locator("#productionChoice");
    const save=panel.getByRole("button",{name:"Save production",exact:true});
    await panel.getByText("Productions",{exact:true}).click();
    await page.locator("#scenes option").filter({hasText:"Timeline fixture"}).waitFor({state:"attached"});
    await scene.locator("option").filter({hasText:"Timeline fixture"}).waitFor({state:"attached"});
    const source=await (await page.request.get(base+"/api/scenes")).json();
    await page.locator("#productionName").fill("Fixture production");
    await scene.selectOption({label:"Timeline fixture"});
    await panel.getByRole("button",{name:"Add scene",exact:true}).click();
    await scene.selectOption({label:"The Empty Box"});
    await panel.getByRole("button",{name:"Add scene",exact:true}).click();
    await list.getByRole("button",{name:"Move The Empty Box up"}).click();
    assert.match(await list.locator("li").first().innerText(),/The Empty Box · Incomplete/);
    assert.match(await list.locator("li").last().innerText(),/Timeline fixture · Ready/);
    if(process.env.DEX_REVIEW_DIR){
      await panel.screenshot({path:process.env.DEX_REVIEW_DIR+"/productions-narrow.png"});
      await page.setViewportSize({width:1440,height:960});
      await panel.screenshot({path:process.env.DEX_REVIEW_DIR+"/productions-desktop.png"});
      await page.setViewportSize({width:390,height:844});
    }
    await save.click();
    await panel.getByText("Production saved.",{exact:true}).waitFor();
    await page.reload();
    await panel.getByText("Productions",{exact:true}).click();
    await pick.locator("option").filter({hasText:"Fixture production"}).waitFor({state:"attached"});
    await pick.selectOption({label:"Fixture production"});
    assert.match(await list.locator("li").first().innerText(),/The Empty Box · Incomplete/);
    await list.locator("li").last().getByRole("button",{name:"Open scene",exact:true}).click();
    await page.getByRole("heading",{name:"Timeline fixture",exact:true}).waitFor();
    await panel.getByRole("button",{name:"Delete production",exact:true}).click();
    await panel.getByText("Production removed. Original scenes are unchanged.",{exact:true}).waitFor();
    const after=await (await page.request.get(base+"/api/scenes")).json();
    assert.deepEqual(after,source);
    assert.deepEqual(errors,[]);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    console.log("PASS: create, order, reopen and remove a production without changing original scenes.");
  }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
