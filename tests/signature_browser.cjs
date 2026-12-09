"use strict";
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const path = require("node:path");
const readline = require("node:readline");
const helper = process.env.CHROMIUM_HELPER && require(process.env.CHROMIUM_HELPER);
const cwd = path.resolve(__dirname, "..");

async function main() {
  const child = spawn(process.env.PYTHON || "python3", ["tests/signature_fixture_server.py"],
    {cwd, env:{...process.env,PYTHONPATH:cwd},stdio:["ignore","pipe","inherit"]});
  const childExit = new Promise(resolve => child.once("close", resolve));
  const lines = readline.createInterface({input:child.stdout});
  let browser, timer;
  try {
    const port = await new Promise((resolve,reject) => {
      timer = setTimeout(() => reject(Error("Signature fixture did not start.")),10000);
      lines.once("line",resolve); child.once("error",reject);
      child.once("exit",code=>reject(Error("Signature fixture exited: " + code)));
    });
    clearTimeout(timer); assert.match(port,/^\d+$/);
    browser = await chromium.launch({executablePath:helper ? await helper.executablePath() : process.env.CHROMIUM,
      args:[...(helper?.args ?? []),"--no-sandbox"]});
    const page = await browser.newPage({viewport:{width:390,height:900}});
    const origin = "http://127.0.0.1:" + port;
    const errors=[], calls=[];
    page.on("pageerror",error=>errors.push(error.message));
    page.on("request",req=>{if (req.url().startsWith(origin+"/api/signature/")) calls.push(req.url().split("/").pop());});
    await page.goto(origin);
    const panel = page.locator("#signatureReferences");
    await panel.getByText("Signature references",{exact:true}).click();
    await panel.getByLabel("Character",{exact:true}).selectOption("codec");
    await panel.locator("#signatureTake option").filter({hasText:"Reference fixture · Line 1"}).waitFor({state:"attached"});
    const listen = panel.getByRole("button",{name:"Play exact take",exact:true});
    const stop = panel.getByRole("button",{name:"Stop playback",exact:true});
    const save = panel.getByRole("button",{name:"Save reference",exact:true});
    const heard = panel.getByRole("checkbox");
    await listen.click();
    await page.waitForFunction(()=>{const a=document.getElementById("signatureAudio"); return a.currentTime>.1&&!a.ended;});
    await page.evaluate(()=>document.getElementById("signatureAudio").dispatchEvent(new Event("ended")));
    assert.equal(await save.isVisible(),false);
    assert.ok(!calls.includes("ended"));
    await stop.click();
    assert.equal(await save.isVisible(),false);
    await listen.click();
    await panel.getByText("Playback finished. Name the reference and confirm that you listened.",{exact:true}).waitFor();
    assert.equal(await heard.isChecked(),false);
    const label = panel.getByRole("textbox",{name:"Reference name"});
    await label.fill("Fixture reference");
    assert.equal(await save.isEnabled(),false);
    await page.evaluate(()=>{
      const field=document.getElementById("signatureHeard");
      field.checked=true;field.dispatchEvent(new Event("change"));
    });
    assert.equal(await save.isEnabled(),false);
    await page.evaluate(()=>{document.getElementById("signatureHeard").checked=false;});
    await heard.check();
    assert.equal(await save.isEnabled(),true);
    const wrote = page.waitForResponse(r=>r.url().endsWith("/api/signature/save")&&r.ok());
    await save.click();
    assert.equal((await wrote).headers()["cache-control"],"no-store");
    const replay = panel.getByRole("button",{name:"Play reference: Fixture reference"});
    await replay.waitFor();
    const narrow = await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1);
    assert.equal(narrow,true);
    if (process.env.EVIDENCE_DIR) await panel.screenshot({path:path.join(process.env.EVIDENCE_DIR,"signature-mobile.png")});
    await page.setViewportSize({width:1200,height:900});
    if (process.env.EVIDENCE_DIR) await panel.screenshot({path:path.join(process.env.EVIDENCE_DIR,"signature-desktop.png")});
    await replay.click();
    await panel.getByText("Reference finished.",{exact:true}).waitFor();
    assert.equal(calls.filter(x=>x==="save").length,1);
    await panel.getByLabel("Character",{exact:true}).selectOption("mabel");
    await panel.getByText("No saved references for this character.",{exact:true}).waitFor();
    assert.equal(await replay.isVisible(),false);
    assert.deepEqual(errors,[]);
    console.log("PASS: real Chromium listen-to-end, unchecked human review, private pinned save/play, isolated characters; 390px fit.");
  } finally {
    clearTimeout(timer);
    lines.close();
    await browser?.close(); child.kill(); await childExit;
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
