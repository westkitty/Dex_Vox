"use strict";
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
(async()=>{
  const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,args:[...(h?.args??[]),"--no-sandbox"]});
  try {
    const page=await b.newPage({viewport:{width:390,height:844}});
    page.setDefaultTimeout(8000);
    const errors=[];page.on("pageerror",e=>errors.push(e.message));
    await page.goto(process.env.DEX_TEST_URL);
    await page.locator("#talkView").waitFor({state:"visible"});
    const show=async()=>{
      await page.locator("#liveSettings > summary").click();
      await page.getByText("Edit this character’s private profile",{exact:true}).click();
      await page.waitForFunction(()=>document.querySelector("#profilePrompt").value.length>0);
    };
    await show();
    const cadence=page.locator("#responsePolicy");
    assert.equal(await cadence.inputValue(),"standard");
    const oldPrivacy=await page.locator("#profileNoHistory").isChecked();
    await cadence.selectOption("brief");
    await page.getByRole("button",{name:"Save reply style",exact:true}).click();
    await page.getByText("Reply style saved. It applies to new conversations and does not change the voice.").waitFor();
    await page.reload();await show();
    assert.equal(await cadence.inputValue(),"brief");
    assert.equal(await page.locator("#profileNoHistory").isChecked(),oldPrivacy);
    await page.locator("#characterPicker summary").click();
    await page.locator('button[data-speaker="codec"]').click();
    await page.waitForFunction(()=>document.querySelector("#responsePolicy").value==="standard");
    assert.deepEqual(errors,[]);
    console.log("PASS: saved per-character reply style persists without changing privacy or other characters.");
  }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
