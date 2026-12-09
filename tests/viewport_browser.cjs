"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
const url=process.env.DEX_TEST_URL||"http://127.0.0.1:4316/";

async function fit(page,label,selectors){
  const result=await page.evaluate(selectors=>{
    const root=document.documentElement;
    const problems=[];
    if(root.scrollWidth>innerWidth+1){
      problems.push(`page ${root.scrollWidth}px / viewport ${innerWidth}px`);
      for(const el of [...document.querySelectorAll("main *")].filter(e=>e.getClientRects().length)){
        const box=el.getBoundingClientRect();
        const right=box.right+Math.max(0,el.scrollWidth-el.clientWidth);
        if(right>innerWidth+.5)problems.push(`${el.id||el.className?.baseVal||el.className||el.localName} right edge ${right.toFixed(1)}`);
        if(problems.length===9)break;
      }
    }
    for(const selector of selectors){
      const found=[...document.querySelectorAll(selector)].filter(e=>e.getClientRects().length);
      if(!found.length)problems.push(`${selector} missing`);
      for(const el of found){
        const box=el.getBoundingClientRect();
        const parent=el.closest(".chamber");
        const boundary=parent?.getBoundingClientRect();
        if(box.left<-.5||box.right>innerWidth+.5||boundary&&(box.left<boundary.left-.5||box.right>boundary.right+.5)){
          problems.push(`${selector} outside readable area (${box.left.toFixed(1)}–${box.right.toFixed(1)})`);
        }
        if(el.matches("button,summary,h3")&&el.scrollWidth>el.clientWidth+1)problems.push(`${selector} has internally clipped text`);
      }
    }
    return problems;
  },selectors);
  assert.deepEqual(result,[],label+": "+result.join("; "));
}

(async()=>{
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    const page=await browser.newPage({viewport:{width:390,height:880}});
    const errors=[];page.on("pageerror",e=>errors.push(e.message));
    await page.goto(url);
    await page.locator("#talkView").waitFor();
    for(const width of [390,768,1024,1440]){
      await page.setViewportSize({width,height:900});
      await fit(page,width+"px default",["#enterFocus","#openLiveText"]);
      if(process.env.EVIDENCE_DIR&&(width===390||width===1440))
        await page.screenshot({path:process.env.EVIDENCE_DIR+"/after-"+width+".png",fullPage:true});
    }
    await page.locator("#quietDisplay").check();
    assert.equal(await page.locator(".channel-art").isVisible(),false);
    await page.reload();
    await page.locator("#talkView").waitFor();
    assert.equal(await page.locator("#quietDisplay").isChecked(),true);
    await page.locator("#serviceReadiness summary").click();
    await page.locator("#serviceResults dt").filter({hasText:"Voice Shelf"}).waitFor();
    assert.match(await page.locator("#serviceResults").innerText(),/Speech recognition/);
    assert.deepEqual(errors,[]);
    await page.close();

    // Desktop page zoom maps the device pixels to a smaller CSS layout viewport.
    // These Chromium contexts exercise that layout/DPR mapping, not pinch zoom.
    // Narrow text enlargement separately tests 200% font scaling without hiding content.
    for(const [label,width,height,dpr,textScale] of [
      ["desktop-200",640,450,2,1],["desktop-400",320,225,4,1],["narrow-text-200",390,780,1,2],
    ]){
      const resized=await browser.newPage({viewport:{width,height},deviceScaleFactor:dpr,reducedMotion:"reduce"});
      const errors=[],micCalls=[];
      resized.on("pageerror",e=>errors.push(e.message));
      resized.on("request",r=>{if(r.url().endsWith("/api/live/start"))micCalls.push("call");});
      await resized.addInitScript(()=>{
        window.micAttempts=0;
        navigator.mediaDevices.getUserMedia=()=>{window.micAttempts++;throw Error("Unexpected microphone capture");};
      });
      await resized.route("**/api/shelf/library",async route=>{
        const response=await route.fetch(),json=await response.json();
        json.profiles=[{...json.profiles[0],name:"Sternenarchivmikrofon".repeat(3)}];
        await route.fulfill({response,json});
      });
      if(textScale===2)await resized.route("**/desk.css",async route=>{
        const response=await route.fetch();
        // The installed system font varies across Chromium runners. Exercise
        // a wider fallback plus modest tracking independently of the host font.
        await route.fulfill({response,body:(await response.text())+"\n:root{font-size:200%}body{font-family:DejaVu Sans,sans-serif;letter-spacing:.025em}"});
      });
      await resized.goto(url);
      await resized.locator("#talkView").waitFor();
      assert.deepEqual(await resized.evaluate(()=>[innerWidth,devicePixelRatio,parseFloat(getComputedStyle(document.body).fontSize)]),
        [width,dpr,16*textScale]);
      await resized.locator("#liveSettings > summary").press("Enter");
      await resized.locator("#echoDiagnostics > summary").press("Enter");
      await fit(resized,label+" Live Talk + expanded settings",
        ["#talkTab","#shelfTab","#sceneTab","#enterFocus","#startInputCheck","#echoDiagnostics > summary","#liveMicDevice","#liveOutputDevice"]);
      if(textScale===2)assert(await resized.locator("#inputCheck").evaluate(e=>e.clientWidth>=innerWidth*.75),
        "Narrow enlarged text should not lose its reading width to scaled gutters.");
      if(process.env.EVIDENCE_DIR)await resized.locator("#inputCheck").screenshot({path:`${process.env.EVIDENCE_DIR}/${label}-microphone.png`});
      await resized.locator("#enterFocus").press("Enter");
      await fit(resized,label+" Focus mode",["#exitFocus","#liveStart","#liveIdentity"]);
      await resized.locator("#exitFocus").press("Escape");
      await resized.locator("#shelfTab").press("Enter");
      await resized.locator("#savedVoices button").waitFor();
      await fit(resized,label+" Voice Shelf",["#voiceSearch","#savedVoices button","#bindSpeaker"]);
      const voice=resized.locator("#savedVoices button").first();
      await voice.press("Enter");
      assert.equal(await voice.getAttribute("aria-pressed"),"true");
      await resized.locator("#voiceTechnical > summary").press("Enter");
      await fit(resized,label+" Voice Shelf details",["#voiceReadiness","#selectedBinding","#voiceTechnicalCopy"]);
      await resized.locator("#sceneTab").press("Enter");
      await resized.locator("#create").press("Enter");
      await fit(resized,label+" New scene",["#title","#newScene button"]);
      const title="Projektionsprotokoll".repeat(4);
      await resized.locator("#title").fill(title);
      await resized.locator("#title").press("Enter");
      await resized.locator("#sceneName").filter({hasText:title}).waitFor();
      await fit(resized,label+" Empty Recording Desk",["#scenes","#sceneName","#firstLine","#create"]);
      await resized.locator("#firstLine").press("Enter");
      await fit(resized,label+" Add a line",["#speaker","#gap","#text","#add button"]);
      await resized.locator("#text").fill("One clean line for reflow testing.");
      await resized.locator("#add button").click();
      await resized.locator("#lines section").waitFor();
      await resized.locator("#sceneTiming > summary").press("Enter");
      await fit(resized,label+" Recording Desk",["#scenes","#sceneName","#sceneTiming summary","#timingCues small","#create","#fill"]);
      if(process.env.EVIDENCE_DIR)await resized.locator("#sheet").screenshot({path:`${process.env.EVIDENCE_DIR}/${label}-scene.png`});
      assert.equal(await resized.evaluate(()=>window.micAttempts),0);
      assert.deepEqual(micCalls,[]);
      assert.deepEqual(errors,[]);
      await resized.close();
      console.log("PASS "+label+": Chromium settings, Focus, Voice Shelf and Recording Desk fit with no microphone use.");
    }
    console.log("PASS: four ordinary viewports, magnified reflow, 200% text, persisted Migraine Mode and readiness.");
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
