"use strict";
(() => {
  // capture.js supplies 320 samples at 16 kHz: one 20 ms frame.
  const TURN_FRAME_MS=20, MAX_TURN_FRAMES=725, BALANCED_MS=560;
  const ADAPTIVE_MIN_FRAMES=32, ADAPTIVE_MAX_FRAMES=50, PAUSE_MARGIN_FRAMES=8;
  function createTurnTiming(choice){
    return {adaptive:choice==="adaptive",fixedFrames:Math.ceil(
      (["300","560","1000"].includes(choice)?Number(choice):BALANCED_MS)/TURN_FRAME_MS
    ),quiet:0,longestPause:0,resumePause:0,resumeVoice:0};
  }
  function turnTimingFrame(t,loud,bufferedFrames){
    if(loud){
      if(t.quiet>0){t.resumePause=t.quiet;t.resumeVoice=0;}
      t.quiet=0;
      if(t.adaptive&&t.resumePause&&++t.resumeVoice>=3){
        // Learn only from a pause followed by sustained speech in this turn.
        t.longestPause=Math.max(t.longestPause,t.resumePause);
        t.resumePause=0;
      }
    }else{
      t.quiet++;
      t.resumePause=0;t.resumeVoice=0;
    }
    const threshold=t.adaptive
      ? Math.min(ADAPTIVE_MAX_FRAMES,Math.max(ADAPTIVE_MIN_FRAMES,t.longestPause+PAUSE_MARGIN_FRAMES))
      : t.fixedFrames;
    return bufferedFrames>=MAX_TURN_FRAMES||t.quiet>=threshold;
  }
  if(typeof document==="undefined"&&typeof module!=="undefined"){
    module.exports={createTurnTiming,turnTimingFrame,MAX_TURN_FRAMES};
    return;
  }
  const $ = id => document.getElementById(id);
  const start = $("liveStart"), end = $("liveEnd"), interrupt = $("liveInterrupt"),
    finishTurn = $("liveFinishTurn"), replay = $("liveReplay"), hold=$("liveHold"), resume=$("liveResume"), phones = $("liveHeadphones"), state = $("liveStatus"),
    micDevice = $("liveMicDevice"), outputDevice = $("liveOutputDevice"),
    turnEnd = $("liveTurnEnd"), deviceHint = $("liveDeviceHint");
  const media = navigator.mediaDevices;
  const reviewOption=$("reviewSpeech"),reviewForm=$("speechReview"),reviewText=$("speechReviewText"),
    reviewStatus=$("speechReviewStatus"),discardReview=$("discardSpeechReview");
  const confirmReview=reviewForm.querySelector('button[type="submit"]');
  const transport=$("voiceTransport"), readout=$("activeReadout"), meter=$("micLevel"), clock=$("liveSessionClock");
  const quiet=$("quietDisplay"),captionOption=$("liveCaptionOption"),captionCheck=$("liveCaptionPreview"),
    captionDraft=$("liveCaptionDraft"),captionText=$("liveCaptionText");
  let captionAvailable=false;
  function displayCaption(text){
    captionText.textContent=text;
    captionDraft.hidden=!text;
  }
  try { quiet.checked=localStorage.getItem("dex-vox-migraine")==="1"; } catch {}
  function applyQuiet() { document.documentElement.toggleAttribute("data-quiet-display",quiet.checked); }
  applyQuiet();
  quiet.onchange=()=>{applyQuiet();try {localStorage.setItem("dex-vox-migraine",quiet.checked?"1":"0");} catch {}};
  function stamp(s) {
    const sec=s?Math.max(0,Math.floor((performance.now()-s.opened)/1000)):0;
    const minutes=Math.floor(sec/60),seconds=sec%60;
    clock.textContent=minutes+":"+String(seconds).padStart(2,"0");
    clock.dateTime="PT"+sec+"S";
    clock.setAttribute("aria-label",`Elapsed conversation: ${minutes} minute${minutes===1?"":"s"}, ${seconds} second${seconds===1?"":"s"}`);
  }
  let run = null, available = false, character = null, cast = [], busy = false,
    testVoices = false, shelfAvailable = false, deviceRevision = 0, viewRevision = 0;
  const focusView=$("talkView"), enterFocus=$("enterFocus"), exitFocus=$("exitFocus");
  const mute=$("liveMute"), callTranscript=$("callTranscript"), voiceLog=$("callTranscriptEntries"),
    emptyTranscript=$("callTranscriptEmpty"), textLog=$("callTextTranscriptLog"),
    roundtableLog=$("callRoundtableTranscript"),
    waveform=$("liveWaveform"), waveLine=$("liveWaveformLine");
  const portrait=$("magistratePortrait");
  let portraitStarted=false, portraitReady=false;
  function paintPortrait(){
    if(!portrait)return;
    const selected=character==="dexgpt";
    if(selected&&!portraitStarted){
      portraitStarted=true;
      const portraitImage=new Image(1254,1254);
      portraitImage.id="magistrateImage";
      portraitImage.alt="";
      portraitImage.decoding="async";
      portraitImage.addEventListener("load",()=>{
        portrait.querySelector(".magistrate-rig").prepend(portraitImage);
        portraitReady=true;
        paintPortrait();
      },{once:true});
      portraitImage.src="/persona/dexgpt-magistrate.png";
    }
    portrait.hidden=!(selected&&portraitReady);
    focusView.toggleAttribute("data-magistrate-ready",!portrait.hidden);
  }
  const flatWave="0,22 320,22";
  function chamberMode(mode){
    const was=focusView.dataset.conversation;
    if(!mode)delete focusView.dataset.conversation;
    else focusView.dataset.conversation=mode;
    callTranscript.hidden=!mode;
    // The log role lives on the wrapper (role=log is not allowed on <ol>), so hide both together.
    voiceLog.hidden=voiceLog.parentElement.hidden=mode!=="voice";
    textLog.hidden=mode!=="text";
    if(roundtableLog)roundtableLog.hidden=mode!=="roundtable";
    waveform.toggleAttribute("hidden",mode!=="voice");
    if(!run&&!busy&&(was==="text")!==(mode==="text"))queueMicrotask(()=>refresh());
    if(was!==mode){
      voiceLog.replaceChildren();
      waveLine.setAttribute("points",flatWave);
      emptyTranscript.hidden=!mode||mode==="roundtable";
    }
  }
  function drawWave(frame, divisor=1){
    if(!frame?.length||document.hidden||quiet.checked||matchMedia("(prefers-reduced-motion: reduce)").matches){
      waveLine.setAttribute("points",flatWave);return;
    }
    const steps=48, points=[];
    for(let i=0;i<=steps;i++){
      const index=Math.min(frame.length-1,Math.floor(i*frame.length/(steps+1)));
      const level=Math.max(-1,Math.min(1,frame[index]/divisor));
      points.push((i*320/steps).toFixed(1)+","+(22-level*19).toFixed(1));
    }
    waveLine.setAttribute("points",points.join(" "));
  }
  function showPassage(turn, dialogue){
    if(voiceLog.lastElementChild?.dataset.turn===String(turn)||
        typeof dialogue?.input!=="string"||typeof dialogue?.reply!=="string")return;
    emptyTranscript.hidden=true;
    const follow=voiceLog.scrollHeight-voiceLog.clientHeight-voiceLog.scrollTop<52;
    for(const [label,body] of [["You",dialogue.input],[characterLabel(),dialogue.reply]]){
      const line=document.createElement("li"), name=document.createElement("strong"), words=document.createElement("p");
      name.textContent=label;words.textContent=body;line.dataset.turn=String(turn);
      line.dataset.speaker=label==="You"?"user":character;
      line.append(name,words);voiceLog.append(line);
    }
    while(voiceLog.children.length>40)voiceLog.firstElementChild.remove();
    if(follow)voiceLog.scrollTop=voiceLog.scrollHeight;
  }
  let cancelPendingCapture=null, cancelPendingStartForSelection=null;
  const startInputCheck=$("startInputCheck"),cancelInputCheck=$("cancelInputCheck"),
    inputCheckStatus=$("inputCheckStatus"),inputCheckResults=$("inputCheckResults"),inputCheckScale=$("inputCheckScale");
  let calibration=null;
  const echoEvidence=$("echoEvidence"), echoSettings=$("echoSettings");
  const trackedSettings=[
    ["echoCancellation",$("echoSetting")],["noiseSuppression",$("noiseSetting")],["autoGainControl",$("gainSetting")],
  ];
  let echoSource=null, echoRouteRefresh=false;
  function clearEchoEvidence(expectedSource){
    if(expectedSource&&echoSource!==expectedSource)return;
    echoSource=null;
    echoEvidence.textContent="Not checked. Start a conversation or use Check microphone to see what your browser reports.";
    echoSettings.hidden=true;
    for(const [,row] of trackedSettings)row.textContent="";
  }
  function showEchoEvidence(stream,source){
    const track=stream.getAudioTracks().find(t=>t.readyState==="live");
    if(!track){clearEchoEvidence();return;}
    let values;
    try { values=track.getSettings?.(); } catch { /* Some browsers omit these details. */ }
    echoSource=source;
    for(const [key,row] of trackedSettings){
      const value=values?.[key];
      row.textContent=value===true?"On":value===false?"Off"
        :key==="echoCancellation"&&value==="all"?"On (all audio)"
        :key==="echoCancellation"&&value==="remote-only"?"On (remote audio only)"
        :"Unknown";
    }
    echoEvidence.textContent=source==="call"?"Browser settings for the current conversation."
      :"Browser settings from the microphone check.";
    echoSettings.hidden=false;
  }
  function paintEchoHeadphones(){
    $("echoHeadphones").textContent=phones.checked
      ?"Headphone mode is on. If using speakers, turn it off and use Interrupt."
      :"Headphone mode is off. On speakers, use Interrupt. Dex Vox doesn’t detect connected headphones.";
  }
  phones.addEventListener("change",paintEchoHeadphones);
  paintEchoHeadphones();
  function paintFocus(active){
    focusView.toggleAttribute("data-focus-mode",active);
    enterFocus.hidden=active;exitFocus.hidden=!active;
    $("liveIntro").hidden=active;$("focusHint").hidden=!active;
    $("focusMicState").hidden=!active&&!run;
  }
  function invalidateCapture(){
    viewRevision++;
    cancelPendingCapture?.();
    abortInputCheck();
    clearEchoEvidence();
  }
  function leaveFocus(){
    if(!focusView.hasAttribute("data-focus-mode"))return;
    invalidateCapture();
    paintFocus(false);
    if(run)stopRun("Focus mode ended. Microphone off.");
    else if(busy)show("Mic off","Focus mode ended. Microphone off.");
    enterFocus.focus();
  }
  enterFocus.onclick=()=>{
    if(window.voxLive.isTextStarting?.()||window.voxLive.isTextActive?.()) {
      $("notice").textContent="End your text chat before opening voice focus mode.";
      return;
    }
    $("notice").textContent="";
    abortInputCheck();
    $("player").pause();
    paintFocus(true);
    exitFocus.focus();
  };
  exitFocus.onclick=leaveFocus;
  // Call shortcuts only stop or pause work, and only act on a visible, enabled control.
  const callKeys={KeyI:"liveInterrupt",KeyE:"liveEnd",KeyM:"liveMute",KeyH:["liveHold","liveResume"]};
  window.addEventListener("keydown",e=>{
    let id=callKeys[e.code];
    if(Array.isArray(id))id=id.find(x=>!$(x).hidden&&!$(x).disabled);
    if(!id||!e.altKey||!e.shiftKey||e.metaKey||e.ctrlKey||e.repeat||e.isComposing||
       document.querySelector("dialog[open]")||focusView.hidden)return;
    const b=$(id);
    if(!b||b.hidden||b.disabled)return;
    // Act as a real press: the control's own focus hand-off (End → Start) then applies.
    e.preventDefault();b.focus({preventScroll:true});b.click();
  });
  window.addEventListener("keydown",e=>{
    if(e.key!=="Escape"||e.defaultPrevented||e.isComposing||document.querySelector("dialog[open]")||
       !focusView.hasAttribute("data-focus-mode"))return;
    e.preventDefault();leaveFocus();
  });
  const supported = () => !!(window.AudioContext && window.AudioWorkletNode && media?.getUserMedia);
  const outputSupported = () => !!window.AudioContext?.prototype.setSinkId;
  const defaultDeviceHint=deviceHint.textContent, departedDevices=new Set();
  const acceptDefaultRoutes=$("liveUseDefaultRoutes");
  const audioSelectionReviewPending=()=>departedDevices.size>0;
  function paintDeviceHint(){
    let text=outputSupported()?defaultDeviceHint
      :"Change playback in your system sound settings. Device names may appear after microphone permission.";
    if(departedDevices.size){
      const gone=[...(departedDevices.has(micDevice)?["microphone"]:[]),
        ...(departedDevices.has(outputDevice)?["playback device"]:[])];
      text="Unavailable: selected "+gone.join(" and ")+". The affected "+
        (gone.length===1?"control now shows System default. Review it":"controls now show System default. Review them")+
        " before starting. "+text;
    }
    if(deviceHint.textContent!==text)deviceHint.textContent=text;
    if(acceptDefaultRoutes)acceptDefaultRoutes.hidden=!audioSelectionReviewPending();
  }
  acceptDefaultRoutes?.addEventListener("click",()=>{
    if(!audioSelectionReviewPending())return;
    for(const select of departedDevices)select.value="";
    departedDevices.clear();
    paintDeviceHint();paintInputCheck();emit("audio-routing");
    (outputDevice.disabled?micDevice:outputDevice).focus({preventScroll:true});
  });
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  const emit = (name, detail) => window.dispatchEvent(new CustomEvent("vox:" + name, {detail}));
  const unreachableStart = () => Error("Couldn’t reach or verify the local conversation service. Microphone off. Open Check local services in Quick Settings, then start again.");
  const action = (name, args, keepalive = false) => fetch("/api/live/" + name, {
    method:"POST", keepalive,
    signal:keepalive ? undefined : AbortSignal.timeout(name === "poll" ? 16000 : name === "start" ? 25000 : 8000),
    headers: {"Content-Type":"application/json","X-Dex-Vox":"desk"}, body:JSON.stringify(args)
  }).then(async res => {
    let body;
    try { body = await res.json(); }
    catch (error) { throw name==="start"?unreachableStart():error; }
    if (!res.ok) {
      if(name==="start"&&(res.status>=500||typeof body?.error!=="string"||!body.error.trim()))throw unreachableStart();
      throw Object.assign(Error(body.error || "Live connection unavailable."),{code:body.code});
    }
    // The local API returns uuid4().hex. Require a usable session token
    // before requesting the microphone, not just an HTTP success status.
    if(name==="start"&&(typeof body?.session!=="string"||!/^[a-f0-9]{32}$/.test(body.session)))throw unreachableStart();
    return body;
  }, error => { throw name==="start"?unreachableStart():error; });
  const valid = (s, epoch, turn = s.generation) => s === run && epoch === s.gate && turn === s.generation;
  function show(phase, detail = "") {
    state.dataset.phase = phase;
    document.querySelector(".channel").dataset.phase=phase;
    state.textContent = detail || phase;
    const mic=run?.stream?.getAudioTracks().find(track=>track.readyState==="live");
    $("focusMicState").hidden=!run&&!focusView.hasAttribute("data-focus-mode");
    $("focusMicState").textContent=mic?(run.userMuted?"Mic muted":mic.enabled?"Mic on":"Mic paused"):"Mic off";
    mute.hidden=!run||!!run.held;
    mute.disabled=!mic||!!run?.transportDown;
    mute.setAttribute("aria-pressed",String(!!run?.userMuted));
    mute.textContent=run?.userMuted?"Unmute microphone":"Mute microphone";
    interrupt.hidden = !run;
    interrupt.disabled = !["Thinking","Speaking","Transcribing","Replay"].includes(phase);
    $("interruptHint").hidden = interrupt.hidden || !interrupt.disabled || !!run?.held;
    replay.hidden = !run?.replayCache?.length;
    replay.disabled = phase!=="Listening"||!!run?.chunk;
    hold.hidden = !run||!!run.held;hold.disabled=!!run?.transportDown;
    resume.hidden = !run?.held;resume.disabled=!run?.holdReady||!!run?.resuming;
    finishTurn.hidden = !run?.chunk;
  }
  // On phones the active dock is fixed; keep keyboard focus from landing underneath it.
  document.addEventListener("focusin",e=>{
    if(!transport.hasAttribute("data-active")||transport.contains(e.target)||getComputedStyle(transport).position!=="fixed")return;
    const dock=transport.getBoundingClientRect(),box=e.target.getBoundingClientRect();
    if(box.bottom>dock.top-8)window.scrollBy({top:box.bottom-dock.top+16,behavior:"instant"});
  });
  // Name the actual capture and playback route beside Start, not only inside settings.
  function paintRoute(){
    const label=id=>{const o=$(id)?.selectedOptions?.[0];return o&&o.value?o.textContent:"System default";};
    $("liveRoute").textContent="Microphone: "+label("liveMicDevice")+" · Playback: "+label("liveOutputDevice");
  }
  for(const id of ["liveMicDevice","liveOutputDevice"]){
    $(id).addEventListener("change",paintRoute);
    new MutationObserver(paintRoute).observe($(id),{childList:true,subtree:true,characterData:true});
  }
  function voiceReady() { return (testVoices && character!=="tiger") || cast.find(x => x.id === character)?.approved === true; }
  function refresh(keepStatus=false) {
    const c = cast.find(x => x.id === character);
    $("talkView").dataset.character=character||"";
    paintPortrait();
    transport.toggleAttribute("data-active",!!run);
    const departingFocus=run&&document.activeElement?.closest(".castChoice, .conversation-setup");
    if(run)chamberMode("voice");
    else if(focusView.dataset.conversation==="voice")chamberMode(null);
    readout.hidden=!run;
    captionOption.hidden=!captionAvailable||!available;
    captionCheck.disabled=!!run||busy;
    if(captionOption.hidden)captionCheck.checked=false;
    $("liveIdentity").textContent = c ? c.name : "Choose a character";
    $("liveVoice").textContent = c?.role || "";
    $("liveVoiceSource").textContent = c?.voice || "";
    start.hidden = !!run; end.hidden = !run;
    start.classList.toggle("primary",focusView.dataset.conversation!=="text");
    paintRoute();
    if(departingFocus)end.focus({preventScroll:true});
    const voiceServiceDown = c?.voiceState === "unavailable" && c.voiceReason === "voice_service";
    $("checkVoiceConnection").hidden = !!run || busy || !voiceServiceDown;
    $("openVoiceShelf").hidden = !!run || busy || !shelfAvailable || !c || voiceReady() || voiceServiceDown || c.voiceState === "checking";
    $("openLiveText").classList.toggle("primary",!run&&(!voiceReady()||!supported()));
    // One name for the text route; the status line confirms the microphone turns off.
    $("openLiveText").textContent = "Chat by text";
    start.disabled = !available || !supported() || busy || !!calibration || !voiceReady();
    paintInputCheck();
    if (keepStatus) return;
    if (!run && !busy && calibration)show("Input check",
      calibration.cancelled?"Waiting for the microphone permission request to finish."
        :calibration.stream?"Checking microphone levels in this tab. No audio is sent."
        :"Opening the microphone for a local level check…");
    else if (!run && !busy && focusView.dataset.conversation==="text")
      show("Text chat","Text chat open. Microphone off. Type below; replies appear in the dialogue.");
    else if (!run && !busy) show("Mic off", available
      ? supported()
        ? voiceReady() ? "Mic off. Start when you’re ready."
          : c?.voiceState === "checking" ? "Mic off. Checking the saved voice…"
          : voiceServiceDown ? "Big Mac’s voice service isn’t responding. Your saved voice is still assigned. You can chat by text."
          : c?.voiceState === "unavailable" ? "Mic off. The assigned voice is unavailable. Recheck Voice Shelf or chat by text."
          : "Mic off. No approved voice assigned. Chat by text now, or set up a voice."
        : "This browser can’t open live microphone audio."
      : "Live Talk is not configured on this computer.");
  }
  function clearAudio(s) {
    for (const node of s.nodes) {
      node.onended = null;
      try { node.stop(); } catch {}
      node.disconnect();
    }
    s.nodes.clear();
    drawWave(null);
    s.replaying=false;
    s.replayParts=[];s.replaySamples=0;
    s.playhead = s.audio?.currentTime||0; s.received = 0; s.finish = null; s.firstStart = null; s.firstStages = null;
  }
  function clearCapture(s,keepCaption=false) {
    if(!keepCaption)s.caption?.clear();
    s.chunk = null; s.pre = []; s.loud = 0; s.turnTiming = null; s.lastVoice = null;
  }
  function clearReview(s,unmute=true){
    const draft=!!s.waitReview||s.reviewTurn!=null;
    s.waitReview=false;s.reviewTurn=null;
    reviewForm.hidden=true;reviewText.value="";confirmReview.disabled=false;discardReview.disabled=false;
    if(draft&&unmute&&!s.userMuted)for(const track of s.stream?.getAudioTracks()||[])track.enabled=true;
  }
  function releaseCapture(s){
    const {tap,mic,stream,audio,waveAnalyser,waveTimer}=s;
    clearInterval(waveTimer);waveAnalyser?.disconnect();drawWave(null);
    s.tap=s.mic=s.stream=s.audio=s.waveAnalyser=s.waveTimer=null;
    if(tap){tap.port.onmessage=null;tap.disconnect();}
    mic?.disconnect();
    stream?.getTracks().forEach(track=>track.stop());
    audio?.close().catch(()=>{});
  }
  function disposePendingCapture(audio,stream){
    stream?.getTracks().forEach(track=>track.stop());
    audio?.close().catch(()=>{});
  }
  function attachCapture(s,audio,stream){
    const mic=audio.createMediaStreamSource(stream),tap=new AudioWorkletNode(audio,"vox-capture",{numberOfOutputs:0});
    mic.connect(tap);
    const waveAnalyser=audio.createAnalyser?.();
    let waveTimer=null;
    if(waveAnalyser){
      waveAnalyser.fftSize=512;waveAnalyser.connect(audio.destination);
      const samples=new Float32Array(waveAnalyser.fftSize);
      waveTimer=setInterval(()=>{
        if(s!==run||!s.nodes.size||document.hidden)return;
        waveAnalyser.getFloatTimeDomainData(samples);drawWave(samples);
      },100);
    }
    if(s.userMuted)for(const track of stream.getAudioTracks())track.enabled=false;
    Object.assign(s,{audio,stream,mic,tap,waveAnalyser,waveTimer,playhead:audio.currentTime});
    showEchoEvidence(stream,"call");
    tap.port.onmessage=e=>onSpeech(s,e.data);
    for(const track of stream.getTracks())track.addEventListener("ended",()=>{
      if(s.stream===stream)trackEnd(s,"Microphone disconnected. Choose a device and start again.");
    });
    audio.addEventListener("statechange",()=>{
      if(s.audio===audio&&(audio.state==="interrupted"||audio.state==="suspended")){
        trackEnd(s,"Playback device interrupted. Check your audio and start again.");
      }
    });
  }
  function microphone(inputId){
    const constraints={echoCancellation:true,noiseSuppression:true,autoGainControl:true,channelCount:1};
    if(inputId)constraints.deviceId={exact:inputId};
    return media.getUserMedia({audio:constraints});
  }
  const QUIET_INPUT_SAMPLES=16000,SPEECH_INPUT_SAMPLES=48000;
  function inputCheckBusy(){
    return !!(audioSelectionReviewPending()||busy||run||window.voxLive?.isTextStarting?.()||window.voxLive?.isTextActive?.()||
      window.voxLive?.isLegacyMicBusy?.()||window.voxLive?.isRoundtableBusy?.());
  }
  function paintInputCheck(){
    startInputCheck.disabled=!!calibration||inputCheckBusy()||!supported();
    cancelInputCheck.hidden=!calibration||calibration.cancelled;
  }
  function finishInputCheck(check,detail,returnFocus=false,preserveEcho=false){
    if(calibration!==check)return;
    if(check.awaitingPermission)check.returnFocus=returnFocus;
    check.cancelled=true;
    clearTimeout(check.timer);
    releaseCapture(check);
    if(!preserveEcho)clearEchoEvidence("check");
    if(detail)inputCheckStatus.textContent=detail;
    if(!check.awaitingPermission){
      calibration=null;
      emit("calibration",false);
    }
    refresh();
    if(returnFocus&&!startInputCheck.disabled&&!focusView.hidden&&$("liveSettings").open)startInputCheck.focus();
  }
  function abortInputCheck(detail="Microphone check canceled.",pendingDetail=""){
    const check=calibration;
    if(!check||check.cancelled)return;
    if(pendingDetail)check.cancelDetail=detail;
    finishInputCheck(check,check.awaitingPermission
      ?pendingDetail||"Check canceled. Close the browser permission prompt to retry."
      :detail,document.activeElement===cancelInputCheck);
  }
  function clearInputCheckResult(){
    inputCheckResults.hidden=true;inputCheckScale.hidden=true;
  }
  function inputCheckRouteChanged(reason){
    const hadResult=!inputCheckResults.hidden;
    clearInputCheckResult();clearEchoEvidence("check");
    const detail="Microphone off. "+reason+" Choose an input and run a new check.";
    if(calibration)abortInputCheck(detail,reason+" Close the browser permission prompt to retry.");
    else if(hadResult)inputCheckStatus.textContent=detail;
  }
  function reportInputCheck(check){
    const quiet=Math.sqrt(check.quietSum/QUIET_INPUT_SAMPLES),speech=Math.sqrt(check.speechSum/SPEECH_INPUT_SAMPLES);
    const dbfs=level=>level?Math.round(20*Math.log10(level))+" dBFS":"No signal";
    $("inputQuiet").textContent=dbfs(quiet);
    $("inputSpeech").textContent=dbfs(speech);
    $("inputPeak").textContent=dbfs(check.peak);
    $("inputClip").textContent=String(check.clipped);
    const advice=check.clipped?"Clipping detected. Lower the input gain or move back."
      :check.peak>=.89?"Peak near clipping. Move back slightly or lower the input gain."
      :speech<.015?"Speech was quiet or absent. Move closer and try again."
      :quiet>.025&&speech<quiet*2?"Background is close to the speech level. Try somewhere quieter."
      :"Speech level is usable. Speak at the same distance during a conversation.";
    inputCheckResults.hidden=false;inputCheckScale.hidden=false;
    finishInputCheck(check,"Microphone off. "+advice,true,true);
  }
  function inputCheckFrame(check,frame){
    if(calibration!==check||check.cancelled)return;
    const before=check.count;
    for(const sample of frame){
      const level=Math.abs(sample)/32768;
      if(check.count<QUIET_INPUT_SAMPLES)check.quietSum+=level*level;
      else check.speechSum+=level*level;
      if(sample===32767||sample===-32768)check.clipped++;
      check.peak=Math.max(check.peak,level);
      if(++check.count===QUIET_INPUT_SAMPLES+SPEECH_INPUT_SAMPLES){
        reportInputCheck(check);return;
      }
    }
    if(before<QUIET_INPUT_SAMPLES&&check.count>=QUIET_INPUT_SAMPLES){
      inputCheckStatus.textContent="Speak normally now for three seconds.";
    }
  }
  startInputCheck.onclick=async()=>{
    if(calibration||inputCheckBusy()||!supported()||focusView.hidden||focusView.hasAttribute("data-focus-mode")||
       !$("liveSettings").open||document.hidden)return;
    const check={inputId:micDevice.value,audio:null,stream:null,mic:null,tap:null,timer:null,awaitingPermission:false,
      cancelled:false,quietSum:0,speechSum:0,count:0,clipped:0,peak:0};
    calibration=check;clearInputCheckResult();clearEchoEvidence();
    inputCheckStatus.textContent="Opening the selected microphone…";
    const wasFocused=document.activeElement===startInputCheck;
    refresh();emit("calibration",true);
    if(wasFocused)cancelInputCheck.focus();
    check.timer=setTimeout(()=>abortInputCheck("Microphone check timed out. Try again."),20000);
    try{
      check.audio=new AudioContext();await check.audio.resume();
      if(check.cancelled)return;
      check.awaitingPermission=true;
      try{check.stream=await microphone(check.inputId);}finally{check.awaitingPermission=false;}
      if(check.cancelled){
        finishInputCheck(check,check.cancelDetail||"Microphone off. Check canceled.",
          check.returnFocus&&document.activeElement===document.body);
        return;
      }
      clearTimeout(check.timer);
      check.timer=setTimeout(()=>abortInputCheck("Microphone off. No usable samples arrived. Check your input and try again."),7000);
      refresh();
      for(const track of check.stream.getTracks())track.addEventListener("ended",()=>{
        if(calibration===check)abortInputCheck("Microphone disconnected. Choose an input and try again.");
      });
      if(check.audio.sampleRate<16000)throw Error("The selected input sample rate is not supported.");
      await check.audio.audioWorklet.addModule("/capture.js");
      if(check.cancelled)return;
      check.tap=new AudioWorkletNode(check.audio,"vox-capture",{numberOfOutputs:0});
      check.mic=check.audio.createMediaStreamSource(check.stream);
      check.tap.port.onmessage=e=>inputCheckFrame(check,e.data);
      check.mic.connect(check.tap);
      showEchoEvidence(check.stream,"check");
      inputCheckStatus.textContent="Keep quiet for one second…";
    }catch(e){
      if(calibration===check)finishInputCheck(check,check.cancelled?(check.cancelDetail||"Microphone off. Check canceled.")
        :e.name==="NotAllowedError"?"Microphone access was denied. Allow it in the browser and try again."
        :"Microphone check could not start. Check your input and try again.",
        document.activeElement===cancelInputCheck||(check.returnFocus&&document.activeElement===document.body));
    }
  };
  cancelInputCheck.onclick=()=>abortInputCheck();
  document.addEventListener("visibilitychange",()=>{if(document.hidden)abortInputCheck();});
  function detach(s) {
    run=null;s.replayCache=null;
    clearInterval(s.clockTimer);stamp(null);meter.value=0;s.gate++;clearAudio(s);clearCapture(s);
    clearReview(s,false);releaseCapture(s);s.unhold?.();
    clearEchoEvidence("call");
    emit("live", null);
    refresh();
  }
  async function stopRun(detail, immediately = false) {
    const s = run;
    if (!s) return;
    detach(s);
    // Serialize close behind an already-sent control, without ever restarting it.
    const settled = immediately ? Promise.resolve() : s.control.catch(() => {});
    const closingResume=s.resuming===true;
    const closed=settled.then(() => action("close", {session:s.token}, !closingResume||immediately))
      .then(result => { if (result?.receipt) emit("receipt", result.receipt); return true; })
      .catch(() => false);
    if(closingResume)s.resumeClose=closed;
    if (detail) show("Mic off", detail);
  }
  async function toTranscript() {
    const s = run;
    if (!s) return null;
    const revision = viewRevision;
    busy = true;
    detach(s);
    show("Mic off","Microphone off. Switching to text…");
    try {
      await s.control.catch(() => {});
      const result = await action("transcript-mode", {session:s.token});
      if (revision !== viewRevision) throw Error("View changed before the transfer.");
      show("Mic off","Microphone off. Continue in text below.");
      return {session:s.token,turn:result.turn,cursor:s.cursor,model:s.model,inference_preset:s.inference_preset,inference_options:s.inference_options,session_mode:result.session_mode,text_only:true,no_history:result.no_history};
    } catch (e) {
      action("close",{session:s.token},true).catch(() => {});
      if (revision === viewRevision) show("Mic off","The previous session disconnected. You can open Chat by text again.");
      throw e;
    } finally {
      busy = false;
      start.disabled = !available || !supported() || !voiceReady();
    }
  }
  function control(s, fn) {
    const next = s.control.catch(() => {}).then(() => { if (s === run) return fn(); });
    s.control = next;
    return next;
  }
  function trackEnd(s, text) {
    if (s === run) stopRun(text);
  }
  async function enumerateDevices() {
    if (!media?.enumerateDevices) return;
    const revision = ++deviceRevision;
    try {
      const devices = await media.enumerateDevices();
      if (revision !== deviceRevision) return;
      const s = run;
      let removed = null, routingChanged = false;
      for (const [select, kind, fallback] of [[micDevice, "audioinput", "Microphone"], [outputDevice, "audiooutput", "Output"]]) {
        const before = select.value;
        const named = devices.filter(v => v.kind === kind && v.deviceId && !["default","communications"].includes(v.deviceId));
        const choices=[["","System default"],...named.map((d,i)=>[d.deviceId,d.label||fallback+" "+(i+1)])];
        window.voxSelect.sync(select,choices);
        if (before && !select.value) routingChanged = true;
        if (before && !select.value) {
          departedDevices.add(select);
          if(select===micDevice&&!s)inputCheckRouteChanged("Selected microphone is unavailable.");
        }
        if (s) {
          const id = kind === "audioinput" ? s.inputId : s.outputId;
          if (id && !named.some(d => d.deviceId === id)) removed = fallback;
        }
      }
      outputDevice.disabled = !outputSupported();
      paintDeviceHint();paintInputCheck();
      if (removed) trackEnd(s, removed + " disconnected. Choose a device and start again.");
      if (echoRouteRefresh) {
        echoRouteRefresh=false;
        // Re-read only the current foreground track after resolving device
        // removal. A completed check, held call or pending grant has none.
        if(run?.stream)showEchoEvidence(run.stream,"call");
        else if(calibration?.tap&&!calibration.cancelled&&calibration.stream)showEchoEvidence(calibration.stream,"check");
      }
      if (routingChanged) {
        // Removing a choice via enumeration doesn't dispatch the select's change event.
        // Invalidate the pending grant before the browser can attach the missing device.
        if (!s) cancelPendingStartForSelection?.();
        emit("audio-routing");
      }
    } catch { /* Authorization or device enumeration can be unavailable before starting. */ }
  }
  function sendInterrupt(s, epoch) {
    return control(s, async () => {
      if (epoch !== s.gate) return;
      const result = await action("interrupt", {session:s.token});
      if (s === run) s.generation = Math.max(s.generation, result.turn);
    });
  }
  function recover(s) {
    if (s !== run || s.recovery) return s.recovery;
    s.gate++; s.block = true; s.transportDown = true; s.replayCache=null;
    clearAudio(s);clearCapture(s);clearReview(s);s.turnVoice=null;
    show("Connecting", "Reconnecting. Interrupted replies won’t replay.");
    s.recovery = (async () => {
      await s.control.catch(() => {});
      for (const wait of [250, 750, 1500]) {
        await delay(wait);
        if (s !== run) return false;
        try {
          await sendInterrupt(s, s.gate);
          if (s !== run) return false;
          s.block = false; s.transportDown = false;
          show("Listening", "Connection restored. Speak again when ready.");
          return true;
        } catch (e) {
          if (/session ended|conversation is closed/i.test(e.message)) break;
        }
      }
      await stopRun("Connection lost. Start a new conversation when the local app is ready.");
      return false;
    })().finally(() => { s.recovery = null; });
    return s.recovery;
  }
  function onSpeech(s, frame) {
    if (s !== run || s.transportDown || s.replaying || s.held || s.waitReview || s.userMuted) return;
    const phase = state.dataset.phase;
    let energy = 0; for (const sample of frame) energy += sample * sample;
    const rms = Math.sqrt(energy / frame.length) / 32768;
    const now=performance.now();
    if(now-s.lastMeter>=100&&!document.hidden){
      s.lastMeter=now;
      meter.value=Math.min(1,rms*3);
      if(!s.nodes.size)drawWave(frame,32768);
      const clipping=frame.some(v=>Math.abs(v)>=32600);
      const label=clipping?"Clipping":rms>.018?"Signal":"Quiet";
      const level=$("micLevelState");
      if(level.textContent!==label)level.textContent=label;
    }
    const playing = phase === "Speaking" || s.nodes.size > 0;
    if (playing && !phones.checked) { s.loud = 0; s.pre = []; return; }
    s.pre.push(frame); if (s.pre.length > 9) s.pre.shift();
    const loud = rms > Math.max(playing ? .052 : .018, s.floor * 3.6);
    if (loud) s.lastVoice = performance.now();
    if (!s.chunk) {
      s.loud = loud ? s.loud + 1 : 0;
      if (!loud) s.floor = s.floor * .97 + Math.min(.025, rms) * .03;
      if (s.loud < 5) return;
      if (playing || phase === "Thinking" || phase === "Transcribing") {
        s.block = true; const epoch = ++s.gate; clearAudio(s);
        sendInterrupt(s, epoch).catch(() => { if (s === run) recover(s); });
      }
      s.chunk = s.pre.slice(); s.turnTiming = createTurnTiming(turnEnd.value);
      show("Listening", "Listening…");
      return;
    }
    s.chunk.push(frame);
    if (turnTimingFrame(s.turnTiming,loud,s.chunk.length)) flush(s);
    else s.caption?.observe(s.chunk,s.turnTiming.quiet,s.control);
  }
  function flush(s) {
    if (!s.chunk) return;
    const frames = s.chunk.slice(0, s.chunk.length - Math.max(0, s.turnTiming.quiet - 8));
    const lastVoice = s.lastVoice;
    clearCapture(s,frames.length>=16);
    if (frames.length >= 16) sendUtterance(s, frames, lastVoice);
    else {
      s.block = false;
      show("Listening", "That phrase was too short. Speak again.");
    }
  }
  function sendUtterance(s, frames, lastVoice) {
    const epoch = ++s.gate;
    s.block = true;clearAudio(s);s.waitReview=reviewOption.checked||s.asrVocabulary||!!s.caption;
    const captionReceipt=s.caption?.finish(s.control);
    const bytes = new Uint8Array(frames.length * 640);
    frames.forEach((frame, i) => {
      const view = new DataView(bytes.buffer, i * 640, 640);
      for (let j = 0; j < frame.length; j++) view.setInt16(j * 2, frame[j], true);
    });
    let raw = "";
    for (let i = 0; i < bytes.length; i += 8192) raw += String.fromCharCode(...bytes.subarray(i, i + 8192));
    show("Transcribing", "Processing your turn…");
    control(s, async () => {
      if (epoch !== s.gate) return;
      const capture=captionReceipt?await captionReceipt:null;
      if(s!==run||epoch!==s.gate)return;
      if(s.caption&&!capture){
        stopRun("Live captions could not finish. No message was sent to the character. Start again with captions off.");
        return;
      }
      s.caption?.clear();
      const result = await action("utterance", {session:s.token, pcm:btoa(raw),review:s.waitReview,
        ...(capture?{capture:capture.capture,turn:capture.turn}:{})});
      if (s !== run) return;
      s.generation = Math.max(s.generation, result.turn);
      if (epoch === s.gate) { s.turnVoice = lastVoice; s.block = false; }
    }).catch(() => { if (s === run) recover(s); });
  }
  async function processEvent(s, event, pollMs) {
    if (s !== run || event.turn !== s.generation || s.block) return;
    if (event.type === "thinking" || event.type === "transcribing") {
      show(event.type === "thinking" ? "Thinking" : "Transcribing",
        event.type === "thinking" ? "Preparing a reply…" : "Processing your turn…");
    } else if(event.type==="review"){
      if(!s.waitReview)return;
      s.reviewTurn=event.turn;
      for(const track of s.stream?.getAudioTracks()||[])track.enabled=false;
      clearCapture(s);
      reviewText.value=event.text;reviewForm.hidden=false;
      reviewStatus.textContent="New speech is paused while you edit.";
      show("Review","Check what Dex Vox heard before it replies.");
      reviewText.scrollIntoView({block:"center"});
      reviewText.focus({preventScroll:true});
    } else if (event.type === "audio") {
      const epoch = s.gate;
      const decodeStarted=performance.now();
      const raw = Uint8Array.from(atob(event.wav), ch => ch.charCodeAt(0));
      const pcm = await s.audio.decodeAudioData(raw.buffer);
      const decodeMs=Math.round(performance.now()-decodeStarted);
      if (!valid(s, epoch, event.turn) || s.block) return;
      if (Math.abs(pcm.duration - event.samples / 24000) > .03) throw Error("Unverified reply audio.");
      if (s.playhead - s.audio.currentTime > 24) throw Error("Playback fell behind.");
      const node = s.audio.createBufferSource();
      node.buffer = pcm; node.connect(s.waveAnalyser||s.audio.destination);
      s.playhead = Math.max(s.audio.currentTime + .03, s.playhead);
      if (s.firstStart === null) {
        s.firstStart = s.playhead;
        s.firstStages = {browser_first_decode_ms:decodeMs,
          browser_first_audio_poll_ms:pollMs,
          browser_schedule_lead_ms:Math.max(0,Math.round((s.firstStart-s.audio.currentTime)*1000))};
      }
      if(s.replayParts){
        s.replaySamples+=event.samples;
        if(s.replaySamples<=24*24000)s.replayParts.push(pcm);
        else s.replayParts=null; // Do not retain a partial replay.
      }
      s.nodes.add(node); s.received += event.samples;
      node.onended = () => {
        node.disconnect(); s.nodes.delete(node);
        if (valid(s, epoch, event.turn) && !s.block) complete(s);
      };
      node.start(s.playhead); s.playhead += pcm.duration;
      show("Speaking", characterLabel() + " is speaking");
    } else if (event.type === "drained") {
      s.finish = event.samples; complete(s);
    } else if (event.type === "empty") {
      clearReview(s);show("Listening", "No speech detected. Try again.");
    } else if (event.type === "error") {
      clearAudio(s);clearReview(s);show("Listening",event.detail);
    }
  }
  function complete(s) {
    if (s.nodes.size || s.finish === null || s.received !== s.finish) return;
    const actual = s.finish, epoch = s.gate, turn = s.generation;
    const clock = s.audio.getOutputTimestamp?.();
    const ms = !clock?.performanceTime || !Number.isFinite(s.turnVoice) || s.firstStart === null ? null
      : Math.round(clock.performanceTime + 1000 * (s.firstStart - clock.contextTime) - s.turnVoice);
    // Browser stage timings are optional. A suspended tab or device can make
    // one clock interval exceed the receipt bound without changing played samples.
    const stages=s.firstStages&&Object.fromEntries(Object.entries(s.firstStages)
      .filter(([,value])=>Number.isInteger(value)&&value>=0&&value<=60000));
    const replayParts=s.replayParts;
    s.replayParts=[];s.replaySamples=0;
    s.finish = null; s.received = 0; s.firstStart = null; s.firstStages=null;
    control(s, async () => {
      if (!valid(s, epoch, turn)) return;
      // Commit playback and its optional estimate together; End still releases
      // all local devices immediately and waits only before closing the session.
      // Match the server’s first-audible limit, not the shorter stage limits.
      const estimate=Number.isInteger(ms)&&ms>0&&ms<=120000 ? ms : null;
      const receipt=await action("heard", {session:s.token,turn,samples:actual,ms:estimate,stages,display_dialogue:true});
      if (!valid(s, epoch, turn)) return;
      if(receipt.heard){
        s.replayCache=replayParts;
        showPassage(turn,receipt.dialogue);
        emit("heard",{session:s.token,turn});
      }
      show("Listening", "Listening…");
    }).catch(() => { if (s === run) recover(s); });
  }
  async function pump(s) {
    while (s === run) {
      let epoch=s.gate;
      try {
        if(s.held){await s.holdWait;continue;}
        if (s.recovery && !(await s.recovery)) break;
        epoch=s.gate;
        const pollStart=performance.now();
        const data = await action("poll", {session:s.token,cursor:s.cursor});
        const pollMs=Math.round(performance.now()-pollStart);
        if (s !== run) return;
        if (epoch !== s.gate) continue;
        if (data.closed) break;
        if (s.block && data.events.length) {
          // A poll may reach the server before the utterance ACK. Don't consume
          // out-of-order events while the client's reply ID is unresolved.
          await delay(35); continue;
        }
        if (!s.block && data.turn > s.generation) {
          clearAudio(s); s.generation = data.turn;
        }
        for (const event of data.events) await processEvent(s, event,pollMs);
        if (epoch === s.gate) s.cursor = data.cursor;
      } catch {
        if(s!==run)return;
        // Interrupt advances the client gate even when a poll is still in
        // flight. A failure from that old request cannot recover a new turn.
        if(s.held||epoch!==s.gate)continue;
        if (!(await recover(s))) break;
      }
    }
    if (s === run) await stopRun("Conversation ended. Mic off.");
  }
  function characterLabel() { return cast.find(c => c.id === character)?.name || "Character"; }
  function startMicError(error) {
    if (error.name==="NotAllowedError"||error.name==="SecurityError")
      return "Microphone off. Microphone access was denied. Allow it in your browser’s site settings, then try again.";
    if (error.name==="NotFoundError"||error.name==="OverconstrainedError")
      return "Microphone off. The selected microphone is unavailable. Reconnect it or choose another in Audio settings.";
    if (error.name==="NotReadableError"||error.name==="AbortError")
      return "Microphone off. The selected microphone could not open. Close other apps using it or choose another in Audio settings, then try again.";
    return "Microphone off. The browser could not open this microphone. Check your input in Audio settings and try again.";
  }
  function focusLiveStatus(){
    if(document.activeElement===state)return;
    const previous=state.getAttribute("tabindex");
    state.tabIndex=-1;
    state.focus({preventScroll:true});
    const restore=()=>{if(previous===null)state.removeAttribute("tabindex");else state.setAttribute("tabindex",previous);};
    if(document.activeElement===state)state.addEventListener("blur",restore,{once:true});
    else restore();
  }
  start.onclick = async () => {
    if (busy || run || calibration || window.voxLive.isTextStarting?.()) return;
    if(audioSelectionReviewPending()) {
      show("Mic off","A selected audio device disconnected. Choose a device or confirm System default in Audio settings.");
      return;
    }
    if (window.voxLive.isRoundtableBusy?.()) {
      show("Mic off","End the spoken round before starting Live Talk.");
      return;
    }
    // Disabling Start may blur it synchronously. Move only the focus it owns,
    // and do not reclaim focus after a person moves to another control.
    const ownedFocus=document.activeElement===start;
    const startedInFocus=focusView.hasAttribute("data-focus-mode");
    const revision = viewRevision;
    const stillOwnsFocus=(allowInitialBlur=false)=>{
      const focused=document.activeElement;
      return ownedFocus&&revision===viewRevision&&!focusView.hidden&&
        focusView.hasAttribute("data-focus-mode")===startedInFocus&&!document.querySelector("dialog[open]")&&
        (focused===state||focused===start||(allowInitialBlur&&
          (!focused||focused===document.body||focused===document.documentElement)));
    };
    busy = true; emit("opening",true); refresh(); show("Connecting", "Opening a local conversation…");
    if(stillOwnsFocus(true))focusLiveStatus();
    const chosen = character;
    let audio, stream, token, closing, selectionRevision, openingMicrophone=false, voiceRejected=false;
    const cancel=()=>disposePendingCapture(audio,stream);
    const closeUnusedSession=()=>{
      if(token&&!closing){
        const stillHere=revision===viewRevision||selectionRevision===viewRevision;
        closing=action("close",{session:token},!stillHere).catch(()=>{});
      }
      return closing;
    };
    const cancelForSelection=()=>{
      // getUserMedia cannot be aborted. Keep Start locked until its old request drains.
      invalidateCapture();
      selectionRevision=viewRevision;
      closeUnusedSession();
      show("Mic off","Audio selection changed. Dismiss any open microphone prompt before starting again.");
    };
    cancelPendingCapture=cancel;
    cancelPendingStartForSelection=cancelForSelection;
    try {
      $("player").pause();
      const inputId = micDevice.value, outputId = outputDevice.value;
      audio = new AudioContext(); await audio.resume();
      if (outputId && outputSupported()) await audio.setSinkId(outputId);
      if (revision !== viewRevision) throw Error("Start canceled.");
      const stillOpening=()=>revision===viewRevision&&chosen===character&&!$("talkView").hidden;
      let showedPreparation=false;
      const model=await window.voxLive.waitForModel?.(()=>{
        showedPreparation=true;
        show("Connecting","Preparing the conversation model. Mic off.");
      },stillOpening);
      if (!stillOpening()) throw Error("Character or view changed. Start again.");
      if(showedPreparation)show("Connecting","Opening a local conversation…");
      const settings = window.voxLive.selectedOptions?.() || {};
      const preview=captionAvailable&&captionCheck.checked;
      const vocabulary=window.voxLive.requestVocabulary?.()===true;
      if(preview&&(settings.no_history!==true||vocabulary||settings.recap_id)){
        throw Error("Live captions require no history and spelling hints off.");
      }
      const live = await action("start", {...settings,...(model?{model}:{}),speaker:chosen,text_only:false,asr_vocabulary:vocabulary,
        ...(preview?{caption_preview:true}:{})});
      token=live.session;
      if(preview&&live.caption_preview!==true)throw Error("This service could not enable live captions.");
      if (revision !== viewRevision || chosen !== character || $("talkView").hidden) throw Error("Character or view changed. Start again.");
      if(audioSelectionReviewPending())throw Error("Review the disconnected audio devices in Audio settings.");
      openingMicrophone=true;
      stream = await microphone(inputId);
      openingMicrophone=false;
      if (revision !== viewRevision || chosen !== character || $("talkView").hidden) throw Error("Character or view changed. Start again.");
      if (audio.sampleRate < 16000) throw Error("This device’s microphone sample rate is not supported.");
      await audio.audioWorklet.addModule("/capture.js");
      if (revision !== viewRevision || chosen !== character || $("talkView").hidden) throw Error("Character or view changed. Start again.");
      const s={token,asrVocabulary:live.asr_vocabulary===true,model:live.model,inference_preset:live.inference_preset,inference_options:live.inference_options,inputId,outputId,nodes:new Set(),cursor:0,generation:0,gate:0,block:false,
        control:Promise.resolve(),floor:.004,loud:0,turnTiming:null,pre:[],chunk:null,lastVoice:null,turnVoice:null,
        firstStart:null,received:0,finish:null,replayCache:null,replayParts:[],replaySamples:0,replaying:false};
      if(preview){
        s.caption=new window.DexVoxCaptionPreview({request:action,session:token,
          currentTurn:()=>s.generation,current:()=>s===run&&!s.held&&!s.transportDown,display:displayCaption});
        captionCheck.checked=false;
      }
      attachCapture(s,audio,stream);
      s.opened=performance.now();s.lastMeter=-Infinity;stamp(s);
      meter.value=0;$("micLevelState").textContent="Quiet";
      s.clockTimer=setInterval(()=>stamp(s),1000);
      run=s;
      emit("live", {session:token,asr_vocabulary:s.asrVocabulary,model:live.model,inference_preset:live.inference_preset,inference_options:live.inference_options,session_mode:live.session_mode,text_only:false,no_history:live.no_history});
      show("Listening","Listening…"); pump(s); enumerateDevices();
    } catch (e) {
      cancel();
      const cleanup=closeUnusedSession();
      if(selectionRevision!==undefined){
        await cleanup;
        if(selectionRevision===viewRevision)show("Mic off","Audio selection changed. Start again to use it.");
      }
      voiceRejected=e.code==="voice_not_ready" && revision===viewRevision && chosen===character;
      if(revision===viewRevision){
        show("Mic off",openingMicrophone?startMicError(e):
          e.name==="NotFoundError"||e.name==="NotAllowedError"||e.name==="OverconstrainedError"
            ?"Microphone off. The selected playback device is unavailable. Check Playback in Audio settings and try again."
            :e.message);
        // Chrome/Brave may fail locally after the host issued a session token. Start
        // remains locked while closing that abandoned session; never auto-retry.
        await cleanup;
      }
    } finally {
      if(cancelPendingCapture===cancel)cancelPendingCapture=null;
      if(cancelPendingStartForSelection===cancelForSelection)cancelPendingStartForSelection=null;
      busy = false;emit("opening",false);
      if (voiceRejected) emit("voice-unready",chosen);
      else if (run) {
        refresh();
        if(run.token===token&&stillOwnsFocus())end.focus({preventScroll:true});
      }
      else { start.disabled = !available || !supported() || !!calibration || !voiceReady(); paintInputCheck(); }
      if(!run&&!startedInFocus&&stillOwnsFocus()&&!start.disabled&&!start.hidden)start.focus({preventScroll:true});
    }
  };
  end.onclick = () => {
    const ownedFocus=document.activeElement===end;
    const waiting=run?.awaitingResumeMic===true;
    invalidateCapture();
    if(waiting)run.resumeDismissRevision=viewRevision;
    stopRun(waiting
      ?"Conversation ended. Microphone off. Dismiss the browser microphone prompt before starting again."
      :"Conversation ended. Mic off.");
    if(focusView.hasAttribute("data-focus-mode"))exitFocus.focus();
    else if(ownedFocus&&!focusView.hidden&&!document.querySelector("dialog[open]")){
      // The clicked End button is now hidden. A permission prompt or voice
      // change can still keep Start disabled; the live status is the fallback.
      if(!start.disabled&&!start.hidden)start.focus({preventScroll:true});
      else focusLiveStatus();
    }
  };
  finishTurn.onclick = () => { if (run) flush(run); };
  mute.onclick=()=>{
    const s=run;
    if(!s||s.held||s.transportDown||!s.stream)return;
    s.userMuted=!s.userMuted;
    for(const track of s.stream.getAudioTracks())track.enabled=!s.userMuted&&!s.waitReview;
    if(s.userMuted){
      s.caption?.mute();
      clearCapture(s,true);
      if(!s.nodes.size)drawWave(null);
      meter.value=0;$("micLevelState").textContent="Muted";
    }else $("micLevelState").textContent=s.waitReview?"Mic paused":"Quiet";
    // Preserve the playback phase and running reply; this is not Hold. While listening, say the mic is muted.
    const listening=state.dataset.phase==="Listening";
    show(state.dataset.phase,listening?(s.userMuted?"Microphone muted. The character can’t hear you. Unmute to talk.":"Listening…"):state.textContent);
  };
  hold.onclick=async()=>{
    const s=run;if(!s||s.held||s.transportDown)return;
    s.held=true;s.block=true;s.gate++;s.replayCache=null;
    s.holdReady=false;s.holdWait=new Promise(resolve=>{s.unhold=resolve;});
    clearAudio(s);clearCapture(s);clearReview(s,false);releaseCapture(s);
    clearEchoEvidence("call");
    meter.value=0;$("micLevelState").textContent="Mic off";
    show("On hold","On hold. Microphone off.");
    try{
      await control(s,async()=>{
        const result=await action("hold",{session:s.token});
        if(s!==run)return;
        s.generation=result.turn;s.holdReady=true;
        show("On hold","On hold. Microphone off. Resume within 90 seconds.");
        resume.focus();
      });
    }catch{if(s===run)stopRun("Couldn’t hold the connection. Microphone off; start a new conversation.");}
  };
  resume.onclick=async()=>{
    const s=run;if(!s?.held||!s.holdReady||s.resuming||busy)return;
    const revision=viewRevision;
    s.resuming=true;
    // A permission prompt can outlive this session. Keep a second Start (and
    // other microphone actions) locked until the old grant and host close drain.
    busy=true;emit("opening",true);
    show("On hold","Resuming. Microphone off until ready.");
    let audio,stream;
    const cancel=()=>disposePendingCapture(audio,stream);
    cancelPendingCapture=cancel;
    try{
      audio=new AudioContext();await audio.resume();
      const result=await control(s,()=>action("resume",{session:s.token}));
      if(s!==run)throw Error("Conversation already ended.");
      s.generation=result.turn;
      if(s.outputId&&outputSupported())await audio.setSinkId(s.outputId);
      await audio.audioWorklet.addModule("/capture.js");
      if(s!==run)throw Error("Conversation already ended.");
      s.awaitingResumeMic=true;
      stream=await microphone(s.inputId);
      s.awaitingResumeMic=false;
      if(s!==run)throw Error("Conversation already ended.");
      if(audio.sampleRate<16000)throw Error("This device’s microphone sample rate is not supported.");
      attachCapture(s,audio,stream);
      s.held=false;s.block=false;s.resuming=false;s.holdReady=false;s.unhold();
      $("micLevelState").textContent=s.userMuted?"Muted":"Quiet";
      show("Listening",s.userMuted?"Resumed. Microphone muted.":"Resumed. Listening…");
      hold.focus();
    }catch(e){
      cancel();
      if(s===run)stopRun(s.awaitingResumeMic
        ?"Couldn’t resume. "+startMicError(e)+" Start a new conversation when ready."
        :"Couldn’t resume. Microphone off. Check local services, then start a new conversation.");
    }finally{
      s.awaitingResumeMic=false;
      if(cancelPendingCapture===cancel)cancelPendingCapture=null;
      const closed=await s.resumeClose;
      busy=false;emit("opening",false);
      const sameView=revision===viewRevision||s.resumeDismissRevision===viewRevision;
      refresh(sameView);
      if(!run&&sameView){
        if(closed===false)show("Mic off","Microphone off. The paired host couldn’t confirm the close. Check local services before starting a new conversation.");
        else if(s.resumeDismissRevision===viewRevision)
          show("Mic off","Conversation ended. Microphone off. You can start a new conversation.");
      }
    }
  };
  reviewForm.onsubmit=async event=>{
    event.preventDefault();
    const s=run;
    const corrected=reviewText.value.trim();
    if(!s||s.reviewTurn==null||s.block||!corrected)return;
    const epoch=s.gate,turn=s.reviewTurn;
    s.block=true;confirmReview.disabled=true;discardReview.disabled=true;
    try{
      await control(s,async()=>{
        if(!valid(s,epoch,turn))return;
        const result=await action("confirm-review",{session:s.token,turn,text:corrected});
        if(!valid(s,epoch,turn))return;
        s.generation=result.turn;s.turnVoice=null;s.block=false;
        clearReview(s);
        show("Thinking","Preparing a reply to the corrected message…");hold.focus();
      });
    }catch(e){
      if(s===run)stopRun("Couldn’t confirm the message. Microphone off. Nothing will resend automatically.");
    }
  };
  discardReview.onclick=async()=>{
    const s=run;if(!s||s.reviewTurn==null||s.block)return;
    const epoch=++s.gate;s.block=true;
    try{
      await sendInterrupt(s,epoch);
      if(valid(s,epoch)){
        clearReview(s);clearCapture(s);s.block=false;
        show("Listening","Draft discarded. Listening…");hold.focus();
      }
    }catch{if(s===run)stopRun("Couldn’t discard the draft. Microphone off.");}
  };
  replay.onclick = () => {
    const s=run;
    if(!s||!s.replayCache?.length||s.chunk||state.dataset.phase!=="Listening")return;
    s.replaying=true;
    clearCapture(s);
    let at=s.audio.currentTime+.03;
    for(const pcm of s.replayCache){
      const node=s.audio.createBufferSource();node.buffer=pcm;node.connect(s.waveAnalyser||s.audio.destination);
      s.nodes.add(node);
      node.onended=()=>{
        node.disconnect();s.nodes.delete(node);
        if(s===run&&s.replaying&&!s.nodes.size){
          s.replaying=false;show("Listening","Replay finished. Listening…");
        }
      };
      node.start(at);at+=pcm.duration;
    }
    meter.value=0;$("micLevelState").textContent="Replay";
    show("Replay","Replaying the last reply. New speech is ignored until it finishes.");
  };
  interrupt.onclick = async () => {
    const s = run;
    if (!s) return;
    if(s.replaying){clearAudio(s);clearCapture(s);show("Listening","Replay stopped. Listening…");return;}
    const epoch = ++s.gate;
    s.block = true;clearAudio(s);clearCapture(s);clearReview(s);
    try {
      await sendInterrupt(s, epoch);
      if (valid(s, epoch)) { s.block = false; show("Listening","Interrupted. Listening…"); }
    } catch { if (s === run) recover(s); }
  };
  for (const select of [micDevice, outputDevice]) select.addEventListener("change", () => {
    departedDevices.delete(select);
    paintDeviceHint();paintInputCheck();
    clearEchoEvidence();
    if(select===micDevice)inputCheckRouteChanged("Selected microphone changed.");
    if (run) stopRun("Audio selection changed. Start again to use it.");
    else cancelPendingStartForSelection?.();
  });
  outputDevice.disabled = !outputSupported();
  paintDeviceHint();
  media?.addEventListener("devicechange",()=>{
    clearEchoEvidence();
    echoRouteRefresh=true;
    enumerateDevices();
  });
  $("liveSettings").addEventListener("toggle", () => {
    if ($("liveSettings").open) { enumerateDevices();paintInputCheck(); }
    else abortInputCheck();
  });
  window.addEventListener("focus", enumerateDevices);
  window.addEventListener("pagehide", () => { invalidateCapture(); paintFocus(false); stopRun(null, true); });
  window.voxLive = {
    configure(enabled,cards,fixture=false,shelfEnabled=false,captionCapable=false) {
      available=enabled; cast=cards; testVoices=fixture; shelfAvailable=shelfEnabled;
      captionAvailable=captionCapable===true&&typeof window.DexVoxCaptionPreview==="function"; refresh();
    },
    character(id) {
      if (character === id) return;
      invalidateCapture(); stopRun(); character=id; refresh(); emit("character",id);
    },
    away() { invalidateCapture(); paintFocus(false); stopRun(); emit("away", null); },
    toTranscript,
    chamberMode,
    handoffRevision:()=>viewRevision,
    hasConversation:()=>!!(run||busy||window.voxLive.isTextActive?.()||window.voxLive.isTextStarting?.()),
    isCalibrating:()=>!!calibration,
    audioSelectionReviewPending,
    refreshInputCheck:paintInputCheck
  };
})();
