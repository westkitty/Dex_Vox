"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
(async()=>{
  const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    const page=await b.newPage({viewport:{width:390,height:844}});
    page.on("dialog", dialog=>dialog.accept());
    const errors=[];page.on("pageerror",error=>errors.push(error.message));
    await page.goto(process.env.DEX_TEST_URL);
    await page.locator("#talkView").waitFor({state:"visible"});
    await page.locator("#liveSettings > summary").click();
    await page.getByText("Edit this character’s private profile",{exact:true}).click();
    await page.waitForFunction(()=>document.querySelector("#profilePrompt").value.length>0);
    const save=page.getByRole("button",{name:"Save recap",exact:true});
    const current=page.locator("#liveRecap"),edit=page.locator("#recapEdit");
    const title=page.locator("#recapName"),note=page.locator("#recapText"),search=page.locator("#recapSearch");
    async function store(name,text){
      await title.fill(name);await note.fill(text);
      const wrote=page.waitForResponse(r=>r.url().endsWith("/api/profile/save-recap")&&r.ok());
      await save.click();await wrote;
      await page.waitForFunction(({name,text})=>document.querySelector("#recapEdit").selectedOptions[0]?.text===name&&document.querySelector("#recapText").value===text,{name,text});
    }
    await store("Ice station","First notes: lantern.");
    assert.equal(await current.inputValue(),"");
    await store("Ice station updated","Second notes: sunlight.");
    await edit.selectOption("");
    await store("Radio room","Talk after dusk.");
    await search.fill("SUNLIGHT");
    assert.deepEqual(await edit.locator("option").allTextContents(),["New recap","Ice station updated","Radio room (current editor)"]);
    await edit.selectOption({label:"Ice station updated"});
    const revision=page.locator("#recapRevisions");
    await revision.selectOption({index:1});
    await page.getByText("Ice station — First notes: lantern.",{exact:true}).waitFor();
    const restored=page.waitForResponse(r=>r.url().endsWith("/api/profile/restore-recap")&&r.ok());
    await page.getByRole("button",{name:"Restore this version",exact:true}).click();await restored;
    await page.waitForFunction(()=>document.querySelector("#recapText").value==="First notes: lantern.");
    assert.equal(await current.inputValue(),"");
    await current.selectOption({label:"Ice station"});
    assert.ok(await page.getByText("First notes: lantern.",{exact:true}).isVisible());
    await page.locator("#liveNoHistory").check();
    assert.equal(await current.isDisabled(),true);
    assert.equal((await page.evaluate(()=>window.voxLive.selectedOptions())).recap_id,null);
    assert.deepEqual(errors,[]);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth));
    console.log("PASS: recap text search, version preview/restore, explicit activation, no-history gate, narrow viewport.");
  }finally{await b.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
