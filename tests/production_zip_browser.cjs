"use strict";
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const {execFile, spawn} = require("node:child_process");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");
const {promisify} = require("node:util");
const run = promisify(execFile);
const helper = process.env.CHROMIUM_HELPER && require(process.env.CHROMIUM_HELPER);
const cwd = path.resolve(__dirname, "..");
const python = process.env.PYTHON || "python3";
const env = {...process.env, PYTHONPATH: cwd};

async function main() {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "dex-vox-production-"));
  const source = path.join(root, "original");
  const restored = path.join(root, "restored");
  const packageFile = path.join(root, "downloaded.zip");
  const fixture = path.join("tests", "production_zip_fixture.py");
  const server = spawn(python, [fixture, "serve", source], {cwd, env, stdio: ["ignore", "pipe", "inherit"]});
  const serverExit = new Promise(resolve => server.once("close", resolve));
  const lines = readline.createInterface({input: server.stdout});
  let browser, timer;
  try {
    const port = await new Promise((resolve, reject) => {
      timer = setTimeout(() => reject(new Error("Production ZIP fixture did not start")), 30000);
      lines.once("line", resolve);
      server.once("error", reject);
      server.once("exit", (code, signal) => reject(new Error(`Production ZIP fixture exited: ${code || signal}`)));
    });
    clearTimeout(timer);
    assert.match(port, /^\d+$/);
    const base = "http://127.0.0.1:" + port;
    browser = await chromium.launch({executablePath: helper ? await helper.executablePath() : process.env.CHROMIUM,
      args: [...(helper?.args ?? []), "--no-sandbox"]});
    const page = await browser.newPage({viewport: {width: 390, height: 900}, acceptDownloads: true});
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.route("**/*", route => new URL(route.request().url()).origin === base ? route.continue() : route.abort());
    await page.goto(base);
    await page.locator("#scenes").locator("option").filter({hasText: "Production ZIP fixture"}).waitFor({state: "attached"});
    await page.locator("#scenes").selectOption({label: "Production ZIP fixture"});
    await page.getByRole("heading", {name: "Production ZIP fixture", exact: true}).waitFor();
    await page.getByText("Timeline and captions", {exact: true}).click();
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("link", {name: "Download production ZIP", exact: true}).click(),
    ]);
    assert.match(download.suggestedFilename(), /\.zip$/i);
    await download.saveAs(packageFile);
    assert.equal(await download.failure(), null);
    assert.ok((await fs.stat(packageFile)).size > 25 * 1024 * 1024, "fixture should exercise a real-sized ZIP");
    assert.deepEqual(errors, []);
    await browser.close();
    browser = null;

    const options = {cwd, env, timeout: 30000};
    const command = ["-m", "cast_desk.scene_package", packageFile, "--restore-to", restored];
    const result = await run(python, command, options);
    const receipt = JSON.parse(result.stdout);
    assert.equal(receipt.verified, true);
    // An existing destination is not an overwrite path; prove it remains intact below.
    await assert.rejects(run(python, command, options), {code: 1});
    const proof = await run(python, [fixture, "verify", source, restored, packageFile, JSON.stringify(receipt)], options);
    console.log("PASS: browser production ZIP and exact isolated restore:", proof.stdout.trim());
  } finally {
    clearTimeout(timer);
    lines.close();
    await browser?.close();
    server.kill();
    await serverExit;
    await fs.rm(root, {recursive: true, force: true});
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
