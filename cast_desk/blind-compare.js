"use strict";
(()=>{
  const $=id=>document.getElementById(id), panel=$("blindComparison");
  if(!panel)return;
  const form=$("comparisonForm"), status=$("comparisonStatus"), start=$("comparisonStart"),
    clear=$("comparisonClear"), choice=$("comparisonChoice"), review=$("comparisonReview"),
    fields=[$("comparisonFirst"),$("comparisonSecond")], cue=$("comparisonCue");
  let round=null, state=null, seq=0, timer=null, pending=false;
  const blocked=()=>window.voxLive?.hasConversation?.()||window.voxLive?.isCalibrating?.()||window.voxLive?.isLegacyMicBusy?.();
  const token=value=>typeof value==="string"&&/^[a-f0-9]{32}$/.test(value);
  function fill(){
    const actors=[...document.querySelectorAll("#characterOptions button[data-speaker]")];
    for(const field of fields){
      const before=field.value;
      field.replaceChildren(new Option("Choose a character",""),...actors.map(b=>new Option(b.textContent,b.dataset.speaker)));
      field.value=actors.some(b=>b.dataset.speaker===before)?before:"";
    }
  }
  async function api(action,data,keepalive=false){
    const res=await fetch("/api/comparison/"+action,{method:"POST",keepalive,signal:AbortSignal.timeout(14000),
      headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},body:JSON.stringify(data)});
    const out=await res.json();
    if(!res.ok)throw Error(out.error||"The local comparison did not respond.");
    return out;
  }
  function cancel(r){if(token(r))api("cancel",{pair:r},true).catch(()=>{});}
  function paint(){
    start.disabled=pending||!!round||!!blocked()||fields[0].options.length<3;
    form.hidden=!!round;
    clear.hidden=!round&&!pending;
    clear.textContent=state==="thinking"||!round?"Stop and clear":"Clear comparison";
    choice.hidden=state!=="ready";
    for(const b of choice.querySelectorAll("button"))b.disabled=pending;
  }
  function reset(message=""){
    seq++;clearTimeout(timer);cancel(round);round=null;state=null;pending=false;
    cue.value=""; review.hidden=true;
    for(const label of ["A","B"]){$("comparison"+label).textContent="";$("comparisonTitle"+label).textContent="Reply "+label;}
    status.textContent=message;paint();
  }
  function accept(data, expected){
    if(data?.schema!==1||!token(data.pair)||(expected&&expected!==data.pair)||!data.text_only||!data.no_history||
       !["ready","revealed","thinking","failed","cancelled"].includes(data.state)||!Array.isArray(data.replies)){
      throw Error("Unexpected local comparison response. Clear it and start again.");
    }
    const ready=["ready","revealed"].includes(data.state);
    if(ready&&(data.replies.length!==2||data.replies.some((r,i)=>r.label!=="AB"[i]||
      typeof r.text!=="string"||(data.state==="revealed"&&(typeof r.character!=="string"||typeof r.revision!=="string"))))){
      throw Error("The local model did not return two complete replies.");
    }
    round=data.pair;state=data.state;
    review.hidden=!ready;
    if(ready)for(const r of data.replies){
      $("comparison"+r.label).textContent=r.text;
      $("comparisonTitle"+r.label).textContent=state==="revealed"?
        "Reply "+r.label+" · "+r.character+" · revision "+r.revision:"Reply "+r.label;
    }
    status.textContent=data.error||({
      thinking:"Preparing two text replies. No microphone is in use.",
      ready:"Read the replies, then pick one to reveal the authors.",
      revealed:(data.choice==="tie"?"No preference recorded.":"You preferred reply "+data.choice+".")+" Model: "+data.model+".",
      failed:"The comparison did not finish. Nothing was saved.",
      cancelled:"Comparison cleared."
    })[state];
  }
  async function request(action,data){
    const mine=++seq, focus=document.activeElement;clearTimeout(timer);
    pending=action!=="poll";paint();
    try{
      const response=await api(action,data);
      if(mine!==seq){if(action==="start")cancel(response.pair);return;}
      accept(response,data.pair);
      if(state==="thinking")timer=setTimeout(()=>request("poll",{pair:round}),300);
    }catch(e){
      if(mine!==seq)return;
      status.textContent=e.message;
    }finally{
      if(mine===seq){
        pending=false;paint();
        if((action==="start"||action==="choose")&&round&&
           (focus===document.activeElement||document.activeElement===document.body))clear.focus();
      }
    }
  }
  form.onsubmit=e=>{
    e.preventDefault();
    if(pending||round||blocked())return;
    const speakers=fields.map(f=>f.value);
    if(!speakers[0]||!speakers[1]||speakers[0]===speakers[1]){status.textContent="Choose two different characters.";return;}
    if(!cue.value.trim())return;
    const model=window.voxLive.selectedOptions?.().model;
    request("start",{speakers,cue:cue.value,...(model?{model}:{})});
  };
  choice.onclick=e=>{
    const label=e.target.closest("button")?.dataset.choice;
    if(label&&round&&state==="ready"&&!pending)request("choose",{pair:round,choice:label});
  };
  clear.onclick=()=>{
    reset("Comparison cleared. Nothing saved.");
    cue.focus();
  };
  panel.ontoggle=()=>{if(panel.open){fill();paint();}else reset();};
  $("enterFocus").addEventListener("click",()=>{panel.open=false;reset();});
  window.addEventListener("vox:away",()=>{panel.open=false;reset();});
  window.addEventListener("pagehide",()=>reset());
  window.addEventListener("vox:character",()=>{if(panel.open&&!round)fill();paint();});
  for(const event of ["vox:opening","vox:live","vox:calibration"])window.addEventListener(event,()=>{
    if(blocked()&&(round||pending))reset("Comparison cleared. End the conversation before starting another.");
    paint();
  });
  fill();paint();
})();
