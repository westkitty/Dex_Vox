"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    for(const [lane,width] of [["Keep",1280],["Discard",390]]){
      const page=await browser.newPage({viewport:{width,height:850}}), errors=[],requests=[];
      page.setDefaultTimeout(12000);
      page.on("pageerror",e=>errors.push(e.message));
      page.on("request",r=>{
        const path=new URL(r.url()).pathname;
        if(path.startsWith("/api/live/")&&r.method()==="POST")requests.push([path,r.postDataJSON()]);
      });
      await page.addInitScript(()=>{
        window.micAttempts=0;
        navigator.mediaDevices.getUserMedia=()=>{micAttempts++;throw Error("Text branch requested microphone.");};
      });
      await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4505");
      const start=page.locator("#openLiveText");
      await start.press("Enter");
      const panel=page.locator("#liveAlternateReply"), log=page.locator("#textConversation [aria-live=polite]");
      const input=page.locator("#liveTranscriptInput"), send=page.getByRole("button",{name:"Send text",exact:true});
      const type=async(message, expected)=>{
        await input.fill(lane+": "+message);await send.press("Enter");
        await log.getByText(expected,{exact:true}).waitFor();
      };
      await type("First.","First reply.");
      await type("Branch.","Original branch reply.");
      await panel.locator("summary").press("Enter");
      assert.match(await panel.textContent(),/Only the reply you keep/);
      await panel.getByRole("button",{name:"Generate alternative",exact:true}).press("Enter");
      await panel.getByText("Alternative branch reply.",{exact:true}).waitFor();
      assert(await send.isDisabled());
      assert(await log.getByText("Original branch reply.",{exact:true}).isVisible());
      const keep=lane==="Keep";
      await panel.getByRole("button",{name:keep?"Keep alternative":"Keep original",exact:true}).press("Enter");
      await panel.getByText(keep?"Alternative kept for this conversation.":"Original reply kept.",{exact:true}).waitFor();
      const selected=keep?"Alternative branch reply.":"Original branch reply.";
      const rejected=keep?"Original branch reply.":"Alternative branch reply.";
      assert(await log.getByText(selected,{exact:true}).isVisible());
      assert.equal(await log.getByText(rejected,{exact:true}).count(),0);
      await type("Next.","Only the selected reply was carried forward.");
      assert.equal(requests.filter(([p])=>p==="/api/live/text-alternate").length,1);
      assert.equal(requests.filter(([p])=>p==="/api/live/text-alternate-choice").length,1);
      assert.equal(requests.find(([p])=>p==="/api/live/text-alternate-choice")[1].keep,keep);
      assert(!requests.some(([p])=>p==="/api/live/utterance"||p==="/api/live/bookmark"));
      assert.equal(await page.evaluate(()=>micAttempts),0);
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      assert.deepEqual(errors,[]);
      await page.getByRole("button",{name:"End text conversation",exact:true}).press("Enter");
      await page.close();
      console.log("PASS "+lane+": true same-context browser branch, then local inference only sees retained choice.");
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
