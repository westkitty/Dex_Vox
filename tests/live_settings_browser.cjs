"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs/promises");

(async()=>{
  const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    const p=await b.newPage({viewport:{width:390,height:844},acceptDownloads:true});
    const errors=[];p.on("pageerror",e=>errors.push(e.message));p.on("dialog",d=>d.accept());
    await p.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4315");
    await p.locator("#talkView").waitFor({state:"visible"});
    await p.locator("#liveSettings > summary").click();
    await p.getByText("Edit this character’s private profile",{exact:true}).click();
    await p.locator("#characterPicker summary").click();
    await p.locator('#characterOptions button[data-speaker="codec"]').click();
    await p.waitForFunction(()=>document.querySelector("#profilePrompt").value.includes("morally unsettled"));
    await p.locator("#profilePronunciations").fill("Jay’zen = Jay zen\nNiAlBu = Nee al boo");
    await p.getByRole("button",{name:"Save character settings"}).click();
    await p.getByText("Character settings saved.",{exact:false}).waitFor();
    await p.locator("#recapName").fill("Fixture ledger");
    await p.locator("#recapText").fill("A synthetic continuity note.");
    await p.getByRole("button",{name:"Save recap",exact:true}).click();
    await p.getByText("Continuity notes saved locally.",{exact:true}).waitFor();
    assert.match(await p.locator("#liveRecap").innerText(),/Fixture ledger/);
    await p.locator("#characterPicker summary").click();
    await p.locator('#characterOptions button[data-speaker="mabel"]').click();
    await p.waitForFunction(()=>!document.querySelector("#liveRecap").textContent.includes("Fixture ledger"));
    await p.locator("#characterPicker summary").click();
    await p.locator('#characterOptions button[data-speaker="codec"]').click();
    await p.waitForFunction(()=>document.querySelector("#liveRecap").textContent.includes("Fixture ledger"));
    const dl=p.waitForEvent("download");
    await p.getByRole("button",{name:"Export private character data"}).click();
    const payload=JSON.parse(await fs.readFile(await (await dl).path(),"utf8"));
    assert.equal(payload.character,"codec");
    assert.equal(payload.recaps[0].name,"Fixture ledger");
    const microphones=[];
    p.on("request",r=>{ if(r.url().endsWith("/api/live/utterance"))microphones.push(r.url()); });
    await p.getByText("Continue without audio",{exact:true}).click();
    await p.getByRole("button",{name:"Start or switch to text"}).click();
    await p.locator("#liveTranscriptInput").fill("A new synthetic text turn.");
    await p.getByRole("button",{name:"Send text",exact:true}).click();
    await p.getByText("The chamber is listening. Your recording was not saved.",{exact:true}).waitFor();
    assert.equal(microphones.length,0);
    assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
    const deleteData=p.getByRole("button",{name:"Delete private character data",includeHidden:true});
    assert(await deleteData.isHidden(),"character settings stay out of the active conversation");
    await p.getByRole("button",{name:"End text conversation",exact:true}).click();
    await p.getByText("Text conversation closed.",{exact:true}).waitFor();
    await p.getByRole("button",{name:"Delete private character data",exact:true}).click();
    await p.getByText("Private character data deleted.",{exact:true}).waitFor();
    assert(!String(await p.locator("#liveRecap").innerText()).includes("Fixture ledger"));
    assert.deepEqual(errors,[]);
    console.log("PASS: isolated profile, pronunciation save, named recap, data export/delete, live text only, narrow phone layout.");
  }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
