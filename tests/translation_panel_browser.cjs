"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);

(async()=>{
  const browser=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM,
    args:[...(helper?.args??[]),"--no-sandbox"]});
  try{
    for(const width of [1280,320]){
      const page=await browser.newPage({viewport:{width,height:844}});
      page.setDefaultTimeout(4500);
      const errors=[],submissions=[],cancellations=[],disallowed=[];
      let enabled=false, mode="success", release=null, onHold;
      const holdEntered=new Promise(resolve=>{onHold=resolve;});
      page.on("pageerror",error=>errors.push(error.message));
      page.on("request",request=>{
        const path=new URL(request.url()).pathname;
        if(request.method()==="POST"&&/^\/api\/(live\/|talk|mic|shelf|conversation)/.test(path))disallowed.push(path);
      });
      await page.addInitScript(()=>{
        window.translationMicAttempts=0;
        navigator.mediaDevices.getUserMedia=()=>{window.translationMicAttempts++;throw Error("Translation should not request capture.");};
      });
      await page.route("**/api/cast",async route=>{
        const actual=await route.fetch();
        await route.fulfill({response:actual,json:{...(await actual.json()),text_translation_enabled:enabled}});
      });
      await page.route("**/api/translate-text/cancel",async route=>{
        cancellations.push(route.request().postDataJSON());
        await route.fulfill({json:{cancelled:true}});
      });
      await page.route("**/api/translate-text",async route=>{
        const body=route.request().postDataJSON();
        submissions.push(body);
        if(mode==="hold")await new Promise(resolve=>{release=resolve;onHold();});
        if(mode==="error"){
          await route.fulfill({status:400,json:{error:"The local translation model is busy. Try again."}});
          return;
        }
        if(mode==="disconnect"){await route.abort("failed");return;}
        await route.fulfill({json:{source:body.source,target:body.target,
          text:body.source==="en"?"Todavía hay 7 libros. <strong>literal</strong>":"Jay’zen did not leave."}}).catch(()=>{});
      });
      await page.goto(process.env.DEX_TEST_URL);
      const panel=page.locator("#translateTextPanel"), summary=panel.locator("summary"), form=panel.locator("form");
      const direction=panel.getByLabel("Translation direction",{exact:true}), input=page.getByLabel("Text to translate"), output=page.getByLabel("Draft translation");
      const translate=page.getByRole("button",{name:"Translate",exact:true}), status=panel.getByRole("status");
      await summary.press("Enter");
      await status.filter({hasText:"Text translation is unavailable"}).waitFor();
      assert(await form.isHidden());
      assert.deepEqual(submissions,[]);
      await summary.press("Enter");
      enabled=true;
      await summary.press("Enter");
      await direction.waitFor();
      assert.equal(await direction.inputValue(),"");
      assert(await translate.isDisabled(),"no default direction can lead to an accidental send");
      await summary.press("Tab");
      assert(await direction.evaluate(node=>document.activeElement===node),"keyboard reaches the direction from the panel heading");
      await direction.selectOption("en-es");
      await input.fill("  There are still 7 books.  ");
      await translate.press("Enter");
      await output.waitFor();
      assert.equal(await output.inputValue(),"Todavía hay 7 libros. <strong>literal</strong>");
      assert.equal(await output.getAttribute("lang"),"es");
      assert.equal(await page.locator("#translateTextPanel strong").count(),0);
      assert.deepEqual(Object.keys(submissions[0]).sort(),["request_id","source","target","text"]);
      assert.match(submissions[0].request_id,/^[a-f0-9-]{36}$/);
      assert.equal(submissions[0].source,"en");
      assert.equal(submissions[0].target,"es");
      assert.equal(submissions[0].text,"There are still 7 books.");

      await direction.selectOption("es-en");
      assert(await output.isHidden(),"no stale draft after changing direction");
      await input.fill("  Jay’zen no se fue.  ");
      await translate.press("Enter");
      await output.waitFor();
      assert.equal(await output.inputValue(),"Jay’zen did not leave.");
      assert.equal(await output.getAttribute("lang"),"en");
      assert.equal(submissions[1].source,"es");
      assert.equal(submissions[1].target,"en");
      assert.equal(submissions[1].text,"Jay’zen no se fue.");
      const meter=await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth);
      assert(meter,"the workspace does not horizontally overflow");

      await input.fill("a".repeat(401));
      await translate.press("Enter");
      await status.filter({hasText:"Keep the text to 400 characters or fewer."}).waitFor();
      assert.equal(submissions.length,2,"oversized input never reaches the local model");
      await input.fill("🪁".repeat(400));
      await translate.press("Enter");
      await output.waitFor();
      assert.equal([...submissions.at(-1).text].length,400,"Unicode code points count the same as the server");
      await output.press("Escape");
      assert(await input.isHidden(),"Escape closes the panel from inside");
      assert(await summary.evaluate(node=>document.activeElement===node));
      await summary.press("Enter");
      await direction.waitFor();
      assert.equal(await input.inputValue(),"");
      assert.equal(await output.inputValue(),"");
      await direction.selectOption("es-en");
      await input.fill("  Jay’zen no se fue.  ");

      mode="error";
      await translate.press("Enter");
      await status.filter({hasText:"The local translation model is busy."}).waitFor();
      assert.equal(await input.inputValue(),"  Jay’zen no se fue.  ","transient error preserves a draft in the open panel");
      mode="disconnect";
      await translate.press("Enter");
      await status.filter({hasText:"Couldn’t reach Dex Vox"}).waitFor();
      assert(await output.isHidden());

      mode="hold";
      await translate.press("Enter");
      await status.filter({hasText:"Translating"}).waitFor();
      await holdEntered;
      await status.filter({hasText:/Still translating\. The first draft can take longer while the local model loads\./}).waitFor({timeout:6500});
      await page.waitForFunction(()=>document.querySelector("#translationStop").textContent==="Stop and clear");
      await Promise.all([
        page.waitForResponse(res=>res.url().endsWith("/api/translate-text/cancel")),
        page.getByRole("button",{name:"Recording Desk",exact:true}).press("Enter")
      ]);
      release();
      assert.deepEqual(cancellations.filter(c=>c.request_id===submissions.at(-1).request_id),[{request_id:submissions.at(-1).request_id}]);
      assert(cancellations.every(c=>Object.keys(c).join()==="request_id"));
      await page.getByRole("button",{name:"Live Talk",exact:true}).press("Enter");
      assert(await input.isHidden());
      await summary.press("Enter");
      await direction.waitFor();
      assert.equal(await direction.inputValue(),"");
      assert.equal(await input.inputValue(),"");
      assert.equal(await output.inputValue(),"");
      assert(await output.isHidden());
      assert.equal(await page.evaluate(()=>window.translationMicAttempts),0);
      assert.deepEqual(disallowed,[]);
      assert(await page.evaluate(()=>![...Object.values(localStorage),...Object.values(sessionStorage)].some(v=>/Jay’zen|7 books/.test(v))));
      assert.deepEqual(errors,[]);
      await page.close();
      console.log("PASS "+width+"px: keyboard directions, plain drafts, unavailable and reconnect errors, stale cancellation, no capture or storage.");
    }
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
