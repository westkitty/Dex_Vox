"use strict";
const assert=require("node:assert/strict");
const test=require("node:test");
const fs=require("node:fs");
const vm=require("node:vm");
const route=require("../cast_desk/translation-send-route.js");

const input={kind:"audioinput",deviceId:"input-explicit",label:"MacBook Air Microphone",groupId:"apple-input"};
const monitor={kind:"audiooutput",deviceId:"monitor-explicit",label:"External Headphones",groupId:"apple-output"};
const bus={kind:"audiooutput",deviceId:"bus-explicit",label:"BlackHole 2ch",groupId:"virtual-bus"};
const selection={inputId:input.deviceId,monitorId:monitor.deviceId,sendId:bus.deviceId};
const listed=()=>[input,monitor,bus].map(row=>({...row}));
const prepared=()=>route.plan(listed(),selection);

function fixture(){
  const ops=[];
  const element={
    localName:"audio",paused:true,autoplay:false,sinkId:"",src:"",currentSrc:"",srcObject:null,
    async setSinkId(id){ops.push(["bind",id]);this.sinkId=id;},
    getAttribute(){return null;},querySelector(){return null;},
    play(){throw Error("This helper must never play media.");}
  };
  const devices={
    async enumerateDevices(){ops.push("enum");return listed();},
    getUserMedia(){throw Error("This helper must never open a microphone.");}
  };
  return {element,devices,ops};
}

test("loading initializes the explicit browser helper without touching environment or devices",()=>{
  const source=fs.readFileSync(require.resolve("../cast_desk/translation-send-route.js"),"utf8");
  const vmContext={window:{}};
  for(const key of ["navigator","fetch","Audio","document"]){
    Object.defineProperty(vmContext,key,{get(){throw Error("Unexpected "+key);}});
  }
  vm.runInNewContext(source,vmContext);
  assert.equal(typeof vmContext.window.DexVoxTranslationSendRoute.bind,"function");
  assert.equal(typeof vmContext.window.DexVoxTranslationSendRoute.privateOutputAllowed,"function");
});

test("exact named physical and BlackHole 2ch identities are frozen; all speculative alternatives fail",()=>{
  const plan=prepared();
  assert(Object.isFrozen(plan)&&Object.isFrozen(plan.input)&&Object.isFrozen(plan.monitor)&&Object.isFrozen(plan.send));
  assert.deepEqual(plan,{input,monitor,send:bus});
  assert.equal(route.isBlackHoleOutput(bus),true);
  assert.equal(route.isBlackHoleOutput({...bus,deviceId:"default"}),false);
  assert.equal(route.isBlackHoleOutput({...bus,groupId:""}),false);
  assert.equal(route.isBlackHoleOutput({...bus,label:"BlackHole 16ch"}),false);
  assert.equal(route.isBlackHoleOutput({...bus,kind:"audioinput"}),false);
  assert.equal(route.matches(plan,listed()),true);
  assert.equal(route.matches({input,monitor,send:bus},listed()),false,"no caller-forged plan");
  assert.equal(route.matches(plan,[...listed(),bus]),false,"ambiguously repeated sink");
  for(const [key, options] of Object.entries({
    inputId:["","default","communications",bus.deviceId,monitor.deviceId],
    monitorId:["","default","system-default",input.deviceId,bus.deviceId],
    sendId:["",input.deviceId,monitor.deviceId,"replacement-no-fallback"]
  })){
    for(const value of options)assert.throws(()=>route.plan(listed(),{...selection,[key]:value}));
  }
  for(const [field, value, index] of [
    ["label","BlackHole 16ch",2],["label","Default - BlackHole 2ch",2],["groupId","",2],
    ["label","VB-Cable",0],["label","Loopback Audio",1],["label","Unverified headset",1],
    ["groupId","virtual-bus",0],["groupId","virtual-bus",1],["kind","audioinput",2]
  ]){
    const rows=listed();rows[index][field]=value;
    assert.throws(()=>route.plan(rows,selection));
    assert.equal(route.matches(plan,rows),false);
  }
  const virtualAlias={...bus,deviceId:"new-virtual-alias",label:"Soundflower (2ch)",groupId:monitor.groupId};
  assert.throws(()=>route.plan([...listed(),virtualAlias],selection));
  assert.equal(route.matches(plan,[...listed(),virtualAlias]),false);
});

test("private preview rejects named virtual devices and ambiguous or virtual aliases",()=>{
  const data=listed();
  const outputAlias=(label,groupId)=>({kind:"audiooutput",deviceId:"default",label,groupId});
  assert.equal(route.privateOutputAllowed(data,monitor.deviceId),true);
  assert.equal(route.privateOutputAllowed(data,bus.deviceId),false);
  assert.equal(route.privateOutputAllowed(data,"no-longer-present"),false);
  assert.equal(route.privateOutputAllowed(data,""),false);
  assert.equal(route.privateOutputAllowed([...data,outputAlias("Default - BlackHole 2ch",bus.groupId)],""),false);
  assert.equal(route.privateOutputAllowed([...data,outputAlias("",bus.groupId)],""),false);
  assert.equal(route.privateOutputAllowed([...data,outputAlias("Default - External Headphones","unknown")],""),false);
  const physical=outputAlias("Default - External Headphones",monitor.groupId);
  assert.equal(route.privateOutputAllowed([...data,physical],""),true);
  assert.equal(route.privateOutputAllowed([...data,physical,physical],""),false);
  const virtual={...bus,deviceId:"loopback-1",label:"Loopback Audio"};
  assert.equal(route.privateOutputAllowed([...data,virtual],virtual.deviceId),false);
  const alias={...monitor,deviceId:"unknown",groupId:bus.groupId};
  assert.equal(route.privateOutputAllowed([...data,alias],alias.deviceId),false);
  const normal={...monitor,label:"Fixture headset"};
  assert.equal(route.privateOutputAllowed([input,normal],normal.deviceId),true);
  assert.equal(route.privateOutputAllowed([input,normal],""),true);
  assert.equal(route.privateOutputAllowed([input,normal,virtual],normal.deviceId),false);
});

test("bind uses only the exact one-use send sink, never private preview or any media",async()=>{
  const plan=prepared(),{element,devices,ops}=fixture();
  const result=await route.bind({mediaDevices:devices,element,plan,current:()=>true});
  assert.equal(result,plan);
  assert.deepEqual(ops,["enum",["bind",bus.deviceId],"enum"]);
  assert.equal(element.src,"");
  assert.equal(element.paused,true);
  await assert.rejects(route.bind({mediaDevices:devices,element,plan,current:()=>true}),/new empty/);
  const preview=fixture();
  preview.element.src="blob:existing-preview";
  preview.element.sinkId=monitor.deviceId;
  await assert.rejects(route.bind({mediaDevices:preview.devices,element:preview.element,plan,current:()=>true}),/separate/);
  assert.deepEqual(preview.ops,[]);
});

test("stale, missing, reused ids or false browser sink readback never authorize a send",async()=>{
  for(const stage of [0,1]){
    const {element,devices,ops}=fixture(), plan=prepared();
    let call=0;
    devices.enumerateDevices=async()=>{
      ops.push("enum");
      return call++===stage?[input,monitor,{...bus,groupId:"reused-id-new-group"}]:listed();
    };
    await assert.rejects(route.bind({mediaDevices:devices,element,plan,current:()=>true}),/device changed/);
    assert.deepEqual(ops,stage?["enum",["bind",bus.deviceId],"enum"]:["enum"]);
  }
  for(const [implementation,message] of [
    [async()=>{},"did not confirm"],
    [async()=>{throw Error("private device identifier");},"Could not route"]
  ]){
    const {element,devices}=fixture();
    element.setSinkId=implementation;
    await assert.rejects(route.bind({mediaDevices:devices,element,plan:prepared(),current:()=>true}),error=>{
      assert.match(error.message,new RegExp(message));
      assert.doesNotMatch(error.message,/private device identifier/);
      return true;
    });
  }
});

test("cancellation or concurrent claims during an await never produce a playable token",async()=>{
  const plan=prepared(),{element,devices,ops}=fixture();
  let release,announced,sourceStillCurrent=true;
  const entered=new Promise(resolve=>{announced=resolve;});
  element.setSinkId=async function(id){
    ops.push(["bind",id]);
    await new Promise(resolve=>{release=resolve;announced();});
    this.sinkId=id; // an old device binding can succeed late, but remains empty
  };
  const args={mediaDevices:devices,element,plan,current:()=>sourceStillCurrent};
  const pending=route.bind(args);
  await entered;
  await assert.rejects(route.bind(args),/new empty/);
  sourceStillCurrent=false;release();
  await assert.rejects(pending,/changed/);
  assert.deepEqual(ops,["enum",["bind",bus.deviceId]]);
  assert.equal(element.src,"");
  assert.equal(element.paused,true);
  sourceStillCurrent=true;
  element.sinkId="";
  await assert.rejects(route.bind(args),/new empty/);
});
