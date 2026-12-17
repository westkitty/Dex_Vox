const {chromium}=require("playwright");
const assert=require("node:assert/strict");
(async()=>{
const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
const b=await chromium.launch({executablePath:helper?await helper.executablePath():process.env.CHROMIUM||"/usr/bin/chromium",
args:[...(helper?.args??[]),"--no-sandbox","--autoplay-policy=no-user-gesture-required"]});
try {
 const p=await b.newPage({viewport:{width:390,height:844}});
 const errors=[];p.on("pageerror",e=>errors.push(e.message));p.on("dialog",d=>d.accept());
 await p.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4312");
 await p.getByRole("button",{name:"Voice Shelf",exact:true}).click();
 await p.locator("#savedVoices button").first().waitFor({state:"attached"});
 await p.getByText("Design a new voice").click();
 await p.locator("#designName").fill("Fixture Voice");
 await p.locator("#personality").fill("Measured, precise and slightly amused.");
 await p.getByRole("button",{name:"Create draft on DexDiffusion"}).click();
 await p.getByText("Draft created in DexDiffusion.",{exact:false}).waitFor();
 await p.locator("#auditionText").fill("The fixture is ready for a short audition.");
 await p.getByRole("button",{name:"Render two auditions"}).click();
 await p.getByRole("button",{name:"Play candidate 1"}).click();
 await p.waitForFunction(()=>document.querySelector("#player").currentTime>.05);
 const candidate=await p.locator("#player").getAttribute("src");
 const ref=await (await p.request.get(new URL(candidate,p.url()).href)).body();
 await p.locator("#voiceABReference").setInputFiles({name:"fixture-reference.wav",mimeType:"audio/wav",buffer:ref});
 await p.getByRole("button",{name:"Play A · Your recording"}).click();
 await p.getByText("A playing at matched level.",{exact:true}).waitFor();
 await p.getByRole("button",{name:"Play B · This take"}).click();
 await p.getByText("B playing at matched level.",{exact:true}).waitFor();
 await p.getByRole("button",{name:"Approve candidate 1"}).click();
 await p.getByText("Voice approved.",{exact:false}).waitFor();
 await p.locator("#bindSpeaker").selectOption("codec");
 assert.equal(await p.locator("#manualReview").isEnabled(),true,"approving a played candidate counts as listening");
 await p.locator("#manualReview").check();
 await p.getByRole("button",{name:/^Assign voice to /}).click();
 await p.locator("#voiceReadiness").filter({hasText:"Assignment was saved, but Live Talk could not confirm this exact voice."}).waitFor();
 await p.locator("#selectedBinding").filter({hasText:"Current voice: Fixture Voice"}).waitFor();
 assert.deepEqual(errors,[]);
 console.log("PASS: draft audition, manual approval, exact Codec assignment and local recovery when Live Talk cannot verify it.");
}finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
