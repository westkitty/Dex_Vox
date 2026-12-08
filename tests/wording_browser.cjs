"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
(async()=>{
  const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    const page=await b.newPage({viewport:{width:390,height:844}});
    const errors=[];page.on("pageerror",e=>errors.push(e.message));
    page.setDefaultTimeout(8000);
    await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4343");
    await page.locator("#scenes option").filter({hasText:"Timeline fixture"}).waitFor({state:"attached"});
    await page.locator("#scenes").selectOption({label:"Timeline fixture"});
    await page.getByRole("heading",{name:"Timeline fixture",exact:true}).waitFor();
    const panel=page.locator("#lines section").first();
    const first=panel.getByRole("textbox",{name:"Dialogue for line 1"});
    await first.waitFor();const before=await first.inputValue();
    await panel.getByText("Check recorded wording",{exact:true}).click();
    await panel.getByRole("button",{name:"Check this take’s wording",exact:true}).click();
    await panel.getByText("Recognized: Selected selected.",{exact:true}).waitFor();
    assert.match(await panel.locator("li").allTextContents().then(v=>v.join(" ")),/Possibl/);
    assert.equal(await first.inputValue(),before);
    assert.deepEqual(errors,[]);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    console.log("PASS: exact original take uses loopback ASR fixture and shows review-only wording differences.");
  }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
