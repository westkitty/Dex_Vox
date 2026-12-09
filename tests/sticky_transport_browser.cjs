"use strict";
// Real Chromium mic/worklet and loopback transport; synthetic input and reply only.
const assert = require("node:assert/strict");
const {chromium} = require("playwright");
const helper = process.env.CHROMIUM_HELPER && require(process.env.CHROMIUM_HELPER);

async function pinned(page, label, target) {
  const geometry = await page.evaluate(async where => {
    const root = document.scrollingElement, bar = document.querySelector("#voiceTransport");
    const max = root.scrollHeight - innerHeight;
    window.scrollTo(0, Math.max(0, max * where));
    await new Promise(requestAnimationFrame);
    function measure(id) {
      const element = document.getElementById(id), box = element.getBoundingClientRect();
      const x = (box.left + box.right) / 2, y = (box.top + box.bottom) / 2;
      return {x, y, top:box.top, left:box.left, right:box.right, bottom:box.bottom,
        width:box.width, height:box.height, enabled:!element.disabled, hidden:element.hidden,
        hit:element.contains(document.elementFromPoint(x,y))};
    }
    const rect = bar.getBoundingClientRect();
    return {scrollY, max, width:innerWidth, height:innerHeight, scrollWidth:root.scrollWidth,
      active:bar.hasAttribute("data-active"), barTop:rect.top,
      interrupt:measure("liveInterrupt"), end:measure("liveEnd")};
  }, target);
  assert(geometry.active && geometry.max >= 100 && geometry.scrollY > 0,
    `${label}: test did not reach an active, scrolled conversation: ${JSON.stringify(geometry)}`);
  assert(geometry.scrollWidth <= geometry.width, `${label}: horizontal overflow`);
  for (const name of ["interrupt", "end"]) {
    const control = geometry[name];
    assert(!control.hidden && control.enabled && control.hit && control.height >= 44
      && control.width >= 44 && control.top >= 0 && control.bottom <= geometry.height
      && control.left >= 0 && control.right <= geometry.width,
    `${label}: ${name} is not in-view and actionable: ${JSON.stringify(geometry)}`);
  }
  return geometry;
}

(async () => {
  const browser = await chromium.launch({
    executablePath:helper ? await helper.executablePath() : process.env.CHROMIUM,
    args:[...(helper?.args ?? []), "--no-sandbox", "--use-fake-device-for-media-stream",
      "--use-fake-ui-for-media-stream", "--use-file-for-fake-audio-capture=" + process.env.MIC_FIXTURE],
  });
  try {
    for (const [label, viewport] of [
      ["desktop", {width:1280, height:760}], ["short-phone", {width:320, height:300}],
    ]) {
      const page = await browser.newPage({viewport, reducedMotion:"reduce"});
      page.setDefaultTimeout(10000);
      const errors = [];
      page.on("pageerror", error => errors.push(error.message));
      await page.addInitScript(() => {
        const capture = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
        window.activeFixtureStreams = [];
        navigator.mediaDevices.getUserMedia = async (...args) => {
          const stream = await capture(...args); activeFixtureStreams.push(stream); return stream;
        };
      });
      await page.goto(process.env.DEX_TEST_URL);
      await page.locator("#liveSettings > summary").click();
      const start = page.getByRole("button", {name:"Start conversation", exact:true});
      // Keep only the first real utterance request pending long enough to
      // inspect the Transcribing phase before allowing it to reach the server.
      let releaseUpload, markUpload;
      const uploaded = new Promise(resolve => { markUpload = resolve; });
      const allowUpload = new Promise(resolve => { releaseUpload = resolve; });
      await page.route("**/api/live/utterance", async route => {
        markUpload();
        await allowUpload;
        await route.continue();
      }, {times:1});
      await start.click();
      try {
        await page.locator('#liveStatus[data-phase="Transcribing"]').waitFor();
        assert.equal(await Promise.race([uploaded.then(() => true), page.waitForTimeout(1000).then(() => false)]),
          true, "did not observe a pending browser upload");
        await pinned(page, `${label} processing speech`, .82);
      } finally { releaseUpload(); }
      await page.locator('#liveStatus[data-phase="Speaking"]').waitFor();
      await pinned(page, `${label} mid-scroll`, .72);
      // Resize during the same pending reply, preserving the actual session state.
      if (label === "short-phone") {
        await page.setViewportSize({width:360, height:285});
        await pinned(page, "resized compact viewport", .72);
        await page.setViewportSize(viewport);
      }
      const bottom = await pinned(page, `${label} at page end`, 1);
      await page.keyboard.press("Escape");
      assert.equal(await page.evaluate(() =>
        activeFixtureStreams[0].getAudioTracks()[0].readyState), "live",
      "Escape is not an undisclosed global call-end shortcut outside Focus mode");
      const interrupt = page.waitForResponse(response => response.ok() &&
        response.url().endsWith("/api/live/interrupt"));
      if (label === "desktop") {
        // Explicit coordinates: a locator click may auto-scroll and mask the bug.
        await page.mouse.click(bottom.interrupt.x, bottom.interrupt.y);
      } else {
        await page.locator("#liveEnd").focus();
        await page.keyboard.press("Shift+Tab");
        assert.equal(await page.evaluate(() => document.activeElement.id), "liveInterrupt");
        await page.keyboard.press("Space");
      }
      await interrupt;
      await page.getByText("Interrupted. Listening…", {exact:true}).waitFor();
      assert.equal(await page.evaluate(() =>
        activeFixtureStreams[0].getAudioTracks()[0].readyState), "live",
      "An actual interrupt must stop the reply without ending the conversation");
      await page.locator('#liveStatus[data-phase="Speaking"]').waitFor({timeout:15500});
      const final = await pinned(page, `${label} active again`, .91);
      const close = page.waitForResponse(response => response.ok() &&
        response.url().endsWith("/api/live/close"));
      if (label === "desktop") {
        await page.locator("#liveEnd").focus();
        await page.keyboard.press("Enter");
      } else {
        await page.mouse.click(final.end.x, final.end.y);
      }
      await close;
      await page.getByText("Conversation ended. Mic off.", {exact:true}).waitFor();
      assert.equal(await page.evaluate(() =>
        activeFixtureStreams[0].getAudioTracks()[0].readyState), "ended");
      assert.equal(await page.locator("#voiceTransport[data-active]").count(), 0);
      assert(await page.locator("#liveEnd").isHidden());
      assert.deepEqual(errors, []);
      await page.close();
      console.log(`PASS ${label}: scrolled active controls, resize, pointer and keyboard, real interrupt and mic teardown.`);
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
