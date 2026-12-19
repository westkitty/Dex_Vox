const assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm");
function fixture(path){
  const orig=fs.readFileSync(path,"utf8");
  const code=orig.slice(orig.indexOf("(()=>{"),orig.indexOf('  const hintHolder=el("div");'));
  const ui=()=>({value:"",hidden:false,children:[],append(...children){this.children.push(...children)},setAttribute(){},addEventListener(){}});
  const ids={liveAdvancedSettings:ui(),modelSettings:ui(),modelControls:ui()};
  const doc={getElementById:id=>ids[id],createElement:ui,createComment:ui,addEventListener(){}};
  const calls=[],pending=[];
  const window={addEventListener(){},voxLive:{},voxSelect:{sync(e,options){if(!options.some(x=>x[0]===e.value))e.value=options[0][0]}}};
  const ctx=vm.createContext({document:doc,window,AbortSignal,performance,setTimeout:()=>1,clearTimeout(){},fetch(url,opt){
    calls.push({url,model:JSON.parse(opt.body).model});
    return new Promise(resolve=>pending.push({url,finish(payload,ok=true){resolve({ok,status:ok?200:502,json:async()=>payload});}}));
  }});
  vm.runInContext(code+`
    const spelling=el("input"),mode=el("select"),modeEffective=el("p"),modeLabels={};
    presets.value="standard";
    this.fixture={refreshModels,loadAgain,modelInfo,listModels};
  })();`,ctx);
  const f=ctx.fixture;
  const next=(url,payload,ok)=>{const i=pending.findIndex(x=>x.url.endsWith(url));assert.notEqual(i,-1,url);pending.splice(i,1)[0].finish(payload,ok);};
  return {...f,calls,next,wait:window.voxLive.waitForModel};
}
const names={default:"local",installed:["local:latest"]};
const noModels={default:null,installed:[]};
const ready={loaded:"local:latest",idle_seconds:75,inference_preset:"standard"};
const tick=()=>new Promise(setImmediate);
async function list(f,viaButton=false,value=names){
 const task=viaButton?f.refreshModels.onclick():f.listModels();
 f.next("live/models",value);return task;
}
async function prepare(f){
 const task=f.loadAgain.onclick();f.next("live/prepare-model",ready);await task;
}
async function main(){
 let f=fixture("cast_desk/live-settings.js");await list(f);await prepare(f);assert.match(f.modelInfo.textContent,/Ready to talk/);
 await list(f,true);assert.doesNotMatch(f.modelInfo.textContent,/Ready to talk/);
 const before=f.calls.length;const explicitStart=f.wait();f.next("live/prepare-model",ready);assert.equal(await explicitStart,"local");
 assert.equal(f.calls.length,before+1);
 f=fixture("cast_desk/live-settings.js");await list(f);
 const old=f.loadAgain.onclick();await list(f,true,noModels);
 f.next("live/prepare-model",ready);await old;await tick();
 assert.match(f.modelInfo.textContent,/No local model/);assert.equal(f.calls.filter(c=>c.url.endsWith("prepare-model")).length,1);
 f=fixture("cast_desk/live-settings.js");await list(f);await prepare(f);
 const down=f.refreshModels.onclick();f.next("live/models",{error:"Broker offline"},false);await down;
 assert.equal(f.modelInfo.textContent,"Broker offline");
 const afterFailure=f.wait();f.next("live/models",names);await tick();f.next("live/prepare-model",ready);
 assert.equal(await afterFailure,"local");
 console.log("Candidate: stale ready, in-flight removed model and failed refresh all revalidate without automatic prep.");
}
main().catch(e=>{console.error(e);process.exitCode=1;});
