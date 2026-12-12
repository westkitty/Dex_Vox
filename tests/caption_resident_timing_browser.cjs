"use strict";
// Browser-delivery-to-DOM proof, not physical microphone or visible monitor latency.
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const path = require("node:path");
const readline = require("node:readline");
const {chromium} = require("playwright");

const root = path.resolve(__dirname, "..");
const HEADER = "X-Dex-Caption-Timing-Lab";

async function measure(browser, fixture) {
  const unapproved = await fetch(new URL("/api/live/start",fixture.url), {
    method:"POST", headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},
    body:'{"speaker":"dexgpt","no_history":true,"caption_preview":true}',
  });
  assert.equal(unapproved.status, 403, "The private fixture must not admit a call without its nonce.");
  const context = await browser.newContext({
    reducedMotion:"reduce", viewport:{width:390,height:740},
    extraHTTPHeaders:{[HEADER]:fixture.nonce},
  });
  const origin = new URL(fixture.url).origin;
  try {
    await context.route("**/*", route => {
      if (new URL(route.request().url()).origin !== origin) return route.abort();
      return route.continue({headers:{...route.request().headers(),[HEADER]:fixture.nonce}});
    });
    const page = await context.newPage();
    page.setDefaultTimeout(13000);
    const errors = [], events = [], rejected = [], captionResponses = [];
    page.on("response", response => {
      if (new URL(response.url()).pathname.startsWith("/api/live/caption"))
        captionResponses.push([new URL(response.url()).pathname,response.status()]);
      if (response.status() >= 400) rejected.push([new URL(response.url()).pathname,response.status()]);
    });
    page.on("pageerror", err => errors.push(err.name));
    page.on("request", request => {
      if (request.method() === "POST") events.push(new URL(request.url()).pathname);
    });
    await page.addInitScript(() => {
      const proof = window.fixtureTiming = {
        onset:null, lastVoiced:null, firstDraft:null, firstDraftPaint:null, utterance:null, review:null,
        frameCount:0, draftChars:0, finalChars:0, streams:[], firstDraftMutation:null,
      };
      const capture = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia = async (...args) => {
        const stream = await capture(...args); proof.streams.push(stream); return stream;
      };

      // No scripted timestamps from the audio file. Observe the actual
      // 20ms blocks delivered by the product AudioWorklet to the browser UI.
      const CaptureNode = AudioWorkletNode;
      window.AudioWorkletNode = class extends CaptureNode {
        constructor(audio, name, options) {
          super(audio, name, options);
          if (name !== "vox-capture") return;
          let stable = 0, candidate = null;
          this.port.addEventListener("message", ({data}) => {
            if (!(data instanceof Int16Array) || data.length !== 320) return;
            proof.frameCount++;
            let energy = 0;
            for (const value of data) energy += value**2;
            const voiced = Math.sqrt(energy/data.length)/32768 > .018;
            const now = performance.now();
            if (!voiced) { stable=0; candidate=null; return; }
            if (!stable) candidate=now;
            stable++;
            if (stable >= 3) {
              proof.onset ??= candidate;
              proof.lastVoiced = now;
            }
          });
          this.port.start();
        }
      };

      const fetchOriginal = window.fetch.bind(window);
      window.fetch = (input, options) => {
        if (new URL(input, location.href).pathname === "/api/live/utterance")
          proof.utterance ??= performance.now();
        return fetchOriginal(input, options);
      };

      window.addEventListener("DOMContentLoaded", () => {
        const draft = document.querySelector("#liveCaptionDraft");
        const draftText = document.querySelector("#liveCaptionText");
        const transport = document.querySelector("#voiceTransport");
        const waveform = document.querySelector("#liveWaveform");
        const review = document.querySelector("#speechReview");
        const reviewText = document.querySelector("#speechReviewText");
        const visible = element => {
          if (element.hidden || !element.getClientRects().length) return false;
          const rect = element.getBoundingClientRect();
          const x = Math.min(innerWidth - 1, (rect.right + rect.left) / 2);
          const y = Math.min(innerHeight - 1, (rect.bottom + rect.top) / 2);
          const first = document.elementFromPoint(x,y);
          return element.contains(first);
        };
        new MutationObserver(() => {
          if (!draftText.textContent.trim()) return;
          if (proof.firstDraftMutation === null) {
            const {x,y,width,height} = draft.getBoundingClientRect();
            const hit = document.elementFromPoint(Math.min(innerWidth-1,x+width/2), Math.min(innerHeight-1,y+height/2));
            proof.firstDraftMutation = {at:performance.now(), x,y,width,height, hidden:draft.hidden,
              viewport:[innerWidth,innerHeight], barTop:transport.getBoundingClientRect().top, waveBottom:waveform.getBoundingClientRect().bottom, scrollY, target:hit?.id || hit?.tagName || null, visible:visible(draft)};
          }
          if (proof.firstDraft !== null || !visible(draft)) return;
          proof.draftChars = draftText.textContent.trim().length;
          proof.firstDraft = performance.now();
          requestAnimationFrame(() => requestAnimationFrame(() => {
            if (visible(draft) && draftText.textContent.trim()) proof.firstDraftPaint = performance.now();
          }));
        }).observe(draft, {attributes:true, attributeFilter:["hidden"], childList:true, characterData:true, subtree:true});
        new MutationObserver(() => {
          if (proof.review !== null || !visible(review) || !reviewText.value.trim()) return;
          proof.finalChars = reviewText.value.trim().length;
          proof.review = performance.now();
        }).observe(review, {attributes:true, attributeFilter:["hidden"]});
      });
    });
    await page.goto(fixture.url);
    await page.locator("#liveSettings > summary").click();
    await page.locator("#liveNoHistory").check();
    await page.locator("#liveCaptionPreview").check();
    await page.locator("#liveTurnEnd").selectOption("1000");
    await page.locator("#liveSettings > summary").click();
    await page.getByRole("button", {name:"Start conversation", exact:true}).click();
    await page.locator("#liveStatus").evaluate(status => status.scrollIntoView({block:"center"}));
    try {
      await page.locator("#speechReviewText").waitFor();
    } catch (error) {
      const state = await page.evaluate(() => ({
        phase:document.querySelector("#liveStatus").dataset.phase, ...(() => {
          const {streams,...safe} = fixtureTiming;
          return {tracks:streams.length,...safe};
        })(),
      }));
      throw Error("Final review did not arrive: "+JSON.stringify({state,events,rejected,errors}), {cause:error});
    }
    const clocks = await page.evaluate(() => {
      const {streams,...values} = fixtureTiming;
      return values;
    });
    const stats = await page.evaluate(async () => {
      const response = await fetch("/fixture-metrics");
      if (!response.ok) throw Error("Missing resident metrics.");
      return response.json();
    });
    for (const key of ["onset","firstDraft","firstDraftPaint","lastVoiced","utterance","review"])
      assert(Number.isFinite(clocks[key]), "missing browser clock: " + key + " " + JSON.stringify({clocks,stats,captionResponses,rejected}));
    assert(clocks.firstDraftMutation.y + clocks.firstDraftMutation.height <= clocks.firstDraftMutation.barTop &&
      clocks.firstDraftMutation.waveBottom <= clocks.firstDraftMutation.barTop,
      "fixed phone controls must not obscure the caption or waveform");
    assert(clocks.firstDraft > clocks.onset, "partial must follow AudioWorklet onset");
    assert(clocks.firstDraftPaint >= clocks.firstDraft && clocks.firstDraftPaint < clocks.lastVoiced,
      "partial must have a render opportunity before the final voiced frame");
    assert(clocks.lastVoiced < clocks.utterance && clocks.utterance < clocks.review,
      "the full capture must be submitted before an independent review appears");
    assert(clocks.frameCount >= 150 && clocks.draftChars > 0 && clocks.finalChars > 0);
    assert.equal(events.filter(event => event === "/api/live/utterance").length, 1);
    assert.equal(events.some(event => ["/api/live/confirm-review","/api/live/heard","/api/live/text"].includes(event)), false);
    assert.deepEqual(errors, []);

    assert(stats.prepare_ms > 0 && stats.prefix.length > 0 && stats.final.length === 1);
    assert.equal(stats.prefix[0].input_ms, 1500);
    assert(stats.final[0].input_ms > stats.prefix[0].input_ms, "fresh final must see more than the pending prefix");
    const ended = page.waitForResponse(response => response.ok() &&
      new URL(response.url()).pathname === "/api/live/close");
    await page.getByRole("button", {name:"End conversation", exact:true}).click();
    await ended;
    await page.getByText("Conversation ended. Mic off.", {exact:true}).waitFor();
    assert(await page.evaluate(() => fixtureTiming.streams.length === 1 &&
      fixtureTiming.streams.every(stream => stream.getTracks().every(track => track.readyState === "ended"))),
    "browser fixture track did not close");
    const elapsed = (end,start) => +(clocks[end]-clocks[start]).toFixed(2);
    return {
      scope:fixture.native ? "native resident MLX with synthetic WAV through Chromium" : "resident stdlib fixture through Chromium",
      physical_mic_or_gpu_quiescence_verified:false,
      onset_boundary:"first of three above-threshold 20ms AudioWorklet messages",
      partial_boundary:"visible draft DOM and a browser render opportunity",
      prepared_ms:stats.prepare_ms,
      observed_capture_frames:clocks.frameCount,
      onset_to_partial_dom_ms:elapsed("firstDraft","onset"),
      onset_to_partial_render_opportunity_ms:elapsed("firstDraftPaint","onset"),
      onset_to_fresh_final_review_ms:elapsed("review","onset"),
      last_voiced_to_utterance_ms:elapsed("utterance","lastVoiced"),
      utterance_to_fresh_final_review_ms:elapsed("review","utterance"),
      resident_prefix_roundtrips:stats.prefix,
      resident_fresh_final_roundtrip:stats.final[0],
    };
  } finally { await context.close(); }
}

(async () => {
  const proc = spawn(process.env.PYTHON || "python3", ["tests/caption_resident_timing_fixture.py", ...process.argv.slice(2)], {
    cwd:root, env:{...process.env,PYTHONPATH:root,PYTHONDONTWRITEBYTECODE:"1"}, stdio:["ignore","pipe","inherit"],
  });
  const exits = once(proc, "exit");
  const lines = readline.createInterface({input:proc.stdout});
  let browser, report;
  try {
    const fixture = await Promise.race([once(lines,"line").then(([line]) => JSON.parse(line)),
      exits.then(() => { throw Error("Loopback caption timing fixture failed before readiness."); })]);
    const helper = process.env.CHROMIUM_HELPER && require(process.env.CHROMIUM_HELPER);
    browser = await chromium.launch({
      executablePath:helper ? await helper.executablePath() : process.env.CHROMIUM,
      chromiumSandbox:process.platform !== "linux",
      args:[...(helper?.args ?? []),...(process.platform === "linux" ? ["--no-sandbox"] : []),
        "--disable-background-networking",
        "--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream","--autoplay-policy=no-user-gesture-required",
        "--use-file-for-fake-audio-capture="+fixture.wav],
    });
    report = await measure(browser, fixture);
  } finally {
    try { await browser?.close(); }
    finally {
      lines.close();
      proc.kill("SIGTERM");
      const [code, signal] = await exits;
      assert(code === 0 && signal === null, "Fixture cleanup or resident reap was not verified.");
    }
  }
  console.log(JSON.stringify({...report, browser_fixture_track_ended:true, resident_cleanup_verified:true}));
})().catch(error => { console.error(error.message); process.exitCode=1; });
