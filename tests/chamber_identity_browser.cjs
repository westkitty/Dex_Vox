"use strict";

const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const helper = process.env.CHROMIUM_HELPER && require(process.env.CHROMIUM_HELPER);

const cast = [
  ["dexgpt", "DexGPT"], ["tiger", "Shard-God Tiger"], ["codec", "Codec"],
  ["projector", "Projector Narrator"], ["mabel", "Mabel"],
];
const base = process.env.DEX_TEST_URL || "http://127.0.0.1:4316";

function luminance(rgb) {
  const linear = rgb.match(/[0-9]+/g).map(channel => {
    const v = Number(channel) / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2];
}

(async () => {
  const browser = await chromium.launch({
    executablePath: helper ? await helper.executablePath() : process.env.CHROMIUM,
    args: [...(helper?.args ?? []), "--no-sandbox"],
  });
  try {
    for (const viewport of [{ width: 1120, height: 800 }, { width: 375, height: 812 }]) {
      const context = await browser.newContext({ viewport, reducedMotion: "reduce" });
      const page = await context.newPage();
      const errors = [];
      const starts = [];
      page.on("pageerror", error => errors.push(error.message));
      page.on("request", request => {
        if (request.url().endsWith("/api/live/start")) starts.push(request.url());
      });
      await page.addInitScript(() => {
        window.micRequests = 0;
        navigator.mediaDevices.getUserMedia = () => {
          window.micRequests++;
          throw Error("Unexpected microphone request");
        };
      });
      await page.goto(base);
      const name = page.locator("#liveIdentity");
      const svg = page.locator(".channel-art");
      const picker = page.locator("#characterPicker summary");
      const snapshots = [];
      for (const [id, label] of cast) {
        await picker.click();
        await page.locator(`#characterOptions button[data-speaker="${id}"]`).click();
        await page.waitForFunction(label => document.querySelector("#liveIdentity").textContent === label, label);
        await name.waitFor();
        const appearance = await name.evaluate(el => ({
          color: getComputedStyle(el).color,
          stage: getComputedStyle(el.closest(".chamber")).backgroundColor,
          geometry: getComputedStyle(document.querySelector(".channel-art path")).d,
          transition: getComputedStyle(document.querySelector("#openLiveText")).transitionDuration,
          fits: document.documentElement.scrollWidth <= innerWidth,
        }));
        assert(appearance.fits, `${label} overflows at ${viewport.width}px`);
        assert((luminance(appearance.color) + .05) / (luminance(appearance.stage) + .05) >= 4.5);
        assert.match(appearance.geometry, /^path\(/);
        assert.equal(appearance.transition, "0s");
        snapshots.push(appearance);
      }
      assert.equal(new Set(snapshots.map(s => s.color)).size, cast.length);
      assert.equal(new Set(snapshots.map(s => s.geometry)).size, cast.length);
      assert.equal(await svg.getAttribute("aria-hidden"), "true");
      await page.getByLabel("Migraine mode").check();
      assert(await svg.isHidden());
      assert(await name.isVisible());
      assert.notEqual(await name.evaluate(el => getComputedStyle(el).color), snapshots.at(-1).color);
      await page.getByLabel("Migraine mode").uncheck();
      assert(await svg.isVisible());
      await page.getByRole("button", { name: "Recording Desk" }).click();
      assert(await page.locator("#talkView").isHidden());
      assert.equal(await page.locator("#sceneView").evaluate(el => getComputedStyle(el).getPropertyValue("--cast-ink")), "");
      assert.equal(await page.evaluate(() => window.micRequests), 0);
      assert.deepEqual(starts, []);
      assert.deepEqual(errors, []);
      await context.close();
    }
    console.log("PASS: five cast silhouettes and WCAG AA name contrast in desktop/narrow Live Talk; reduced motion, quiet mode, no microphone, and Recording Desk isolation.");
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
