"use strict";
(() => {
  const thresholds=[75,125,175]; // Committed prefixes only; 20 ms per frame.
  const token=value=>typeof value==="string"&&/^[0-9a-f]{32}$/.test(value);
  function encodeFrames(frames) {
    const bytes=new Uint8Array(frames.length*640), view=new DataView(bytes.buffer);
    frames.forEach((frame,i)=>{
      if(frame.length!==320)throw Error("Unexpected microphone frame.");
      for(let j=0;j<320;j++)view.setInt16(i*640+j*2,frame[j],true);
    });
    let raw="";
    for(let i=0;i<bytes.length;i+=8192)raw+=String.fromCharCode(...bytes.subarray(i,i+8192));
    return btoa(raw);
  }

  class LiveCaptionPreview {
    constructor({request,session,currentTurn,current,display}) {
      Object.assign(this,{request,session,currentTurn,current,display});
      this.scope=null;
      this.retiring=null;
    }
    valid(scope){return this.scope===scope&&this.current();}
    begin(settled) {
      if(this.scope)return this.scope;
      const scope={sequence:0,offset:0,wanted:0,requested:0,frames:null,sealed:false,running:null,timer:null,fault:false};
      this.scope=scope;
      scope.ready=Promise.all([settled,this.retiring]).then(async()=>{
        if(!this.valid(scope))return null;
        const turn=this.currentTurn(), r=await this.request("caption-begin",{session:this.session,turn});
        if(r?.turn!==turn||!token(r.capture)||r.offset!==0||r.frame_bytes!==640||
           r.max_batch_frames!==15||r.max_prefix_frames!==175)throw Error("Invalid live caption receipt.");
        return {session:this.session,turn,capture:r.capture};
      }).catch(()=>{scope.fault=true;return null;});
      return scope;
    }
    observe(frames,quiet,settled) {
      const committed=frames.length-Math.max(0,quiet-8);
      const wanted=thresholds.filter(t=>t<=committed).at(-1);
      if(!wanted)return;
      const scope=this.begin(settled);
      if(scope.sealed||scope.fault||wanted<=scope.wanted)return;
      scope.wanted=wanted;
      scope.frames=frames.slice(0,wanted);
      if(!scope.running)this.pump(scope);
    }
    pump(scope) {
      scope.running=(async()=>{
        const receipt=await scope.ready;
        if(!receipt||!this.valid(scope))return;
        while(this.valid(scope)&&!scope.sealed&&scope.offset<scope.wanted){
          const frames=scope.frames.slice(scope.offset,Math.min(scope.offset+15,scope.wanted));
          const r=await this.request("caption-append",{...receipt,offset:scope.offset,pcm:encodeFrames(frames)});
          if(!this.valid(scope))return;
          if(r?.turn!==receipt.turn||r.capture!==receipt.capture||r.offset!==scope.offset+frames.length)
            throw Error("Unexpected caption offset.");
          scope.offset=r.offset;
        }
        if(this.valid(scope)&&!scope.sealed&&scope.offset>=75&&!scope.timer)this.read(scope,receipt);
      })().catch(()=>{
        scope.fault=true;
        if(this.valid(scope))this.display("");
      }).finally(()=>{
        scope.running=null;
        if(this.valid(scope)&&!scope.sealed&&!scope.fault&&scope.offset<scope.wanted)this.pump(scope);
      });
    }
    read(scope,receipt) {
      if(!this.valid(scope)||scope.sealed||scope.fault)return;
      const timer=setTimeout(async()=>{
        if(!this.valid(scope)||scope.sealed||scope.fault)return;
        try {
          const r=await this.request("caption-read",receipt), draft=r?.caption;
          if(!this.valid(scope)||scope.sealed)return;
          if(r?.turn!==receipt.turn||r.capture!==receipt.capture||r.phase!=="collecting")return;
          if(draft?.stage==="partial"&&Number.isSafeInteger(draft.sequence)&&draft.sequence>scope.sequence&&
             typeof draft.text==="string"&&draft.text.length<=1200){
            scope.sequence=draft.sequence;
            this.display(draft.text.trim());
          }
        }catch{
          // A rejected read can no longer vouch for the old tentative words.
          // Preserve the sequence fence: a duplicate must stay hidden, and a
          // late failure from a revoked capture must not clear a newer one.
          if(this.valid(scope)&&!scope.sealed)this.display("");
        }finally{
          if(scope.timer===timer){scope.timer=null;this.read(scope,receipt);}
        }
      },180);
      scope.timer=timer;
    }
    async finish(settled) {
      const scope=this.begin(settled);
      scope.sealed=true;
      clearTimeout(scope.timer);
      scope.timer=null;
      scope.frames=null;
      this.display("");
      await scope.running;
      const receipt=await scope.ready;
      if(!this.valid(scope)||!receipt)return null;
      if(!scope.fault)return receipt;
      // Do not resend a possibly committed prefix. If its exact scope can
      // be cancelled, obtain an empty new scope for the ordinary final audio.
      try {
        const aborted=await this.request("caption-cancel",receipt);
        if(!this.valid(scope)||aborted?.turn!==receipt.turn||aborted.capture!==receipt.capture||
           aborted.cancelled!==true)return null;
        this.clear();
        const fresh=this.begin(Promise.resolve());
        fresh.sealed=true;
        const next=await fresh.ready;
        return this.valid(fresh)?next:null;
      } catch { return null; }
    }
    mute() {
      const scope=this.scope;
      // The completed turn already owns its receipt and PCM. Mute only
      // discards input that has not crossed the end-of-turn boundary.
      if(!scope||scope.sealed)return;
      this.clear();
      const retirement=scope.ready.then(receipt=>{
        if(receipt&&this.current())return this.request("caption-cancel",receipt);
      }).catch(()=>{}).finally(()=>{
        if(this.retiring===retirement)this.retiring=null;
      });
      this.retiring=retirement;
    }
    clear() {
      const scope=this.scope;
      this.scope=null;
      if(scope){clearTimeout(scope.timer);scope.timer=null;scope.frames=null;}
      this.display("");
    }
  }
  if(typeof module!=="undefined"&&module.exports)module.exports={LiveCaptionPreview,encodeFrames};
  else window.DexVoxCaptionPreview=LiveCaptionPreview;
})();
