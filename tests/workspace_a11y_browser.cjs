"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);

(async()=>{
  const browser=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,
    args:[...(h?.args??[]),"--no-sandbox"]});
  try{
    for(const [label,width] of [["desktop",1280],["narrow",390]]){
      const page=await browser.newPage({viewport:{width,height:880},reducedMotion:"reduce"});
      page.setDefaultTimeout(5000);
      const errors=[],calls=[];
      page.on("pageerror",e=>errors.push(e.message));
      page.on("request",request=>{
        const path=new URL(request.url()).pathname;
        if(path==="/api/render"||path==="/api/live/start"||path.startsWith("/api/shelf/")&&path.endsWith("bind"))calls.push(path);
      });
      await page.addInitScript(()=>{
        window.captureAttempts=0;
        window.playAttempts=0;
        window.fixtureDevices=[
          {kind:"audioinput",deviceId:"fixture-desk-input",label:"Fixture desk microphone"},
          {kind:"audioinput",deviceId:"fixture-headset-input",label:"Fixture headset microphone"},
          {kind:"audiooutput",deviceId:"fixture-headset-output",label:"Fixture headset playback"},
        ];
        navigator.mediaDevices.getUserMedia=()=>{window.captureAttempts++;throw Error("Unexpected microphone use");};
        navigator.mediaDevices.enumerateDevices=async()=>fixtureDevices;
        // Locally synthetic selector support (no sink is opened).
        Object.defineProperty(AudioContext.prototype,"setSinkId",{configurable:true,value:()=>{
          throw Error("Unexpected output routing");
        }});
        HTMLMediaElement.prototype.play=async()=>{window.playAttempts++;throw Error("Unexpected playback");};
      });
      let emptyShelf=false;
      await page.route("**/api/live/voice-readiness",r=>r.request().postDataJSON().speaker==="tiger"
        ?r.fulfill({json:{state:"unavailable"}}):r.continue());
      await page.route("**/api/shelf/library",async route=>{
        const response=await route.fetch(),data=await response.json();
        const profile=data.profiles[0];
        data.profiles=emptyShelf?[]:[
          {...profile,id:"fixture-c",name:"Cedar Studio"},
          {...profile,id:"fixture-g",name:"Granite Studio"},
          {...profile,id:"fixture-m",name:"Meadow Studio"},
        ];
        await route.fulfill({response,json:data});
      });
      const key=name=>page.keyboard.press(name);
      const focus=id=>page.waitForFunction(id=>document.activeElement?.id===id,id);
      const voice=id=>page.waitForFunction(id=>document.activeElement?.dataset.voice===id,id);
      const pressed=()=>page.locator("#savedVoices [aria-pressed=true]").evaluateAll(e=>e.map(b=>b.dataset.voice));
      await page.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4316/");
      await page.locator("#talkView").waitFor();
      // Unavailable voice and disconnected audio routing must remain useful with a keyboard,
      // without granting permission, binding an approval, or opening an output stream.
      const tabTo=async (locator,direction="Tab")=>{
        for(let i=0;i<36;i++){
          if(await locator.evaluate(el=>document.activeElement===el))return;
          await key(direction);
        }
        throw Error("Keyboard traversal missed "+locator);
      };
      await key("Tab");await key("Enter");await focus("liveHeading");
      await tabTo(page.locator("#characterPicker > summary"));await key("Enter");
      const tiger=page.locator('#characterOptions button[data-speaker="tiger"]');
      await tabTo(tiger);await key("Enter");
      const status=page.locator("#liveStatus"),blocked=page.locator("#liveStart"),setup=page.locator("#openVoiceShelf");
      await status.filter({hasText:"assigned voice is unavailable"}).waitFor();
      assert.equal(await blocked.isDisabled(),true);
      assert.equal(await setup.getAttribute("aria-describedby"),"liveStatus");
      await tabTo(page.locator("#liveSettings > summary"));await key("Enter");
      const mic=page.getByRole("combobox",{name:"Microphone",exact:true});
      const output=page.getByRole("combobox",{name:"Playback",exact:true});
      const hint=page.locator("#liveDeviceHint");
      await page.getByRole("option",{name:"Fixture headset playback",exact:true}).waitFor({state:"attached"});
      assert.equal(await mic.getAttribute("aria-describedby"),"liveDeviceHint");
      assert.equal(await output.getAttribute("aria-describedby"),"liveDeviceHint");
      assert.equal(await hint.getAttribute("role"),"status");
      await tabTo(mic);await key("End");
      assert.equal(await mic.inputValue(),"fixture-headset-input");
      await tabTo(output);await key("End");
      assert.equal(await output.inputValue(),"fixture-headset-output");
      await page.evaluate(()=>{
        window.fixtureDevices=fixtureDevices.filter(d=>d.kind!=="audiooutput");
        navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
      });
      await hint.filter({hasText:/playback device.*System default/}).waitFor();
      assert.equal(await output.inputValue(),"");
      assert.equal(await mic.inputValue(),"fixture-headset-input");
      await focus("liveOutputDevice");
      await page.evaluate(()=>{
        fixtureDevices.push({kind:"audiooutput",deviceId:"fixture-headset-output",label:"Fixture headset playback"});
        navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
      });
      await page.getByRole("option",{name:"Fixture headset playback",exact:true}).waitFor({state:"attached"});
      assert.equal(await output.inputValue(),"","a returning device is not reselected without a choice");
      await key("End");
      assert.equal(await output.inputValue(),"fixture-headset-output");
      await hint.filter({hasText:"Device names may appear"}).waitFor();
      assert(!String(await hint.textContent()).includes("Unavailable:"));
      await tabTo(setup,"Shift+Tab");await key("Enter");await focus("shelfHeading");
      await page.getByText("3 saved voices",{exact:true}).waitFor();
      assert.equal(await page.locator("#bindSpeaker").inputValue(),"tiger");
      assert.equal(await page.locator("#manualReview").isChecked(),false);
      assert.deepEqual(calls,[]);
      assert.equal(await page.evaluate(()=>[captureAttempts,playAttempts].join(",")),"0,0");

      // Return to a clean page for the other keyboard workspaces.
      await page.reload();await page.locator("#talkView").waitFor();
      await key("Tab");
      await page.waitForFunction(()=>document.activeElement?.classList.contains("skip"));
      await key("Enter");await focus("liveHeading");
      await key("Shift+Tab");await focus("sceneTab");
      await key("Enter");await focus("deskHeading");
      await page.waitForFunction(()=>!document.querySelector("#scenes").disabled);
      await key("Tab");await focus("scenes");
      await key("Tab");await focus("create");
      await key("Enter");await focus("title");
      assert.equal(await page.locator("#create").getAttribute("aria-expanded"),"true");
      await key("Escape");await focus("create");
      assert.equal(await page.locator("#create").getAttribute("aria-expanded"),"false");
      await key("Enter");await focus("title");
      await page.keyboard.type("Keyboard desk " + label);
      await key("Enter");await focus("sceneName");
      assert.equal(await page.locator("#sceneName").textContent(),"Keyboard desk "+label);
      assert.equal(await page.locator("#create").getAttribute("aria-expanded"),"false");
      if(process.env.EVIDENCE_DIR)await page.screenshot({path:`${process.env.EVIDENCE_DIR}/workspace-recording-${label}.png`});

      await page.locator("#sceneEmpty").waitFor();
      assert.equal(await page.locator("#play").isDisabled(),true);
      assert.equal(await page.locator("#fill").isDisabled(),true);
      await page.locator("#firstLine").focus();await key("Enter");await focus("text");
      await page.keyboard.type("First scripted line.");
      await page.getByRole("button",{name:"Add to scene",exact:true}).click();
      await page.locator("#sceneEmpty").waitFor({state:"hidden"});
      assert.equal(await page.locator("#lines section").count(),1);
      await page.getByText(/No take yet. Import a WAV/).waitFor();
      assert.equal(await page.locator("#play").isDisabled(),true);
      assert.equal(await page.locator("#fill").isEnabled(),true);
      await page.locator("#sceneName").focus();
      await key("Control+k");await focus("commandSearch");
      await key("Escape");await focus("sceneName");
      await key("Control+k");await focus("commandSearch");
      await page.keyboard.type("voice shelf");await key("ArrowDown");await key("Enter");await focus("shelfHeading");
      await page.getByText("3 saved voices",{exact:true}).waitFor();
      await key("Tab");await focus("voiceSearch");
      await key("Tab");await voice("fixture-c");
      assert.deepEqual(await pressed(),[]);
      await key("ArrowDown");await voice("fixture-g");
      await key("End");await voice("fixture-m");
      await key("Home");await voice("fixture-c");
      assert.deepEqual(await pressed(),[]);
      await key("ArrowDown");await voice("fixture-g");
      await key("Space");assert.deepEqual(await pressed(),["fixture-g"]);
      await page.getByText("Granite Studio · Listen and confirm before assigning.",{exact:true}).waitFor();
      assert.equal(await page.locator("#manualReview").isChecked(),false);
      assert.equal(await page.locator("#savedVoices button[tabindex='0']").count(),1);
      const ring=await page.evaluate(()=>getComputedStyle(document.activeElement).outlineStyle);
      assert.notEqual(ring,"none");
      if(process.env.EVIDENCE_DIR)await page.screenshot({path:`${process.env.EVIDENCE_DIR}/workspace-shelf-${label}.png`});
      await key("Tab");await focus("playSavedVoice");
      await key("Tab");await focus("bindSpeaker");
      await key("Shift+Tab");await focus("playSavedVoice");
      await key("Shift+Tab");await voice("fixture-g");
      await key("Shift+Tab");await focus("voiceSearch");
      await page.keyboard.type("no matches");
      await page.getByText("No matching saved voices.",{exact:true}).waitFor();
      await key("Tab");await focus("bindSpeaker");

      emptyShelf=true;
      await page.locator("#shelfRefresh").click();
      await page.getByText(/No saved voices yet/).waitFor();
      await page.locator("#firstVoice").focus();await key("Enter");await focus("designName");
      await page.locator("#designDetails[open]").waitFor();
      assert.equal(await page.getByRole("button",{name:/^Assign voice to /}).isDisabled(),true);

      assert.deepEqual(calls,[]);
      assert.equal(await page.evaluate(()=>[captureAttempts,playAttempts].join(",")),"0,0");
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
      assert.deepEqual(errors,[]);
      await page.close();
      console.log("PASS "+label+": keyboard device routing/recovery and unavailable voice guidance; Desk and Shelf flows; no audio/rendering/binding.");
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
