"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    for(const width of [390,1280]){
      const page=await browser.newPage({viewport:{width,height:850}}), errors=[], snapshots=[], requests=[];
      page.on("pageerror",e=>errors.push(e.message));
      page.on("request",r=>{
        const path=new URL(r.url()).pathname;
        if(path.startsWith("/api/")&&r.method()==="POST")requests.push(path);
      });
      page.on("response",async r=>{
        if(r.ok()&&r.url().endsWith("/api/comparison/poll"))snapshots.push(await r.json());
      });
      await page.addInitScript(()=>{
        window.micAttempts=0;
        navigator.mediaDevices.getUserMedia=()=>{micAttempts++;throw Error("Comparison requested microphone");};
      });
      await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4504");
      const summary=page.locator("#blindComparison > summary");
      await summary.focus();await summary.press("Enter");
      const first=page.locator("#comparisonFirst"), second=page.locator("#comparisonSecond");
      await first.selectOption("codec");await second.selectOption("mabel");
      await page.locator("#comparisonCue").fill("One cue only.");
      const start=page.getByRole("button",{name:"Compare replies",exact:true});
      await start.focus();await start.press("Enter");
      const prefer=page.getByRole("button",{name:"Prefer B",exact:true});
      await prefer.waitFor();
      assert.equal(await page.locator("#comparisonTitleA").textContent(),"Reply A");
      assert.equal(await page.locator("#comparisonTitleB").textContent(),"Reply B");
      if(process.env.DEX_SCREEN_DIR)await page.locator("#blindComparison").screenshot({path:process.env.DEX_SCREEN_DIR+"/blind-"+width+".png"});
      const ready=snapshots.find(s=>s.state==="ready");
      assert(ready);
      assert.deepEqual(ready.replies.map(r=>Object.keys(r).sort()),[["label","text"],["label","text"]]);
      assert.deepEqual(ready.replies.map(r=>r.text).sort(),["Answer with crystal.","Answer with rain."]);
      await prefer.focus();await prefer.press("Enter");
      await page.getByText(/You preferred reply B/).waitFor();
      const byReply={"Answer with rain.":"Mabel","Answer with crystal.":"Codec"};
      for(const label of ["A","B"]){
        const text=await page.locator("#comparison"+label).textContent();
        assert.match(await page.locator("#comparisonTitle"+label).textContent(),
          new RegExp(byReply[text]+" · revision [a-f0-9]"));
      }
      await page.getByRole("button",{name:"Clear comparison",exact:true}).click();
      await page.getByText("Comparison cleared. Nothing saved.",{exact:true}).waitFor();
      assert.equal(await page.locator("#comparisonA").textContent(),"");
      assert.equal(await page.evaluate(()=>micAttempts),0);
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      assert(!requests.some(p=>p==="/api/live/start"||p==="/api/talk"||p.includes("bookmark")));
      assert.deepEqual(errors,[]);
      await page.close();
    }
    console.log("PASS: narrow and desktop Chromium → HTTP → paired local fixture; keyboard, blind choice and exact reveal, no mic/history.");
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
