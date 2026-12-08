const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const h=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
(async()=>{
const b=await chromium.launch({executablePath:h?await h.executablePath():process.env.CHROMIUM,args:[...(h?.args??[]),"--no-sandbox"]});
try{
 const p=await b.newPage({viewport:{width:390,height:880}});
 const errors=[];p.on("pageerror",e=>errors.push(e.message));
 await p.goto(process.env.DEX_TEST_URL||"http://127.0.0.1:4316/");
 await p.locator("#talkView").waitFor({state:"visible"});
 for(const width of [390,768,1024,1440]){
   await p.setViewportSize({width,height:900});
   assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
   if(process.env.EVIDENCE_DIR&&(width===390||width===1440))await p.screenshot({path:process.env.EVIDENCE_DIR+"/after-"+width+".png",fullPage:true});
 }
 await p.locator("#quietDisplay").check();
 assert.equal(await p.locator(".channel-art").isVisible(),false);
 await p.reload();
 await p.locator("#talkView").waitFor({state:"visible"});
 assert.equal(await p.locator("#quietDisplay").isChecked(),true);
 await p.locator("#serviceReadiness summary").click();
 await p.locator("#serviceResults dt").filter({hasText:"Voice Shelf"}).waitFor();
 assert.match(await p.locator("#serviceResults").innerText(),/Speech recognition/);
 assert.deepEqual(errors,[]);
 console.log("PASS: four viewports, persisted Migraine Mode, separate readiness status, no browser errors.");
}finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1;});
