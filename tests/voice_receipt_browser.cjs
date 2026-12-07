const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const {spawnSync} = require("node:child_process");

(async () => {
  const helper = process.env.CHROMIUM_HELPER && require(process.env.CHROMIUM_HELPER);
  const browser = await chromium.launch({
    executablePath: helper ? await helper.executablePath() : process.env.CHROMIUM || "/usr/bin/chromium",
    args: [...(helper?.args ?? []), "--no-sandbox", "--use-fake-device-for-media-stream",
      "--use-fake-ui-for-media-stream", "--use-file-for-fake-audio-capture="+process.env.MIC_FIXTURE,
      "--autoplay-policy=no-user-gesture-required"]
  });
  try {
    const page = await browser.newPage({acceptDownloads:true});
    const url = process.env.DEX_TEST_URL || "http://127.0.0.1:4315";
    const issues = [];
    page.on("pageerror", error => issues.push(error.message));
    await page.goto(url);
    const firstMeasurement = page.waitForResponse(r => r.url().endsWith("/api/live/measurement") && r.ok(),
      {timeout:20000});
    await page.getByRole("button", {name:"Start conversation"}).click();
    assert.equal((await (await firstMeasurement).json()).accepted,true);
    await page.locator("#liveStatus").filter({hasText:"is speaking"}).waitFor({timeout:16000});
    await page.getByRole("button", {name:"Interrupt", exact:true}).click();
    await page.getByText("Interrupted. Listening…", {exact:true}).waitFor();
    await page.getByRole("button", {name:"End conversation"}).click();
    await page.getByText("Audio, conversation and privacy settings", {exact:true}).click();
    await page.getByText("Call diagnostics (no conversation content)", {exact:true}).click();
    // The download becomes available only after the completed call receipt returns.
    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("button", {name:"Download timing report"}).click();
    const download = await downloadPromise;
    assert.equal(download.suggestedFilename(),"dex-vox-timing.json");
    const path = await download.path();
    const validation = spawnSync("python3",["-c",[
      "import sys",
      "from pathlib import Path",
      "from scripts.voice_release_gate import load_records,validate_records",
      "session,turns=validate_records(load_records(Path(sys.argv[1])))",
      "assert session['source']=='synthetic'",
      "assert any(r['outcome']=='played' and r['mic_to_ear_ms']>0 for r in turns)",
      "assert any(r['outcome']=='interrupted' for r in turns)",
    ].join("\n"),path], {encoding:"utf8"});
    assert.equal(validation.status,0,validation.stderr);
    assert.deepEqual(issues,[]);
    console.log("PASS: Chromium exported a real synthetic call's redacted timing receipt; output and interrupted outcomes verified.");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
