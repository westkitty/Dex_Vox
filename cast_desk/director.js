"use strict";
(()=>{
  const $=id=>document.getElementById(id);
  const panel=$("directorMode"),setup=$("directorSetup"),turn=$("directorTurn");
  if(!panel)return;
  const speakers=[$("directorFirst"),$("directorSecond"),$("directorThird")],
    status=$("directorStatus"),prompt=$("directorPrompt"),editor=$("directorEdit"),
    send=$("directorSend"),pause=$("directorPause"),end=$("directorEnd");
  const states=new Set(["ready","thinking","paused","complete","cancelled"]);
  let snapshot=null,revision=0,replied=-1,pending=null,controller=null,timer=null,pollFailed=false;
  const stoppingRounds=new Set();
  const stoppingText="Round cleared here. Waiting for the previous text reply to stop…";
  const busyElsewhere=()=>window.voxLive.hasConversation()||window.voxLive.isCalibrating()||window.voxLive.isLegacyMicBusy();
  const text=value=>{status.textContent=value;};
  const castName=(id)=>snapshot?.speakers.find(s=>s.id===id)?.name||"next speaker";
  const roundToken=value=>typeof value==="string"&&/^[a-zA-Z0-9_-]{1,128}$/.test(value);
  function refreshCast(){
    const cast=[...document.querySelectorAll("#characterOptions button[data-speaker]")];
    for(const [index,select] of speakers.entries()){
      const current=select.value;
      select.replaceChildren(new Option(index===2?"None":"Choose a character",""),
        ...cast.map(b=>new Option(b.textContent,b.dataset.speaker)));
      select.value=cast.some(b=>b.dataset.speaker===current)?current:"";
    }
  }
  function readyForTurn(){
    return snapshot?.state==="ready"&&!snapshot.busy&&!pending&&!busyElsewhere();
  }
  function paint(){
    const blocked=busyElsewhere();
    $("directorRound").hidden=!snapshot;
    setup.hidden=!!snapshot;
    $("directorStart").disabled=!!pending||!!stoppingRounds.size||blocked||speakers[0].options.length<3;
    send.textContent=snapshot?.next_speaker?"Ask "+castName(snapshot.next_speaker):"Ask next speaker";
    send.disabled=!readyForTurn();
    prompt.readOnly=(!!pending&&pending!=="poll")||!!snapshot?.busy;
    turn.hidden=snapshot?.state==="complete";
    pause.hidden=!snapshot||["complete","cancelled"].includes(snapshot.state);
    pause.textContent=snapshot?.state==="paused"?"Resume round":"Pause round";
    pause.disabled=blocked||["start","pause","resume"].includes(pending)||(snapshot?.state==="paused"&&snapshot.busy);
    $("directorReuse").disabled=!readyForTurn()||!editor.value.trim();
  }
  function read(action,args,signal,keepalive=false){
    return fetch("/api/director/"+action,{method:"POST",signal,keepalive,
      headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},body:JSON.stringify(args)})
      .then(async response=>{
        const result=await response.json();
        if(!response.ok)throw Error(result.error||"The local Director didn’t respond.");
        return result;
      });
  }
  async function stopServer(round,detail=""){
    if(stoppingRounds.has(round))return;
    stoppingRounds.add(round);
    if(panel.open&&!snapshot&&!pending)text(stoppingText);
    paint();
    const signal=AbortSignal.timeout(8000);
    let confirmed=false;
    try{
      let previous=await read("cancel",{round},signal,true);
      for(;;){
        validate(previous,round);
        if(previous.state!=="cancelled"||typeof previous.busy!=="boolean")break;
        if(!previous.busy){confirmed=true;break;}
        // Only read this cancelled round's drain state; never retry a turn.
        await new Promise(resolve=>setTimeout(resolve,300));
        signal.throwIfAborted();
        previous=await read("poll",{round},signal);
      }
    }catch{
      // The backend still enforces the previous worker's gate after timeout.
    }finally{
      stoppingRounds.delete(round);
      if(panel.open&&!snapshot&&!pending&&!stoppingRounds.size){
        text(confirmed?detail:"Round cleared here. The host didn’t confirm it stopped. Wait before setting up another round.");
      }
      paint();
    }
  }
  function validate(next,round){
    if(next?.schema!==1||!roundToken(next.round)||round&&next.round!==round||!states.has(next.state)
      ||next.no_history!==true||next.text_only!==true||!Array.isArray(next.speakers)
      ||next.speakers.length<2||next.speakers.length>3
      ||next.speakers.some(s=>typeof s.id!=="string"||typeof s.name!=="string")
      ||!Number.isInteger(next.limit)||!Number.isInteger(next.completed)){
      throw Error("The local Director returned an unexpected round. End and start again.");
    }
  }
  function update(next,round){
    validate(next,round);
    snapshot=next;pollFailed=false;
    const {state,completed,limit,result}=next;
    if(result&&Number.isInteger(result.index)&&result.index>replied&&typeof result.text==="string"&&
      next.speakers.some(s=>s.id===result.speaker)){
      replied=result.index;
      $("directorReplyLabel").textContent="Latest reply · "+castName(result.speaker);
      editor.value=result.text;
      $("directorReply").hidden=false;
    }
    $("directorOrder").textContent=next.speakers.map(s=>s.name).join(" → ")+" · "+completed+" of "+limit+" turns";
    text(next.error||({
      ready:"Ready. Cue "+castName(next.next_speaker)+" when you want the next reply.",
      thinking:castName(next.next_speaker)+" is preparing one text reply.",
      paused:next.busy?"Paused. Waiting for the interrupted reply to stop.":"Paused. Resume does not send a turn.",
      complete:"Turn limit reached. No more replies will run.",
      cancelled:"Round ended.",
    })[state]);
  }
  function poll(){
    clearTimeout(timer);
    if(snapshot?.busy&&!pollFailed&&panel.open&&!busyElsewhere()){
      timer=setTimeout(()=>operation("poll",{round:snapshot.round}),300);
    }
  }
  async function operation(action,args){
    const mine=++revision;
    const initialFocus=document.activeElement;
    let focusPrompt=false;
    clearTimeout(timer);controller?.abort();
    const abort=new AbortController();
    controller=action==="start"?null:abort;
    pending=action;paint();
    try{
      const next=await read(action,args,AbortSignal.any([abort.signal,AbortSignal.timeout(16000)]));
      if(mine!==revision){
        if(action==="start"&&roundToken(next?.round))stopServer(next.round);
        return;
      }
      update(next,args.round);
      focusPrompt=action==="start";
    }catch(error){
      if(mine!==revision)return;
      pollFailed=action==="poll";
      text(error.name==="TimeoutError"?"The local Director took too long. End the round before trying again.":error.message);
    }finally{
      if(mine===revision){
        pending=null;controller=null;paint();poll();
        if(focusPrompt&&(document.activeElement===initialFocus||document.activeElement===document.body))prompt.focus();
      }
    }
  }
  function clearRound(detail=""){
    const round=snapshot?.round,hadRound=!!round||pending==="start";
    revision++;clearTimeout(timer);controller?.abort();controller=null;
    snapshot=null;pending=null;replied=-1;pollFailed=false;
    prompt.value="";editor.value="";$("directorReply").hidden=true;$("directorOrder").textContent="";
    setup.reset();text(detail);paint();
    if(round)stopServer(round,detail);
    return hadRound;
  }
  setup.onsubmit=e=>{
    e.preventDefault();
    if(busyElsewhere()){text("End the current conversation or microphone check before starting.");return;}
    if(pending||stoppingRounds.size)return;
    const order=speakers.map(s=>s.value).filter(Boolean);
    if(order.length<2||new Set(order).size!==order.length){text("Choose two or three different characters.");return;}
    const limit=$("directorLimit").valueAsNumber;
    if(!Number.isInteger(limit)||limit<2||limit>9)return;
    const model=window.voxLive.selectedOptions?.().model;
    operation("start",{speakers:order,limit,...(model?{model}:{})});
  };
  turn.onsubmit=e=>{
    e.preventDefault();
    if(!readyForTurn()||!prompt.value.trim())return;
    operation("turn",{round:snapshot.round,speaker:snapshot.next_speaker,text:prompt.value});
  };
  pause.onclick=()=>{
    if(!snapshot||busyElsewhere())return;
    operation(snapshot.state==="paused"?"resume":"pause",{round:snapshot.round});
  };
  end.onclick=()=>{clearRound("Round ended and cleared here.");panel.querySelector("summary").focus();};
  $("directorReuse").onclick=()=>{if(!readyForTurn())return;prompt.value=editor.value;prompt.focus();};
  editor.oninput=paint;
  $("directorDiscard").onclick=()=>{editor.value="";$("directorReply").hidden=true;(turn.hidden?end:prompt).focus();};
  panel.addEventListener("toggle",()=>{
    if(panel.open){
      if(stoppingRounds.size&&!snapshot&&!pending)text(stoppingText);
      refreshCast();paint();
    }else clearRound();
  });
  $("enterFocus").addEventListener("click",()=>{if(panel.open){panel.open=false;clearRound();}});
  window.addEventListener("vox:away",()=>{panel.open=false;clearRound();});
  window.addEventListener("pagehide",()=>clearRound());
  for(const event of ["vox:opening","vox:live","vox:calibration"]){
    window.addEventListener(event,()=>{if(snapshot&&busyElsewhere())clearRound("Round ended. Microphone and text chats use a separate session.");paint();});
  }
  window.addEventListener("vox:text-activity",()=>{
    if(snapshot&&window.voxLive.isTextActive())clearRound("Round ended. Microphone and text chats use a separate session.");
    paint();
  });
  window.addEventListener("vox:character",()=>{if(panel.open&&!snapshot)refreshCast();paint();});
  refreshCast();paint();
})();
