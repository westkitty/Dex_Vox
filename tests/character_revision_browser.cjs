"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
(async()=>{
 const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
 const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,args:[...(h?.args??[]),"--no-sandbox"]});
 try{
   const p=await b.newPage({viewport:{width:390,height:844}});
   p.setDefaultTimeout(8000);
   const errors=[];p.on("pageerror",e=>errors.push(e.message));p.on("dialog",d=>d.accept());
   await p.goto(process.env.DEX_TEST_URL);
   await p.locator("#talkView").waitFor({state:"visible"});
   await p.locator("#liveSettings > summary").click();
   await p.getByText("Edit this character’s private profile",{exact:true}).click();
   const prompt=p.locator("#profilePrompt"),terms=p.locator("#profilePronunciations");
   await p.waitForFunction(()=>document.querySelector("#profilePrompt").value.length>0);
   const original=await prompt.inputValue();
   const save=p.getByRole("button",{name:"Save character settings",exact:true});
   await prompt.fill("Synthetic earlier instructions.");
   await terms.fill("Qarath = Kah-rath");
   await save.click();
   await p.getByText("Character settings saved. New conversations use these changes.").waitFor();
   await prompt.fill("Synthetic newer instructions.");
   await terms.fill("Qarath = Kar-ath");
   await p.locator("#profileNoHistory").check();
   const updates=p.waitForResponse(r=>r.url().endsWith("/api/profile/update")&&r.ok());
   await save.click();await updates;
   await p.getByText("Character settings saved. New conversations use these changes.").waitFor();
   await p.locator("#characterRevisionHistory > summary").click();
   await p.waitForFunction(()=>document.querySelector("#characterRevision").options.length===3);
   await p.locator("#characterRevision").selectOption({index:1});
   await p.getByText("Changes: character instructions and pronunciations.",{exact:true}).waitFor();
   assert.match(await p.locator("#revisionOldText").inputValue(),/Synthetic earlier instructions\.[\s\S]*Kah-rath/);
   assert.match(await p.locator("#revisionCurrentText").inputValue(),/Synthetic newer instructions\.[\s\S]*Kar-ath/);
   if(process.env.DEX_REVIEW_DIR){
     const panel=p.locator("#characterRevisionHistory");
     await panel.screenshot({path:process.env.DEX_REVIEW_DIR+"/revision-narrow.png"});
     await p.setViewportSize({width:1440,height:960});
     await panel.screenshot({path:process.env.DEX_REVIEW_DIR+"/revision-desktop.png"});
     await p.setViewportSize({width:390,height:844});
   }
   await p.getByRole("button",{name:"Restore this saved version",exact:true}).click();
   await p.getByText("Restored. The new settings apply when you start a conversation.",{exact:true}).waitFor();
   assert.equal(await prompt.inputValue(),"Synthetic earlier instructions.");
   assert.notEqual(await prompt.inputValue(),original);
   assert.equal(await terms.inputValue(),"Qarath = Kah-rath");
   assert.equal(await p.locator("#profileNoHistory").isChecked(),true);
   assert.equal(await p.locator("#liveNoHistory").isChecked(),true);
   assert.deepEqual(errors,[]);
   assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   console.log("PASS: private named-slot settings history/preview/rollback; current no-history remains untouched.");
 }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
