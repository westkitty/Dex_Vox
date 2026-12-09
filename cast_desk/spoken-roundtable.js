"use strict";
(()=>{
  const get=id=>document.getElementById(id), node=name=>get("roundtableSpoken"+name);
  const panel=get("spokenRoundtable"), view=get("talkView"), live=window.voxLive;
  if(!panel||!view||!live)return;
  const [a,b,limit,approval,prepare,record,stop,transcribe,review,draft,render,play,interrupt,end,status]=
    ["SpeakerA","SpeakerB","Limit","Approval","Prepare","Record","Stop","Transcribe","Review","Draft","Render","Play","Interrupt","End","Status"].map(node);
  if(![a,b,limit,approval,prepare,record,stop,transcribe,review,draft,render,play,interrupt,end,status].every(Boolean))return;
  const ask=node("Ask"), typeCue=node("Type"), useLast=node("UseLast");
  const c=node("SpeakerC"), selects=[a,b,...(c?[c]:[])], setupIssue=node("SetupIssue");
  const lines=get("callRoundtableEntries"), empty=get("callRoundtableEmpty"), clear=get("callRoundtableClear");
  function clearDialogue(){
    lines?.replaceChildren();
    if(empty)empty.hidden=false;
    if(clear)clear.hidden=true;
    if(view.dataset.conversation==="roundtable")live.chamberMode(null);
  }
  function markPlayed(line, count){
    if(!lines||!line||lines.lastElementChild?.dataset.turn===String(count))return;
    const follow=lines.scrollHeight-lines.scrollTop-lines.clientHeight<52;
    const row=document.createElement("li"), name=document.createElement("strong"), words=document.createElement("p");
    row.dataset.speaker=line.speaker;row.dataset.turn=String(count);
    name.textContent=names.get(line.speaker)||"Character";
    words.textContent=line.text;
    row.append(name,words);lines.append(row);
    if(empty)empty.hidden=true;
    if(follow)lines.scrollTop=lines.scrollHeight;
  }
  clear?.addEventListener("click",()=>{
    clearDialogue();
    if(visible())(prepare.disabled?panel.querySelector("summary"):prepare)?.focus({preventScroll:true});
  });
  const mic=get("liveMicDevice"), sink=get("liveOutputDevice"), ordinaryPlayer=get("player");
  if(!mic||!sink||!ordinaryPlayer)return;
  const MAX_SAMPLES=8*16000, MIN_SAMPLES=4160, WAV_LIMIT=4*1024*1024;
  const HOST_LEASE_MS=120000, CAPTURE_MS=8000, PERMISSION_MS=15000;
  const stamp=()=>[performance.now(),Date.now()];
  function remaining(s){
    const [mono,wall]=stamp();
    return HOST_LEASE_MS-Math.max(0,mono-s.lease[0],wall-s.lease[1]);
  }
  const phases=new Set(["preparing","ready","recognizing","review","rendering","output_ready","offered","draining","complete","closed","refused"]);
  const needsSpeaker=new Set(["ready","review","rendering","output_ready","offered"]);
  const message=text=>{status.textContent=text;};
  const visible=()=>panel.open&&!panel.hidden&&!view.hidden&&!view.hasAttribute("data-focus-mode")&&!document.hidden;
  const needsRoutes=()=>live.audioSelectionReviewPending?.()===true;
  const busyElsewhere=()=>live.hasConversation?.()||live.isCalibrating?.()||live.isLegacyMicBusy?.()||
    !ordinaryPlayer.paused||Boolean(get("spokenTranslation")?.open);
  const matchingDevices=s=>s.inputId===mic.value&&s.outputId===sink.value;
  let round=null, retiring=null, permission=null, approvedKey="", names=new Map(), repliesAvailable=false;
  function owned(){return Boolean(round||retiring||permission);}
  live.isRoundtableBusy=owned;
  const active=s=>round===s&&visible()&&matchingDevices(s)&&!needsRoutes();
  function phase(s,next,text){if(round===s){s.phase=next;message(text);paint();}}
  function speakerOrder(){return [a.value,b.value,...(c?.value?[c.value]:[])];}
  function choice(){return JSON.stringify([speakerOrder(),limit.value]);}
  function validSetup(order,count){
    return [2,3].includes(order.length)&&order.every(id=>names.has(id))&&
      new Set(order).size===order.length&&Number.isInteger(count)&&count>=order.length&&count<=9;
  }
  function canRecord(){return Boolean(navigator.mediaDevices?.getUserMedia&&window.AudioWorkletNode);}
  function usable(){return Boolean(window.AudioContext&&crypto.randomUUID&&crypto.subtle&&(typeCue||canRecord()));}
  function paint(){
    const s=round, stage=s?.phase;
    const order=speakerOrder(), duplicate=order.every(Boolean)&&new Set(order).size!==order.length;
    const minimum=[...limit.options].find(option=>option.value==="2");
    if(minimum)minimum.disabled=Boolean(c?.value);
    if(setupIssue){
      setupIssue.hidden=!duplicate;
      setupIssue.textContent=duplicate?"Each slot needs a different character.":"";
    }
    for(const select of selects)select.disabled=owned();
    limit.disabled=approval.disabled=owned();
    prepare.disabled=owned()||!usable()||needsRoutes()||
      !validSetup(order,Number(limit.value))||!approval.checked||approvedKey!==choice();
    record.hidden=stage!=="ready"||!canRecord();record.disabled=Boolean(permission)||busyElsewhere();
    if(typeCue){
      typeCue.hidden=stage!=="ready";
      typeCue.disabled=Boolean(permission)||busyElsewhere();
    }
    if(useLast){
      useLast.hidden=stage!=="ready"||!s.lastPlayed||!repliesAvailable;
      useLast.disabled=useLast.hidden||Boolean(permission)||busyElsewhere();
    }
    stop.hidden=stage!=="recording";
    transcribe.hidden=stage!=="recorded";
    review.hidden=stage!=="review"&&stage!=="drafting";
    draft.readOnly=stage==="drafting";
    render.disabled=stage!=="review"||!draft.value.trim()||[...draft.value.trim()].length>700;
    if(ask){
      ask.hidden=!repliesAvailable||Boolean(s?.replyDrafted);
      ask.disabled=ask.hidden||render.disabled;
    }
    play.hidden=stage!=="output_ready";
    interrupt.hidden=!s||["preparing","ready","stopping","complete"].includes(stage);
    interrupt.disabled=stage==="stopping";
    end.hidden=!s&&!retiring;
    end.disabled=Boolean(retiring?.pending)||stage==="stopping";
    end.textContent=retiring?"Retry host cleanup":"End spoken round";
  }
  function reportOwnership(){paint();live.refreshInputCheck?.();}
  function clearApproval(){approvedKey="";approval.checked=false;}
  function nextCue(s){
    draft.value="";s.line=null;s.replyDrafted=false;
    const choice=typeCue?(canRecord()?"Type or record a cue when ready.":"Type a cue when ready."):"Record one cue when ready.";
    phase(s,"ready","Next: "+(names.get(s.next)||"the selected participant")+". Microphone off. "+choice);
  }
  function verify(s,r,states=phases){
    if(r?.round!==s.id||!states.has(r.state)||!Number.isSafeInteger(r.played)||r.played<0||r.played>s.limit||
       !Number.isSafeInteger(r.generation)||r.generation<0||
       (r.next!==null&&r.next!==s.order[r.played%s.order.length])||
       (needsSpeaker.has(r.state)&&(r.next===null||r.played>=s.limit))||
       (r.state==="complete"&&(r.next!==null||r.played!==s.limit)))throw Error("The paired host did not confirm this round.");
    return r;
  }
  function turnState(s,r,states){
    verify(s,r,states);
    if(r.generation!==s.generation||r.played!==s.played)throw Error("The paired host did not confirm this cue.");
    return r;
  }
  function net(s,path,body={},signal,ms=9000){
    const deadline=AbortSignal.timeout(ms);
    return fetch("/api/spoken-roundtable/"+path,{
      method:"POST",cache:"no-store",headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},
      body:JSON.stringify({round:s.id,...body}),
      signal:signal?AbortSignal.any([signal,deadline]):deadline,
      keepalive:path==="close"||path==="interrupt"||path==="drained"
    }).then(async r=>{
      if(Number(r.headers.get("Content-Length"))>5600000)throw Error("The paired host returned an oversized receipt.");
      const receipt=await r.json().catch(()=>null);
      if(!r.ok||!receipt)throw Error(typeof receipt?.error==="string"
        ?receipt.error:"The paired host could not confirm this step.");
      return receipt;
    });
  }
  function tracksOff(stream){for(const track of stream?.getTracks()||[])track.stop();}
  function silence(s){
    clearTimeout(s.cutoff);
    tracksOff(s.stream);
    if(s.tap){s.tap.port.onmessage=null;s.tap.disconnect();}
    s.mic?.disconnect();
    if(s.source){s.source.onended=null;try{s.source.stop();}catch{}s.source.disconnect();}
    s.stream=s.tap=s.mic=s.source=null;
    const context=s.audio;s.audio=null;
    return context&&context.state!=="closed"?context.close():Promise.resolve();
  }
  function clearTurn(s){
    s.operation?.abort();s.operation=null;
    s.pcm=null;s.count=0;s.line=null;draft.value="";
    return silence(s);
  }
  function newOp(s){s.operation?.abort();return s.operation=new AbortController();}
  const current=(s,op)=>active(s)&&s.operation===op&&!op.signal.aborted&&!busyElsewhere();

  async function finishRetired(job){
    if(retiring!==job||job.pending)return;
    job.pending=true;paint();
    try{
      // Even if browser context close failed, request terminal host shutdown;
      // never attest a possible output drain if local stop is uncertain.
      const quiet=await job.quiet.then(()=>true,()=>false);
      if(quiet&&job.s.mayOwnOutput){
        const {generation}=job.s;
        try{
          const stopped=verify(job.s,await net(job.s,"interrupt",{generation}));
          if(stopped.generation===generation){
            verify(job.s,await net(job.s,"drained",{generation}));
            job.s.mayOwnOutput=false;
          }
        }catch{/* Still send terminal close. If ownership was ambiguous, retry below. */}
      }
      // The host releases the lease on the final exact ACK and can return
      // its cached complete receipt to a later close for the same round.
      const closingStates=new Set(["closed","draining","complete"]);
      let reply=verify(job.s,await net(job.s,"close"),closingStates);
      const expires=performance.now()+8000;
      while(reply.state==="draining"&&performance.now()<expires){
        await delay(400);
        reply=verify(job.s,await net(job.s,"status",{},undefined,3500),closingStates);
      }
      const complete=reply.state==="complete"&&reply.generation===job.s.generation;
      if((reply.state!=="closed"&&!complete)||!quiet)
        throw Error("The previous spoken round has not been confirmed closed.");
      if(retiring===job){retiring=null;message(job.text);reportOwnership();}
    }catch{
      if(retiring===job)message("Microphone and playback are off. Host cleanup wasn’t confirmed. Retry cleanup before another round.");
    }finally{job.pending=false;paint();}
  }
  function closeRound(s,text="Spoken round ended. Microphone and playback are off.", keepDialogue=false){
    if(round!==s)return;
    round=null;s.lastPlayed=null;clearApproval();
    if(keepDialogue&&clear&&lines?.childElementCount)clear.hidden=false;
    else clearDialogue();
    // Catch immediately, but never attest output drain when local close was uncertain.
    const quiet=clearTurn(s);quiet.catch(()=>{});
    const job=retiring={s,quiet,text,pending:false};
    message("Microphone and playback are stopping. Closing the previous round…");
    reportOwnership();
    void finishRetired(job);
  }
  function fail(s,op,error){
    if(current(s,op))closeRound(s,error.name==="TimeoutError"
      ?"The paired host took too long. No cue was retried.":error.message||"The local step failed. Start a new round when ready.");
  }

  function stopCapture(s){
    if(!active(s)||s.phase!=="recording")return;
    silence(s).catch(()=>{});
    if(s.count<MIN_SAMPLES){
      s.pcm=null;s.count=0;nextCue(s);message("Microphone off. That recording was too short. Record again when ready.");
      return;
    }
    phase(s,"recorded","Microphone off. Choose Transcribe cue to send this short recording to your paired host.");
    transcribe.focus({preventScroll:true});
  }
  function encode(pcm,count){
    const data=new Uint8Array(count*2), view=new DataView(data.buffer);let out="";
    for(let i=0;i<count;i++)view.setInt16(i*2,pcm[i],true);
    for(let i=0;i<data.length;i+=8192)out+=String.fromCharCode(...data.subarray(i,i+8192));
    return btoa(out);
  }
  record.onclick=async()=>{
    const s=round;
    if(!s||!active(s)||s.phase!=="ready"||permission||busyElsewhere())return;
    phase(s,"permission","Waiting for the browser microphone prompt. No cue has been sent.");
    const op=newOp(s);
    let permissionTimer;
    try{
      if(remaining(s)<=CAPTURE_MS)throw Error("This spoken round expired. Start a new round before recording.");
      if(s.inputId&&navigator.mediaDevices.getSupportedConstraints?.().deviceId!==true)
        throw Error("This browser cannot select that microphone. Choose a supported device in Audio settings.");
      const audio=s.audio=new AudioContext();
      await audio.resume();
      if(!current(s,op))return;
      if(audio.sampleRate<16000)throw Error("The selected input does not support this sample rate.");
      await audio.audioWorklet.addModule("/capture.js");
      if(!current(s,op))return;
      const ensureReady=async()=>{
        const checked=await net(s,"status",{},op.signal,5500);
        if(!current(s,op))return false;
        if(checked.state!=="ready"||remaining(s)<=CAPTURE_MS)
          throw Error("This spoken round expired or changed. No cue was captured.");
        const exact=turnState(s,checked,new Set(["ready"]));
        if(exact.next!==s.next)throw Error("The selected speaker changed. No cue was captured.");
        return true;
      };
      if(!await ensureReady())return;
      const duration=Math.min(PERMISSION_MS,remaining(s)-CAPTURE_MS);
      const permit=stamp();
      const expired=()=>{const now=stamp();return Math.max(now[0]-permit[0],now[1]-permit[1])>=duration;};
      permissionTimer=setTimeout(()=>{
        if(current(s,op))closeRound(s,"Microphone permission took too long. No cue was captured.");
      },duration);
      permission=op;reportOwnership();
      let stream;
      try{
        stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true,
          ...(s.inputId?{deviceId:{exact:s.inputId}}:{})}});
      }finally{
        if(permission===op)permission=null;
        reportOwnership();
      }
      if(!current(s,op)){tracksOff(stream);return;}
      s.stream=stream;
      if(expired()||remaining(s)<=CAPTURE_MS)
        throw Error("Microphone permission took too long. No cue was captured.");
      // The prompt can outlive host ownership. No PCM graph is connected
      // until the same round and generation are confirmed after the grant.
      if(!await ensureReady())return;
      if(expired())throw Error("Microphone permission took too long. No cue was captured.");
      clearTimeout(permissionTimer);
      const track=stream.getAudioTracks()[0];
      if(!track||track.readyState!=="live"||(s.inputId&&track.getSettings().deviceId!==s.inputId))
        throw Error("The browser did not confirm the selected microphone. No cue was sent.");
      s.mic=audio.createMediaStreamSource(stream);
      s.tap=new AudioWorkletNode(audio,"vox-capture",{numberOfOutputs:0});
      s.pcm=new Int16Array(MAX_SAMPLES);s.count=0;
      s.tap.port.onmessage=({data})=>{
        if(!current(s,op)||s.phase!=="recording"||!(data instanceof Int16Array))return;
        const samples=data.subarray(0,MAX_SAMPLES-s.count);
        s.pcm.set(samples,s.count);s.count+=samples.length;
        if(s.count===MAX_SAMPLES)stopCapture(s);
      };
      track.addEventListener("ended",()=>{if(current(s,op)&&s.phase==="recording")closeRound(s,"Microphone disconnected. No cue was sent.");});
      audio.addEventListener("statechange",()=>{
        if(current(s,op)&&s.phase==="recording"&&["suspended","interrupted"].includes(audio.state))
          closeRound(s,"Microphone capture stopped. No cue was sent.");
      });
      s.mic.connect(s.tap);
      phase(s,"recording","Microphone on for one cue, up to 8 seconds.");
      s.cutoff=setTimeout(()=>stopCapture(s),CAPTURE_MS);
      stop.focus({preventScroll:true});
    }catch(error){
      fail(s,op,error.name==="NotAllowedError"?Error("Microphone permission was denied. No cue was sent."):error);
    }finally{clearTimeout(permissionTimer);}
  };
  stop.onclick=()=>{if(round)stopCapture(round);};
  transcribe.onclick=async()=>{
    const s=round;
    if(!s||!active(s)||s.phase!=="recorded"||busyElsewhere())return;
    const op=newOp(s), pcm=encode(s.pcm,s.count);
    s.pcm=null;s.count=0;
    phase(s,"recognizing","Microphone off. Transcribing this cue on your paired host…");
    try{
      const r=await net(s,"cue",{speaker:s.next,pcm},op.signal,55000);
      if(!current(s,op))return;
      verify(s,r,new Set(["review"]));
      if(r.generation!==s.generation+1||r.played!==s.played||r.next!==s.next||
         typeof r.text!=="string"||!r.text.trim()||[...r.text].length>700)
        throw Error("The paired host could not confirm the transcript for this cue.");
      s.generation=r.generation;
      draft.value=r.text;
      phase(s,"review",repliesAvailable&&ask
        ?"Review the cue. Render these words, or ask the private local model to draft a character reply."
        :"Review or correct this cue. Nothing will be spoken unless you render and play it.");
      draft.focus({preventScroll:true});
    }catch(error){fail(s,op,error);}
  };
  if(ask)ask.onclick=async()=>{
    const s=round,text=draft.value.trim();
    if(!s||!active(s)||s.phase!=="review"||!repliesAvailable||s.replyDrafted||ask.disabled||!text||busyElsewhere())return;
    const op=newOp(s), generation=s.generation, original=draft.value;
    phase(s,"drafting","Drafting one reply as the selected character on the private paired host. Microphone and playback are off.");
    try{
      const r=await net(s,"draft-reply",{generation,text},op.signal,78000);
      if(!current(s,op))return;
      turnState(s,r,new Set(["review"]));
      if(r.next!==s.next||draft.value!==original||typeof r.text!=="string"||!r.text.trim()||
         [...r.text].length>700||/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/u.test(r.text))
        throw Error("The paired host did not confirm a reply draft for this cue. Nothing was spoken.");
      s.replyDrafted=true;
      draft.value=r.text;
      phase(s,"review","Generated reply draft for "+(names.get(s.next)||"the selected character")+
        ". Check or edit it. Nothing plays unless you choose Render, then Play.");
      if([ask,draft,document.body].includes(document.activeElement))draft.focus({preventScroll:true});
    }catch(error){fail(s,op,error);}
  };
  const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  render.onclick=async()=>{
    const s=round,text=draft.value.trim();
    if(!s||!active(s)||s.phase!=="review"||!text||render.disabled||busyElsewhere())return;
    const op=newOp(s), generation=s.generation;
    s.line={generation,speaker:s.next,text};
    draft.value="";
    phase(s,"rendering","Rendering with the assigned voice. No playback has started.");
    try{
      let receipt=await net(s,"render",{generation,text},op.signal);
      const expires=performance.now()+171000;
      while(current(s,op)){
        turnState(s,receipt,new Set(["rendering","output_ready","refused"]));
        if(receipt.state==="output_ready"){
          phase(s,"output_ready","Exact voice ready. Choose Play cue to hear it.");
          play.focus({preventScroll:true});return;
        }
        if(receipt.state==="refused")throw Error("The assigned voice could not render this cue. No substitute was used.");
        if(performance.now()>=expires)throw Error("The render took too long. It was not retried.");
        await delay(650);
        if(current(s,op))receipt=await net(s,"status",{},op.signal);
      }
    }catch(error){fail(s,op,error);}
  };
  async function exactWav(r){
    if(typeof r.wav!=="string"||r.wav.length>Math.ceil(WAV_LIMIT/3)*4||
       typeof r.sha256!=="string"||!/^[0-9a-f]{64}$/.test(r.sha256)||!Number.isSafeInteger(r.samples)||
       r.samples<1||r.samples>(WAV_LIMIT-44)/2)throw Error("The host did not supply a verified WAV.");
    const bytes=Uint8Array.from(atob(r.wav),ch=>ch.charCodeAt(0)), wav=new DataView(bytes.buffer);
    const has=(offset,id)=>[...id].every((c,i)=>bytes[offset+i]===c.charCodeAt(0));
    if(bytes.length!==44+r.samples*2||!has(0,"RIFF")||!has(8,"WAVE")||!has(12,"fmt ")||!has(36,"data")||
       wav.getUint32(4,true)!==bytes.length-8||wav.getUint32(16,true)!==16||
       wav.getUint16(20,true)!==1||wav.getUint16(22,true)!==1||wav.getUint32(24,true)!==24000||
       wav.getUint32(28,true)!==48000||wav.getUint16(32,true)!==2||wav.getUint16(34,true)!==16||
       wav.getUint32(40,true)!==r.samples*2)throw Error("The host did not supply canonical speech audio.");
    const digest=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)),
      n=>n.toString(16).padStart(2,"0")).join("");
    if(digest!==r.sha256)throw Error("The paired host playback checksum did not match.");
    return wav;
  }
  play.onclick=async()=>{
    const s=round;
    if(!s||!active(s)||s.phase!=="output_ready"||busyElsewhere())return;
    const op=newOp(s), generation=s.generation, line=s.line;
    if(line?.generation!==generation||line.speaker!==s.next){closeRound(s,"The rendered line no longer matches this cue.");return;}
    phase(s,"claiming","Checking the selected playback device before claiming this cue…");
    try{
      const audio=s.audio=new AudioContext();
      // Unlock only through this explicit user's gesture, before async preflight.
      await audio.resume();
      if(!current(s,op))return;
      if(s.outputId){
        if(typeof audio.setSinkId!=="function")throw Error("The selected output is unsupported. No fallback played.");
        const devices=await navigator.mediaDevices.enumerateDevices();
        if(!current(s,op))return;
        if(!devices.some(d=>d.kind==="audiooutput"&&d.deviceId===s.outputId))
          throw Error("The selected output is unavailable. No fallback played.");
        await audio.setSinkId(s.outputId);
        if(!current(s,op))return;
        if(audio.sinkId!==s.outputId)throw Error("The selected output was not confirmed. No fallback played.");
      }
      s.mayOwnOutput=true;  // Even an interrupted receipt may have claimed host output.
      const receipt=await net(s,"claim",{generation},op.signal,18000);
      if(!current(s,op))return;
      turnState(s,receipt,new Set(["offered"]));
      if(receipt.speaker!==s.next)throw Error("The host did not confirm the requested speaker.");
      const wav=await exactWav(receipt);
      if(!current(s,op))return;
      const buffer=audio.createBuffer(1,receipt.samples,24000), samples=buffer.getChannelData(0);
      for(let i=0;i<samples.length;i++)samples[i]=wav.getInt16(44+i*2,true)/32768;
      const source=s.source=audio.createBufferSource();source.buffer=buffer;source.connect(audio.destination);
      audio.addEventListener("statechange",()=>{
        if(current(s,op)&&s.phase==="playing"&&["suspended","interrupted"].includes(audio.state))
          closeRound(s,"Playback was interrupted. No cue was counted.");
      });
      source.onended=async()=>{
        if(!current(s,op))return;
        phase(s,"acking","Confirming completion with the paired host…");
        try{
          await silence(s);
          if(!current(s,op))return;
          const receiptRequested=stamp();
          const done=verify(s,await net(s,"heard",{generation,samples:receipt.samples,sha256:receipt.sha256},op.signal),
            new Set(["ready","complete"]));
          if(!current(s,op))return;
          if(done.generation!==generation||done.played!==s.played+1)throw Error("The paired host did not confirm completed playback.");
          s.mayOwnOutput=false;
          markPlayed(line,done.played);
          s.lastPlayed=line.text;
          s.played=done.played;s.next=done.next;s.lease=receiptRequested;
          if(done.state==="complete")closeRound(s,"Spoken round complete. Microphone and playback are off.",true);
          else if(s.next)nextCue(s);
          else throw Error("The paired host did not confirm the next participant.");
        }catch(error){fail(s,op,error);}
      };
      source.start();
      phase(s,"playing","Playing "+(names.get(s.next)||"the approved voice")+". Microphone off.");
      interrupt.focus({preventScroll:true});
    }catch(error){fail(s,op,error);}
  };
  interrupt.onclick=async()=>{
    const s=round;
    if(!s||!active(s)||s.phase==="stopping")return;
    const before=s.phase;
    if(before==="recognizing"||before==="drafting"||before==="acking"){
      closeRound(s,"Cue interrupted. This round was closed because its last step was unconfirmed.");return;
    }
    const quiet=clearTurn(s);
    const op=newOp(s);
    phase(s,"stopping","Stopping local audio and clearing this cue…");
    try{
      await quiet;
      if(!current(s,op))return;
      if(["recorded","permission","recording"].includes(before)){
        nextCue(s);return;
      }
      const generation=s.generation;
      let r=turnState(s,await net(s,"interrupt",{generation},op.signal),new Set(["ready","draining","closed"]));
      if(!current(s,op))return;
      if(s.mayOwnOutput){
        r=turnState(s,await net(s,"drained",{generation},op.signal),new Set(["ready","draining","closed"]));
        if(!current(s,op))return;
        s.mayOwnOutput=false;
      }
      const expires=performance.now()+10000;
      while(r.state==="draining"&&current(s,op)){
        if(performance.now()>=expires)throw Error("Host cleanup is still pending. End this round before trying again.");
        await delay(350);if(current(s,op))r=turnState(s,await net(s,"status",{},op.signal),new Set(["ready","draining","closed"]));
      }
      if(!current(s,op))return;
      if(r.state==="closed")closeRound(s);
      else nextCue(s);
    }catch(error){fail(s,op,error);}
  };
  prepare.onclick=async()=>{
    if(!visible()||owned()||busyElsewhere()||prepare.disabled||approvedKey!==choice())return;
    const count=Number(limit.value), order=speakerOrder();
    if(!validSetup(order,count))return;
    const s=round={id:crypto.randomUUID(),order,limit:count,inputId:mic.value,outputId:sink.value,played:0,generation:0,
      next:order[0],phase:"preparing",lastPlayed:null,mayOwnOutput:false,lease:stamp()};
    const op=newOp(s);reportOwnership();
    message("Checking every selected voice assignment. Microphone off.");
    try{
      const r=await net(s,"prepare",{speakers:order,limit:count,acknowledged:true},op.signal,35000);
      if(!current(s,op))return;
      turnState(s,r,new Set(["ready"]));
      if(r.next!==s.next)throw Error("The paired host did not confirm the selected speaking order.");
      clearDialogue();
      if(lines&&empty&&clear)live.chamberMode("roundtable");
      nextCue(s);(record.hidden&&typeCue?typeCue:record).focus({preventScroll:true});
    }catch(error){fail(s,op,error);}
  };
  async function openTypedCue(button, previous=false){
    const s=round;
    if(!s||!active(s)||s.phase!=="ready"||button.disabled||busyElsewhere()||(previous&&(!s.lastPlayed||!repliesAvailable)))return;
    const prefill=previous?s.lastPlayed:"";
    const op=newOp(s), generation=s.generation;
    phase(s,"preparing","Opening a typed cue. Microphone off.");
    try{
      const r=await net(s,"type-cue",{speaker:s.next,generation},op.signal);
      if(!current(s,op))return;
      verify(s,r,new Set(["review"]));
      if(r.generation!==generation+1||r.played!==s.played||r.next!==s.next)
        throw Error("The paired host did not confirm the typed cue. Nothing was spoken.");
      s.generation=r.generation;
      s.replyDrafted=false;
      draft.value=prefill;
      phase(s,"review",previous
        ?"The last played line is ready to edit. Choose Draft a reply to send it to the next character."
        :"Type your cue. Nothing is sent until you render it or ask for a character reply.");
      draft.focus({preventScroll:true});
    }catch(error){fail(s,op,error);}
  };
  if(typeCue)typeCue.onclick=()=>openTypedCue(typeCue);
  if(useLast)useLast.onclick=()=>openTypedCue(useLast,true);
  end.onclick=()=>{if(round)closeRound(round);else if(retiring)void finishRetired(retiring);};
  for(const selector of [...selects,limit])selector.addEventListener("change",()=>{
    if(c?.value&&Number(limit.value)<3)limit.value="3";
    if(approvedKey!==choice())clearApproval();
    paint();
  });
  approval.addEventListener("change",()=>{approvedKey=approval.checked?choice():"";paint();});
  draft.addEventListener("input",paint);
  const leave=()=>{
    if(round)closeRound(round);
    else{clearApproval();clearDialogue();}
    draft.value="";paint();
  };
  const scope=new MutationObserver(records=>{
    if(records.some(r=>r.attributeName==="open"&&r.oldValue!==null)||!visible())leave();
    else paint();
  });
  scope.observe(panel,{attributes:true,attributeFilter:["open"],attributeOldValue:true});
  scope.observe(view,{attributes:true,attributeFilter:["hidden","data-focus-mode"]});
  const routeChanged=()=>{if(round&&(!matchingDevices(round)||needsRoutes()))closeRound(round,"Audio routing changed. Review Audio settings and start a new round.");
    else if(!round&&needsRoutes())message("A selected device disconnected. Review your routing in Live Talk Audio settings before setting up a round.");
    paint();};
  for(const selector of [mic,sink])selector.addEventListener("change",routeChanged);
  window.addEventListener("vox:audio-routing",routeChanged);
  for(const e of ["vox:away","vox:character","pagehide"])window.addEventListener(e,leave);
  for(const e of ["vox:opening","vox:live","vox:calibration","vox:text-activity"])
    window.addEventListener(e,()=>{
      if(round&&busyElsewhere())closeRound(round,"Other audio activity started. The spoken round stopped.");
      else if(!round&&busyElsewhere())clearDialogue();
      paint();
    });
  document.addEventListener("play",()=>{if(round&&busyElsewhere())closeRound(round,"Other playback started. The spoken round stopped.");},true);
  document.addEventListener("visibilitychange",()=>{if(document.hidden)leave();});
  paint();
  fetch("/api/cast",{cache:"no-store",signal:AbortSignal.timeout(8000)}).then(async response=>{
    if(!response.ok)return;
    const config=await response.json();
    if(config.spoken_roundtable_available!==true||!Array.isArray(config.cast))return;
    repliesAvailable=config.spoken_roundtable_replies_available===true;
    for(const entry of config.cast)if(typeof entry?.id==="string"&&typeof entry?.name==="string")
      names.set(entry.id,entry.name);
    if(names.size<2)return;
    for(const select of selects){
      select.replaceChildren(new Option(select===c?"No third character":"Choose a character",""));
      for(const [id,name] of names)select.add(new Option(name,id));
    }
    panel.hidden=false;
    message("Choose two or three characters with distinct approved voices. The microphone stays off until you record a cue.");
    paint();
  }).catch(()=>{});
})();
