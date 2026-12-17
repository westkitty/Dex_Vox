"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
const url=process.env.DEX_TEST_URL||"http://127.0.0.1:4316/";

async function activeWorkspace(page,buttonId,panelId){
  const nav=page.getByRole("navigation",{name:"Workspaces",exact:true});
  assert.deepEqual(await nav.getByRole("button").allTextContents(),["Live Talk","Voice Shelf","Recording Desk"]);
  const selection=nav.locator('[aria-current="page"]');
  assert.equal(await nav.locator('[aria-pressed]').count(),0,"workspaces are locations, not toggles");
  assert.equal(await selection.getAttribute("id"),buttonId);
  assert.equal(await selection.getAttribute("aria-controls"),panelId);
  assert.equal(await selection.evaluate(e=>getComputedStyle(e).borderBottomWidth),"2px");
  assert(await page.locator("#"+panelId).isVisible());
  const touchTargets=await nav.getByRole("button").evaluateAll(buttons=>buttons.every(button=>{
    const r=button.getBoundingClientRect();
    return r.width>=44&&r.height>=44;
  }));
  assert(touchTargets,"all named workspaces retain 44px targets");
}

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

async function chamberLayout(page,width){
  const layout=await page.evaluate(()=>{
    const box=selector=>{
      const {left,top,right,bottom}=document.querySelector(selector).getBoundingClientRect();
      return {left,top,right,bottom};
    };
    const stage=document.querySelector(".channel-work");
    const settings=document.querySelector(".castChoice");
    return {
      stage:box(".channel-work"),settings:box(".castChoice"),identity:box("#liveIdentity"),
      status:box("#liveStatus"),text:box("#textConversation"),
      stageFirst:!!(stage.compareDocumentPosition(settings)&Node.DOCUMENT_POSITION_FOLLOWING),
      stageHasReview:stage.contains(document.querySelector("#speechReview")),
      routeInSettings:settings.contains(document.querySelector("#liveSettings")),
    };
  });
  assert(layout.stageFirst&&layout.stageHasReview&&layout.routeInSettings);
  assert.equal(await page.locator("#chamberSettings").innerText(),"Quick Settings");
  assert(await page.locator("#callTranscript").isHidden(),"Dialogue is not shown before a call.");
  assert(await page.locator("#liveWaveform").isHidden(),"No waveform claims activity before a call.");
  for(const card of [layout.identity,layout.status,layout.text]){
    assert(card.left>=layout.stage.left&&card.right<=layout.stage.right,
      "The character, status and text conversation stay with the speaker.");
  }
  if(width>=768){
    assert(layout.stage.right<=layout.settings.left&&layout.stage.top===layout.settings.top,
      `${width}px: speaker sits to the left of settings.`);
  }else{
    assert(layout.stage.bottom<=layout.settings.top,
      `${width}px: speaker precedes settings on a single column.`);
  }
}

(async()=>{
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    const page=await browser.newPage({viewport:{width:390,height:880}});
    const errors=[];page.on("pageerror",e=>errors.push(e.message));
    // Host fallback typefaces differ. Force broader labels for the mast budget
    // without changing font size or preventing line wrapping.
    await page.route("**/desk.css",async route=>{
      const response=await route.fetch();
      await route.fulfill({response,body:(await response.text())+"\n.workspace-nav button{font-family:DejaVu Sans,system-ui,sans-serif;letter-spacing:.05em}"});
    });
    await page.goto(url);
    await page.locator("#talkView").waitFor();
    const mastHeights=[];
    for(const width of [390,768,1024,1440]){
      await page.setViewportSize({width,height:900});
      await fit(page,width+"px default",["#enterFocus","#openLiveText","#liveIdentity","#liveStatus","#chamberSettings"]);
      await chamberLayout(page,width);
      const mast=await page.locator("header.mast").evaluate(e=>e.getBoundingClientRect().height);
      assert(mast<=(width===390?101:62),`Workspace bar occupied ${mast}px at ${width}px`);
      mastHeights.push(width+"px: "+mast+"px");
      await activeWorkspace(page,"talkTab","talkView");
      if(process.env.EVIDENCE_DIR&&(width===390||width===1440))
        await page.screenshot({path:process.env.EVIDENCE_DIR+"/after-"+width+".png",fullPage:true});
    }
    const title=page.locator("#liveIdentity");
    const topBefore=await title.evaluate(e=>e.getBoundingClientRect().top+scrollY);
    await page.locator("#liveSettings > summary").press("Enter");
    await chamberLayout(page,1440);
    assert.equal(await title.evaluate(e=>e.getBoundingClientRect().top+scrollY),topBefore,
      "Expanding the right settings must not move the left character/status downward.");
    if(process.env.EVIDENCE_DIR)await page.screenshot({path:process.env.EVIDENCE_DIR+"/after-1440-expanded.png",fullPage:true});
    await page.locator("#liveSettings > summary").press("Enter");
    console.log("PASS: left speaker/right settings, mobile speaker-first and independent desktop positioning.");
    for(const width of [390,1440]){
      await page.setViewportSize({width,height:900});
      // Supply only the documented view-state contract. The actual mic, speaker
      // attribution and cleanup are exercised by the live browser fixture.
      await page.evaluate(()=>{
        const $=id=>document.getElementById(id);
        $("talkView").dataset.conversation="voice";
        $("callTranscript").hidden=false;
        $("liveWaveform").removeAttribute("hidden");
        $("callTranscriptEmpty").hidden=true;
        $("liveMute").hidden=false;
        $("liveEnd").hidden=false;
        $("voiceTransport").dataset.active="";
        const line=(name,text)=>{
          const row=document.createElement("li"),speaker=document.createElement("strong"),copy=document.createElement("p");
          speaker.textContent=name;copy.textContent=text;row.append(speaker,copy);return row;
        };
        $("callTranscriptEntries").replaceChildren(
          line("You","The visible transcript is only a fixture."),
          line("DexGPT","SeparateDialogueLane ".repeat(15).trim()+ "X".repeat(65))
        );
      });
      assert(await page.locator("#chamberSettings").isHidden());
      assert(await page.locator("#callTranscript").isVisible());
      await fit(page,width+"px active stage",
        ["#liveIdentity","#liveStatus","#liveWaveform","#liveMute","#liveEnd","#callTranscriptEntries"]);
      const geometry=await page.evaluate(()=>{
        const box=selector=>document.querySelector(selector).getBoundingClientRect();
        const stage=box(".channel-work"),title=box("#liveIdentity"),
          mark=box(".channel-art"),wave=box("#liveWaveform"),
          script=box("#callTranscript"),stop=box("#liveEnd");
        return {
          centered:Math.abs((title.left+title.right)-(stage.left+stage.right))<2&&
            Math.abs((mark.left+mark.right)-(stage.left+stage.right))<2,
          high:title.top-stage.top<180&&mark.top<title.top,
          waveformUnderName:title.bottom<=wave.top,
          right:stage.right<=script.left,
          below:script.top>=stage.bottom,
          stopFits:stop.left>=stage.left&&stop.right<=stage.right,
          boxes:{stage:stage.toJSON(),title:title.toJSON(),mark:mark.toJSON(),wave:wave.toJSON(),stop:stop.toJSON()},
        };
      });
      assert(geometry.centered&&geometry.high&&geometry.waveformUnderName&&geometry.stopFits,
        JSON.stringify({width,...geometry}));
      assert(width>768?geometry.right:geometry.below,"Dialogue follows the stage visually.");
      if(process.env.EVIDENCE_DIR)await page.screenshot({path:process.env.EVIDENCE_DIR+"/active-"+width+".png",fullPage:true});
      await page.evaluate(()=>{
        const $=id=>document.getElementById(id);
        delete $("talkView").dataset.conversation;delete $("voiceTransport").dataset.active;
        $("callTranscriptEntries").replaceChildren();
        for(const id of ["callTranscript","liveMute","liveEnd","liveWaveform"])$(id).setAttribute("hidden","");
        $("callTranscriptEmpty").hidden=false;
      });
    }
    console.log("PASS: active conversation layout replaces settings with the dialogue pane, with centered character and readable waveform and controls.");
    console.log("PASS: named workspace targets and mast height ("+mastHeights.join(", ")+").");
    await page.locator("#quietDisplay").check();
    assert.equal(await page.locator(".channel-art").isVisible(),false);
    await page.reload();
    await page.locator("#talkView").waitFor();
    assert.equal(await page.locator("#quietDisplay").isChecked(),true);
    await page.locator("#serviceReadiness summary").click();
    await page.locator("#serviceResults dt").filter({hasText:"Voice Shelf"}).waitFor();
    const defaultModelState=page.locator("#serviceResults").locator("dt").filter({hasText:"Default conversation model"}).locator("+ dd");
    await defaultModelState.getByText("Available",{exact:true}).waitFor();
    await page.getByText("Speech recognition is English only. These checks don’t test the microphone or play audio.",{exact:true}).waitFor();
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
      await activeWorkspace(resized,"shelfTab","shelfView");
      await fit(resized,label+" Voice Shelf",["#voiceSearch","#savedVoices button","#bindSpeaker"]);
      const voice=resized.locator("#savedVoices button").first();
      await voice.press("Enter");
      assert.equal(await voice.getAttribute("aria-pressed"),"true");
      await resized.locator("#voiceTechnical > summary").press("Enter");
      await fit(resized,label+" Voice Shelf details",["#voiceReadiness","#selectedBinding","#voiceTechnicalCopy"]);
      await resized.locator("#sceneTab").press("Enter");
      await activeWorkspace(resized,"sceneTab","sceneView");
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
