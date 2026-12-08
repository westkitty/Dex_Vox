"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs/promises"),os=require("node:os"),path=require("node:path");

function hesitationFixture(){
  // Two synthetic syllables with a 600 ms hesitation. No recorded speech.
  const rate=48000,length=rate*4;
  const file=Buffer.alloc(44+length*2);
  file.write("RIFF",0);file.writeUInt32LE(file.length-8,4);file.write("WAVEfmt ",8);
  file.writeUInt32LE(16,16);file.writeUInt16LE(1,20);file.writeUInt16LE(1,22);
  file.writeUInt32LE(rate,24);file.writeUInt32LE(rate*2,28);
  file.writeUInt16LE(2,32);file.writeUInt16LE(16,34);file.write("data",36);
  file.writeUInt32LE(length*2,40);
  for(let i=0;i<length;i++){
    const t=i/rate;
    if((t>=.30&&t<.78)||(t>=1.38&&t<1.86)){
      file.writeInt16LE(Math.round(11500*Math.sin(2*Math.PI*177*t)),44+i*2);
    }
  }
  return file;
}

(async()=>{
  const dir=await fs.mkdtemp(path.join(os.tmpdir(),"vox-adaptive-test-"));
  try{
    const fixture=path.join(dir,"hesitation.wav");
    await fs.writeFile(fixture,hesitationFixture());
    const helper=process.env.CHROMIUM_HELPER&&require(process.env.CHROMIUM_HELPER);
    const args=[...(helper?.args??[]),"--no-sandbox","--use-fake-device-for-media-stream",
      "--use-fake-ui-for-media-stream","--use-file-for-fake-audio-capture="+fixture];
    const lengths={};
    for(const mode of ["560","adaptive"]){
      const browser=await chromium.launch({args,executablePath:helper?await helper.executablePath():process.env.CHROMIUM});
      try{
        const p=await browser.newPage({viewport:{width:390,height:844}});
        const errors=[];p.on("pageerror",e=>errors.push(e.message));
        await p.goto(process.env.DEX_TEST_URL);
        await p.locator("#liveSettings > summary").click();
        assert.equal(await p.locator("#liveTurnEnd").inputValue(),"560");
        await p.getByLabel("Wait after speaking").selectOption(mode);
        await p.locator("#liveSettings > summary").click();
        assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
        const speech=p.waitForRequest(r=>r.url().endsWith("/api/live/utterance"),{timeout:15000});
        await p.getByRole("button",{name:"Start conversation"}).click();
        const request=await speech;
        lengths[mode]=Buffer.from(request.postDataJSON().pcm,"base64").length/32000;
        await p.getByRole("button",{name:"End conversation"}).click();
        await p.getByText(/Conversation ended. Mic off./).waitFor();
        assert.deepEqual(errors,[]);
      }finally{await browser.close();}
    }
    assert(lengths["560"]>=.3&&lengths["560"]<1,JSON.stringify(lengths));
    assert(lengths.adaptive>1.3&&lengths.adaptive<2,JSON.stringify(lengths));
    console.log("PASS: simulated mic sends the first syllable at fixed timing and keeps both across the hesitation in Adaptive.",lengths);
  }finally{await fs.rm(dir,{recursive:true,force:true});}
})().catch(error=>{console.error(error);process.exitCode=1;});
