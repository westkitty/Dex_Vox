"use strict";
const assert=require("node:assert/strict");
const {LiveCaptionPreview,encodeFrames}=require("../cast_desk/live-caption-preview.js");
const token="0123456789abcdef0123456789abcdef";
const deferred=()=>{let resolve,reject;const promise=new Promise((r,j)=>{resolve=r;reject=j;});return {resolve,reject,promise};};
const frames=Array.from({length:175},(_,i)=>new Int16Array(320).fill(-i));
async function waitFor(predicate){
  const end=Date.now()+1800;
  while(!predicate()&&Date.now()<end)await new Promise(r=>setTimeout(r,10));
  assert(predicate(),"fixture did not reach expected state");
}
(async()=>{
  const requests=[],shown=[];
  let reads=0,next=0,pending=null;
  const preview=new LiveCaptionPreview({
    session:"fixture-session",currentTurn:()=>4,current:()=>true,display:t=>shown.push(t),
    request:async(name,args)=>{
      requests.push([name,args]);
      assert.equal(args.session,"fixture-session");
      assert.equal(args.turn,4);
      if(name==="caption-begin"){
        next=0;
        return {turn:4,capture:token,offset:0,frame_bytes:640,max_batch_frames:15,max_prefix_frames:175};
      }
      assert.equal(args.capture,token);
      if(name==="caption-append"){
        assert.equal(args.offset,next);
        const bytes=Buffer.from(args.pcm,"base64");
        const count=bytes.length/640;
        assert(count>=1&&count<=15);
        assert.equal(args.pcm,encodeFrames(frames.slice(next,next+count)));
        next+=count;
        return {turn:4,capture:token,offset:next};
      }
      if(name==="caption-read"){
        if(pending)return pending.promise;
        reads++;
        return {turn:4,capture:token,phase:"collecting",
          caption:{stage:"partial",sequence:reads,text:"Synthetic preview only"}};
      }
      assert.fail("Unexpected request "+name);
    }
  });
  preview.observe(frames.slice(0,80),14,Promise.resolve());
  await new Promise(r=>setTimeout(r,30));
  assert.equal(requests.length,0,"six trimmable trailing frames cannot drive 75 committed frames");
  const ready=deferred();
  preview.observe(frames.slice(0,75),0,ready.promise);
  await new Promise(r=>setTimeout(r,30));
  assert.equal(requests.length,0,"caption begin must wait for previous legitimate transport control");
  ready.resolve();
  await waitFor(()=>shown.includes("Synthetic preview only"));
  assert.equal(next,75);
  pending=deferred();
  await waitFor(()=>requests.filter(([name])=>name==="caption-read").length>=2);
  const finished=await preview.finish(Promise.resolve());
  assert.deepEqual(finished,{session:"fixture-session",turn:4,capture:token});
  assert.equal(shown.at(-1),"");
  pending.resolve({turn:4,capture:token,phase:"collecting",
    caption:{stage:"partial",sequence:99,text:"Stale result"}});
  await new Promise(r=>setTimeout(r,30));
  assert(!shown.includes("Stale result"),"a transcript resolving after finalization cannot reappear");
  preview.clear();

  let published=false;
  const append=deferred(), called=deferred();
  const revoked=new LiveCaptionPreview({session:"fixture-session",currentTurn:()=>4,current:()=>true,display:t=>{if(t)published=true;},
    request:async(name)=>{
      if(name==="caption-begin")return {turn:4,capture:token,offset:0,frame_bytes:640,max_batch_frames:15,max_prefix_frames:175};
      if(name==="caption-append"){called.resolve();return append.promise;}
      throw Error("A superseded scope must not poll.");
    }});
  revoked.observe(frames.slice(0,125),0,Promise.resolve());
  await called.promise;
  revoked.clear();
  append.resolve({turn:4,capture:token,offset:15});
  await new Promise(r=>setTimeout(r,20));
  assert.equal(published,false);
  const fallbackRequests=[];
  const secondToken="f".repeat(32);
  const fallback=new LiveCaptionPreview({session:"fixture-session",currentTurn:()=>1,current:()=>true,display:()=>{},
    request:async(name,args)=>{
      fallbackRequests.push([name,args]);
      if(name==="caption-begin"){
        const capture=fallbackRequests.length===1?token:secondToken;
        return {turn:1,capture,offset:0,frame_bytes:640,max_batch_frames:15,max_prefix_frames:175};
      }
      if(name==="caption-append")throw Error("Response lost after sending; outcome unknown.");
      assert.equal(name,"caption-cancel");
      return {turn:1,capture:token,cancelled:true};
    }});
  fallback.observe(frames.slice(0,75),0,Promise.resolve());
  await waitFor(()=>fallbackRequests.some(([name])=>name==="caption-append"));
  assert.deepEqual(await fallback.finish(Promise.resolve()),{session:"fixture-session",turn:1,capture:secondToken});
  assert.deepEqual(fallbackRequests.map(([name])=>name),["caption-begin","caption-append","caption-cancel","caption-begin"]);
  fallback.clear();
  // Fail an in-flight read belonging to a replaced capture after the new
  // capture has already rendered text. No revoked promise may erase it.
  const oldRead=deferred(), oldRequested=deferred();
  const replacementToken="a".repeat(32),replacementShown=[];
  let current=8;
  const replaced=new LiveCaptionPreview({
    session:"fixture-session",currentTurn:()=>current,current:()=>true,display:t=>replacementShown.push(t),
    request:async(name,args)=>{
      if(name==="caption-begin")return {turn:args.turn,capture:args.turn===8?token:replacementToken,
        offset:0,frame_bytes:640,max_batch_frames:15,max_prefix_frames:175};
      if(name==="caption-append")return {turn:args.turn,capture:args.capture,
        offset:args.offset+Buffer.from(args.pcm,"base64").length/640};
      assert.equal(name,"caption-read");
      if(args.turn===8){oldRequested.resolve();return oldRead.promise;}
      return {turn:9,capture:replacementToken,phase:"collecting",
        caption:{stage:"partial",sequence:1,text:"New capture kept"}};
    },
  });
  replaced.observe(frames.slice(0,75),0,Promise.resolve());
  await oldRequested.promise;
  replaced.clear();current=9;
  replaced.observe(frames.slice(0,75),0,Promise.resolve());
  await waitFor(()=>replacementShown.at(-1)==="New capture kept");
  oldRead.reject(Error("The old read failed late."));
  await new Promise(setImmediate);
  assert.equal(replacementShown.at(-1),"New capture kept");
  replaced.clear();

  console.log("PASS opt-in caption client: committed prefixes only, ordered PCM, stale/revoked results suppressed, and no retry of uncertain PCM.");
})().catch(e=>{console.error(e);process.exitCode=1;});
