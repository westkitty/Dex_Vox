"use strict";
// Real Chromium keyboard and persistence assertions against the fixture server.
// Opening settings must not start a live call, microphone, or audio playback.
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const helper = process.env.CHROMIUM_HELPER && require(process.env.CHROMIUM_HELPER);

const url = process.env.DEX_TEST_URL || "http://127.0.0.1:4316/";
const modelSummary = "#modelSettings > summary";
const settingsSummary = "#liveSettings > summary";
const profileSummary = "#liveAdvancedSettings details:has(> label #profilePrompt) > summary";
const prohibited = new Set([
  "/api/live/start", "/api/live/utterance", "/api/live/text", "/api/live/confirm-review",
  "/api/translate-text", "/api/start", "/api/render", "/api/transcribe", "/api/talk",
  "/api/profile/pronunciation-rehearsal", "/api/shelf/audition",
]);
function trace(page) {
  const paths = [], errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("request", req => {
    const route = new URL(req.url()).pathname;
    if (req.method() === "POST" && (prohibited.has(route) || route.startsWith("/api/live/caption-")))
      paths.push(route);
  });
  return {paths, errors};
}
async function guards(page) {
  await page.addInitScript(() => {
    window.settingsSafety = {mic:0, play:0, buffers:0, speech:0};
    navigator.mediaDevices.getUserMedia = async () => {
      settingsSafety.mic++;
      throw Error("Opening settings unexpectedly requested a microphone");
    };
    const play = HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play = function (...args) {
      settingsSafety.play++;
      return play.apply(this, args);
    };
    const bufferStart = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function (...args) {
      settingsSafety.buffers++;
      return bufferStart.apply(this, args);
    };
    if (window.speechSynthesis) window.speechSynthesis.speak = () => { settingsSafety.speech++; };
  });
}
async function tabTo(page, selector, limit = 36) {
  const trail = [];
  for (let n = 0; n < limit; n++) {
    const current = await page.evaluate(query => {
      const element = document.activeElement;
      return {matched:element?.matches(query), id:element?.id || element?.textContent.trim().slice(0,45)};
    }, selector);
    trail.push(current.id);
    if (current.matched) return;
    await page.keyboard.press("Tab");
  }
  assert.fail("Keyboard did not reach " + selector + " from: " + trail.join(" → "));
}
async function keyboardHome(page) {
  await page.getByRole("heading", {name:"Voice Chamber", exact:true}).waitFor();
  await page.keyboard.press("Tab");
  assert(await page.locator(".skip").evaluate(element => element === document.activeElement));
  await page.keyboard.press("Enter");
  assert.equal(await page.evaluate(() => document.activeElement.id), "liveHeading");
}
async function disclosure(page, selector, limit) {
  await tabTo(page, selector, limit);
  const target = page.locator(selector);
  const shown = await target.evaluate(summary => summary.parentElement.open);
  assert.equal(shown, false, "Expected a closed disclosure before testing keyboard activation");
  await page.keyboard.press("Enter");
  assert.equal(await target.evaluate(summary => summary.parentElement.open && document.activeElement === summary), true);
}
async function noActivity(page, observed) {
  assert.deepEqual(observed.paths, [], "Settings inspection must not start a voice, chat, or render request");
  assert.deepEqual(await page.evaluate(() => settingsSafety), {mic:0, play:0, buffers:0, speech:0});
  assert.deepEqual(observed.errors, []);
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "settings horizontally overflow");
}

(async () => {
  const browser = await chromium.launch({
    executablePath:helper ? await helper.executablePath() : process.env.CHROMIUM,
    args:[...(helper?.args ?? []), "--no-sandbox"],
  });
  try {
    for (const [name, width] of [["desktop",1280], ["phone",390]]) {
      const context = await browser.newContext({viewport:{width,height:760}, reducedMotion:"reduce"});
      try {
        const page = await context.newPage();
        page.setDefaultTimeout(8500);
        await guards(page);
        const observed = trace(page);
        let preparations = 0;
        page.on("request", req => {
          if (new URL(req.url()).pathname === "/api/live/prepare-model") preparations++;
        });
        await page.goto(url);
        await keyboardHome(page);
        await disclosure(page, modelSummary);
        const model = page.getByRole("combobox", {name:"Model for the next conversation", exact:true});
        await model.locator('option[value="second:latest"]').waitFor({state:"attached"});
        assert.equal(preparations, 0, "Opening the model menu only lists installed models");
        await page.keyboard.press("Tab");
        assert.equal(await page.evaluate(() => document.activeElement.id), "liveModel");
        assert.notEqual(await model.evaluate(element => getComputedStyle(element).outlineStyle), "none");
        await page.keyboard.press("ArrowDown");
        assert.equal(await model.inputValue(), "second:latest");
        await page.getByText("second:latest · Ready to talk", {exact:true}).waitFor();
        assert.equal(preparations, 1);

        await tabTo(page, "#quietDisplay");
        await page.keyboard.press("Space");
        assert(await page.getByRole("checkbox", {name:"Migraine mode", exact:true}).isChecked());
        await disclosure(page, settingsSummary);
        await page.keyboard.press("Tab");
        assert.equal(await page.evaluate(() => document.activeElement.id), "reviewSpeech");
        assert.equal(await page.getByRole("checkbox", {name:"Review what was heard before sending", exact:true}).isChecked(), false);
        await page.keyboard.press("Space");
        await tabTo(page, "#liveTurnEnd");
        const audioTiming = page.getByRole("combobox", {name:"Wait after speaking", exact:true});
        assert.equal(await audioTiming.inputValue(), "560");
        await page.keyboard.press("End");
        assert.equal(await audioTiming.inputValue(), "adaptive");
        assert.equal(await page.getByRole("combobox", {name:"Microphone", exact:true}).inputValue(), "");
        await tabTo(page, "#liveSessionMode");
        const mode = page.getByRole("combobox", {name:"Purpose of the next conversation", exact:true});
        await page.keyboard.press("End");
        assert.equal(await mode.inputValue(), "rehearse");
        await disclosure(page, profileSummary);
        await page.keyboard.press("Tab");
        assert.equal(await page.evaluate(() => document.activeElement.id), "profilePrompt");
        const prompt = page.getByRole("textbox", {name:"Character instructions", exact:true});
        await page.waitForFunction(() => document.querySelector("#profilePrompt").value.length > 0);
        const original = await prompt.inputValue();
        const fixture = original + "\nContextual settings persistence fixture (" + name + ").";
        await prompt.fill(fixture);
        await page.getByRole("button", {name:"Save character settings", exact:true}).press("Enter");
        await page.getByText("Character settings saved. New conversations use these changes.", {exact:true}).waitFor();
        // The profile editor is below these controls; inspect their actual
        // adjacent keyboard order independently of the save button's state.
        await page.locator("#liveSessionMode").focus();
        await page.keyboard.press("Tab");
        assert.equal(await page.evaluate(() => document.activeElement.id), "liveNoHistory");
        const privacy = page.getByRole("checkbox", {name:"Use no history when starting a conversation", exact:true});
        assert.equal(await privacy.isChecked(), false);
        await page.keyboard.press("Space");
        assert(await privacy.isChecked());
        assert.equal(await page.getByRole("checkbox", {name:"Default to no history", exact:true}).isChecked(), false);
        await noActivity(page, observed);

        await page.reload();
        await page.getByRole("heading", {name:"Voice Chamber", exact:true}).waitFor();
        assert(await page.locator("#quietDisplay").isChecked(), "the browser-local display setting must survive reload");
        await page.locator(settingsSummary).press("Enter");
        await page.locator(profileSummary).press("Enter");
        await page.waitForFunction(text => document.querySelector("#profilePrompt").value === text, fixture);
        assert.equal(await privacy.isChecked(), false, "an unsaved next-call choice is not a character default");
        assert.equal(await mode.inputValue(), "neutral", "call purpose is not a persisted persona setting");
        assert.equal(await audioTiming.inputValue(), "560", "unsaved timing is not a persisted profile setting");
        assert.equal(await page.locator("#reviewSpeech").isChecked(), false);
        await page.locator(modelSummary).press("Enter");
        await model.locator('option[value="second:latest"]').waitFor({state:"attached"});
        assert.equal(await model.inputValue(), "", "a temporary model selection must not rewrite the default");
        assert.equal(preparations, 1, "reopening settings must not preload the former selection");

        const fresh = await browser.newPage({viewport:{width,height:760}});
        try {
          await guards(fresh);
          const newObserved = trace(fresh);
          await fresh.goto(url);
          await fresh.getByRole("heading", {name:"Voice Chamber", exact:true}).waitFor();
          assert.equal(await fresh.locator("#quietDisplay").isChecked(), false, "display preference is browser-local");
          await fresh.locator(settingsSummary).press("Enter");
          await fresh.locator(profileSummary).press("Enter");
          await fresh.waitForFunction(text => document.querySelector("#profilePrompt").value === text, fixture);
          await noActivity(fresh, newObserved);
        } finally { await fresh.close(); }
        await prompt.fill(original);
        const restored = page.waitForResponse(response => response.ok()
          && new URL(response.url()).pathname === "/api/profile/update");
        await page.getByRole("button", {name:"Save character settings", exact:true}).press("Enter");
        await restored;
        await page.getByText("Character settings saved. New conversations use these changes.", {exact:true}).waitFor();
        await noActivity(page, observed);
        console.log(`PASS ${name}: keyboard settings, focus ring, scope across reload/browser, no microphone or sound.`);
      } finally { await context.close(); }
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode=1; });
