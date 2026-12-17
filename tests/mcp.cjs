"use strict";
const assert=require("node:assert/strict");
const crypto=require("node:crypto");
const sdk=process.env.MCP_SDK_DIR||"@modelcontextprotocol/sdk";
const {Client}=require(sdk+"/client/index.js");
const {StreamableHTTPClientTransport}=require(sdk+"/client/streamableHttp.js");
(async()=>{
const home=process.env.DEX_TEST_URL||"http://127.0.0.1:4298";
const url=new URL("/mcp",home);
const token=process.env.DEX_VOX_MCP_KEY;
const req={method:"POST",headers:{"Content-Type":"application/json"},body:'{}'};
assert.equal((await fetch(url,req)).status,401);
assert.equal((await fetch(url,{...req,headers:{...req.headers,Authorization:"Bearer "+token,Origin:"https://example.org"}})).status,403);
const cs=await fetch(home+"/api/cast").then(r=>r.json());
const ids=cs.cast.map(c=>c.id);
for(const id of ["tiger","dexgpt","codec","projector","mabel"]){
 assert(ids.includes(id),"missing built-in cast member "+id);
}
assert.ok(ids.length>=5);
const client=new Client({name:"dex-test",version:"1.0.0"},{capabilities:{}});
const t=new StreamableHTTPClientTransport(url,{requestInit:{headers:{Authorization:"Bearer "+token}}});
await client.connect(t);
try{
const names=(await client.listTools()).tools.map(t=>t.name);
assert(names.includes("dex_vox_render_line"));
const {resources}=await client.listResources();
assert.equal(resources.length,1);
const {contents}=await client.readResource({uri:resources[0].uri});
assert(contents[0].text.includes("Checksum verified"));
const call=async(name,args)=>(await client.callTool({name,arguments:args}));
const {structuredContent:{lines}}=await call("dex_vox_scene_lines",{scene_id:"the-empty-box"});
assert(!("text" in lines[0]));
const id="sdk-"+crypto.randomUUID();
const args={line_id:lines[0].line_id,text:"The first page has been preserved.",render_id:id,expected:lines[0].selected};
await call("dex_vox_render_line",args);
await call("dex_vox_render_line",args);
let result;
for(let i=0;i<40;i++){
 result=(await call("dex_vox_render_status",{render_id:id})).structuredContent;
 if(result.status==="complete")break;
 await new Promise(r=>setTimeout(r,100));
}
assert.equal(result.status,"complete");
const ch=[];
let size;
for(let i=0;size===undefined||ch.length*98304<size;i++){
 const c=(await call("dex_vox_wav_chunk",{render_id:id,index:i}))._meta.chunk;
 assert.equal(c.index,i);size=c.bytes;ch.push(Buffer.from(c.b64,"base64"));
}
const wav=Buffer.concat(ch);
assert.equal(wav.length,size);
assert.equal(crypto.createHash("sha256").update(wav).digest("hex"),result.take.sha);
assert.equal(wav.subarray(0,4).toString(),"RIFF");
console.log("PASS: official MCP SDK handshake/list/call, denied unauthenticated and cross-origin requests, duplicate render ID, checksum-verified audio bytes.");
}finally{await client.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
