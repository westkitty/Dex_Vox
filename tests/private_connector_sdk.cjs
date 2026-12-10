"use strict";
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const sdk = process.env.MCP_SDK_DIR || "@modelcontextprotocol/sdk";
const {Client} = require(sdk + "/client/index.js");
const {StreamableHTTPClientTransport} = require(sdk + "/client/streamableHttp.js");

(async () => {
  const url = new URL(process.env.DEX_VOX_FIXTURE_URL);
  assert.equal(url.protocol, "http:");
  assert.equal(url.hostname, "127.0.0.1");
  assert.equal(url.pathname, "/mcp");
  assert.ok(url.port && !url.search && !url.hash && !url.username && !url.password);
  const token = process.env.DEX_VOX_FIXTURE_KEY;
  assert.ok(token?.length >= 32);
  const request = {method:"POST", headers:{"Content-Type":"application/json"}, body:"{}"};
  assert.equal((await fetch(url, request)).status, 401);
  const client = new Client({name:"dex-vox-synthetic-connector-check", version:"1.0.0"}, {capabilities:{}});
  try {
    await client.connect(new StreamableHTTPClientTransport(url, {requestInit:{headers:{Authorization:"Bearer " + token}}}));
    assert.deepEqual((await client.listTools()).tools.map(tool => tool.name), ["dex_vox_fixture_status"]);
    const status = (await client.callTool({name:"dex_vox_fixture_status",arguments:{}})).structuredContent;
    assert.equal(status.label, "Calibration Lantern 731");
    assert.equal(status.synthetic, true);
    assert.match(status.rehearsal_id, /^[0-9a-f]{12}$/);
    if (process.env.DEX_VOX_EXPECTED_REHEARSAL_ID) {
      assert.equal(status.rehearsal_id, process.env.DEX_VOX_EXPECTED_REHEARSAL_ID);
    }
    const {resources} = await client.listResources();
    assert.deepEqual(resources.map(r => r.uri), [status.uri]);
    const {contents} = await client.readResource({uri:status.uri});
    assert.equal(contents[0].mimeType,"audio/wav");
    const wav = Buffer.from(contents[0].blob, "base64");
    assert.equal(crypto.createHash("sha256").update(wav).digest("hex"), status.sha256);
    if (process.env.DEX_VOX_FIXTURE_CHECK_BROWSER === "1") {
      const {chromium} = require("playwright");
      const browser = await chromium.launch({executablePath:process.env.CHROMIUM || undefined,args:["--mute-audio"]});
      try {
        const page = await browser.newPage();
        const result = await page.evaluate(async (b64) => {
          const offline = new OfflineAudioContext(1, 6400, 16000);
          const clip = await offline.decodeAudioData(Uint8Array.from(atob(b64), c=>c.charCodeAt(0)).buffer);
          const source = offline.createBufferSource();
          source.buffer = clip;
          source.connect(offline.destination);
          source.start();
          const rendered = await offline.startRendering();
          return {duration:clip.duration, peak:Math.max(...rendered.getChannelData(0).map(Math.abs))};
        }, contents[0].blob);
        assert.equal(result.duration, .4);
        assert.ok(result.peak > .1 && result.peak < .12);
      } finally { await browser.close(); }
    }
    console.log("PASS: read-only MCP catalog and checksum-confirmed synthetic WAV" +
      (process.env.DEX_VOX_FIXTURE_CHECK_BROWSER === "1" ? "; decoded and rendered offline in Chromium." : "."));
  } finally { await client.close(); }
})().catch(error => {console.error(error); process.exitCode = 1;});
