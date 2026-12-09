"use strict";
(()=>{
  const $=id=>document.getElementById("spoken"+id);
  const dialog=document.getElementById("spokenTranslation"), view=document.getElementById("talkView");
  const open=$("Open"), close=$("Close"), setup=$("Setup"), status=$("Status"),
    direction=$("Direction"), speaker=$("Speaker"), approval=$("Approval"), prepare=$("Prepare"),
    record=$("Record"), stop=$("Stop"), asr=$("Asr"), source=$("Source"), target=$("Target"),
    translate=$("Translate"), render=$("Render"), play=$("Play"), reset=$("Reset"), playback=$("Playback");
  const maxSamples=8*16000;
  let turn=null, lookup=null, pendingPermission=false, phase="setup", objectURL=null;
  const busyElsewhere=()=>{
    const live=window.voxLive;
    return live?.hasConversation?.()||live?.isCalibrating?.()||live?.isLegacyMicBusy?.()||
      !document.getElementById("player").paused;
  };
  const canRecord=()=>!!(navigator.mediaDevices?.getUserMedia&&window.AudioContext&&window.AudioWorkletNode);
  const valid=(t)=>turn===t&&dialog.open&&!view.hidden&&!view.hasAttribute("data-focus-mode");
  const options=body=>({method:"POST",headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},body:JSON.stringify(body)});
  function release(t){
    if(!t)return;
    clearTimeout(t.cutoff);
    t.stream?.getTracks().forEach(track=>track.stop());
    if(t.node){t.node.port.onmessage=null;t.node.disconnect();}
    t.input?.disconnect();
    if(t.context&&t.context.state!=="closed")t.context.close().catch(()=>{});
    t.context=t.stream=t.node=t.input=null;
  }
  function clearAudio(){
    playback.pause();
    playback.removeAttribute("src");
    if(objectURL){URL.revokeObjectURL(objectURL);objectURL=null;playback.load();}
    play.textContent="Play translation";
  }
  function abandon(message=""){
    const old=turn;
    turn=null;
    if(old){
      release(old);
      old.samples=null;
      old.network.abort();
      fetch("/api/spoken-translation/cancel",{...options({request_id:old.id}),keepalive:true}).catch(()=>{});
    }
    clearAudio();source.value="";target.value="";
    source.removeAttribute("lang");target.removeAttribute("lang");
    approval.checked=false;
    phase="setup";status.textContent=message;paint();
  }
  function paint(){
    setup.hidden=phase!=="setup"&&phase!=="preparing";
    const checking=phase==="preparing";
    direction.disabled=speaker.disabled=approval.disabled=checking;
    prepare.disabled=checking||!!lookup||pendingPermission||!direction.value||!speaker.value||!approval.checked||
      !canRecord()||typeof crypto.randomUUID!=="function";
    record.hidden=phase!=="ready";
    stop.hidden=phase!=="recording";
    asr.hidden=phase!=="recorded";
    $("SourceReview").hidden=!["source","translating"].includes(phase);
    $("TargetReview").hidden=!["target","rendering","playable"].includes(phase);
    source.readOnly=phase!=="source";
    target.readOnly=phase!=="target";
    translate.disabled=phase!=="source"||!source.value.trim();
    const tooLong=[...target.value.trim()].length>700;
    $("TargetTooLong").hidden=!tooLong;
    render.disabled=phase!=="target"||!target.value.trim()||tooLong;
    play.hidden=phase!=="playable";
    reset.hidden=phase==="setup";
  }
  function show(next,message){phase=next;status.textContent=message;paint();}
  async function request(t,action,body,timeout=65000){
    const timer=setTimeout(()=>t.network.abort(),timeout);
    try{
      const response=await fetch("/api/spoken-translation/"+action,{
        ...options({request_id:t.id,...body}),signal:t.network.signal
      });
      const result=await response.json().catch(()=>null);
      if(!response.ok||!result)throw Error(result?.error||"The paired host rejected this step.");
      return result;
    }finally{clearTimeout(timer);}
  }
  function fail(t,error){
    if(valid(t))abandon(error.name==="NotAllowedError"?"Microphone access was denied. Nothing was sent.":
      error.name==="AbortError"?"The request took too long. Start a new turn when the host is ready.":
      error.message||"The local step failed. Start a new turn.");
  }
  async function openPanel(){
    if(dialog.open)return;
    dialog.showModal();
    direction.value="";speaker.replaceChildren(new Option("Choose a character",""));
    const check=new AbortController();
    lookup=check;
    show("setup","Checking local cast…");
    const timer=setTimeout(()=>check.abort(),8000);
    try{
      const response=await fetch("/api/cast",{cache:"no-store",signal:check.signal});
      const config=await response.json();
      if(lookup!==check||!dialog.open)return;
      if(!response.ok||!Array.isArray(config.cast))throw Error();
      for(const item of config.cast){
        if(typeof item.id==="string"&&typeof item.name==="string")speaker.add(new Option(item.name,item.id));
      }
      status.textContent=!canRecord()?"This browser can’t open the microphone. Text translation is still available.":
        busyElsewhere()?"End the current call, text session, or recording before starting a translation turn.":
        "Choose the direction and approved output voice.";
    }catch{
      if(lookup===check&&dialog.open)status.textContent="Couldn’t check the local cast. Close and reopen when Dex Vox is reachable.";
    }finally{
      clearTimeout(timer);
      if(lookup===check)lookup=null;
      paint();
    }
  }
  function leave(){
    lookup?.abort();lookup=null;
    abandon();
    if(dialog.open)dialog.close();
  }
  open.addEventListener("click",openPanel);
  close.addEventListener("click",leave);
  dialog.addEventListener("cancel",event=>{event.preventDefault();leave();});
  dialog.addEventListener("close",()=>{if(!dialog.open&&(turn||lookup))leave();});
  window.addEventListener("vox:away",leave);
  window.addEventListener("pagehide",leave);
  document.addEventListener("visibilitychange",()=>{if(document.hidden&&dialog.open)leave();});
  for(const input of [direction,speaker,approval,source,target])input.addEventListener("input",paint);
  reset.addEventListener("click",()=>{abandon("Turn cleared. The microphone is off.");direction.focus();});
  prepare.addEventListener("click",async()=>{
    if(phase!=="setup"||prepare.disabled)return;
    if(busyElsewhere()){status.textContent="End the current call, text session, or recording first.";return;}
    if(!["en-es","es-en"].includes(direction.value))return;
    const [from,to]=direction.value.split("-");
    const t={id:crypto.randomUUID(),from,to,network:new AbortController()};
    turn=t;show("preparing","Checking the configured host and exact approved voice. The microphone is off.");
    try{
      const result=await request(t,"prepare",{source:from,target:to,speaker:speaker.value,acknowledged:true},12000);
      if(!valid(t))return;
      if(result.request_id!==t.id||result.source!==from||result.target!==to||typeof result.voice!=="string"||
         result.max_seconds!==8)throw Error("The host did not confirm the requested turn.");
      show("ready","Approved output voice: "+result.voice+". Record one phrase of up to 8 seconds.");
      record.focus();
    }catch(error){fail(t,error);}
  });
  function finishRecording(t){
    if(!valid(t)||phase!=="recording")return;
    release(t);
    if(t.count<4160){abandon("That recording was too short. Speak a short phrase and try again.");return;}
    show("recorded","Microphone off. Choose Transcribe to send this turn to your paired Dex Vox host.");
    asr.focus();
  }
  stop.addEventListener("click",()=>finishRecording(turn));
  record.addEventListener("click",async()=>{
    const t=turn;
    if(!t||phase!=="ready"||pendingPermission)return;
    if(busyElsewhere()){abandon("End the current call, text session, or recording before trying again.");return;}
    show("opening","Waiting for permission to open the microphone…");
    let stream;
    try{
      const context=new AudioContext();
      t.context=context;
      await context.resume();
      if(!valid(t))return;
      if(context.sampleRate<16000)throw Error("This microphone sample rate is unavailable.");
      await context.audioWorklet.addModule("/capture.js");
      if(!valid(t)||busyElsewhere()){if(valid(t))abandon("End the other microphone activity first.");return;}
      pendingPermission=true;
      try{stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true}});}
      finally{pendingPermission=false;paint();}
      if(!valid(t)){stream.getTracks().forEach(track=>track.stop());return;}
      t.stream=stream;
      if(busyElsewhere()){abandon("Another session started. The microphone is off; start a new turn.");return;}
      const track=stream.getAudioTracks()[0];
      if(!track||track.readyState!=="live")throw Error("No live microphone is available.");
      t.input=context.createMediaStreamSource(stream);
      t.node=new AudioWorkletNode(context,"vox-capture",{numberOfOutputs:0});
      t.samples=new Int16Array(maxSamples);t.count=0;
      t.node.port.onmessage=({data})=>{
        if(!valid(t)||phase!=="recording"||!(data instanceof Int16Array))return;
        const take=data.subarray(0,maxSamples-t.count);
        t.samples.set(take,t.count);t.count+=take.length;
        if(t.count>=maxSamples)finishRecording(t);
      };
      track.addEventListener("ended",()=>{if(valid(t)&&phase==="recording")abandon("The microphone disconnected. Nothing was sent.");});
      context.addEventListener("statechange",()=>{
        if(valid(t)&&phase==="recording"&&["suspended","interrupted"].includes(context.state))
          abandon("Microphone capture was interrupted. Nothing was sent.");
      });
      t.input.connect(t.node);
      show("recording","Microphone on. Speak one phrase, then choose Stop recording.");
      t.cutoff=setTimeout(()=>finishRecording(t),8000);
      stop.focus();
    }catch(error){fail(t,error);}
  });
  function encode(samples,count){
    const bytes=new Uint8Array(count*2), view=new DataView(bytes.buffer);
    for(let i=0;i<count;i++)view.setInt16(i*2,samples[i],true);
    let binary="";
    for(let offset=0;offset<bytes.length;offset+=8192)binary+=String.fromCharCode(...bytes.subarray(offset,offset+8192));
    return btoa(binary);
  }
  asr.addEventListener("click",async()=>{
    const t=turn;
    if(!t||phase!=="recorded")return;
    show("transcribing","Microphone off. Transcribing on your paired Dex Vox host…");
    try{
      const pcm=encode(t.samples,t.count);
      t.samples=null;
      const result=await request(t,"asr",{pcm});
      if(!valid(t))return;
      if(result.source!==t.from||typeof result.text!=="string"||!result.text.trim())throw Error("No source transcript came back.");
      source.value=result.text;source.lang=t.from;
      show("source","Check and edit the transcript before sending it to the translation model.");
      source.focus();
    }catch(error){fail(t,error);}
  });
  translate.addEventListener("click",async()=>{
    const t=turn, text=source.value.trim();
    if(!t||phase!=="source"||!text)return;
    show("translating","Drafting a translation on the paired host…");
    try{
      const result=await request(t,"translate",{text});
      if(!valid(t))return;
      if(result.source!==t.from||result.target!==t.to||typeof result.text!=="string"||!result.text.trim())
        throw Error("No translation draft came back.");
      target.value=result.text;target.lang=t.to;
      show("target","Check and edit this draft before sending it to the approved voice.");
      target.focus();
    }catch(error){fail(t,error);}
  });
  render.addEventListener("click",async()=>{
    const t=turn, text=target.value.trim();
    if(!t||phase!=="target"||!text)return;
    show("rendering","Rendering the reviewed translation with the approved voice…");
    try{
      const result=await request(t,"render",{text},135000);
      if(!valid(t))return;
      if(result.target!==t.to||typeof result.wav!=="string"||result.wav.length>5600000||
         !result.wav.startsWith("UklGR"))throw Error("The host did not return a playable translation WAV.");
      const bytes=Uint8Array.from(atob(result.wav),ch=>ch.charCodeAt(0));
      objectURL=URL.createObjectURL(new Blob([bytes],{type:"audio/wav"}));
      playback.src=objectURL;
      show("playable","Translation ready. Choose Play translation to hear it.");
      play.focus();
    }catch(error){fail(t,error);}
  });
  play.addEventListener("click",()=>{
    if(phase!=="playable")return;
    if(playback.paused)playback.play().catch(()=>{if(phase==="playable")status.textContent="Playback could not start. Check the audio output and try again.";});
    else playback.pause();
  });
  playback.addEventListener("play",()=>{if(phase==="playable")play.textContent="Pause translation";});
  for(const ev of ["pause","ended"])playback.addEventListener(ev,()=>{play.textContent="Play translation";});
  paint();
})();
