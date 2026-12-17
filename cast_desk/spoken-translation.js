"use strict";
(()=>{
  const $=id=>document.getElementById("spoken"+id);
  const dialog=document.getElementById("spokenTranslation"), view=document.getElementById("talkView");
  const open=$("Open"), returnNote=$("ReturnNote"), close=$("Close"), setup=$("Setup"), status=$("Status"),
    direction=$("Direction"), speaker=$("Speaker"), approval=$("Approval"), prepare=$("Prepare"),
    record=$("Record"), stop=$("Stop"), asr=$("Asr"), source=$("Source"), target=$("Target"),
    translate=$("Translate"), render=$("Render"), play=$("Play"), reset=$("Reset");
  let playback=$("Playback"), pendingPreviewSink=null;
  const micDevice=document.getElementById("liveMicDevice"), outputDevice=document.getElementById("liveOutputDevice");
  const call={panel:$("CallPilot"),bus:$("CallBus"),approval:$("CallApproval"),send:$("CallSend"),
    stop:$("CallStop"),status:$("CallStatus"),template:$("CallPlayback")};
  const hasPilot=Object.values(call).every(Boolean), sendRoute=window.DexVoxTranslationSendRoute;
  const receive={panel:$("ReceivePilot"),enabled:$("ReceiveEnabled"),bus:$("ReceiveBus"),
    approval:$("ReceiveApproval"),arm:$("ReceiveArm"),status:$("ReceiveStatus")};
  const hasReceive=Object.values(receive).every(Boolean)&&typeof sendRoute?.isBlackHoleInput==="function"&&
    typeof sendRoute?.planReceive==="function"&&typeof sendRoute?.matchesReceive==="function"&&
    typeof navigator.mediaDevices?.enumerateDevices==="function"&&typeof playback?.setSinkId==="function";
  const receiveLost="Call input or headphones are no longer verified. Nothing else will be captured or played. Arm a new turn.";
  let receivePlan=null, receiveScan=0, receiveBusy=false;
  let sendRun=null, sendApproval=null, routeEpoch=0, busScan=0, privatePreview=null;
  const virtualName=label=>typeof label==="string"&&/blackhole|soundflower|loopback|virtual|aggregate|multi[- ]output/i.test(label);
  const captureSeconds=8, maxSamples=captureSeconds*16000;
  const selectionChanged="Audio device selection changed. Nothing else will be sent. Close this panel to choose your devices in Live Talk.";
  const expired="Spoken translation setup expired. Check setup again before recording.";
  const unresolved="Audio routing needs review. Close this panel and confirm your devices in Live Talk Audio settings first.";
  const routeReviewPending=()=>window.voxLive?.audioSelectionReviewPending?.()===true;
  const clock=()=>[performance.now(),Date.now()];
  function remaining(t){
    // Server resets its idle lease when prepare completes; start our clock when the request
    // starts so late transport or host setup cannot extend the hard server deadline.
    const [mono,wall]=clock();
    return t.lease-Math.max(mono-t.started[0],wall-t.started[1],0);
  }
  function sameDevices(t){
    return t.receive?t.outputId===outputDevice.value&&receive.enabled.checked&&receive.approval.checked&&
      receive.bus.value===t.inputId&&direction.value==="es-en":
      t.inputId===micDevice.value&&t.outputId===outputDevice.value;
  }
  function captureReady(t,minTime=0){
    if(!t||!valid(t))return false;
    if(routeReviewPending()){abandon(unresolved);return false;}
    if(!sameDevices(t)){abandon(t.receive?receiveLost:selectionChanged);return false;}
    if(!(remaining(t)>minTime)){abandon(expired);return false;}
    return true;
  }
  function stopTracks(stream){stream?.getTracks().forEach(track=>track.stop());}
  function chosenLabel(select){return select.selectedOptions[0]?.textContent||"System default";}
  let turn=null, lookup=null, pendingPermission=false, phase="setup", objectURL=null;
  let approvedChoice=null;
  const supportedDirection=value=>["en-es","es-en"].includes(value);
  function hasCurrentApproval(){
    return approval.checked&&approvedChoice?.direction===direction.value&&
      approvedChoice?.speaker===speaker.value;
  }
  function clearApproval(){
    approvedChoice=null;
    approval.checked=false;
  }
  const busyElsewhere=()=>{
    const live=window.voxLive;
    return live?.hasConversation?.()||live?.isCalibrating?.()||live?.isLegacyMicBusy?.()||live?.isRoundtableBusy?.()||
      !document.getElementById("player").paused;
  };
  const canRecord=()=>!!(navigator.mediaDevices?.getUserMedia&&window.AudioContext&&window.AudioWorkletNode);
  const valid=(t)=>turn===t&&dialog.open&&!view.hidden&&!view.hasAttribute("data-focus-mode")&&
    !(t?.receive&&document.hidden);
  const options=body=>({method:"POST",headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},body:JSON.stringify(body)});
  function release(t){
    if(!t)return;
    clearTimeout(t.cutoff);
    stopTracks(t.stream);
    if(t.node){t.node.port.onmessage=null;t.node.disconnect();}
    t.input?.disconnect();
    if(t.context&&t.context.state!=="closed")t.context.close().catch(()=>{});
    t.context=t.stream=t.node=t.input=null;
  }
  function stopPreview(){
    privatePreview=null;
    playback.pause();
    playback.removeAttribute("src");
    playback.load();
    if(pendingPreviewSink===playback){
      // A browser cannot cancel a pending setSinkId. Retire its empty element
      // so that a late native bind cannot reroute a new turn's attached WAV.
      const old=playback;
      playback=old.cloneNode(false);
      old.replaceWith(playback);
      pendingPreviewSink=null;
      attachPreviewEvents(playback);
    }
    play.textContent="Play translation";
  }
  function clearSendApproval(){
    sendApproval=null;
    if(hasPilot)call.approval.checked=false;
  }
  function stopSend(message=""){
    const old=sendRun;
    sendRun=null;
    clearSendApproval();
    if(old){
      // Retire the dedicated element in its current sink. Never set it to the
      // system default, even when a pending setSinkId call later finishes.
      old.media.pause();
      old.media.removeAttribute("src");
      old.media.load();
      old.media.remove();
    }
    if(hasPilot)call.status.textContent=message;
  }
  function clearAudio(){
    stopSend();
    stopPreview();
    if(objectURL){URL.revokeObjectURL(objectURL);objectURL=null;}
  }
  function renderedMatches(t){
    return valid(t)&&phase==="playable"&&objectURL&&t.renderedText===target.value.trim();
  }
  function pilotEligible(t){
    return Boolean(hasPilot&&sendRoute&&t&&!t.receive&&t.from==="en"&&t.to==="es"&&renderedMatches(t));
  }
  function readyForCall(t){
    return Boolean(pilotEligible(t)&&!routeReviewPending()&&sameDevices(t)&&t.inputId&&t.outputId&&t.previewed===routeEpoch&&
      !sendRun&&!t.routing&&playback.paused&&!t.callConsumed&&call.bus.value);
  }
  function paintCall(){
    if(!hasPilot)return;
    const t=turn, shown=pilotEligible(t);
    call.panel.hidden=!shown;
    const active=Boolean(sendRun);
    call.bus.disabled=active||Boolean(t?.callConsumed);
    call.approval.disabled=!readyForCall(t);
    call.send.disabled=!readyForCall(t)||!call.approval.checked||sendApproval?.turn!==t||
      sendApproval?.url!==objectURL||sendApproval?.sendId!==call.bus.value||sendApproval?.epoch!==routeEpoch;
    call.stop.hidden=!active;
  }
  function clearCallOptions(){
    busScan++;
    if(!hasPilot)return;
    call.bus.replaceChildren(new Option("Choose BlackHole 2ch",""));
  }
  function isBlackHoleOutput(device){
    return sendRoute?.isBlackHoleOutput?.(device)??(
      device?.kind==="audiooutput"&&typeof device.deviceId==="string"&&!!device.deviceId&&
      !["default","communications"].includes(device.deviceId)&&/^BlackHole 2ch$/i.test(device.label||""));
  }
  async function listCallBuses(t){
    if(!pilotEligible(t))return;
    const requested=++busScan;
    try{
      const devices=await navigator.mediaDevices.enumerateDevices();
      if(requested!==busScan||!pilotEligible(t))return;
      const last=call.bus.value;
      call.bus.replaceChildren(new Option("Choose BlackHole 2ch",""));
      for(const device of devices.filter(isBlackHoleOutput))call.bus.add(new Option(device.label,device.deviceId));
      if([...call.bus.options].some(option=>option.value===last))call.bus.value=last;
      if(!call.bus.value)clearSendApproval();
      if(!t.callConsumed&&!sendRun&&!call.status.textContent)
        call.status.textContent=call.bus.options.length<2?"BlackHole 2ch is not exposed by this browser. Private preview still works.":
          !t.inputId||!t.outputId?"Select a physical microphone and a separate physical monitor in Live Talk first.":
          "Listen to the whole phrase privately before sending it to your call.";
    }catch{
      if(requested===busScan&&pilotEligible(t))call.status.textContent="Couldn’t verify the call output. Nothing was sent.";
    }finally{if(requested===busScan)paintCall();}
  }
  function previewAllowed(devices,id){
    if(sendRoute?.privateOutputAllowed)return sendRoute.privateOutputAllowed(devices,id);
    // Older markup can lack the pilot helper. Never preview a known virtual
    // sink there either; default is acceptable only without an exposed bus.
    const outputs=devices.filter(d=>d.kind==="audiooutput");
    const chosen=outputs.find(d=>d.deviceId===(id||"default"));
    const virtual=outputs.filter(d=>virtualName(d.label)||virtualName(d.deviceId));
    if(chosen&&(virtualName(chosen.label)||virtualName(chosen.deviceId)||
      (chosen.groupId&&virtual.some(d=>d.groupId===chosen.groupId))))return false;
    return Boolean(id||!virtual.length);
  }
  function resetReceive(message="",disable=false){
    if(!hasReceive)return;
    receiveScan++;
    receiveBusy=false;
    receivePlan=null;
    receive.approval.checked=false;
    if(disable){
      receive.enabled.checked=false;
      receive.bus.replaceChildren(new Option("Choose BlackHole 2ch input",""));
    }
    receive.status.textContent=message;
  }
  function wantsReceive(){return hasReceive&&receive.enabled.checked;}
  function receiveSelected(){
    return wantsReceive()&&direction.value==="es-en"&&receive.approval.checked&&
      !!receive.bus.value&&!!outputDevice.value;
  }
  function receiveArmed(){
    return receiveSelected()&&receivePlan?.receive.deviceId===receive.bus.value&&
      receivePlan?.monitor.deviceId===outputDevice.value;
  }
  function paintReceive(){
    if(!hasReceive)return;
    receive.panel.hidden=direction.value!=="es-en";
    const checking=phase!=="setup";
    receive.enabled.disabled=checking;
    receive.bus.disabled=receive.approval.disabled=checking||!wantsReceive();
    receive.arm.disabled=checking||receiveBusy||!receiveSelected()||!!receivePlan;
  }
  async function listReceiveInputs(){
    if(!wantsReceive()||direction.value!=="es-en")return;
    const scan=++receiveScan;
    try{
      const devices=await navigator.mediaDevices.enumerateDevices();
      if(scan!==receiveScan||!dialog.open||!wantsReceive()||phase!=="setup")return;
      receive.bus.replaceChildren(new Option("Choose BlackHole 2ch input",""));
      for(const device of devices.filter(sendRoute.isBlackHoleInput))
        receive.bus.add(new Option(device.label,device.deviceId));
      receive.status.textContent=receive.bus.options.length<2?
        "No named BlackHole 2ch input is available. Nothing will be captured.":
        "Choose BlackHole 2ch input and confirm participant consent, then arm one Spanish phrase.";
    }catch{
      if(scan===receiveScan&&dialog.open)receive.status.textContent="Could not verify the input. No alternate input will be used.";
    }finally{if(scan===receiveScan)paint();}
  }
  async function confirmReceive(t){
    if(!t.receive)return captureReady(t);
    const devices=await navigator.mediaDevices.enumerateDevices();
    if(!captureReady(t))return false;
    if(!sendRoute.matchesReceive(t.receive,devices)){
      abandon(receiveLost);
      return false;
    }
    return true;
  }
  function abandon(message=""){
    const old=turn;
    turn=null;
    if(old){
      clearTimeout(old.leaseTimer);
      release(old);
      old.samples=null;
      old.network.abort();
      if(old.hostRequested)fetch("/api/spoken-translation/cancel",{...options({request_id:old.id}),keepalive:true}).catch(()=>{});
    }
    clearAudio();clearCallOptions();source.value="";target.value="";
    source.removeAttribute("lang");target.removeAttribute("lang");
    clearApproval();
    // A receive lease covers one attempted phrase. Clear consent on all exit
    // paths, including any stale async completion, without switching to a mic.
    resetReceive("",!dialog.open);
    if(wantsReceive())void listReceiveInputs();
    phase="setup";status.textContent=message;paint();
  }
  function paint(){
    setup.hidden=phase!=="setup"&&phase!=="preparing";
    const checking=phase==="preparing";
    direction.disabled=speaker.disabled=approval.disabled=checking;
    prepare.disabled=checking||!!lookup||pendingPermission||!hasCurrentApproval()||
      !canRecord()||typeof crypto.randomUUID!=="function"||(wantsReceive()&&!receiveArmed());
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
    play.disabled=turn?.routing===true||Boolean(sendRun);
    reset.hidden=phase==="setup";
    paintCall();paintReceive();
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
    if(returnNote)returnNote.textContent="";
    dialog.showModal();
    resetReceive("",true);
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
        busyElsewhere()?"End the current conversation, text chat, or recording before starting a translation turn.":
        "Choose the direction and approved output voice. Uses the microphone and playback device selected in Live Talk.";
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
    resetReceive("",true);
    if(dialog.open)dialog.close();
  }
  open.addEventListener("click",openPanel);
  close.addEventListener("click",leave);
  dialog.addEventListener("cancel",event=>{event.preventDefault();leave();});
  dialog.addEventListener("close",()=>{if(!dialog.open&&(turn||lookup))leave();});
  window.addEventListener("vox:away",leave);
  window.addEventListener("vox:character",leave);
  // Closing through a normal button/Escape runs leave synchronously. Also
  // retire any old output on native programmatic close before the queued
  // close event, including when a disclosure reopens in the same turn.
  const scope=new MutationObserver(records=>{
    if(records.some(row=>row.target===dialog&&row.oldValue!==null)||
       (dialog.open&&(view.hidden||view.hasAttribute("data-focus-mode"))))leave();
  });
  scope.observe(dialog,{attributes:true,attributeFilter:["open"],attributeOldValue:true});
  scope.observe(view,{attributes:true,attributeFilter:["hidden","data-focus-mode"]});
  function invalidateOutput(){
    routeEpoch++;
    const t=turn;
    if(t&&routeReviewPending()){abandon(unresolved);return;}
    if(sendRun)stopSend("Audio routing changed. Sending stopped; nothing will replay automatically.");
    else clearSendApproval();
    if(privatePreview||!playback.paused)stopPreview();
    if(t){t.previewed=null;void listCallBuses(t);}
    paint();
  }
  function routeChanged(){
    if(turn?.receive&&dialog.open)abandon(receiveLost);
    else if(!turn&&dialog.open&&wantsReceive()){
      resetReceive("Audio routing changed. Confirm consent and arm again.");
      void listReceiveInputs();paint();
    }
    else if(turn&&dialog.open&&routeReviewPending())abandon(unresolved);
    else if(turn&&dialog.open&&!sameDevices(turn))abandon(selectionChanged);
    else if(turn&&dialog.open)invalidateOutput();
  }
  for(const selector of [micDevice,outputDevice])selector.addEventListener("change",routeChanged);
  window.addEventListener("vox:audio-routing",routeChanged);
  navigator.mediaDevices?.addEventListener("devicechange",()=>{
    if(turn?.receive||(!turn&&wantsReceive()))routeChanged();
    else if(turn&&dialog.open){
      // The Live Talk selector refresh is asynchronous. Until it finishes,
      // an unchanged selector is not proof that the capture route survived.
      if(phase==="opening"||phase==="recording"){
        abandon(phase==="opening"?
          "Audio devices changed during recording setup. Check your devices and start a new turn. Nothing was sent.":
          "Audio devices changed during recording. The recording was discarded. Check your devices and start a new turn.");
        return;
      }
      invalidateOutput();
    }
  });
  window.addEventListener("pagehide",leave);
  document.addEventListener("visibilitychange",()=>{
    if(!document.hidden||!dialog.open)return;
    const hadTurn=Boolean(turn);
    leave();
    if(returnNote) returnNote.textContent=(hadTurn?
      "Translation stopped when this tab was hidden. The local phrase was cleared.":
      "Translation setup closed when this tab was hidden.")+
      " Open it again in a separate visible window beside your call.";
  });
  for(const selector of [direction,speaker])for(const event of ["input","change"]){
    selector.addEventListener(event,()=>{
      if(!hasCurrentApproval())clearApproval();
      if(selector===direction&&wantsReceive()&&direction.value!=="es-en"){
        if(turn?.receive)abandon(receiveLost);
        resetReceive("",true);
      }
      paint();
    });
  }
  approval.addEventListener("input",()=>{
    if(approval.checked&&supportedDirection(direction.value)&&speaker.value){
      approvedChoice={direction:direction.value,speaker:speaker.value};
    }else clearApproval();
    paint();
  });
  if(hasReceive){
    receive.enabled.addEventListener("change",()=>{
      if(turn?.receive)abandon(receiveLost);
      resetReceive("",!receive.enabled.checked);
      if(wantsReceive())void listReceiveInputs();
      paint();
    });
    for(const control of [receive.bus,receive.approval])control.addEventListener("change",()=>{
      if(turn?.receive){abandon(receiveLost);return;}
      receiveScan++;receiveBusy=false;receivePlan=null;
      receive.status.textContent="";
      paint();
    });
    receive.arm.addEventListener("click",async()=>{
      if(phase!=="setup"||receive.arm.disabled||!receiveSelected()||document.hidden)return;
      if(routeReviewPending()){receive.status.textContent=unresolved;return;}
      const snapshot={receiveId:receive.bus.value,monitorId:outputDevice.value}, scan=++receiveScan;
      receiveBusy=true;paint();
      const current=()=>scan===receiveScan&&dialog.open&&!document.hidden&&phase==="setup"&&receiveSelected()&&
        !routeReviewPending()&&snapshot.receiveId===receive.bus.value&&snapshot.monitorId===outputDevice.value;
      try{
        const devices=await navigator.mediaDevices.enumerateDevices();
        if(!current())return;
        receivePlan=sendRoute.planReceive(devices,snapshot);
        receive.status.textContent="Armed for one Spanish phrase. Check setup, then choose Record. Nothing is listening yet.";
      }catch{
        if(current())receive.status.textContent="Choose exact BlackHole 2ch input and named physical headphones in Live Talk. No alternate route will be used.";
      }finally{if(scan===receiveScan){receiveBusy=false;paint();}}
    });
  }
  for(const input of [source,target])input.addEventListener("input",()=>{
    if(turn&&phase==="playable"){
      stopSend("The phrase changed. No more audio will play. Render a new reviewed phrase.");
      stopPreview();turn.previewed=null;
    }
    paint();
  });
  reset.addEventListener("click",()=>{abandon("Turn cleared. The microphone is off.");direction.focus();});
  prepare.addEventListener("click",async()=>{
    if(phase!=="setup"||prepare.disabled)return;
    if(!hasCurrentApproval()){clearApproval();paint();return;}
    if(routeReviewPending()){status.textContent=unresolved;return;}
    if(busyElsewhere()){status.textContent="End the current conversation, text chat, or recording first.";return;}
    const {direction:choice,speaker:speakerId}=approvedChoice;
    const [from,to]=choice.split("-");
    const armed=wantsReceive()?receivePlan:null;
    if(wantsReceive()&&(!receiveArmed()||from!=="es"||to!=="en"))return;
    const t={id:crypto.randomUUID(),from,to,network:new AbortController(),receive:armed,
      inputId:armed?.receive.deviceId??micDevice.value,outputId:outputDevice.value,started:clock()};
    receivePlan=null;
    turn=t;show("preparing","Checking the configured host and exact approved voice. The microphone is off.");
    try{
      if(t.receive){
        const devices=await navigator.mediaDevices.enumerateDevices();
        if(!valid(t))return;
        if(routeReviewPending()||!sameDevices(t)||!sendRoute.matchesReceive(t.receive,devices)){
          abandon(receiveLost);return;
        }
      }
      t.hostRequested=true;
      const result=await request(t,"prepare",{source:from,target:to,speaker:speakerId,acknowledged:true},12000);
      if(!valid(t))return;
      if(result.request_id!==t.id||result.source!==from||result.target!==to||typeof result.voice!=="string"||
         result.max_seconds!==captureSeconds)throw Error("The host did not confirm the requested turn.");
      if(!Number.isInteger(result.capture_lease_ms)||result.capture_lease_ms<captureSeconds*1000||
         result.capture_lease_ms>300000)
        throw Error("The paired host could not confirm the recording window. Update both Dex Vox versions before recording.");
      t.lease=result.capture_lease_ms;
      if(!captureReady(t,captureSeconds*1000))return;
      t.leaseTimer=setTimeout(()=>{if(valid(t))abandon(expired);},remaining(t));
      if(t.receive&&(!(await confirmReceive(t))||!captureReady(t,captureSeconds*1000)))return;
      show("ready","Approved output voice: "+result.voice+(t.receive?". Call input: "+t.receive.receive.label:
        ". Microphone: "+chosenLabel(micDevice))+
        ". Playback: "+(t.receive?t.receive.monitor.label:chosenLabel(outputDevice))+". Record one phrase of up to 8 seconds.");
      record.focus();
    }catch(error){fail(t,error);}
  });
  function finishRecording(t){
    if(phase!=="recording"||!captureReady(t))return;
    release(t);
    if(t.count<4160){abandon(t.receive?"The call capture was too short. Nothing was sent; arm a new phrase.":
      "That recording was too short. Speak a short phrase and try again.");return;}
    show("recorded",(t.receive?"Call input off.":"Microphone off.")+
      " Choose Transcribe to send this turn to your paired Dex Vox host.");
    asr.focus();
  }
  stop.addEventListener("click",()=>finishRecording(turn));
  record.addEventListener("click",async()=>{
    const t=turn;
    if(!t||phase!=="ready"||pendingPermission||!captureReady(t,captureSeconds*1000))return;
    if(busyElsewhere()){abandon("End the current conversation, text chat, or recording before trying again.");return;}
    show("opening",t.receive?"Checking the selected call input. Not recording yet…":
      "Waiting for permission to open the microphone…");
    try{
      if(t.inputId&&navigator.mediaDevices.getSupportedConstraints?.().deviceId!==true)
        throw Error(t.receive?receiveLost:
          "This browser cannot select that microphone. Choose System default in Live Talk only if that is the input you want.");
      const context=new AudioContext();
      t.context=context;
      await context.resume();
      if(!captureReady(t,captureSeconds*1000))return;
      if(context.sampleRate<16000)throw Error("This microphone sample rate is unavailable.");
      await context.audioWorklet.addModule("/capture.js");
      if(!captureReady(t,captureSeconds*1000))return;
      if(busyElsewhere()){abandon("End the other microphone activity first.");return;}
      if(t.receive&&(!(await confirmReceive(t))||!captureReady(t,captureSeconds*1000)))return;
      const audio={channelCount:1,echoCancellation:!t.receive,noiseSuppression:!t.receive};
      if(t.receive)audio.autoGainControl=false;
      if(t.inputId)audio.deviceId={exact:t.inputId};
      let stream;
      pendingPermission=true;
      try{stream=await navigator.mediaDevices.getUserMedia({audio});}
      catch(error){
        if(t.inputId&&["NotFoundError","OverconstrainedError","NotReadableError"].includes(error.name))
          throw Error(t.receive?receiveLost:
            "The selected microphone is unavailable. Reconnect it or choose another in Live Talk. Nothing was sent.");
        throw error;
      }finally{pendingPermission=false;paint();}
      if(!captureReady(t,captureSeconds*1000)){stopTracks(stream);return;}
      t.stream=stream;
      if(t.receive&&(!(await confirmReceive(t))||!captureReady(t,captureSeconds*1000)))return;
      if(busyElsewhere()){abandon("Another session started. The microphone is off; start a new turn.");return;}
      const track=stream.getAudioTracks()[0];
      if(!track||track.readyState!=="live")throw Error("No live microphone is available.");
      if(t.inputId&&track.getSettings().deviceId!==t.inputId)
        throw Error(t.receive?receiveLost:
          "The browser did not confirm the selected microphone. Choose a device in Live Talk. Nothing was sent.");
      t.input=context.createMediaStreamSource(stream);
      t.node=new AudioWorkletNode(context,"vox-capture",{numberOfOutputs:0});
      t.samples=new Int16Array(maxSamples);t.count=0;
      t.node.port.onmessage=({data})=>{
        if(phase!=="recording"||!captureReady(t)||!(data instanceof Int16Array))return;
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
      show("recording",t.receive?"Call input on. Capture one Spanish phrase, then choose Stop recording.":
        "Microphone on. Speak one phrase, then choose Stop recording.");
      t.cutoff=setTimeout(()=>finishRecording(t),captureSeconds*1000);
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
    if(!t||phase!=="recorded"||!captureReady(t))return;
    clearTimeout(t.leaseTimer);
    show("transcribing",(t.receive?"Call input off.":"Microphone off.")+" Transcribing on your paired Dex Vox host…");
    try{
      if(t.receive&&!(await confirmReceive(t)))return;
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
      t.renderedText=text;t.previewed=null;t.callConsumed=false;
      show("playable","Translation ready. Choose Play translation to hear it privately.");
      void listCallBuses(t);
      play.focus();
    }catch(error){fail(t,error);}
  });
  play.addEventListener("click",async()=>{
    const t=turn;
    if(!t||!renderedMatches(t)||t.routing||sendRun)return;
    if(routeReviewPending()){abandon(unresolved);return;}
    if(!sameDevices(t)){abandon(selectionChanged);return;}
    if(!playback.paused){stopPreview();paint();return;}
    clearSendApproval();t.previewed=null;
    const epoch=routeEpoch, url=objectURL, media=playback;
    const current=()=>media===playback&&renderedMatches(t)&&!routeReviewPending()&&sameDevices(t)&&epoch===routeEpoch&&url===objectURL&&!sendRun;
    const notFound="Couldn’t open the selected playback device. Reconnect it and retry, or choose another in Live Talk. Nothing played.";
    const virtual="Private preview won’t play through a virtual or unverified output. Choose a physical monitor in Live Talk.";
    t.routing=true;paint();
    try{
      const devices=await navigator.mediaDevices.enumerateDevices();
      if(!current())return;
      if(t.outputId&&!devices.some(d=>d.kind==="audiooutput"&&d.deviceId===t.outputId)){
        status.textContent=notFound;return;
      }
      if(t.receive&&!sendRoute.matchesReceive(t.receive,devices)){abandon(receiveLost);return;}
      if(!t.receive&&!previewAllowed(devices,t.outputId)){status.textContent=virtual;return;}
      if(t.outputId||(media.sinkId||"")!==t.outputId){
        if(typeof media.setSinkId!=="function"){
          status.textContent="This browser cannot select that playback device. Choose a supported physical output in Live Talk.";
          return;
        }
        pendingPreviewSink=media;
        try{await media.setSinkId(t.outputId);}
        catch{if(current())status.textContent=notFound;return;}
        finally{if(pendingPreviewSink===media)pendingPreviewSink=null;}
      }
      if(!current())return;
      if((media.sinkId||"")!==t.outputId){status.textContent=notFound;return;}
      const verifiedDevices=await navigator.mediaDevices.enumerateDevices();
      if(!current())return;
      if(t.receive&&!sendRoute.matchesReceive(t.receive,verifiedDevices)){abandon(receiveLost);return;}
      if(!t.receive&&!previewAllowed(verifiedDevices,t.outputId)){status.textContent=virtual;return;}
      if(t.outputId&&!verifiedDevices.some(d=>d.kind==="audiooutput"&&d.deviceId===t.outputId)){
        status.textContent=notFound;return;
      }
      privatePreview={turn:t,epoch,url};
      media.src=url;
      await media.play();
      if(current())status.textContent=t.receive?"Playing English privately through the verified physical headphones.":
        "Playing privately through the physical playback device selected in Live Talk.";
    }catch{
      if(current()){stopPreview();status.textContent="Playback could not start. Check the selected playback device and try again.";}
    }finally{t.routing=false;if(valid(t))paint();}
  });
  function previewEnded(){
    const finished=privatePreview,t=turn;
    if(!finished||finished.turn!==t||finished.epoch!==routeEpoch||finished.url!==objectURL||
       !renderedMatches(t)||!sameDevices(t)||!playback.ended)return;
    privatePreview=null;t.previewed=routeEpoch;
    if(pilotEligible(t)&&!t.callConsumed)call.status.textContent="Private preview complete. Choose the call bus, then acknowledge sending this one phrase.";
    paint();
  }

  if(hasPilot){
    call.bus.addEventListener("change",()=>{
      if(sendRun)stopSend("Output selection changed. Sending stopped.");
      else clearSendApproval();
      paintCall();
    });
    call.approval.addEventListener("change",()=>{
      if(call.approval.checked&&readyForCall(turn))
        sendApproval={turn,url:objectURL,epoch:routeEpoch,sendId:call.bus.value};
      else clearSendApproval();
      paintCall();
    });
    call.stop.addEventListener("click",()=>{
      stopSend("Sending stopped. The phrase will not replay automatically.");
      paint();
    });
    call.send.addEventListener("click",async()=>{
      const t=turn, exact=sendApproval;
      if(t&&routeReviewPending()){abandon(unresolved);return;}
      if(!readyForCall(t)||call.send.disabled||!exact||!call.approval.checked||exact.turn!==t||
         exact.epoch!==routeEpoch||exact.url!==objectURL||exact.sendId!==call.bus.value||busyElsewhere())return;
      clearSendApproval();
      const media=call.template.cloneNode(false);
      media.id="spokenCallOwnedOutput";media.removeAttribute("src");media.controls=false;media.autoplay=false;media.hidden=true;
      call.panel.append(media);
      const run=sendRun={turn:t,media,epoch:routeEpoch,url:objectURL,sendId:exact.sendId};
      const current=()=>sendRun===run&&pilotEligible(t)&&!routeReviewPending()&&sameDevices(t)&&run.epoch===routeEpoch&&run.url===objectURL&&
        run.sendId===call.bus.value&&playback.paused&&!busyElsewhere()&&!document.hidden;
      function completed(text){if(sendRun===run){stopSend(text);paint();}}
      media.addEventListener("ended",()=>completed("Phrase sent once to BlackHole 2ch. Check your call app to confirm the other person heard it."),{once:true});
      media.addEventListener("error",()=>completed("The call output failed. No fallback played."),{once:true});
      call.status.textContent="Checking the exact physical devices and BlackHole 2ch. Nothing is playing.";
      paint();
      try{
        const devices=await navigator.mediaDevices.enumerateDevices();
        if(!current())return;
        const plan=sendRoute.plan(devices,{inputId:t.inputId,monitorId:t.outputId,sendId:run.sendId});
        await sendRoute.bind({mediaDevices:navigator.mediaDevices,element:media,plan,current});
        if(!current())return;
        if(media.sinkId!==run.sendId)throw Error("The selected call output was not confirmed.");
        // The moment playback is attempted, this phrase may have reached the
        // other party. It never gets a second call send, even if play rejects.
        t.callConsumed=true;
        media.src=run.url;
        await media.play();
        if(current())call.status.textContent="Sending this one Spanish phrase to BlackHole 2ch.";
      }catch(error){
        if(sendRun===run)completed(error.message+" No alternate output was used.");
      }
      finally{if(sendRun===run&&!current())completed("The call output is no longer verified. Sending stopped.");}
    });
  }
  function attachPreviewEvents(media){
    media.addEventListener("play",()=>{if(media===playback&&phase==="playable")play.textContent="Pause translation";});
    for(const ev of ["pause","ended"])media.addEventListener(ev,()=>{if(media===playback)play.textContent="Play translation";});
    media.addEventListener("ended",()=>{if(media===playback)previewEnded();});
  }
  attachPreviewEvents(playback);
  paint();
})();
