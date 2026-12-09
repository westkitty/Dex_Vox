"use strict";
// Product phase transitions driven by the existing synthetic local fixture only.
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
const fs=require("node:fs/promises");
const path=require("node:path");

const scenarios=[
  ["desktop", {width:1120,height:800}, "no-preference"],
  ["narrow-desktop", {width:720,height:800}, "no-preference"],
  ["reduced-phone", {width:390,height:844}, "reduce"],
];
const capture=new Set(["Mic off","Listening","Review","Thinking","Speaking","On hold"]);

async function proof(browser,base,label,viewport,reducedMotion) {
  const context=await browser.newContext({viewport,reducedMotion});
  const page=await context.newPage();
  const errors=[];
  page.on("pageerror",error=>errors.push(error.name));
  const gates=new Map();
  const guard=endpoint=>{
    let release;
    const defer=new Promise(resolve=>{release=resolve;});
    gates.set(endpoint,{defer,release});
    return release;
  };
  const openGate=guard("/api/live/start");
  const captureGate=guard("/api/live/utterance");
  let releaseReply;
  const reply=new Promise(resolve=>{releaseReply=resolve;});
  const evidence=[];
  try {
    await page.route("**/*",async route=>{
      const request=new URL(route.request().url());
      if (request.origin!==new URL(base).origin) return route.abort();
      const gate=gates.get(request.pathname);
      if (gate) await gate.defer;
      if (request.pathname==="/api/live/poll") {
        const response=await route.fetch();
        const clean=await response.json();
        if (clean.events?.some(event=>event.type==="audio")) await reply;
        return route.fulfill({response});
      }
      return route.continue();
    });
    await page.goto(base);
    await page.evaluate(()=>document.fonts.ready);
    const chamber=page.locator(".channel");
    const status=page.locator("#liveStatus");
    await status.scrollIntoViewIfNeeded();

    async function observe(state,save=!!process.env.GEOMETRY_EVIDENCE_DIR) {
      await page.locator(`#liveStatus[data-phase="${state}"]`).waitFor({timeout:15000});
      const seen=await chamber.evaluate(el=>{
        const art=el.querySelector(".channel-art");
        const core=art.querySelector(".channel-core");
        const detail=art.querySelector("path:nth-child(2)");
        const box=art.getBoundingClientRect();
        const coreBox=core.getBoundingClientRect(),detailBox=detail.getBoundingClientRect();
        const status=el.querySelector("#liveStatus");
        const coreStyle=getComputedStyle(core), detailStyle=getComputedStyle(detail);
        const eventsStyle=getComputedStyle(document.querySelector("#openLiveText"));
        return {
          phase:el.dataset.phase,statusPhase:status.dataset.phase,statusShown:status.textContent.trim().length>0,
          artHidden:art.getAttribute("aria-hidden")==="true",
          narrowFit:document.documentElement.scrollWidth<=innerWidth,
          artVisible:box.width>0 && box.height>0 && getComputedStyle(art).visibility==="visible",
          circleRadius:coreStyle.r, detailTransform:detailStyle.transform, detailDash:detailStyle.strokeDasharray,
          pixelCircleWidth:Math.round(coreBox.width*10)/10,
          pixelDetailWidth:Math.round(detailBox.width*10)/10,
          artPath:getComputedStyle(art.querySelector("path")).d,
          reduced:matchMedia("(prefers-reduced-motion: reduce)").matches,
          runningAnimations:art.getAnimations({subtree:true}).filter(animation=>animation.playState==="running").length,
          interactiveTransition:eventsStyle.transitionDuration,
        };
      });
      assert.equal(seen.phase,state);
      assert.equal(seen.statusPhase,state);
      assert(seen.statusShown && seen.artHidden && seen.narrowFit && seen.artVisible,
        `${label}: ${state} must be visually present with a nondecorative textual equivalent and no overflow`);
      assert.equal(seen.reduced,reducedMotion==="reduce");
      if (seen.reduced) {
        assert.equal(seen.runningAnimations,0);
        assert.equal(seen.interactiveTransition,"0s");
      }
      evidence.push(seen);
      if (save && capture.has(state)) {
        const name=state.toLowerCase().replaceAll(" ","-");
        await chamber.screenshot({path:path.join(process.env.GEOMETRY_EVIDENCE_DIR,`${label}-${name}.png`),
          animations:"disabled",timeout:5500});
      }
    }

    await observe("Mic off");
    await page.getByText("Audio, conversation and privacy settings",{exact:true}).click();
    await page.getByLabel("Review what was heard before sending").check();
    await page.getByText("Audio, conversation and privacy settings",{exact:true}).click();
    await page.getByRole("button",{name:"Start conversation",exact:true}).click();
    await observe("Connecting");
    openGate();
    await observe("Listening");
    await observe("Transcribing");
    captureGate();
    await observe("Review");
    await page.locator("#speechReviewText").fill("Corrected test phrase.");
    await page.getByRole("button",{name:"Send corrected message"}).click();
    await observe("Thinking");
    releaseReply();
    await observe("Speaking");

    await page.locator("#liveHold").click();
    await observe("On hold");
    await page.getByRole("button",{name:"End conversation"}).click();
    await observe("Mic off",false);
    assert.deepEqual(errors,[]);

    const first=evidence.slice(0,-1);
    assert.equal(new Set(first.map(row=>row.artPath)).size,1,
      "State accents must leave the selected cast identity path intact.");
    assert.equal(new Set(first.map(row=>[
      row.circleRadius,row.detailTransform,row.detailDash,
    ].join("|"))).size,first.length,`${label}: states need distinguishable SVG geometry, not just colour or text`);
    assert(new Set(first.map(row=>row.pixelCircleWidth)).size>=4,
      `${label}: computed state geometry must actually scale painted core dimensions`);
    assert(new Set(first.map(row=>row.pixelDetailWidth)).size>=4,
      `${label}: computed state geometry must actually change the visible detail path dimensions`);
    for (const key of ["circleRadius","detailTransform","detailDash","pixelCircleWidth","pixelDetailWidth"]) {
      assert.equal(evidence[0][key],evidence.at(-1)[key],`${label}: End must restore idle ${key}`);
    }
    return {viewport:label,states:evidence.map(row=>row.phase),coreWidths:evidence.map(row=>row.pixelCircleWidth),
      detailWidths:evidence.map(row=>row.pixelDetailWidth),reducedMotion:reducedMotion==="reduce"};
  } finally {
    openGate(); captureGate(); releaseReply();
    await context.close();
  }
}

(async()=>{
  const base=process.env.DEX_TEST_URL;
  assert(base && new URL(base).hostname==="127.0.0.1" && process.env.MIC_FIXTURE,
    "Run only with the local synthetic voice_browser_ci.sh fixture.");
  if (process.env.GEOMETRY_EVIDENCE_DIR) await fs.mkdir(process.env.GEOMETRY_EVIDENCE_DIR,{recursive:true});
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM||"/usr/bin/chromium",
    args:["--no-sandbox","--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream",
      "--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE,
      "--mute-audio","--autoplay-policy=no-user-gesture-required"]});
  try {
    const evidence=[];
    for (const [label,viewport,motion] of scenarios) evidence.push(await proof(browser,base,label,viewport,motion));
    console.log(JSON.stringify({fixtureOnly:true,visibleGeometry:evidence}));
  } finally {
    await browser.close();
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
