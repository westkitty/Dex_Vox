"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");

(async()=>{
  const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    for(const width of [390,1280]){
      const p=await browser.newPage({viewport:{width,height:875}});
      await p.addInitScript(()=>{window.micCalls=0;navigator.mediaDevices.getUserMedia=()=>{window.micCalls++;throw Error("Unexpected mic");};});
      const errors=[],starts=[],bookmarkReads=[];
      p.on("pageerror",e=>errors.push(e.message));
      let release,seen;
      const hold=new Promise(r=>{release=r;}),seenTiger=new Promise(r=>{seen=r;});
      p.on("request",r=>{
        if(r.url().endsWith("/api/live/start"))starts.push(r.postDataJSON());
        if(r.url().endsWith("/api/profile/bookmarks"))bookmarkReads.push(r.postDataJSON().speaker);
      });
      await p.route("**/api/profile/read",async route=>{
        const speaker=route.request().postDataJSON().speaker;
        if(speaker==="tiger"){
          seen();await hold;
          const response=await route.fetch();
          const json=await response.json();
          json.settings.no_history=true;
          return route.fulfill({response,json});
        }
        await route.continue();
      });
      try{
        await p.goto(process.env.DEX_TEST_URL);
        await p.locator("#liveSettings > summary").click();
        const privacy=p.locator("#liveNoHistory");
        await privacy.uncheck();
        const bookmarks=p.locator("#conversationBookmarks > summary");
        if(await bookmarks.count()&&await bookmarks.isVisible())await bookmarks.click();
        await p.locator("#characterPicker summary").click();
        await p.locator('#characterOptions button[data-speaker="tiger"]').click();
        await seenTiger;
        await p.getByRole("button",{name:"Chat by text",exact:true}).click();
        await p.locator("#liveTranscriptInput").waitFor();
        assert.deepEqual(starts.map(r=>[r.speaker,r.no_history,r.recap_id]),[["tiger",true,null]]);
        assert(!bookmarkReads.includes("tiger"));
        release();
        await p.waitForFunction(()=>document.querySelector("#liveNoHistory").checked);
        assert.match(await p.locator("#livePrivacyState").textContent(),/Active conversation: no history/);
        await p.getByRole("button",{name:"End text chat",exact:true}).click();
        await p.getByText("Text conversation closed.",{exact:true}).waitFor();
        if(!(await privacy.isVisible()))await p.locator("#liveSettings > summary").click();
        await privacy.uncheck();
        await p.getByRole("button",{name:"Chat by text",exact:true}).click();
        await p.locator("#liveTranscriptInput").waitFor();
        assert.deepEqual(starts.map(r=>[r.speaker,r.no_history,r.recap_id]),[["tiger",true,null],["tiger",false,null]]);
        assert.deepEqual(errors,[]);
        assert.equal(await p.evaluate(()=>window.micCalls),0);
        console.log("PASS",width,"unresolved profile starts private; confirmed profile honors explicit choice");
      }finally{release();await p.unrouteAll({behavior:"ignoreErrors"});await p.close();}
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
