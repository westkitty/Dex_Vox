"use strict";
// Regression proof for the Impeccable heuristic gaps closed in this revision.
// Runs against the synthetic loopback fixture only: generated tone input, no real
// devices, no voice binding written by the browser (bind and readback are routed).
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
const url=process.env.DEX_TEST_URL||"http://127.0.0.1:4316/";

const twinA={id:"twin-voice-a",name:"Twin Voice",type:"designed",engine:"qwen3-tts-voice-design",
  approval:"approved",locked:false,ready:true,fingerprint:"0123456789abcdef"};
const twinB={...twinA,id:"twin-voice-b",fingerprint:"fedcba9876543210"};
const tinyWav=Buffer.from("UklGRiQAAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YQAAAAA=","base64").toString("base64");

async function shelfDuplicates(browser){
  const page=await browser.newPage({viewport:{width:390,height:844},reducedMotion:"reduce"});
  page.setDefaultTimeout(8000);
  const errors=[],binds=[];
  page.on("pageerror",e=>errors.push(e.message));
  await page.addInitScript(()=>{
    // Synthetic playback: "playing" alone must not count as heard; progress to the end does.
    HTMLMediaElement.prototype.play=function(){
      this.dispatchEvent(new Event("playing"));
      if(window.holdPlayback)return Promise.resolve();
      setTimeout(()=>{Object.defineProperty(this,"ended",{configurable:true,get:()=>true});this.dispatchEvent(new Event("ended"));},50);
      return Promise.resolve();
    };
  });
  await page.route("**/api/shelf/library",async route=>{
    const data=await (await route.fetch()).json();
    await route.fulfill({json:{...data,profiles:[...data.profiles,twinA,twinB]}});
  });
  await page.route("**/api/shelf/preview",route=>{
    const body=route.request().postDataJSON();
    const p=[twinA,twinB].find(v=>v.id===body.profile_id);
    return route.fulfill({json:{id:p.id,engine:p.engine,fingerprint:p.fingerprint,wav:tinyWav}});
  });
  await page.route("**/api/shelf/bind",route=>{
    binds.push(route.request().postDataJSON());
    return route.fulfill({json:twinA});
  });
  // Readback names the same voice but a different profile: the UI must not call this confirmed.
  await page.route("**/api/live/voice-readiness",route=>route.request().postDataJSON().speaker==="codec"
    ?route.fulfill({json:{state:"ready",name:"Twin Voice",id:twinB.id,engine:twinB.engine,fingerprint:twinB.fingerprint}})
    :route.continue());
  await page.goto(url);
  await page.locator("#shelfTab").click();
  const nav=page.getByRole("navigation",{name:"Workspaces"});
  assert.equal(await nav.locator('[aria-current="page"]').getAttribute("id"),"shelfTab");
  assert.equal(await nav.locator("[aria-pressed]").count(),0);
  await page.locator("#bindSpeaker").selectOption("codec");
  const rows=page.locator("#savedVoices button",{hasText:"Twin Voice"});
  await rows.first().waitFor();
  const names=await rows.evaluateAll(list=>list.map(b=>b.querySelector("span").textContent));
  assert.deepEqual(names.sort(),["Twin Voice · 3210","Twin Voice · cdef"],"same-named voices carry a fingerprint tail");
  await page.getByRole("button",{name:/Twin Voice · cdef/}).click();
  await page.locator('#savedVoices button[aria-pressed="true"] small',{hasText:"Selected"}).waitFor();
  const review=page.locator("#manualReview");
  assert.equal(await review.isDisabled(),true,"approval waits for a listen");
  assert.match(await page.locator("#listeningGate").textContent(),/Play the sample of Twin Voice · cdef/);
  assert.equal(await page.locator("#assignVoice").getAttribute("aria-describedby"),"voiceReadiness");
  // Hearing the other twin must not unlock this one.
  await page.getByRole("button",{name:"Prepare saved voice sample"}).click();
  await page.getByRole("button",{name:"Play sample for Twin Voice · cdef"}).waitFor();
  await page.waitForFunction(()=>document.activeElement?.id&&document.activeElement!==document.body,"focus stays on the sample control");
  await page.evaluate(()=>{window.holdPlayback=true;});
  await page.getByRole("button",{name:"Play sample for Twin Voice · cdef"}).click();
  await page.waitForTimeout(200);
  assert.equal(await review.isDisabled(),true,"a play request alone is not listening");
  await page.evaluate(()=>{window.holdPlayback=false;});
  await page.getByRole("button",{name:"Play sample for Twin Voice · cdef"}).click();
  await page.locator("#listeningGate",{hasText:"You heard Twin Voice · cdef"}).waitFor();
  assert.equal(await review.isEnabled(),true);
  const note=name=>page.getByRole("button",{name}).locator("small").textContent();
  assert.match(await note(/Twin Voice · cdef/),/^Selected · Heard · /,"the heard twin is marked in the list");
  assert.doesNotMatch(await note(/Twin Voice · 3210/),/Heard/,"the unheard twin is not");
  await page.getByRole("button",{name:/Twin Voice · 3210/}).click();
  assert.equal(await review.isDisabled(),true,"a different fingerprint needs its own listen");
  await page.getByRole("button",{name:/Twin Voice · cdef/}).click();
  assert.equal(await review.isEnabled(),true,"a heard voice stays heard for this exact fingerprint");
  await review.check();
  await page.getByRole("button",{name:/^Assign voice to /}).click();
  await page.locator("#voiceReadiness",{hasText:"could not confirm this exact voice"}).waitFor();
  assert.match(await page.locator("#voiceReadiness").textContent(),/Listening approval was cleared; tick it again/,"a failed assignment says approval was reset");
  assert.equal(await page.evaluate(()=>document.activeElement?.id),"voiceReadiness","focus stays at the assignment outcome");
  assert.equal(binds.length,1);
  assert.equal(binds[0].profile_id,twinA.id);
  assert.deepEqual(errors,[]);
  await page.close();
}

async function liveText(browser){
  const page=await browser.newPage({viewport:{width:1280,height:900},reducedMotion:"reduce"});
  page.setDefaultTimeout(8000);
  const errors=[];page.on("pageerror",e=>errors.push(e.message));
  await page.goto(url);
  await page.locator("#talkTab").click();
  assert.equal(await page.locator('[aria-current="page"]').getAttribute("id"),"talkTab");
  assert.equal(await page.getByRole("heading",{name:"More ways to work with characters"}).isVisible(),true,"optional tools sit under one labelled group");
  assert.equal(await page.locator("#openLiveText").textContent(),"Chat by text");
  // Enter in the Commands search runs the first match.
  for(const expected of [true,false]){
    await page.keyboard.press("Meta+k");
    await page.locator("#commandSearch").fill("migraine");
    await page.keyboard.press("Enter");
    await page.waitForFunction(q=>document.documentElement.hasAttribute("data-quiet-display")===q,expected);
  }
  assert.equal(await page.locator("#liveFinishTurn").textContent(),"Send what I said");
  assert.match(await page.locator("#liveRoute").textContent(),/^Microphone: .+ · Playback: .+$/);
  assert.equal(await page.locator("#liveStart").getAttribute("aria-describedby"),"liveStatus conversationPrivacy");
  assert.match(await page.locator("#conversationPrivacy").textContent(),/asks your browser for microphone access/);
  assert.equal(await page.locator("#liveInterrupt").getAttribute("aria-describedby"),"interruptHint");
  await page.locator("#openLiveText:not([disabled])").click();
  await page.keyboard.press("Meta+k");
  await page.getByRole("button",{name:"End text chat",exact:true}).waitFor();
  await page.keyboard.press("Escape");
  // No Live Talk copy calls a conversation a "call" (the external call app in spoken translation is a real call).
  const callWords=await page.evaluate(()=>[...document.querySelectorAll("#talkView *:not(script):not(style)")].filter(e=>!e.closest("#spokenTranslation,#spokenCallPilot,#spokenReceivePilot")&&[...e.childNodes].some(n=>n.nodeType===3&&/\bcalls?\b/i.test(n.textContent))).map(e=>e.textContent.trim().slice(0,80)));
  assert.deepEqual(callWords,[],"Live Talk says conversation, not call");
  await page.locator("#liveStatus",{hasText:"Text chat open. Microphone off."}).waitFor();
  assert.equal(await page.locator(".channel").getAttribute("data-phase"),"Text chat");
  assert.equal(await page.locator("#liveStart").isVisible(),false,"voice entry hides while text chat is open");
  assert.equal(await page.locator("#openLiveText").isVisible(),false,"the text route is not offered twice");
  const message=page.locator("#liveTranscriptInput");
  await message.fill("Hello from the fixture.");
  assert.match(await page.locator("#liveSendHint").textContent(),/Enter to send/);
  await message.press(process.platform==="darwin"?"Meta+Enter":"Control+Enter");
  await page.waitForFunction(()=>document.activeElement?.id==="liveTranscriptInput");
  assert.equal(await message.evaluate(t=>t.parentElement.classList.contains("full")),true,"message label sits above its field");
  await page.getByRole("button",{name:"End text chat"}).click();
  await page.waitForFunction(()=>document.activeElement?.id==="openLiveText");
  await page.locator("#liveStatus",{hasText:/^Mic off|No approved voice|assigned voice/}).waitFor();
  assert.equal(await page.locator(".channel").getAttribute("data-phase"),"Mic off");
  assert.deepEqual(errors,[]);
  await page.close();
}

async function shortPhoneTransport(browser){
  const page=await browser.newPage({viewport:{width:375,height:568},reducedMotion:"reduce"});
  page.setDefaultTimeout(8000);
  await page.addInitScript(()=>{document.documentElement.style.fontSize="200%";});
  await page.goto(url);
  await page.locator("#talkTab").click();
  await page.locator("#characterPicker summary").click();
  await page.locator('#characterOptions button[data-speaker="dexgpt"]').click();
  await page.locator("#liveStart:not([disabled])").click();
  await page.locator("#liveEnd").waitFor();
  const box=await page.locator("#voiceTransport").evaluate(t=>{
    const r=t.getBoundingClientRect();return {top:r.top,bottom:r.bottom,height:r.height,scroll:t.scrollHeight,client:t.clientHeight,overflow:getComputedStyle(t).overflowY};
  });
  assert(box.height<=568*.46,"transport stays under half a short phone at 200% text: "+JSON.stringify(box));
  assert(box.top>=0&&box.bottom<=568,"transport stays on screen: "+JSON.stringify(box));
  if(box.scroll>box.client)assert.equal(box.overflow,"auto","overflowing transport scrolls");
  const endVisible=await page.locator("#liveEnd").evaluate(el=>{const r=el.getBoundingClientRect(),t=el.closest("#voiceTransport").getBoundingClientRect();
    return r.top>=t.top-1&&r.bottom<=t.bottom+1&&r.bottom<=innerHeight;});
  assert(endVisible,"End is visible in the dock without scrolling it");
  const micVisible=await page.locator("#focusMicState").evaluate(el=>{const r=el.getBoundingClientRect(),t=el.closest("#voiceTransport").getBoundingClientRect();
    return !el.hidden&&r.height>0&&r.top>=t.top-1&&r.bottom<=t.bottom+1&&r.top>=0&&r.bottom<=innerHeight;});
  assert(micVisible,"mic state is visible at the top of the dock");
  assert.match(await page.locator("#focusMicState").textContent(),/^Mic (on|muted|paused)$/);
  // While listening, Interrupt is disabled and says why, visibly.
  if(await page.locator("#liveInterrupt").isDisabled())assert.equal(await page.locator("#interruptHint").isVisible(),true);
  // Every transport control can be reached by keyboard and scrolled into view inside the dock.
  for(const id of ["liveMute","liveHold","liveEnd"]){
    const b=page.locator("#"+id);
    if(await b.isHidden())continue;
    await b.focus();
    const inside=await b.evaluate(el=>{const r=el.getBoundingClientRect(),t=el.closest("#voiceTransport").getBoundingClientRect();
      return r.top>=t.top-1&&r.bottom<=t.bottom+1;});
    assert(inside,id+" scrolls into view within the dock");
  }
  // Call shortcuts: listed in Commands, announced via aria-keyshortcuts, and they only stop or pause work.
  assert.equal(await page.locator("#liveEnd").getAttribute("aria-keyshortcuts"),"Alt+Shift+E");
  assert.equal(await page.getByRole("heading",{name:"More ways to work with characters"}).isVisible(),false,"optional tools stay out of an active call");
  await page.keyboard.press("Alt+Shift+KeyM");
  await page.locator('#liveMute[aria-pressed="true"]').waitFor();
  if(await page.locator(".channel").getAttribute("data-phase")==="Listening")
    assert.match(await page.locator("#liveStatus").textContent(),/Microphone muted/,"the main status says the mic is muted");
  await page.keyboard.press("Alt+Shift+KeyM");
  await page.locator('#liveMute[aria-pressed="false"]').waitFor();
  await page.keyboard.press("Alt+Shift+KeyH");
  await page.locator("#liveResume:not([hidden])").waitFor();
  await page.locator("#liveResume:not([disabled])").waitFor();
  assert.equal(await page.locator("#liveResume").textContent(),"Resume conversation","Hold and Resume share one noun");
  await page.keyboard.press("Alt+Shift+KeyH");
  await page.locator("#liveHold:not([hidden])").waitFor();
  await page.keyboard.press("Meta+k");
  await page.getByRole("button",{name:"End the conversation (Option+Shift+E)"}).waitFor();
  // Commands lists only what can run now: Interrupt appears exactly when the Interrupt button is usable.
  assert.equal(await page.getByRole("button",{name:"Interrupt the character (Option+Shift+I)"}).count(),await page.locator("#liveInterrupt").isEnabled()?1:0);
  await page.keyboard.press("Escape");
  // The last control on the page can be focused and hit clear of the fixed dock (pointer and keyboard).
  for(const [w,h,root] of [[375,812,"100%"],[375,568,"200%"]]){
    await page.setViewportSize({width:w,height:h});
    await page.evaluate(r=>{document.documentElement.style.fontSize=r;},root);
    const clear=await page.evaluate(async()=>{
      const all=[...document.querySelectorAll("main :is(button,summary,input,select,textarea,a[href])")].filter(e=>e.checkVisibility()&&!e.disabled&&!e.closest("#voiceTransport"));
      const last=all.at(-1);document.activeElement?.blur();last.focus();await new Promise(requestAnimationFrame);
      const r=last.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+Math.min(r.height/2,20);
      const at=document.elementFromPoint(x,y);return {id:last.id||last.textContent.trim().slice(0,30),hit:last.contains(at),at:at?.id||at?.tagName,top:r.top,bottom:r.bottom,h:innerHeight,dock:document.querySelector("#voiceTransport").getBoundingClientRect().top,open:last.closest("details")?.open,disabled:last.disabled,focused:document.activeElement===last,scrollY,max:document.scrollingElement.scrollHeight-innerHeight};
    });
    assert(clear.hit,"last control stays clear of the call dock at "+w+"x"+h+": "+JSON.stringify(clear));
    const pointer=await page.evaluate(async()=>{
      window.scrollTo(0,document.scrollingElement.scrollHeight);await new Promise(requestAnimationFrame);
      const all=[...document.querySelectorAll("main :is(button,summary,input,select,textarea,a[href])")].filter(e=>e.checkVisibility()&&!e.disabled&&!e.closest("#voiceTransport"));
      const r=all.at(-1).getBoundingClientRect();return all.at(-1).contains(document.elementFromPoint(r.left+r.width/2,r.top+Math.min(r.height/2,20)));
    });
    assert(pointer,"at page end the last control sits above the dock at "+w+"x"+h);
  }
  await page.keyboard.press("Alt+Shift+KeyE");
  await page.locator("#liveStart").waitFor();
  await page.waitForFunction(()=>document.activeElement?.id==="liveStart","the End shortcut hands focus to Start");
  assert.equal(await page.locator("#liveEnd").isVisible(),false,"Option+Shift+E ends the call");
  await page.close();
}

async function sceneLine(browser){
  const page=await browser.newPage({viewport:{width:1024,height:900},reducedMotion:"reduce"});
  page.setDefaultTimeout(30000);
  const errors=[];page.on("pageerror",e=>errors.push(e.message));
  await page.goto(url);
  await page.locator("#sceneTab").click();
  await page.locator("#create").click();
  await page.locator("#title").fill("Heuristic closure scene");
  await page.locator("#newScene").getByRole("button",{name:"Create"}).click();
  await page.locator("#sceneName",{hasText:"Heuristic closure scene"}).waitFor();
  await page.locator("#firstLine").waitFor();
  for(const words of ["First fixture line.","Second fixture line."]){
    if(await page.locator("#lineEntry").isHidden()){
      const firstLine=page.locator("#firstLine");
      await (await firstLine.isVisible()?firstLine:page.locator("#addSceneLine")).click();
    }
    await page.locator("#speaker").selectOption("dexgpt");
    await page.locator("#text").fill(words);
    await page.locator("#add").getByRole("button",{name:"Add to scene"}).click();
    await page.waitForFunction(w=>[...document.querySelectorAll("#lines textarea")].some(t=>t.value===w),words);
  }
  const first=page.locator("#lines section").first();
  await first.waitFor();
  const labels=await page.locator("#lines section .actions button").evaluateAll(list=>list.filter(b=>!b.hidden).map(b=>b.getAttribute("aria-label")));
  assert.equal(new Set(labels).size,labels.length,"line actions have unique accessible names");
  for(const label of labels)assert.match(label,/ · line \d+$/);
  const pauses=await page.locator("#lines section input[type=number]").evaluateAll(list=>list.map(i=>i.labels[0]?.textContent.trim()));
  assert.equal(new Set(pauses).size,pauses.length,"each pause field names its line: "+pauses);
  assert.equal(await first.locator("text=keeps every earlier take").count(),0,"no take yet, so no take warning");
  const render=first.locator('button[aria-label^="Render line"],button[aria-label^="Rerender this line"]');
  await render.focus();await page.keyboard.press("Enter");
  await page.waitForFunction(()=>/^Play take · line 1$/.test(document.activeElement?.getAttribute("aria-label")||""));
  await page.locator("#lines section").first().locator(".line-draft",{hasText:"Take ready for line 1. Other takes kept."}).waitFor();
  const save=page.locator("#lines section").first().locator('button[aria-label^="Save dialogue and pause"]');
  const note=await save.evaluate(b=>document.getElementById(b.getAttribute("aria-describedby"))?.textContent);
  assert.match(note,/keeps every earlier take/,"once a take exists, saving explains its effect first");
  // A second scene with the same title is told apart in the scene list.
  await page.locator("#create").click();
  await page.locator("#title").fill("Heuristic closure scene");
  await page.locator("#newScene").getByRole("button",{name:"Create"}).click();
  await page.waitForFunction(()=>[...document.querySelectorAll("#scenes option")].filter(o=>o.textContent.startsWith("Heuristic closure scene")).length>=2);
  const titles=await page.locator("#scenes option").evaluateAll(o=>o.map(x=>x.textContent).filter(t=>t.startsWith("Heuristic closure scene")));
  assert.equal(new Set(titles).size,titles.length,"same-titled scenes have distinct names: "+titles);
  assert(titles.some(t=>/ · 2 lines$/.test(t))&&titles.some(t=>/ · 0 lines$/.test(t)),"same-titled scenes also show their line count: "+titles);
  assert.deepEqual(errors,[]);
  await page.close();
}

async function technical(browser){
  const page=await browser.newPage({viewport:{width:375,height:812},reducedMotion:"reduce"});
  page.setDefaultTimeout(8000);
  const failed=[];page.on("response",r=>{if(r.status()>=400)failed.push(r.status()+" "+r.url());});
  await page.goto(url);
  const icon=await page.request.get(new URL("/favicon.svg",url).href);
  assert.equal(icon.status(),200);assert.match(icon.headers()["content-type"],/image\/svg\+xml/);
  const csp=(await page.request.get(url)).headers()["content-security-policy"];
  assert.match(csp,/default-src 'none'; script-src 'self'/,"served CSP is intact");
  // Every checkbox row meets the 44px floor, including settings built by script.
  await page.locator("#talkTab").click();
  await page.evaluate(()=>document.querySelectorAll("details").forEach(d=>d.open=true));
  const small=await page.evaluate(()=>[...document.querySelectorAll('input[type="checkbox"]')].filter(i=>i.getClientRects().length)
    .map(i=>{const r=(i.closest("label")||i).getBoundingClientRect();return {id:i.id,w:r.width,h:r.height};}).filter(r=>r.h<44||r.w<44));
  assert.deepEqual(small,[],"checkbox rows under 44px");
  // 200% text keeps number values whole.
  await page.evaluate(()=>{document.documentElement.style.fontSize="200%";});
  await page.locator("#sceneTab").click();
  const clipped=await page.evaluate(()=>[...document.querySelectorAll('input[type="number"]')].filter(i=>i.getClientRects().length&&i.scrollWidth>i.clientWidth+1).map(i=>i.id||i.closest("label")?.textContent));
  assert.deepEqual(clipped,[]);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),375,"no horizontal overflow at 200% text");
  await page.close();
  // Forced colors keep a non-color cue on the current workspace.
  const forced=await browser.newPage({viewport:{width:1024,height:800},forcedColors:"active"});
  await forced.goto(url);
  const outline=await forced.locator('.workspace-nav [aria-current="page"]').evaluate(e=>getComputedStyle(e).outlineStyle);
  assert.equal(outline,"solid");
  await forced.close();
  assert.deepEqual(failed,[]);
}

(async()=>{
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox","--mute-audio","--use-fake-device-for-media-stream",
      "--use-fake-ui-for-media-stream",...(process.env.MIC_FIXTURE?["--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE]:[])]});
  try{
    await shelfDuplicates(browser);console.log("PASS shelf: twin names disambiguated, listen gate per fingerprint, exact readback mismatch reported.");
    await liveText(browser);console.log("PASS live: route summary, mic notice, one text-route name, voice entry hidden in text chat, grouped tools, focus kept on draft.");
    await shortPhoneTransport(browser);console.log("PASS transport: 375x568 at 200% text stays on screen and reachable.");
    await sceneLine(browser);console.log("PASS desk: unique line action names, render result and focus at the line.");
    await technical(browser);console.log("PASS technical: favicon served, CSP intact, 44px checkbox rows, 200% number fields, forced-colors cue.");
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
