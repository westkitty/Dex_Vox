"use strict";
const $ = (s) => document.querySelector(s);
const node = (tag, content) => {const e=document.createElement(tag); if(content!==undefined)e.textContent=content;return e;};
const wait = n=>new Promise(resolve=>setTimeout(resolve,n));
const player = $("#player");
let playerOwner=null;
const sec = n=>(n/24000).toFixed(2)+"s";
let cast=[], current, busy=false, talkBlob, recorder, liveEnabled=false, testVoices=false, shelfEnabled=false, captionPreviewAvailable=false;
let voiceCheck=0, voiceReadiness={}, selectedSpeaker="";
function showVoiceReadiness() {
  window.voxLive.configure(liveEnabled,cast.map(c=>{
    const status=voiceReadiness[c.id];
    if(status?.state==="ready")return {...c,voice:"Approved voice: "+status.name,approved:true};
    return {...c,voice:!status || status.state==="unassigned" ? c.voice : "",approved:false,voiceState:status?.state,voiceReason:status?.reason};
  }),testVoices,shelfEnabled,captionPreviewAvailable);
}
let conversation=crypto.randomUUID();
const notice = s=>{$("#notice").textContent=s;};
const err = e=>notice(e.message||String(e));
async function request(path,data,signal) {
  const r=await fetch(path,data===undefined?{signal}:{method:"POST",signal,headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},body:JSON.stringify(data)});
  if(!r.ok){let b={};try{b=await r.json()}catch{}throw new Error(b.error||"Request failed.");}
  return r.json();
}
function option(select,value,label){const o=node("option",label);o.value=value;select.add(o);}
player.addEventListener("play",()=>{if(window.voxLive?.isRoundtableBusy?.())player.pause();});
function play(src,label,startAt=0,owner=null){
  if(window.voxLive?.isRoundtableBusy?.())return Promise.reject(Error("End the spoken round before playing another take."));
  playerOwner=owner;
  if(talkBlob&&talkBlob!==src){URL.revokeObjectURL(talkBlob);talkBlob=null;}
  $("#listenDock").hidden=false;player.src=src;$("#playing").textContent=label;
  if(startAt>0)player.currentTime=startAt;
  return player.play();
}
async function loadScenes(sid){
  const data=await request("/api/scenes");
  const seen=new Map();
  // Same-titled scenes get an order number (oldest first) so the list never shows two identical names.
  const labels=data.map(s=>{const k=s.title.toLocaleLowerCase(),n=(seen.get(k)||0)+1;seen.set(k,n);const lines=Number.isInteger(s.line_count)?" · "+s.line_count+(s.line_count===1?" line":" lines"):"";
    return [s.id,data.filter(o=>o.title.toLocaleLowerCase()===k).length>1?s.title+" ("+n+")"+lines:s.title];});
  window.voxSelect.sync($("#scenes"),labels,{fallback:data[0]?.id||""});
  const haveScenes=data.length>0;
  $("#noScenes").hidden=haveScenes;
  $("#scenes").disabled=!haveScenes;
  if(!haveScenes){
    ++sceneSelectionRevision;
    resetSceneWording();
    clearTakeWordingChecks();
    if(/^\/(?:mix|finished)\//.test(player.getAttribute("src")||""))stopAudio();
    current=null;
    $("#sheet").hidden=$("#sceneTiming").hidden=$("#sceneWording").hidden=true;
    setLineEntry(false);
    $("#play").disabled=$("#fill").disabled=$("#export").hidden=true;
    return;
  }
  await show(data.some(s=>s.id===sid)?sid:$("#scenes").value);
}
let sceneSelectionRevision=0;
async function show(id=current?.id){
  const revision=++sceneSelectionRevision;
  let s;
  try{s=await request("/api/scene/"+id);}
  catch(error){
    if(revision!==sceneSelectionRevision)return;
    if(current)$("#scenes").value=current.id;
    throw error;
  }
  if(revision!==sceneSelectionRevision)return;
  if(current?.timing?.revision!==s.timing.revision&&player.getAttribute("src")?.startsWith("/mix/")){
    stopAudio();
  }
  if(current?.id!==s.id){
    setLineEntry(false);
    $("#sceneRenderStatus").textContent="";
  }
  if(current?.id!==s.id||current?.edit_revision!==s.edit_revision)resetSceneWording();
  current=s;
  $("#sheet").hidden=false;
  const empty=s.lines.length===0;
  $("#addSceneLine").hidden=empty;
  $("#sceneEmpty").hidden=!empty;$("#sceneWording").hidden=empty;
  $("#sceneTiming").hidden=$("#time").hidden=$("#fill").hidden=$("#play").hidden=empty;
  $("#scenes").value=id;$("#sceneName").textContent=s.title;
  const ready=s.lines.filter(l=>l.ready).length;
  $("#time").textContent=ready+" / "+s.lines.length+" ready · "+(ready===s.lines.length&&ready?sec(s.samples)+" total":(s.lines.length-ready)+" missing");
  clearTakeWordingChecks();
  $("#lines").replaceChildren(...s.lines.map(line));
  $("#undoSceneEdit").hidden=!s.can_undo;
  const ok=s.timing.complete;
  const suffix="?rev="+s.timing.revision;
  $("#play").disabled=!ok;$("#export").hidden=!ok;$("#export").href="/export/"+s.id+suffix;
  drawTiming(s.timing);
  updateFinishedLinks();
  $("#fill").disabled=(ready===s.lines.length);
  if(!$("#sceneView").hidden)loadInterrupted(s.id).catch(err);
}
function drawTiming(t){
  $("#timingSummary").textContent=t.complete
    ? sec(t.total_samples)+" total · caption boundaries follow the selected takes."
    : "Preview only. Lines without a take have no known duration; exports unlock when all takes are ready.";
  const view=$("#timingRail");
  const count=Math.max(t.total_samples,1);
  const box=(x,w,klass)=>{
    const rect=document.createElementNS("http://www.w3.org/2000/svg","rect");
    rect.setAttribute("x",String(1000*x/count));rect.setAttribute("width",String(1000*w/count));
    rect.setAttribute("y","3");rect.setAttribute("height","16");rect.setAttribute("class",klass);
    return rect;
  };
  const graphic=[];
  const cues=t.cues.map((cue,index)=>{
    const name=cast.find(c=>c.id===cue.speaker)?.name||cue.speaker;
    const row=node("li");
    row.append(node("span",name+" · "+(cue.take_id?sec(cue.start_sample)+" to "+sec(cue.end_sample):"take missing")));
    if(cue.pause_samples)row.append(node("small","Pause "+sec(cue.pause_samples)));
    if(t.complete){
      const jump=node("button","Play from here");
      jump.type="button";jump.className="timing-jump";
      jump.setAttribute("aria-label","Play scene from line "+(index+1));
      jump.onclick=()=>play("/mix/"+t.scene_id+"?rev="+t.revision,t.title+" · Line "+(index+1),cue.start_sample/t.sample_rate).catch(err);
      row.append(jump);
    }
    if(cue.take_id)graphic.push(box(cue.start_sample,cue.end_sample-cue.start_sample,index%2?"timing-cue-alt":"timing-cue"));
    if(cue.pause_samples)graphic.push(box(cue.end_sample,cue.pause_samples,"timing-pause"));
    return row;
  });
  view.replaceChildren(...graphic);view.toggleAttribute("hidden",!graphic.length);
  $("#timingCues").replaceChildren(...cues);
  $("#captionsActions").hidden=!t.complete;
  $("#productionActions").hidden=!t.complete||t.total_samples>240*t.sample_rate||new Set(t.cues.map(c=>c.speaker)).size>6;
  $("#productionZip").href="/production/"+t.scene_id+"?rev="+t.revision;
  for(const [key,ext] of [["captionJson","json"],["captionSrt","srt"],["captionVtt","vtt"]]){
    $("#"+key).href="/captions/"+t.scene_id+"/"+ext+"?rev="+t.revision;
  }
}
function updateFinishedLinks(){
  if(!current)return;
  const {timing,finishing}=current;
  $("#finishedActions").hidden=!timing.complete||timing.total_samples>240*timing.sample_rate;
  const query="?rev="+finishing.revision+"&norm="+Number($("#normalizeFinished").checked);
  const expected="/finished/"+current.id+"/wav"+query;
  const source=player.getAttribute("src");
  if(source?.startsWith("/finished/")&&(source!==expected||$("#finishedActions").hidden))stopAudio();
  for(const [id,ext] of [["finishedWav","wav"],["finishedJson","json"],["finishedSrt","srt"],["finishedVtt","vtt"]]){
    $("#"+id).href="/finished/"+current.id+"/"+ext+query;
  }
}
$("#normalizeFinished").onchange=updateFinishedLinks;
const playFinished=node("button","Play finished mix");
playFinished.type="button";
$("#finishedWav").before(playFinished);
playFinished.onclick=()=>{
  const src=$("#finishedWav").getAttribute("href");
  if(current&&src&&!$("#finishedActions").hidden){
    const variant=$("#normalizeFinished").checked?" · Finished, normalized":" · Finished";
    play(src,current.title+variant).catch(err);
  }
};

async function loadInterrupted(id){
  const result=await request("/api/recovery/list",{scene_id:id},AbortSignal.timeout(4000));
  if(current?.id!==id)return;
  $("#interruptedRenders").hidden=!result.jobs.length;
  $("#interruptedList").replaceChildren(...result.jobs.map(job=>{
    const wrap=node("div");wrap.className="actions";
    const who=cast.find(x=>x.id===job.speaker)?.name||job.speaker;
    const button=node("button","Retry line "+(job.ord+1)+" · "+who);button.type="button";
    button.onclick=async()=>{
      if(busy||current?.id!==id)return;
      busy=true;button.disabled=true;
      const progress=$("#interruptedStatus");
      progress.textContent="Retry queued from the original render, not a new cast assignment.";
      try{
        const retried=await request("/api/recovery/retry",{job_id:job.id},AbortSignal.timeout(6000));
        for(let i=0;i<105;i++){
          if(current?.id!==id||$("#sceneView").hidden)return;
          const state=await request("/api/status/"+retried.id,undefined,AbortSignal.timeout(6000));
          if(state.status==="complete"){notice("Retry complete. Previous takes are preserved.");await show(id);return;}
          if(state.status==="failed"||state.status==="cancelled")throw Error(state.error||"Retry stopped; original takes were preserved.");
          await wait(500);
        }
        progress.textContent="Retry still queued or rendering. Use Recording Desk to check its status.";
      }catch(error){if(current?.id===id)progress.textContent=error.message;}
      finally{busy=false;button.disabled=false;}
    };
    wrap.append(button);return wrap;
  }));
}
async function render(l,text,signal){
  const args={line_id:l.id,text,render_id:crypto.randomUUID(),expected:l.active};
  let status;
  try{status=await request("/api/start",args);}catch(e){
    try{status=await request("/api/status/"+args.render_id);}catch{throw e;}
  }
  for(let i=0;i<100;i++){
    if(signal?.cancelled){await request("/api/cancel",{render_id:args.render_id});return;}
    if(status.status==="complete")return;
    if(status.status==="failed"||status.status==="cancelled")throw new Error(status.error||"Render cancelled.");
    if(status.waiting_for_foreground)notice("Render queued. It will start when the current voice or text work ends.");
    await wait(450);
    status=await request("/api/status/"+args.render_id);
  }
  if(status.waiting_for_foreground)throw new Error("Your render is still queued. It will resume when the current voice or text work ends.");
  throw new Error("Render still pending. Refresh later; no duplicate was submitted. ID: "+args.render_id);
}
// Scratch dialogue belongs to a line, not its current number or textarea.
const scriptDrafts=new Map();
const draftKey=(scene,l)=>scene+":"+l.id;
const draftConflict=(draft,saved)=>draft&&draft.base!==saved;
function rememberDraft(key,field,value,saved){
  const entry=scriptDrafts.get(key)||{};
  if(value===saved)delete entry[field];
  else entry[field]={value,base:entry[field]?.base??saved};
  if(Object.keys(entry).length)scriptDrafts.set(key,entry);
  else scriptDrafts.delete(key);
}
function acceptDraft(key,field,submitted,saved,latest){
  const entry=scriptDrafts.get(key)||{};
  const value=latest??entry[field]?.value??submitted;
  if(value===submitted||value===saved)delete entry[field];
  else entry[field]={value,base:saved};
  if(Object.keys(entry).length)scriptDrafts.set(key,entry);
  else scriptDrafts.delete(key);
}
async function editLine(action,l,extra={},latest){
  if(busy)return;
  const id=current.id, revision=current.edit_revision;
  busy=true;
  try{
    const result=await request("/api/scene/edit",{scene_id:id,revision,action,line_id:l?.id,...extra});
    if(action==="revise"){
      const saved=result.lines.find(row=>row.id===l.id);
      if(saved){
        acceptDraft(draftKey(id,l),"text",extra.text,saved.text,latest?.().text);
        acceptDraft(draftKey(id,l),"gap",String(extra.gap),String(saved.gap),latest?.().gap);
      }
    }
    await show(id);
    const messages={
      up:"Line moved. Takes are unchanged.",
      down:"Line moved. Takes are unchanged.",
      duplicate:"Script copied as a new line without audio.",
      remove:"Line removed from the scene. Its takes were not deleted.",
      revise:"Script saved. Earlier takes are still available.",
      undo:"Last script edit undone."
    };
    notice(messages[action]);
    const next=l&&Array.from(document.querySelectorAll("#lines section")).find(el=>el.dataset.lineId===l.id);
    if(next){
      next.querySelector("details").open=true;
      next.querySelector("summary").focus();
    }else if(!$("#undoSceneEdit").hidden)$("#undoSceneEdit").focus();
    else $("#scenes").focus();
  }catch(error){
    if(error.message.includes("Refresh before editing"))await show(id);
    throw error;
  }finally{busy=false;}
}
$("#undoSceneEdit").onclick=()=>editLine("undo").catch(err);

function line(l){
  const wrap=node("section");wrap.className="line";wrap.dataset.lineId=l.id;
  wrap.append(node("h3",String(l.ord+1).padStart(2,"0")+" / "+(cast.find(s=>s.id===l.speaker)?.name||l.speaker+" (card not loaded)")));
  const key=draftKey(current.id,l);
  const cached=scriptDrafts.get(key);
  if(cached?.text?.value===l.text)rememberDraft(key,"text",l.text,l.text);
  if(cached?.gap?.value===String(l.gap))rememberDraft(key,"gap",String(l.gap),String(l.gap));
  const draft=scriptDrafts.get(key);
  const input=node("textarea");input.value=draft?.text?.value??l.text;input.maxLength=700;input.setAttribute("aria-label","Dialogue for line "+(l.ord+1));
  const selected=l.takes.find(t=>t.id===l.active&&t.playable);
  const measurement=selected?takeCheck(selected,current.id):null;
  const wording=selected?checkWording(l,selected,current.id,current.edit_revision):null;
  const info=node("p",sec(l.start_sample)+" start · "+(selected?sec(selected.n)+" · "+selected.source+" · ID "+selected.sha.slice(0,12):(l.active?"This take cannot play. Import a WAV or render a replacement with an approved voice.":"No take yet. Import a WAV or render with an approved voice.")));
  info.className="line-meta";wrap.append(input,info);
  const row=node("div");row.className="actions";wrap.append(row);
  const lineStatus=node("p");lineStatus.className="hint line-draft line-status";
  lineStatus.setAttribute("role","status");row.after(lineStatus);
  function button(label,fn){const b=node("button",label);b.setAttribute("aria-label",label+" · line "+(l.ord+1));b.onclick=()=>fn().catch(err);row.append(b);return b;}
  let signal;
  const rerender=button(l.active?"Rerender this line":"Render line",async()=>{
    if(busy)return;
    if(draftConflict(scriptDrafts.get(key)?.text,l.text)){
      lineStatus.textContent="Resolve the changed dialogue beside this line before rendering.";
      return;
    }
    const submitted=input.value;
    const hadFocus=document.activeElement===rerender;
    busy=true;signal={cancelled:false};rerender.disabled=true;cancel.hidden=false;cancel.disabled=false;
    if(hadFocus)cancel.focus();
    lineStatus.textContent="Rendering line "+(l.ord+1)+" locally…";
    try{await render(l,submitted,signal);if(!signal.cancelled){const status=await request("/api/scene/"+current.id);const saved=status.lines.find(row=>row.id===l.id);if(saved?.text===submitted.trim())acceptDraft(key,"text",submitted,saved.text,input.isConnected?input.value:undefined);}const done=signal.cancelled?"Render cancelled. Earlier takes are unchanged.":"Take ready for line "+(l.ord+1)+". Other takes kept.";notice(done);await show();
      const next=[...document.querySelectorAll("#lines section")].find(el=>el.dataset.lineId===l.id);
      if(next){next.querySelector(".line-status").textContent=done;(next.querySelector('[aria-label^="Play take"]')||next.querySelector("button"))?.focus();}}
    catch(error){lineStatus.textContent=error.message+" The dialogue is still here.";}
    finally{busy=false;rerender.disabled=false;cancel.hidden=true;
      if(rerender.isConnected&&[document.body,cancel].includes(document.activeElement))rerender.focus();}
  });
  const cancel=button("Cancel",async()=>{signal.cancelled=true;cancel.disabled=true;});cancel.hidden=true;
  if(selected)button("Play take",()=>play("/audio/"+l.active,"Line "+(l.ord+1)));
  if(l.takes.filter(t=>t.playable).length>1){
    const sel=node("select");sel.setAttribute("aria-label","Select take for line "+(l.ord+1));
    l.takes.forEach((t,i)=>{if(t.playable)option(sel,t.id,"Take "+(i+1)+" · "+t.source);});sel.value=l.active;
    sel.onchange=async()=>{
      if(busy){sel.value=l.active;return;}
      measurement?.clearForSelection("Changing the selected take…");
      wording?.clearForSelection("Changing the selected take…");
      try{
        await request("/api/select",{line_id:l.id,take_id:sel.value});
        await show();notice("Previous take restored.");
      }catch(e){
        measurement?.clearForSelection("Refresh the scene before measuring this selection.");
        wording?.clearForSelection("Refresh the scene before checking this selection.");
        sel.value=l.active;
        err(e);
      }
    };row.append(sel);
  }
  const file=node("input");file.type="file";file.accept=".wav,audio/wav";file.className="file";file.hidden=true;row.append(file);
  button("Import WAV",async()=>file.click());
  file.onchange=async()=>{
    if(busy){file.value="";return;}
    busy=true;lineStatus.textContent="";try{
    const wav=file.files[0];if(!wav)return;
    if(draftConflict(scriptDrafts.get(key)?.text,l.text))throw Error("Resolve the changed dialogue in Edit script before importing.");
    const submitted=input.value;if(wav.size>6291456)throw new Error("WAV exceeds 6 MiB.");
    const b=await new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(r.result.split(",")[1]);r.onerror=reject;r.readAsDataURL(wav);});
    await request("/api/import",{line_id:l.id,text:submitted,wav:b});acceptDraft(key,"text",submitted,submitted.trim(),input.isConnected?input.value:undefined);await show();notice("Imported take selected; earlier takes are safe.");
    }catch(e){lineStatus.textContent=e.message+" The dialogue is still here.";}
    finally{file.value="";busy=false;}};
  const edits=node("details");edits.className="secondary script-edit";edits.append(node("summary","Edit script"));
  const actions=node("div");actions.className="actions";
  const pauseLabel=node("label","Pause after line "+(l.ord+1)+" (ms) ");
  const pause=node("input");pause.type="number";pause.min="0";pause.max="5000";pause.step="1";pause.required=true;pause.value=draft?.gap?.value??l.gap;
  pauseLabel.append(pause);edits.append(pauseLabel,actions);
  const message=node("p");message.className="hint";message.setAttribute("role","status");
  const lineName=" · line "+(l.ord+1);
  const discard=node("button","Discard draft");discard.type="button";discard.setAttribute("aria-label","Discard draft"+lineName);
  const keep=node("button","Keep my draft");keep.type="button";keep.setAttribute("aria-label","Keep my draft"+lineName);
  const draftActions=node("div");draftActions.className="actions";
  message.classList.add("line-draft");
  input.after(message,draftActions);
  function syncDraft(){
    const entry=scriptDrafts.get(key);
    const conflict=draftConflict(entry?.text,l.text)||draftConflict(entry?.gap,String(l.gap));
    message.textContent=conflict?"Saved text or pause changed elsewhere. Review this draft before applying it.":entry?"Unsaved draft · kept in this window only.":"";
    message.hidden=draftActions.hidden=!entry;
    keep.hidden=!conflict;
    save.disabled=Boolean(conflict)||!entry;
  }
  input.oninput=()=>{rememberDraft(key,"text",input.value,l.text);syncDraft();};
  pause.oninput=()=>{rememberDraft(key,"gap",pause.value,String(l.gap));syncDraft();};
  discard.onclick=()=>{if(busy)return;scriptDrafts.delete(key);input.value=l.text;pause.value=l.gap;syncDraft();input.focus();};
  keep.onclick=()=>{
    const entry=scriptDrafts.get(key);if(busy||!entry)return;
    if(entry.text)entry.text.base=l.text;
    if(entry.gap)entry.gap.base=String(l.gap);
    syncDraft();save.focus();
  };
  function editButton(label,action,disabled=false){
    const b=node("button",label);b.type="button";b.disabled=disabled;b.setAttribute("aria-label",label+lineName);
    b.onclick=()=>{
      if(action!=="revise")return editLine(action,l).catch(err);
      if(!pause.validity.valid||!Number.isInteger(pause.valueAsNumber)){
        edits.open=true;pause.reportValidity();return;
      }
      editLine(action,l,{text:input.value,gap:pause.valueAsNumber},
        ()=>input.isConnected?{text:input.value,gap:pause.value}:{}).catch(err);
    };
    actions.append(b);return b;
  }
  const save=editButton("Save dialogue and pause","revise");
  const saveNote=node("p","Saving changed words keeps every earlier take. Render or import again so the take matches the new words.");
  saveNote.className="hint";saveNote.id="saveNote-"+l.id;save.setAttribute("aria-describedby",saveNote.id);
  draftActions.append(save,discard,keep);if(l.active)draftActions.after(saveNote);else save.removeAttribute("aria-describedby");
  editButton("Move earlier","up",l.ord===0);
  editButton("Move later","down",l.ord===current.lines.length-1);
  editButton("Duplicate script only","duplicate",current.lines.length>=24);
  editButton("Remove from scene","remove");
  wrap.append(edits);
  if(selected)wrap.append(measurement.panel,wording.panel,finishingControls(l,selected));
  if(draft)edits.open=true;
  syncDraft();
  return wrap;
}
function takeCheck(take,scene){
  const panel=node("details");panel.className="secondary";
  panel.append(node("summary","Check selected audio"));
  const neutral="Measures the original take. No audio is changed.";
  const status=node("p",neutral);
  status.className="hint";status.setAttribute("role","status");
  const result=node("dl");result.className="service-readout";result.hidden=true;
  const notes=node("p","Full-scale samples can indicate clipping. RMS is signal level, not perceived loudness. Listen to judge the performance.");
  notes.className="hint";notes.hidden=true;
  const check=node("button","Measure this take");check.type="button";
  let active=null,selectionMessage="";
  const inView=()=>panel.isConnected&&panel.open&&!$("#sceneView").hidden
    &&$("#scenes").value===scene&&!selectionMessage;
  function reset(){
    active?.abort();active=null;
    result.replaceChildren();result.hidden=true;notes.hidden=true;
    status.textContent=selectionMessage||neutral;check.disabled=!!selectionMessage;
  }
  function clearForSelection(message){selectionMessage=message;reset();}
  panel.addEventListener("toggle",()=>{if(!panel.open)reset();});
  check.onclick=async()=>{
    if(!inView()||active)return;
    const controller=active=new AbortController();
    const currentMeasurement=()=>active===controller&&inView();
    check.disabled=true;result.replaceChildren();result.hidden=true;notes.hidden=true;
    status.textContent="Measuring duration, levels and quiet sections…";
    try{
      const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(8000)]);
      const m=await request("/api/take/measure",{take_id:take.id,sha256:take.sha},signal);
      if(!currentMeasurement())return;
      if(m.sha256!==take.sha||m.schema!==1)throw Error("The take could not be confirmed. Refresh the scene.");
      const ms=samples=>Math.round(samples*1000/m.sample_rate)+" ms";
      const level=x=>x==null?"Silent":x.toFixed(2)+" dBFS";
      const entries=[
        ["Duration",(m.samples/m.sample_rate).toFixed(3)+" s"],
        ["Peak",level(m.peak_dbfs)],["Average level (RMS)",level(m.rms_dbfs)],
        ["Full-scale samples",String(m.full_scale_samples)],
        ["Quiet at start",ms(m.leading_quiet_samples)],["Quiet at end",ms(m.trailing_quiet_samples)],
        ["Longest quiet section",ms(m.longest_quiet_samples)],["Total quiet time",ms(m.quiet_samples)]
      ];
      result.replaceChildren(...entries.flatMap(([name,value])=>[node("dt",name),node("dd",value)]));
      result.hidden=false;notes.hidden=false;
      status.textContent="Measured original take "+take.sha.slice(0,12)+" · Quiet at or below "+m.silence_threshold_dbfs+" dBFS RMS in 10 ms windows.";
    }catch(error){if(currentMeasurement())status.textContent=error.message;}
    finally{
      if(active===controller){
        active=null;
        if(!inView())reset();
        else check.disabled=false;
      }
    }
  };
  panel.append(check,status,result,notes);
  return {panel,clearForSelection};
}
const takeWordingChecks=new WeakMap();
function clearTakeWordingChecks(){
  for(const panel of $("#lines").querySelectorAll(".take-wording"))takeWordingChecks.get(panel)?.();
}
function checkWording(line,take,scene,revision){
  const panel=node("details");panel.className="secondary take-wording";
  const summary=node("summary","Check recorded wording");
  const neutral="Checks saved audio up to 20 seconds on the local host. Listen before deciding; recognition can be wrong.";
  const status=node("p",neutral);
  status.className="hint";status.setAttribute("role","status");
  const findings=node("div");findings.hidden=true;
  const run=node("button","Check this take’s wording");run.type="button";
  let active=null, selectionMessage="";
  const inScope=()=>panel.isConnected&&panel.open&&!$("#sceneView").hidden&&!selectionMessage&&
    $("#scenes").value===scene&&current?.id===scene&&current?.edit_revision===revision;
  function reset(){
    active?.abort();active=null;
    findings.replaceChildren();findings.hidden=true;
    status.textContent=selectionMessage||neutral;
    run.disabled=!!selectionMessage;
  }
  function clearForSelection(message){selectionMessage=message;reset();}
  takeWordingChecks.set(panel,reset);
  // Native toggle events can coalesce closing and reopening. Retire the
  // receipt on the closing keyboard/click activation rather than waiting.
  summary.addEventListener("click",()=>{if(panel.open)reset();});
  panel.addEventListener("toggle",()=>{if(!panel.open)reset();});
  run.onclick=async()=>{
    if(active||!inScope())return;
    const controller=active=new AbortController();
    const valid=()=>active===controller&&inScope();
    run.disabled=true;findings.replaceChildren();findings.hidden=true;
    status.textContent="Comparing the selected take with local speech recognition…";
    try{
      const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(65000)]);
      const r=await request("/api/take/check-wording",{scene_id:scene,line_id:line.id,take_id:take.id,sha256:take.sha,revision},signal);
      if(!valid())return;
      if(r.schema!==1||r.take_id!==take.id||r.sha256!==take.sha)throw Error("The selected take could not be confirmed.");
      findings.append(node("p","Script: "+r.script_text),node("p","Recognized: "+(r.heard_text||"No reliable wording returned.")));
      if(Number.isInteger(r.pause_markers)&&r.pause_markers>0)
        findings.append(node("p","Explicit pause cues aren’t compared as words. Listen to check timing."));
      if(r.changes.length){
        const list=node("ul");const labels={omission:"Possibly missing",addition:"Possible extra words",repeat:"Possible repeat",substitution:"Possible wording change"};
        for(const c of r.changes)list.append(node("li",labels[c.kind]+": "+[c.script.join(" "),c.heard.join(" ")].filter(Boolean).join(" → ")));
        findings.append(list);
      }
      findings.hidden=false;
      status.textContent=r.status==="no_differences"
        ?"No word differences flagged. Listen before approving the take."
        :r.status==="inconclusive"?"Recognition could not confirm the wording. Listen to the take."
        :"Review the flagged wording against the audio. Nothing was edited.";
    }catch(error){if(valid())status.textContent=error.message;}
    finally{if(active===controller){active=null;run.disabled=!!selectionMessage;}}
  };
  panel.append(summary,run,status,findings);
  return {panel,clearForSelection};
}
const sceneWording=$("#sceneWording"), wordingStatus=$("#sceneWordingStatus"), wordingResults=$("#sceneWordingResults");
const checkScene=$("#checkSceneWording"), cancelScene=$("#cancelSceneWording");
let wordingTask=null;
const wordingPlayback=Symbol("wording review playback");
function stopWordingPlayback(detail=null){
  if(playerOwner?.kind===wordingPlayback&&(!detail||playerOwner.detail===detail))stopAudio();
}
function resetSceneWording(note=""){
  wordingTask?.abort();wordingTask=null;
  stopWordingPlayback();
  checkScene.disabled=false;cancelScene.hidden=true;
  wordingStatus.textContent=note;wordingResults.replaceChildren();
}
cancelScene.onclick=()=>{
  resetSceneWording("Wording check stopped. No takes were changed.");
  checkScene.focus();
};
sceneWording.addEventListener("toggle",()=>{if(!sceneWording.open)resetSceneWording();});
window.addEventListener("pagehide",()=>{resetSceneWording();clearTakeWordingChecks();});
checkScene.onclick=async()=>{
  if(wordingTask||!current?.id)return;
  resetSceneWording();
  const controller=new AbortController();
  wordingTask=controller;
  const args={scene_id:current.id,revision:current.edit_revision};
  const valid=()=>wordingTask===controller&&!controller.signal.aborted&&!$("#sceneView").hidden&&
    current?.id===args.scene_id&&current?.edit_revision===args.revision;
  const ask=(body,ms)=>request("/api/scene/check-wording",{...args,...body},AbortSignal.any([controller.signal,AbortSignal.timeout(ms)]));
  const readable={no_selection:"No take selected.",not_playable:"Take cannot play.",outside_duration:"Take is outside the 0.1–20 second limit.",no_words:"No script words to compare."};
  checkScene.disabled=true;cancelScene.hidden=false;
  wordingStatus.textContent="Checking which selected takes can be reviewed…";
  try{
    const plan=await ask({},8000);
    if(!valid())return;
    if(plan.schema!==1||plan.scene_id!==args.scene_id||plan.revision!==args.revision||
       !/^[0-9a-f]{64}$/.test(plan.plan_revision)||!Array.isArray(plan.lines)||plan.lines.length>24){
      throw Error("The selected takes could not be confirmed. Refresh the scene.");
    }
    if(plan.available===false){
      wordingStatus.textContent="Local speech recognition is unavailable. See Live Talk → Check local services, or listen to the takes directly.";
      return;
    }
    let checked=0,flagged=0,skipped=0,unclear=0;
    const eligible=plan.lines.filter(item=>item.status==="ready").length;
    for(const [i,item] of plan.lines.entries()){
      const row=node("li");
      const label="Line "+(i+1);
      if(item.status!=="ready"){
        row.textContent=label+" · "+(readable[item.status]||"Not available for review.");
        wordingResults.append(row);skipped++;continue;
      }
      wordingStatus.textContent="Checking line "+(i+1)+" · "+checked+" of "+eligible+" selected takes reviewed.";
      const result=await ask({plan_revision:plan.plan_revision,index:item.index},65000);
      if(!valid())return;
      if(result.schema!==1||result.scene_id!==args.scene_id||result.revision!==args.revision||
         result.plan_revision!==plan.plan_revision||result.index!==item.index||
         result.line_id!==item.line_id||result.take_id!==item.take_id||result.sha256!==item.sha256||
         !["review","inconclusive","no_differences"].includes(result.status)){
        throw Error("The selected take changed. Refresh the scene and try again.");
      }
      checked++;
      if(result.status==="review"){
        flagged++;
        const detail=node("details");detail.append(node("summary",label+" · Listen for wording differences"),
          node("p","Script: "+result.script_text),node("p","Recognized: "+result.heard_text));
        const listen=node("button","Play this take");listen.type="button";
        detail.addEventListener("toggle",()=>{if(!detail.open)stopWordingPlayback(detail);});
        listen.onclick=()=>{
          if(!detail.isConnected||!detail.open||!sceneWording.open||$("#sceneView").hidden
             ||current?.id!==args.scene_id||current?.edit_revision!==args.revision)return;
          const owner={kind:wordingPlayback,detail};
          play("/audio/"+item.take_id,label,0,owner).catch(error=>{
            if(playerOwner!==owner)return;
            stopWordingPlayback(detail);err(error);
          });
        };
        detail.append(listen);row.append(detail);
      }else if(result.status==="inconclusive"){
        unclear++;row.textContent=label+" · Recognition was inconclusive. Listen to the take.";
      }else row.textContent=label+" · No wording differences flagged.";
      wordingResults.append(row);
    }
    wordingStatus.textContent=checked+" checked · "+flagged+" flagged · "+unclear+" inconclusive · "+skipped+" skipped. Nothing was changed.";
  }catch(error){
    if(valid()){
      wordingResults.replaceChildren();
      wordingStatus.textContent=error.message+" No takes were changed.";
    }
  }finally{
    if(wordingTask===controller){wordingTask=null;checkScene.disabled=false;cancelScene.hidden=true;}
  }
};
function finishingControls(line,take){
  const box=node("details");box.className="secondary take-finish";
  const summary=node("summary","Finish selected take");
  const explanation=node("p","Remove time from the start or end, then fade what remains. The source WAV is never edited.");
  const duration=node("p");duration.setAttribute("role","status");duration.className="hint";
  duration.id="finish-duration-"+line.id;
  const samplesPerMs=current.timing.sample_rate/1000;
  const format=(samples)=>Number((samples/samplesPerMs).toFixed(3))+" ms ("+samples+" samples)";
  explanation.className="hint";
  const previous=current.finishing.settings[line.id]??null;
  const fields={};
  box.append(summary,explanation);
  for(const [key,name] of [["trim_start","Trim start"],["trim_end","Trim end"],["fade_in","Fade in"],["fade_out","Fade out"]]){
    const label=node("label",name+" (ms) ");
    const input=node("input");input.type="number";input.min="0";input.max="90000";
    input.step="any";input.required=true;input.value=(previous?.[key]??0)/samplesPerMs;
    input.setAttribute("aria-describedby",duration.id);
    fields[key]=input;label.append(input);box.append(label);
  }
  const actions=node("div");actions.className="actions";
  const save=node("button","Save finishing");save.type="button";
  const reset=node("button","Reset finishing");reset.type="button";reset.disabled=!previous;
  function proposal(){
    if(Object.values(fields).some(input=>!input.validity.valid||!Number.isFinite(input.valueAsNumber)))
      return {error:"Enter a nonnegative number in each field."};
    const settings=Object.fromEntries(Object.entries(fields).map(([k,v])=>[k,Math.round(v.valueAsNumber*samplesPerMs)]));
    const kept=take.n-settings.trim_start-settings.trim_end;
    if(kept<1)return {error:"Trim less to keep at least one sample."};
    if(settings.fade_in+settings.fade_out>=kept)return {error:"Shorten the fades to leave at least one unfaded sample."};
    return {settings,kept};
  }
  function update(){
    const state=proposal();
    duration.textContent=state.error||"Keeps "+format(state.kept)+" of "+format(take.n)+".";
    save.disabled=!!state.error;
  }
  for(const field of Object.values(fields))field.addEventListener("input",update);
  const focusId=line.id;
  async function persist(clear){
    if(busy)return;
    const draft=proposal();
    if(!clear&&draft.error){update();return;}
    const settings=clear?null:draft.settings;
    const id=current.id;
    busy=true;save.disabled=reset.disabled=true;
    try{
      await request("/api/finish",{line_id:line.id,take_id:line.active,expected:previous,settings});
      await show(id);
      const detail=Array.from(document.querySelectorAll("#lines section")).find(e=>e.dataset.lineId===focusId)?.querySelector(".take-finish");
      if(detail?.firstElementChild?.textContent==="Finish selected take"){
        detail.open=true;
        detail.firstElementChild.focus();
      }
      notice(clear?"Finishing reset; original take unchanged.":"Finishing saved for this take.");
    }catch(error){
      if(error.message.includes("Refresh before saving"))await show(id);
      err(error);
    }finally{busy=false;update();reset.disabled=!previous;}
  }
  save.onclick=()=>persist(false).catch(err);
  reset.onclick=()=>persist(true).catch(err);
  actions.append(save,reset);box.append(duration,actions);update();return box;
}
$("#scenes").onchange=()=>{if(busy){$("#scenes").value=current.id;return;}resetSceneWording();clearTakeWordingChecks();show($("#scenes").value).catch(err);};
function showNewSceneForm(open){
  $("#newScene").hidden=!open;
  $("#create").setAttribute("aria-expanded",String(open));
}
$("#create").onclick=()=>{
  const open=$("#newScene").hidden;
  showNewSceneForm(open);
  if(open)$("#title").focus();
};
$("#newScene").addEventListener("keydown",e=>{
  if(e.key!=="Escape")return;
  e.preventDefault();showNewSceneForm(false);$("#create").focus();
});
$("#newScene").onsubmit=async e=>{
  e.preventDefault();if(busy)return;
  const form=e.currentTarget;
  try{
    const s=await request("/api/scene",{title:$("#title").value});
    form.reset();
    await loadScenes(s.id);
    const shouldFocus=form.contains(document.activeElement)&&!$("#sceneView").hidden;
    showNewSceneForm(false);
    if(shouldFocus)$("#sceneName").focus();
  }catch(e){err(e);}
};
function setLineEntry(open){
  $("#lineEntry").hidden=!open;
  $("#addSceneLine").setAttribute("aria-expanded",String(open));
  $("#firstLine").setAttribute("aria-expanded",String(open));
  if(open)$("#text").focus();
}
$("#firstLine").onclick=$("#addSceneLine").onclick=()=>setLineEntry(true);
$("#closeLineEntry").onclick=()=>{
  setLineEntry(false);
  ($("#addSceneLine").hidden?$("#firstLine"):$("#addSceneLine")).focus();
};
$("#add").onsubmit=async e=>{e.preventDefault();if(busy)return;try{await request("/api/line",{scene_id:current.id,speaker:$("#speaker").value,text:$("#text").value,gap:Number($("#gap").value)});$("#text").value="";await show();}catch(e){err(e);}};
const stopSceneRender=$("#stopSceneRender"), sceneRenderStatus=$("#sceneRenderStatus");
let stopAfterCurrentLine=false;
stopSceneRender.onclick=()=>{
  stopAfterCurrentLine=true;
  stopSceneRender.disabled=true;
  sceneRenderStatus.textContent="Finishing this line, then stopping.";
};
$("#fill").onclick=async()=>{
  if(busy||!current)return;
  const scene=current;
  busy=true;$("#fill").disabled=true;
  stopAfterCurrentLine=false;
  stopSceneRender.hidden=stopSceneRender.disabled=false;
  let completed=0, lineNumber=0;
  try{
    for(const line of scene.lines.filter(line=>!line.ready)){
      if(stopAfterCurrentLine)break;
      lineNumber=line.ord+1;
      sceneRenderStatus.textContent="Rendering line "+lineNumber+"…";
      await render(line,line.text);
      completed++;
    }
    sceneRenderStatus.textContent=stopAfterCurrentLine
      ?"Stopped after "+completed+(completed===1?" completed take.":" completed takes.")
      :"Scene ready to play.";
  }catch(error){
    sceneRenderStatus.textContent="Line "+lineNumber+": "+error.message+" Completed takes are still available.";
  }finally{
    busy=false;
    stopSceneRender.hidden=true;
    if(current?.id===scene.id)await show(scene.id).catch(err);
  }
};
$("#play").onclick=()=>play("/mix/"+current.id+"?rev="+current.timing.revision,current.title).catch(err);
function tab(talk){resetSceneWording();clearTakeWordingChecks();window.dispatchEvent(new Event("vox:shelf-leave"));if(!talk){window.voxLive.away();stopLegacyCapture();}$("#shelfView").hidden=true;$("#talkView").hidden=!talk;$("#sceneView").hidden=talk;currentWorkspace(talk?"#talkTab":"#sceneTab");notice("");}
function currentWorkspace(id){for(const b of document.querySelectorAll(".workspace-nav button"))b.removeAttribute("aria-current");$(id).setAttribute("aria-current","page");}
function focusWorkspace(){
  const section=$("#workspace > section:not([hidden])");
  const heading=section?.querySelector("h2")||$("#workspace");
  heading.tabIndex=-1;
  heading.focus();
}
$(".skip").addEventListener("click",e=>{e.preventDefault();focusWorkspace();});
$("#sceneTab").onclick=()=>{tab(false);focusWorkspace();if(current?.id)loadInterrupted(current.id).catch(err);};
$("#talkTab").onclick=()=>{tab(true);focusWorkspace();};
function currentSceneForSignatures(){
  return current?.lines.find(l=>l.takes.some(t=>t.id===l.active&&t.source==="User-imported WAV"&&t.playable))?.speaker;
}
function stopAudio(){
  playerOwner=null;
  $("#listenDock").hidden=true;player.pause();player.removeAttribute("src");player.load();$("#playing").textContent="";
  if(talkBlob){URL.revokeObjectURL(talkBlob);talkBlob=null;}
}
$("#newTalk").onclick=()=>{stopLegacyCapture();conversation=crypto.randomUUID();$("#talkReply").textContent="";stopAudio();notice("New local conversation.");};
const characterPicker=$("#characterPicker");
const characterSummary=$("#characterPicker summary");
function chooseCharacter(id,interactive=false){
  if(interactive){characterPicker.open=false;characterSummary.focus();}
  if(selectedSpeaker===id)return;
  const next=cast.find(c=>c.id===id);
  if(!next)return;
  const previous=cast.find(c=>c.id===selectedSpeaker);
  const wasTalking=window.voxLive.hasConversation()||window.voxLive.isLegacyMicBusy?.();
  stopLegacyCapture();
  conversation=crypto.randomUUID();
  if(previous)$("#talkText").value="";
  selectedSpeaker=id;
  $("#selectedCharacter").textContent=next.name;
  for(const button of $("#characterOptions").children){
    button.setAttribute("aria-pressed",String(button.dataset.speaker===id));
  }
  window.voxLive.character(id);
  $("#talkReply").textContent="";stopAudio();
  if(interactive)notice(wasTalking&&previous
    ? "Ended the session with "+previous.name+". "+next.name+" selected. Start again when you’re ready."
    : "");
}
characterPicker.addEventListener("keydown",event=>{
  if(event.key!=="Escape"||!characterPicker.open)return;
  event.preventDefault();characterPicker.open=false;characterSummary.focus();
});
let legacyOpening=false,legacySending=false,legacyEpoch=0,legacyStream=null;
window.voxLive.isLegacyMicBusy=()=>legacyOpening||legacySending||recorder?.state==="recording";
function stopLegacyCapture(){
  legacyEpoch++;
  if(recorder?.state==="recording")recorder.stop();
  legacyStream?.getTracks().forEach(track=>track.stop());
  legacyStream=null;
}
const legacyIdentity=()=>{
  const speaker=selectedSpeaker,sid=conversation,epoch=legacyEpoch;
  return {speaker,sid,current:()=>epoch===legacyEpoch&&conversation===sid&&selectedSpeaker===speaker&&!$("#talkView").hidden};
};
$("#talk").onsubmit=async e=>{e.preventDefault();
  if(window.voxLive.isCalibrating?.()){notice("Finish or cancel the microphone check before speaking.");return;}
  if(legacySending)return;
  legacySending=true;window.voxLive.refreshInputCheck?.();
  const {speaker,sid,current}=legacyIdentity(),b=e.submitter;b.disabled=true;
  notice("Waiting for the local model…");try{
    const r=await request("/api/talk",{speaker,session:sid,text:$("#talkText").value});
    if(!current())return;
    $("#talkReply").textContent=r.text;$("#talkText").value="";notice("Reply ready.");
    if(talkBlob)URL.revokeObjectURL(talkBlob);
    talkBlob=URL.createObjectURL(new Blob([Uint8Array.from(atob(r.wav),c=>c.charCodeAt(0))],{type:"audio/wav"}));
    try{await play(talkBlob,cast.find(v=>v.id===speaker).name);}catch{if(current())notice("Reply ready. Press play to hear it.");}
  }catch(e){if(current())err(e);}finally{legacySending=false;b.disabled=false;window.voxLive.refreshInputCheck?.();}
};
$("#mic").onclick=async()=>{
 const b=$("#mic");if(recorder?.state==="recording"){recorder.stop();return;}
 if(window.voxLive.isCalibrating?.()){notice("Finish or cancel the microphone check before dictating.");return;}
 if(window.voxLive.audioSelectionReviewPending?.()){notice("A selected audio device disconnected. Review your routing in Audio settings before dictating.");return;}
 if(window.voxLive.isRoundtableBusy?.()){notice("End the spoken round before dictating.");return;}
 if(legacyOpening)return;
 legacyOpening=true;window.voxLive.refreshInputCheck?.();
 const {current}=legacyIdentity();
 let stream;try{
   b.disabled=true;stopAudio();stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true}});
   if(!current()){stream.getTracks().forEach(t=>t.stop());return;}
   legacyStream=stream;
   const parts=[],input=$("#talkText");
   const r=new MediaRecorder(stream);recorder=r;
   let timer;
   r.ondataavailable=e=>{if(e.data.size)parts.push(e.data);};
   r.onstop=async()=>{clearTimeout(timer);stream.getTracks().forEach(t=>t.stop());b.textContent="Record";b.disabled=true;window.voxLive.refreshInputCheck?.();
     if(legacyStream===stream)legacyStream=null;
     try{
       if(!current())return;
       notice("Transcribing locally…");
       const audio=await new Promise((resolve,reject)=>{const fr=new FileReader();fr.onload=()=>resolve(fr.result.split(",")[1]);fr.onerror=reject;fr.readAsDataURL(new Blob(parts,{type:r.mimeType}));});
       if(!current())return;
       const out=await request("/api/transcribe",{audio});
       if(current()){input.value=out.text;notice("Transcript ready. Check it and press Send.");}
     }catch(e){if(current())err(e);}finally{b.disabled=false;}
   };
   r.start();timer=setTimeout(()=>{if(r.state==="recording")r.stop();},19000);
   b.textContent="Stop recording";notice("Recording locally…");
 }catch(e){stream?.getTracks().forEach(t=>t.stop());if(legacyStream===stream)legacyStream=null;if(current())err(e);}finally{legacyOpening=false;b.disabled=false;window.voxLive.refreshInputCheck?.();}
};
window.addEventListener("pagehide",stopLegacyCapture);
(async()=>{const r=await request("/api/cast");
  $("#mic").hidden=!(r.mic_enabled&&navigator.mediaDevices&&window.MediaRecorder);liveEnabled=r.live_enabled;captionPreviewAvailable=r.caption_preview_available===true;testVoices=r.test_voices;cast=r.cast;$("#shelfTab").hidden=!r.shelf_enabled;
  if(r.shelf_url){$("#shelfDirect").href=r.shelf_url;$("#shelfDirect").hidden=false;}
  for(const c of cast){option($("#bindSpeaker"),c.id,c.name);option($("#speaker"),c.id,c.name);const button=node("button",c.name);button.type="button";button.dataset.speaker=c.id;
    button.onclick=()=>chooseCharacter(c.id,true);$("#characterOptions").append(button);}
  if(!r.talk_enabled){$("#talk").querySelector("button:not([type])").disabled=true;$("#talkReply").textContent="Spoken replies need a local reply model, which isn’t set up on this computer.";}
  const {model_configured,whisper_configured}=r.live_requirements||{};
  $("#runtimeRequirements").textContent=r.live_enabled?"":!model_configured&&!whisper_configured?"Live Talk needs a local reply model and speech recognition, and neither is set up. Voice Shelf and Recording Desk still work.":!model_configured?"Live Talk can’t reach its local reply model (Ollama).":"Live Talk can’t reach its speech recognition (Whisper).";
  $("#scriptCast").textContent="Character names to use in the script: "+cast.map(c=>c.id).join(", ")+". Pauses are in milliseconds, up to 5000 (5 seconds).";
  $("#bindSpeaker").value="dexgpt";
  $("#speaker").value="dexgpt";
  shelfEnabled=r.shelf_enabled;
  $("#openLiveText").disabled=!(r.talk_enabled||r.live_enabled);
  showVoiceReadiness();chooseCharacter(cast.find(c=>c.id==="dexgpt")?.id||cast[0]?.id);
  if(!cast.length)$("#selectedCharacter").textContent="No characters available";
  if(r.talk_enabled||r.live_enabled)tab(true);
  loadScenes().catch(err);
})().catch(e=>{$("#selectedCharacter").textContent="Cast could not load";err(e);});

let bindings={}, shelfProfiles=[], activeRound=null, shelfCheck=0, savedVoice="", shelfReturn="", shelfLoaded=false, assigningVoice=false;
let auditionRevision=0;
const sample=$("#savedVoiceSample"), sampleButton=$("#playSavedVoice");
const sampleStop=$("#stopSavedVoice"), sampleStatus=$("#savedVoicePreviewStatus");
let sampleUrl=null, sampleKey="";
function resetAuditionPlayback(){
  auditionRevision++;
  window.dispatchEvent(new Event("vox:audition-close"));
  if(/^\/shelf-audio\/[a-f0-9]{64}$/.test(player.getAttribute("src")||""))stopAudio();
  if(sampleUrl){
    sample.pause();
    sample.removeAttribute("src");
    sample.load();
    URL.revokeObjectURL(sampleUrl);
    sampleUrl=null;
  }
  sampleKey="";
  sampleStop.hidden=true;
  sampleStatus.hidden=true;
  sampleStatus.textContent="";
  sampleButton.disabled=false;
  sampleButton.textContent="Prepare saved voice sample";
  return auditionRevision;
}
window.addEventListener("vox:shelf-leave",resetAuditionPlayback);
window.addEventListener("pagehide",resetAuditionPlayback);
const shelf=(action,args={})=>request("/api/shelf/"+action,args,AbortSignal.timeout(12000));
const getVoice=()=>shelfProfiles.find(p=>p.id===savedVoice);
// Listening approval is enabled only after this exact voice was heard here or the user says they heard it in DexDiffusion.
const heardVoices=new Set(), voiceKey=p=>p?p.id+"|"+(p.fingerprint||""):"";
// Same-named voices get a short, stable fingerprint tail wherever the voice is named.
function voiceLabel(p){
  if(!p)return "";
  const twins=shelfProfiles.filter(v=>v.name.localeCompare(p.name,undefined,{sensitivity:"base"})===0).length>1;
  return twins?p.name+" · "+((p.fingerprint||p.id||"").slice(-4)):p.name;
}
const canPreview=profile=>profile?.ready&&profile.approval==="approved";
sampleButton.onclick=async()=>{
  const profile=getVoice(), revision=auditionRevision;
  if(!canPreview(profile)||sampleButton.disabled)return;
  const current=()=>revision===auditionRevision&&!$("#shelfView").hidden;
  sampleStatus.hidden=false;
  sampleButton.disabled=true;
  try{
    if(sampleUrl){
      await sample.play();
      if(current()){
        sampleStop.hidden=false;
        sampleStatus.textContent="Playing "+voiceLabel(profile)+". Listening approval is your choice.";
      }
      return;
    }
    sampleStatus.textContent="Preparing a sample for "+voiceLabel(profile)+"…";
    const result=await request("/api/shelf/preview",{
      profile_id:profile.id,fingerprint:profile.fingerprint,engine:profile.engine
    },AbortSignal.timeout(150000));
    if(!current())return;
    if(result.id!==profile.id||result.fingerprint!==profile.fingerprint||result.engine!==profile.engine)
      throw Error("The sample didn’t match the selected voice. Refresh saved voices before trying again.");
    const bytes=Uint8Array.from(atob(result.wav),character=>character.charCodeAt(0));
    sampleUrl=URL.createObjectURL(new Blob([bytes],{type:"audio/wav"}));
    sample.src=sampleUrl;sampleKey=voiceKey(profile);
    sampleButton.textContent="Play sample for "+voiceLabel(profile);
    sampleStatus.textContent="Sample ready. Play it before confirming listening approval.";
  }catch(error){
    if(current())sampleStatus.textContent=error.message+" You can also listen in DexDiffusion.";
  }finally{
    if(current()){
      const lost=document.activeElement===document.body;
      sampleButton.disabled=false;
      if(lost)sampleButton.focus({preventScroll:true});
    }
  }
};
sampleStop.onclick=()=>{
  sample.pause();sample.currentTime=0;sampleStop.hidden=true;
  sampleButton.focus();
  sampleStatus.textContent="Voice sample stopped.";
};
// "Heard" means the sample played through to its end, not just a play request.
function markHeard(){
  const p=getVoice();
  if(!sampleKey||voiceKey(p)!==sampleKey||heardVoices.has(sampleKey))return;
  if(!sample.ended)return;
  heardVoices.add(sampleKey);
  updateListeningGate();paintVoiceNotes();
}
sample.addEventListener("ended",markHeard);
sample.addEventListener("ended",()=>{
  sampleStop.hidden=true;
  sampleStatus.textContent="Sample ended. Confirm listening approval if this is the voice you want.";
});
function canAssign(p,slot){
  if(!p?.ready||slot==="tiger"&&p.approval!=="approved")return false;
  return !Object.entries(bindings).some(([speaker,b])=>speaker!==slot&&b.profile===p.id&&(slot==="tiger"||speaker==="tiger"));
}
const manualVoiceReview=$("#manualReview"), listenedElsewhere=$("#listenedElsewhere");
function updateListeningGate(){
  const p=getVoice(), heard=heardVoices.has(voiceKey(p))||listenedElsewhere.checked;
  manualVoiceReview.disabled=!p||!heard;
  if(!heard)manualVoiceReview.checked=false;
  $("#listeningGate").textContent=!p?"":heard
    ?"You heard "+voiceLabel(p)+". Approve it only if it’s the voice you want."
    :canPreview(p)?"Play the sample of "+voiceLabel(p)+", or confirm you heard it in DexDiffusion, to enable approval."
    :"Listen to "+voiceLabel(p)+" in DexDiffusion, then confirm that here to enable approval.";
  manualVoiceReview.onchange();
}
listenedElsewhere.onchange=updateListeningGate;
manualVoiceReview.onchange=()=>{
  $("#assignVoice").disabled=assigningVoice||!manualVoiceReview.checked||
    !canAssign(getVoice(),$("#bindSpeaker").value);
};
// Row notes carry recognition cues: which voice is selected and which ones you've already heard this session.
function voiceRowNote(b){
  const p=shelfProfiles.find(v=>v.id===b.dataset.voice);
  return [b.dataset.voice===savedVoice&&"Selected",p&&heardVoices.has(voiceKey(p))&&"Heard",b.dataset.note].filter(Boolean).join(" · ");
}
function paintVoiceNotes(){
  for(const b of savedVoiceList.children){const small=b.querySelector("small");if(small)small.textContent=voiceRowNote(b);}
}
function voiceStatus(){
  manualVoiceReview.checked=false;listenedElsewhere.checked=false;
  const p=getVoice(),slot=$("#bindSpeaker").value,bound=bindings[slot];
  const canAudition=p?.type==="designed"&&p.approval==="draft"&&!p.locked;
  const eligible=canAssign(p,slot);
  const character=cast.find(character=>character.id===slot);
  $("#assignVoice").textContent=character?"Assign voice to "+character.name:"Assign voice";
  $("#assignVoice").disabled=true;
  sampleButton.hidden=!canPreview(p);
  const listenHelp=$("#savedVoiceListenHelp");
  listenHelp.hidden=!eligible;
  listenHelp.textContent=eligible
    ?(canPreview(p)?"You can also listen to “":"In DexDiffusion, listen to “")+
      voiceLabel(p)+(canPreview(p)?"” in DexDiffusion.":"”, then return to approve the assignment.")
    :"";
  $("#auditionStep").hidden=!canAudition;
  $("#voiceTechnical").hidden=!p;
  $("#voiceTechnicalCopy").textContent=p?[p.id,p.engine,p.fingerprint].filter(Boolean).join(" · "):"";

  const profile=shelfProfiles.find(v=>v.id===bound?.profile);
  const available=profile?.ready&&profile.engine===bound.engine&&profile.fingerprint===bound.fingerprint;
  $("#openBoundTalk").hidden=!available;
  $("#selectedBinding").textContent=bound?"Current voice: "+(profile?voiceLabel(profile):"Unavailable saved voice")+(available?"":" · unavailable")
      :"No assigned voice for this character.";
  $("#voiceReadiness").textContent=!p?(shelfLoaded&&!shelfProfiles.length?"Audition and approve a voice before assigning it.":"Choose a saved voice by name.")
      :eligible?voiceLabel(p)+" · Listen and confirm before assigning."
      :slot==="tiger"&&p.approval!=="approved"?"Tiger needs an approved voice, not a draft."
      :canAudition?"Audition and approve this draft before assigning."
      :p.ready?"This voice is reserved for another character.":"This voice is not ready to use.";
  resetAuditionPlayback();$("#candidates").replaceChildren();$("#checkRound").hidden=true;activeRound=null;
  $("#listenedElsewhereRow").hidden=!eligible;
  updateListeningGate();
}
const normalizedName=value=>value.normalize("NFKD").toLowerCase().replace(/[^a-z0-9]+/g," ").trim();
function recommendedTiger(p){
  const letters=normalizedName(p.name).replaceAll(" ","");
  return canAssign(p,"tiger")&&/^(shardgodtiger|tigertheshardgod|tigershardgod)$/.test(letters);
}
const savedVoiceList=$("#savedVoices");
let voiceTabStop=null;
function focusableVoice(button){
  if(voiceTabStop===button)return;
  if(voiceTabStop)voiceTabStop.tabIndex=-1;
  voiceTabStop=button;
  if(button)button.tabIndex=0;
}
const voiceNavKeys=["ArrowUp","ArrowDown","Home","End"];
savedVoiceList.addEventListener("keydown",e=>{
  if(!voiceNavKeys.includes(e.key)||e.altKey||e.ctrlKey||e.metaKey)return;
  const buttons=[...savedVoiceList.children], index=buttons.indexOf(e.target);
  if(index<0)return;
  const next=e.key==="Home"?0:e.key==="End"?buttons.length-1
    :Math.max(0,Math.min(buttons.length-1,index+(e.key==="ArrowUp"?-1:1)));
  e.preventDefault();
  buttons[next].focus();
});
function applyVoiceFilter(selection=savedVoice){
  const query=normalizedName($("#voiceSearch").value).replaceAll(" ","");
  const slot=$("#bindSpeaker").value, list=$("#savedVoices");
  const profiles=shelfProfiles.filter(p=>[p.name,p.id,p.engine,p.fingerprint,p.approval,p.ready?"ready":"unavailable"].some(value=>normalizedName(String(value||"")).replaceAll(" ","").includes(query)));
  const priority=p=>p.id===bindings[slot]?.profile?0:slot==="tiger"&&recommendedTiger(p)?1:canAssign(p,slot)?2:3;
  profiles.sort((a,b)=>priority(a)-priority(b)||a.name.localeCompare(b.name)||a.id.localeCompare(b.id));
  savedVoice=profiles.some(v=>v.id===selection)?selection:"";
  const focused=list.contains(document.activeElement)?document.activeElement.dataset.voice:null;
  list.replaceChildren();
  for(const p of profiles){
    const note=p.id===bindings[slot]?.profile?"Current voice":slot==="tiger"&&recommendedTiger(p)?"Suggested for Tiger"
      :canAssign(p,slot)?(p.approval==="draft"?"Ready · listening approval needed":"Ready")
      :p.approval==="draft"?"Draft":p.ready?"Not assignable":"Unavailable";
    const b=node("button");b.type="button";b.dataset.voice=p.id;b.tabIndex=-1;
    b.setAttribute("aria-pressed",String(p.id===savedVoice));
    b.dataset.note=note;
    b.append(node("span",voiceLabel(p)),node("small",voiceRowNote(b)));
    b.addEventListener("focus",()=>focusableVoice(b));
    b.onclick=()=>{
      if(savedVoice===p.id)return;
      savedVoice=p.id;
      for(const other of list.children)other.setAttribute("aria-pressed",String(other===b));
      paintVoiceNotes();
      voiceStatus();
    };
    list.append(b);
  }
  const active=[...list.children].find(b=>b.dataset.voice===(focused||savedVoice))||list.firstElementChild;
  focusableVoice(active);
  if(focused)(active||$("#voiceSearch")).focus();
  $("#voiceKeys").hidden=profiles.length<2;
  const empty=shelfLoaded&&!shelfProfiles.length;
  $("#firstVoice").hidden=!empty;
  $("#voiceFilterCount").textContent=!shelfLoaded?"":empty
      ?"No saved voices yet. Design one to audition, or open DexDiffusion to find an existing voice."
      :profiles.length?profiles.length+" saved "+(profiles.length===1?"voice":"voices"):"No matching saved voices.";
  voiceStatus();
}
$("#bindSpeaker").onchange=()=>applyVoiceFilter();
$("#voiceSearch").oninput=()=>applyVoiceFilter();
$("#firstVoice").onclick=()=>{$("#designDetails").open=true;$("#designName").focus();};
async function refreshShelf(id,{recommend=false}={}){
  const check=++shelfCheck;
  const s=await shelf("library");if(check!==shelfCheck)return;
  bindings=s.bindings;
  shelfProfiles=s.profiles;shelfLoaded=true;
  const slot=$("#bindSpeaker").value;
  const suggestions=recommend&&slot==="tiger"?s.profiles.filter(recommendedTiger):[];
  const suggestion=suggestions.length===1?suggestions[0].id:"";
  applyVoiceFilter(id||bindings[slot]?.profile||suggestion);
}
async function checkAssignedVoice(speaker=selectedSpeaker){
  if(!shelfEnabled||!speaker||(testVoices&&speaker!=="tiger"))return;
  const check=++voiceCheck;
  voiceReadiness={[speaker]:{state:"checking"}};showVoiceReadiness();
  let status;
  try {
    status=await request("/api/live/voice-readiness",{speaker},AbortSignal.timeout(14000));
  } catch { status={state:"unavailable"}; }
  if(check===voiceCheck&&speaker===selectedSpeaker){
    voiceReadiness={[speaker]:status};showVoiceReadiness();
  }
}
window.addEventListener("vox:character",e=>checkAssignedVoice(e.detail));
window.addEventListener("vox:voice-unready",e=>{
  if(e.detail!==selectedSpeaker)return;
  ++voiceCheck;
  voiceReadiness={[e.detail]:{state:"unavailable"}};showVoiceReadiness();
});
function openShelf(speaker){
  tab(false);$("#sceneView").hidden=true;$("#shelfView").hidden=false;
  shelfReturn=speaker||"";
  if(speaker)$("#bindSpeaker").value=speaker;
  $("#voiceSearch").value="";
  $("#manualReview").checked=false;
  currentWorkspace("#shelfTab");
  focusWorkspace();
  savedVoice="";shelfProfiles=[];bindings={};applyVoiceFilter();
  $("#voiceFilterCount").textContent="Loading saved voices…";
  refreshShelf("",{recommend:!!speaker}).catch(e=>{$("#voiceFilterCount").textContent="Saved voices could not load. Refresh to retry.";err(e);});
}
$("#shelfTab").onclick=()=>openShelf();
$("#openVoiceShelf").onclick=()=>openShelf(selectedSpeaker);
$("#openBoundTalk").onclick=()=>{
  const slot=$("#bindSpeaker").value;
  if(!bindings[slot])return;
  chooseCharacter(slot);
  $("#talkTab").click();
  $("#talkTab").focus();
};
$("#talkTab").addEventListener("click",()=>{checkAssignedVoice();});
$("#shelfRefresh").onclick=()=>refreshShelf(savedVoice).catch(err);
const integrityPanel=$("#voiceIntegrity"), integrityCheck=$("#voiceIntegrityCheck");
const integrityStatus=$("#voiceIntegrityStatus"), integrityHistory=$("#voiceIntegrityHistory");
const integrityLabels={
  ready:"The assigned voice is ready.",
  stale:"The saved voice changed after approval. Listen and review it again before assigning.",
  unavailable:"The assigned voice could not be verified. Check DexDiffusion and try again.",
  unassigned:"This character has no assigned voice.",
  unreviewed:"This character’s voice needs listening approval."
};
let integrityEpoch=0;
function clearIntegrity(close=false){
  ++integrityEpoch;integrityStatus.textContent="";integrityHistory.replaceChildren();integrityCheck.disabled=false;
  if(close)integrityPanel.open=false;
}
async function loadIntegrity(check){
  clearIntegrity();
  const epoch=integrityEpoch,speaker=$("#bindSpeaker").value;
  if(!speaker)return;
  const current=()=>epoch===integrityEpoch&&integrityPanel.open&&!$("#shelfView").hidden&&speaker===$("#bindSpeaker").value;
  const name=cast.find(c=>c.id===speaker)?.name||"Selected character";
  if(check){integrityCheck.disabled=true;integrityStatus.textContent="Checking "+name+"…";}
  try{
    const data=await shelf(check?"integrity-check":"integrity-history",{speaker});
    if(!current())return;
    if(data.speaker!==speaker||!Array.isArray(data.history))throw Error("Voice check did not match this cast slot.");
    integrityStatus.textContent=name+" · "+(check?(integrityLabels[data.state]||"Voice status is unknown."):
      data.history.length?"Recorded changes (most recent first).":"No voice checks recorded.");
    for(const row of data.history){
      if(!integrityLabels[row.state])continue;
      const date=new Date(row.checked_at);
      if(!Number.isFinite(date.getTime()))continue;
      integrityHistory.append(node("li",date.toLocaleString()+" · "+integrityLabels[row.state]));
    }
  }catch(error){if(current())integrityStatus.textContent=error.message;}
  finally{if(current())integrityCheck.disabled=false;}
}
integrityPanel.addEventListener("toggle",()=>integrityPanel.open?loadIntegrity(false):clearIntegrity());
integrityCheck.onclick=()=>loadIntegrity(true);
$("#bindSpeaker").addEventListener("change",()=>{if(integrityPanel.open)loadIntegrity(false);});
window.addEventListener("vox:shelf-leave",()=>clearIntegrity(true));

$("#bindVoice").onsubmit=async e=>{
  e.preventDefault();
  const p=getVoice(), speaker=$("#bindSpeaker").value;
  if(assigningVoice)return;
  if(!canAssign(p,speaker)||!$("#manualReview").checked){
    $("#voiceReadiness").textContent="Choose an eligible voice, listen, then confirm before assigning.";return;
  }
  assigningVoice=true;
  const submit=$("#assignVoice");
  submit.disabled=true;
  $("#voiceReadiness").textContent="Assigning "+voiceLabel(p)+"…";
  let saved=false, feedback="";
  try{
    const result=await shelf(speaker==="tiger"?"tiger-bind":"bind",
      {speaker,profile_id:p.id,fingerprint:p.fingerprint,reviewed:true});
    if(result.id!==p.id||result.engine!==p.engine||result.fingerprint!==p.fingerprint)
      throw Error("The server did not confirm this exact voice. Refresh the shelf before retrying.");
    saved=true;
    const status=await request("/api/live/voice-readiness",{speaker},AbortSignal.timeout(14000));
    if(status.state!=="ready"||status.id!==p.id||status.engine!==p.engine||status.fingerprint!==p.fingerprint)
      throw Error("Assignment was saved, but Live Talk could not confirm this exact voice. Check the assigned voice before starting.");
    if(!$("#shelfView").hidden){
      const slot=$("#bindSpeaker").value;
      if(shelfReturn===speaker&&selectedSpeaker===speaker&&slot===speaker&&savedVoice===p.id){
        $("#talkTab").click();
      }else await refreshShelf(savedVoice);
    }
    feedback=voiceLabel(p)+" assigned to "+(cast.find(c=>c.id===speaker)?.name||"the cast")+". Live Talk confirmed this exact voice.";
    if($("#shelfView").hidden)notice(feedback);
  }catch(error){
    feedback=error.message+" Listening approval was cleared; tick it again before retrying.";
    if(saved&&!$("#shelfView").hidden){
      await refreshShelf(savedVoice).catch(()=>{
        feedback+=" Refresh saved voices to see the current assignment.";
      });
    }
  }finally{
    assigningVoice=false;
    voiceStatus();
    if(!$("#shelfView").hidden&&$("#bindSpeaker").value===speaker){
      const readiness=$("#voiceReadiness");readiness.textContent=feedback;
      // The disabled submit drops focus; keep the keyboard user at the outcome.
      if(document.activeElement===document.body||document.activeElement===submit){readiness.tabIndex=-1;readiness.focus();}
    }
  }
};
$("#design").onsubmit=async e=>{e.preventDefault();const b=e.submitter;b.disabled=true;try{
  const identity=Object.fromEntries(["accent","register","timbre","personality"].map(k=>[k,$("#"+k).value.trim()]).filter(([,v])=>v));
  const p=await shelf("design",{request_id:crypto.randomUUID(),name:$("#designName").value,identity});await refreshShelf(p.id);$("#designDetails").open=false;notice("Draft created in DexDiffusion. Audition it before approving.");
}catch(e){err(e);}finally{b.disabled=false;}};
async function roundStatus(){
  if(!activeRound)return;
  const receipt={...activeRound}, revision=resetAuditionPlayback();
  const r=await shelf("round",receipt);
  if(revision!==auditionRevision||$("#shelfView").hidden)return;
  notice("Audition status: "+r.status+'.');
  $("#candidates").replaceChildren(...r.clips.map((c,i)=>{
    const line=node("div");line.className="actions";
    const b=node("button","Play candidate "+(i+1));
    const approve=node("button","Approve candidate "+(i+1));approve.disabled=true;
    b.onclick=async()=>{const selected=resetAuditionPlayback();try{
      const x=await shelf("listen",{...receipt,artifact_id:c.id});
      if(selected!==auditionRevision||!b.isConnected)return;
      await play("/shelf-audio/"+x.id,b.textContent);
      if(selected!==auditionRevision||!b.isConnected)return;
      window.voxVoiceComparison?.(b.parentElement,"/shelf-audio/"+x.id);
      approve.disabled=false;
    }catch(e){if(selected===auditionRevision)err(e);}};
    approve.onclick=async()=>{if(!confirm("Approve only candidate "+(i+1)+" as the identity for this draft?"))return;
      approve.disabled=true;try{const p=await shelf("approve",{...receipt,candidate_id:c.candidate,request_id:crypto.randomUUID()});await refreshShelf(p.id);const heard=shelfProfiles.find(v=>v.id===p.id);if(heard){heardVoices.add(voiceKey(heard));updateListeningGate();paintVoiceNotes();}notice("Voice approved. Choose a cast slot and click Assign to cast.");}catch(e){err(e);approve.disabled=false;}
    };
    line.append(b,approve);return line;
  }));
}
$("#audition").onsubmit=async e=>{e.preventDefault();const p=getVoice();const b=e.submitter;window.dispatchEvent(new Event("vox:shelf-leave"));
const selected=auditionRevision;b.disabled=true;try{
  if(!p)throw Error("Choose a draft voice first.");
  const next=await shelf("audition",{request_id:crypto.randomUUID(),profile_id:p.id,text:$("#auditionText").value});
  if(selected!==auditionRevision||$("#shelfView").hidden)return;
  activeRound=next;$("#checkRound").hidden=false;await roundStatus();
}catch(e){if(selected===auditionRevision)err(e);}finally{b.disabled=false;}};
$("#checkRound").onclick=()=>roundStatus().catch(err);

const services=$("#serviceReadiness"), serviceResults=$("#serviceResults"), serviceLimits=$("#serviceLimits");
const componentNames={ollama:"Default conversation model",asr:"Speech recognition",voice_shelf:"Voice Shelf"};
const serviceLabels={available:"Available",configured:"Configured; not tested with audio",checking:"Checking…",
  not_configured:"Not configured",model_missing:"Configured model not found",runtime_missing:"Speech runtime not installed",
  no_verified_local_models:"Ollama answered, but no verified local models are available. Restore an existing model on the computer running Dex Vox, then use Refresh checks.",
  unavailable:"Not responding",
  model_incompatible:"Doesn’t support chat. Pick another installed model in Conversation model.",
  model_not_local:"Runs remotely. Pick an installed local model in Conversation model.",
  model_changed:"Changed during the check. Use Refresh checks."};
let statusRevision=0;
async function refreshServices(){
  const version=++statusRevision;
  const button=$("#serviceRefresh");button.disabled=true;
  serviceLimits.hidden=true;serviceLimits.textContent="";
  serviceResults.replaceChildren(node("dt","Local services"),node("dd","Checking…"));
  try {
    for(let i=0;i<4;i++){
      const r=await request("/api/readiness",undefined,AbortSignal.timeout(3500));
      if(version!==statusRevision||!services.open)return;
      if(!r.services||typeof r.services!=="object"||Array.isArray(r.services))throw Error("Invalid local service status.");
      const rows=[];
      for(const [name,label] of Object.entries(componentNames)){
        const service=r.services[name];
        rows.push(node("dt",label),node("dd",serviceLabels[service?.state]||"Unknown"));
      }
      serviceResults.replaceChildren(...rows);
      const capability=r.capabilities, input=capability?.speech_input;
      const englishOnly=capability?.schema===1&&Array.isArray(input?.languages)&&
        input.languages.length===1&&input.languages[0]==="en"&&input.automatic_language_detection===false;
      serviceLimits.hidden=!englishOnly;
      serviceLimits.textContent=englishOnly?"Speech recognition is English only. These checks don’t test the microphone or play audio.":"";
      if(!Object.values(r.services).some(x=>x?.state==="checking"))return;
      if(i<3)await wait(600);
    }
  } catch {
    if(version===statusRevision){
      serviceLimits.hidden=true;serviceLimits.textContent="";
      serviceResults.replaceChildren(node("dt","App connection"),node("dd","No response. Reopen Dex Vox or use Refresh checks."));
    }
  } finally {
    if(version===statusRevision)button.disabled=false;
  }
}
services.ontoggle=()=>{
  if(services.open)refreshServices();
  else {statusRevision++;$("#serviceRefresh").disabled=false;}
};
$("#serviceRefresh").onclick=refreshServices;
$("#checkVoiceConnection").onclick=()=>{
  if($("#talkView").hasAttribute("data-focus-mode"))$("#exitFocus").click();
  if(services.open)refreshServices();
  else services.open=true;
  services.querySelector("summary").focus();
};

// A command can navigate or open a visible control, not activate the microphone.
const commands=$("#commands"), commandSearch=$("#commandSearch");
let commandReturn=null, commandAction=null;
const entries=[
  {label:"Open Live Talk",action:()=>$("#talkTab").click()},
  {label:"Open Voice Shelf",enabled:()=>shelfEnabled,action:()=>openShelf(selectedSpeaker)},
  {label:"Open Recording Desk",action:()=>$("#sceneTab").click()},
  {label:"Open script import",action:()=>{
    $("#sceneTab").click();$("#scriptImport").open=true;$("#scriptSource").focus();
  }},
  ...[["Interrupt the character (Option+Shift+I)","liveInterrupt"],["End the conversation (Option+Shift+E)","liveEnd"],
    ["Mute or unmute the microphone (Option+Shift+M)","liveMute"],["Hold the conversation (Option+Shift+H)","liveHold"],
    ["Resume the conversation (Option+Shift+H)","liveResume"]].map(([label,id])=>({label,
    enabled:()=>{const b=$("#"+id);return !$("#talkView").hidden&&!b.hidden&&!b.disabled;},action:()=>$("#"+id).click()})),
  {label:"End text chat",enabled:()=>{const b=document.getElementById("liveEndText");return !!b&&!$("#talkView").hidden&&b.checkVisibility();},action:()=>$("#liveEndText").click()},
  {label:"Start conversation",enabled:()=>{const b=$("#liveStart");return !$("#talkView").hidden&&!b.hidden&&!b.disabled&&b.checkVisibility();},action:()=>$("#liveStart").click()},
  {label:"Focus conversation controls",enabled:()=>!$("#talkView").hidden,action:()=>{
    $("#voiceTransport").querySelector("button:not([hidden]):not(:disabled)")?.focus();
  }},
  {label:"Add a line to the current scene",enabled:()=>!!current?.id,action:()=>{
    if($("#sceneView").hidden)$("#sceneTab").click();
    setLineEntry(true);
  }},
  {label:"Toggle Migraine Mode",action:()=>{const q=$("#quietDisplay");q.checked=!q.checked;q.dispatchEvent(new Event("change"));}}
];
function paintCommands(){
  // List only what can run now (e.g. call controls appear during a call), as command palettes conventionally do.
  const commandsFound=entries.filter(c=>(!c.enabled||c.enabled())&&c.label.toLowerCase().includes(commandSearch.value.trim().toLowerCase()));
  $("#commandOptions").replaceChildren(...commandsFound.map(c=>{
    const b=node("button",c.label);b.type="button";
    b.onclick=()=>{commandAction=c.action;commands.close();};return b;
  }));
  if(!commandsFound.length)$("#commandOptions").append(node("p","No matching commands available right now."));
}
function showCommands(){
  if(commands.open)return;
  commandReturn=document.activeElement;commandSearch.value="";paintCommands();
  commands.showModal();commandSearch.focus();
}
$("#commandMenu").onclick=showCommands;
$("#closeCommands").onclick=()=>commands.close();
commandSearch.oninput=paintCommands;
commandSearch.onkeydown=e=>{
  if(e.key==="ArrowDown"){e.preventDefault();$("#commandOptions button:not(:disabled)")?.focus();}
  else if(e.key==="Enter"&&!e.isComposing){e.preventDefault();$("#commandOptions button:not(:disabled)")?.click();}
};
commands.addEventListener("close",()=>{
  if(commands.open)return;
  const previous=commandReturn,next=commandAction,focused=document.activeElement;
  commandReturn=null;commandAction=null;
  // Browsers usually return focus when closing a native dialog. Its queued
  // close event must not move focus again after the user has tabbed onward.
  if(previous?.isConnected&&(!focused||focused===document.body||focused===document.documentElement||commands.contains(focused))){
    previous.focus({preventScroll:true});
  }
  next?.();
});
window.addEventListener("keydown",e=>{
  if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==="k"&&!e.altKey&&!e.repeat){
    e.preventDefault();showCommands();
  }
});

let scriptPreview=null, scriptVersion=0, scriptCreating=false;
const scriptSource=$("#scriptSource"), scriptCommit=$("#createScript"), scriptMessage=$("#scriptMessage");
scriptSource.oninput=()=>{
  scriptVersion++;scriptPreview=null;scriptCommit.disabled=true;
  $("#scriptPreview").replaceChildren();scriptMessage.textContent="";
};
$("#previewScript").onclick=async()=>{
  const rev=++scriptVersion;scriptPreview=null;scriptCommit.disabled=true;
  $("#scriptPreview").replaceChildren();scriptMessage.textContent="Checking script…";
  try{
    let script;
    try{script=JSON.parse(scriptSource.value);}catch{throw Error("Invalid JSON. Check the brackets and quotation marks.");}
    const result=await request("/api/script/preview",{script},AbortSignal.timeout(8000));
    if(rev!==scriptVersion)return;
    scriptPreview={...result,operation:crypto.randomUUID()};
    for(const line of result.script.lines){
      const label=cast.find(c=>c.id===line.speaker)?.name||line.speaker;
      $("#scriptPreview").append(node("li",label+" · "+line.text+" ("+line.gap_ms+" ms pause)"));
    }
    scriptMessage.textContent=result.script.title+": "+result.script.lines.length+(result.script.lines.length===1?" line.":" lines.")+" No scene created yet.";
    scriptCommit.disabled=false;
  }catch(error){if(rev===scriptVersion)scriptMessage.textContent=error.message;}
};
scriptCommit.onclick=async()=>{
  const draft=scriptPreview;if(!draft||scriptCreating)return;
  scriptCreating=true;scriptCommit.disabled=true;scriptSource.readOnly=true;
  $("#previewScript").disabled=true;
  try{
    const r=await request("/api/script/create",{script:draft.script,digest:draft.digest,operation:draft.operation},AbortSignal.timeout(10000));
    await loadScenes(r.id);scriptSource.value="";scriptSource.oninput();
    scriptMessage.textContent="Scene imported. No audio was rendered.";
  }catch(error){
    scriptMessage.textContent=error.message+" Retry Create scene to check the same import.";
  }finally{
    scriptCreating=false;scriptSource.readOnly=false;$("#previewScript").disabled=false;scriptCommit.disabled=!scriptPreview;
  }
};

// A production is an ordered reference list; editing it never edits a scene.
(()=>{
  const panel=node("details");panel.id="productionGroups";panel.className="secondary";
  panel.append(node("summary","Productions"),node("p","Group existing scenes and set their chapter order. Scenes and recordings stay unchanged."));
  const actions=node("div");actions.className="bar";
  const makeField=(title,tag,id)=>{
    const label=node("label",title+" "),f=node(tag);f.id=id;label.append(f);actions.append(label);return f;
  };
  const selected=makeField("Production","select","productionChoice");
  const name=makeField("Production name","input","productionName");name.maxLength=90;name.autocomplete="off";
  const scene=makeField("Scene to add","select","productionSceneChoice");
  const btn=(text,fn,parent=actions)=>{
    const b=node("button",text);b.type="button";b.onclick=fn;parent.append(b);return b;
  };
  const list=node("ol");list.id="productionScenes";
  const info=node("p");info.id="productionStatus";info.setAttribute("role","status");
  let productions=[], scenes=[], order=[], group=null, saving=false, seen=false, epoch=0;
  const add=btn("Add scene",()=>{
    if(!scene.value||order.includes(scene.value)||order.length>=24)return;
    order.push(scene.value);paint();info.textContent="Scene added to this draft. Save to keep the order.";
  });
  panel.append(actions,list);
  const final=node("div");final.className="bar";panel.append(final,info);
  const save=btn("Save production",()=>send(false),final);
  const remove=btn("Delete production",()=>{
    if(group&&confirm("Delete this production? Its scenes and recordings will stay."))send(true);
  },final);
  const reload=btn("Reload productions",()=>{
    if(changed()&&!confirm("Discard the unsaved name and scene order?"))return;
    load(group?.id);
  },final);
  $("#scriptImport").before(panel);
  function differs(a,b){return a.length!==b.length||a.some((v,i)=>v!==b[i]);}
  function changed(){
    return (group?.name??"")!==name.value.trim()||differs((group?.scenes??[]).map(s=>s.id),order);
  }
  function paint(){
    selected.disabled=saving||!seen;name.disabled=saving||!seen;reload.disabled=saving;
    save.disabled=saving||!seen||!name.value.trim()||!changed();
    remove.disabled=saving||!group;
    window.voxSelect.sync(scene,[["","Choose an existing scene"],
      ...scenes.filter(row=>!order.includes(row.id)).map(row=>[row.id,row.title])]);
    scene.disabled=saving||order.length>=24||scene.options.length===1;
    add.disabled=scene.disabled||!scene.value;
    const known=new Map([...(group?.scenes??[]),...scenes].map(row=>[row.id,row]));
    list.replaceChildren();
    order.forEach((id,i)=>{
      const row=known.get(id),title=row?.title??"Unavailable scene";
      const item=node("li"),text=node("span",title+" · "+(row?.state==="ready"?"Ready":row?.state==="incomplete"?"Incomplete":"Unavailable"));
      item.append(text);const lineActions=node("div");lineActions.className="actions";item.append(lineActions);
      function move(direction){
        const j=i+direction;if(j<0||j>=order.length)return;
        [order[i],order[j]]=[order[j],order[i]];
        paint();list.children[j]?.querySelector("button:not(:disabled)")?.focus();
        info.textContent="Order changed. Save production to keep it.";
      }
      const open=btn("Open scene",async()=>{
        try{await loadScenes(id);const heading=$("#sceneName");heading.tabIndex=-1;heading.focus();}
        catch(e){info.textContent=e.message;}
      },lineActions);
      open.disabled=saving||row?.state==="missing"||!row;
      const up=btn("Move up",()=>move(-1),lineActions),down=btn("Move down",()=>move(1),lineActions);
      up.disabled=saving||i===0;down.disabled=saving||i===order.length-1;
      up.setAttribute("aria-label","Move "+title+" up");down.setAttribute("aria-label","Move "+title+" down");
      const cut=btn("Remove from production",()=>{
        order.splice(i,1);paint();add.focus();info.textContent="Removed from the draft. The original scene remains.";
      },lineActions);cut.disabled=saving;
      list.append(item);
    });
  }
  function choose(id){
    group=productions.find(p=>p.id===id)??null;
    selected.value=group?.id??"";name.value=group?.name??"";order=(group?.scenes??[]).map(s=>s.id);
    paint();
  }
  async function load(id){
    const version=++epoch;
    try{
      const r=await request("/api/productions/list",{},AbortSignal.timeout(8000));if(version!==epoch)return;
      seen=true;productions=r.productions;scenes=r.scenes;selected.replaceChildren();option(selected,"","New production");
      for(const p of productions)option(selected,p.id,p.name);
      choose(id);info.textContent="";
    }catch(e){if(version===epoch)info.textContent=e.message;}
  }
  async function send(deleting){
    if(saving||!seen)return;
    saving=true;paint();
    const body={name:name.value,scene_ids:order.slice(),production_id:group?.id,revision:group?.revision};
    const action=deleting?"delete":group?"update":"create";
    try{
      const r=await request("/api/productions/"+action,body,AbortSignal.timeout(8000));
      await load(deleting?"":r.id);
      info.textContent=deleting?"Production removed. Original scenes are unchanged.":"Production saved.";
    }catch(e){info.textContent=e.message;}
    finally{saving=false;paint();}
  }
  selected.onchange=()=>{
    if(changed()&&!confirm("Discard the unsaved name and scene order?")){selected.value=group?.id??"";return;}
    choose(selected.value);
  };
  name.oninput=scene.onchange=paint;
  panel.addEventListener("toggle",()=>{if(panel.open&&!seen)load();});
  paint();
})();
