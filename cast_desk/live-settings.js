"use strict";
(()=>{
  const byId=id=>document.getElementById(id);
  const api=(part,args={},signal=part==="live/prepare-model"?AbortSignal.timeout(90000):undefined)=>fetch("/api/"+part,{method:"POST",signal,headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},body:JSON.stringify(args)}).then(async r=>{
    const data=await r.json();if(!r.ok)throw Object.assign(Error(data.error||"Dex Vox could not complete that action."),{httpStatus:r.status});return data;
  });
  const el=(tag,text)=>{const v=document.createElement(tag);if(text)v.textContent=text;return v;};
  function button(root,title,fun){const b=el("button",title);b.type="button";b.onclick=fun;root.append(b);return b;}
  function field(root,title,tag,id){const label=el("label",title+" "),v=el(tag);if(id)v.id=id;label.append(v);root.append(label);return v;}
  function download(name,data){
    const u=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)+"\n"],{type:"application/json"}));
    const a=el("a");a.download=name;a.href=u;a.click();setTimeout(()=>URL.revokeObjectURL(u),1500);
  }
  const root=byId("liveAdvancedSettings");
  if(!root)return;
  const msg=el("p");msg.setAttribute("role","status");
  const modelPane=byId("modelSettings"), modelRoot=byId("modelControls");
  const models=field(modelRoot,"Model for the next conversation","select","liveModel");
  const defaultOpt=el("option","Configured default");defaultOpt.value="";models.append(defaultOpt);
  const presets=field(modelRoot,"Reply length","select","liveInferencePreset");
  const presetLabels={standard:"Standard",quick:"Quick",extended:"More room"};
  for(const [value,label] of Object.entries(presetLabels)){
    const option=el("option",label);option.value=value;presets.append(option);
  }
  const presetHint=el("p","Quick allows a shorter model reply; More room allows extra detail. The model and voice do not change.");
  presetHint.className="hint";presetHint.id="liveInferenceHelp";presets.setAttribute("aria-describedby",presetHint.id);modelRoot.append(presetHint);
  const effectiveModel=el("p");effectiveModel.className="hint";effectiveModel.id="liveEffectiveInference";
  effectiveModel.setAttribute("role","status");effectiveModel.hidden=true;
  const modelHome=document.createComment("active model location");modelRoot.append(modelHome,effectiveModel);
  let character=null, session=null, textRun=null, textStarting=false, textClosing=null, voiceStarting=false, lastReceipt=null, loadedRecaps=[], profileSerial=0;
  let privacyReady=false;
  const modelInfo=el("p","Choose an installed model to load it before you speak.");
  modelInfo.className="hint";modelInfo.setAttribute("role","status");modelRoot.append(modelInfo);
  let defaultModel=null, missingModel=null, catalogKnown=false, menuLoaded=false, listTask=null, preparing=null, wanted=null, prepared=null, expires=null, expiryTimer, catalogRevision=0;
  const MODEL_IDLE_MESSAGE="The model may be idle. Load it again, or start a conversation.";
  const stillWarm=()=>expires!==null&&Date.now()<expires.wall&&performance.now()<expires.monotonic;
  function refreshWarmStatus(){
    if(prepared===currentPick().key&&!preparing&&!stillWarm())modelInfo.textContent=MODEL_IDLE_MESSAGE;
  }
  window.addEventListener("focus",refreshWarmStatus);
  document.addEventListener("visibilitychange",()=>{if(!document.hidden)refreshWarmStatus();});
  const missingPick=()=>Boolean(missingModel&&models.value===missingModel);
  const missingNotice=()=>missingModel+" is no longer installed. Choose another model before starting.";
  const currentModel=()=>missingPick()?null:models.value||defaultModel;
  function currentPick(){
    const model=currentModel(),preset=presets.value;
    return {model,preset,key:JSON.stringify([model,preset])};
  }
  const textActivity=()=>window.dispatchEvent(new Event("vox:text-activity"));
  function syncModelControls(){
    const active=session||textRun;
    models.disabled=presets.disabled=spelling.disabled=mode.disabled=!!active||textStarting||!!textClosing||voiceStarting;
    // During a voice-to-text handoff the voice panel detaches first.
    // The active host receipt, not that intermediate reset, owns the picker.
    if(active && Object.hasOwn(modeLabels,active.session_mode))mode.value=active.session_mode;
    modeEffective.hidden=!active;
    modeEffective.textContent=active?"Current purpose: "+(modeLabels[active.session_mode]||"Conversation")+".":"";
    loadAgain.hidden=models.disabled||!menuLoaded||missingPick();
    effectiveModel.hidden=!active;
    const preset=presetLabels[active?.inference_preset],options=active?.inference_options;
    effectiveModel.textContent=!active?"":(active.model?"Active model: "+active.model+". ":"")
      +(preset&&Number.isInteger(options?.num_predict)?"Reply length: "+preset+" (up to about "+Math.round(options.num_predict*.75)+" words)."
        :"The host did not confirm a reply length.");
    window.voxLive.refreshInputCheck?.();
  }
  const loadAgain=button(modelRoot,"Load selected model",()=>prepare(true));
  loadAgain.hidden=true;
  const refreshModels=button(modelRoot,"Refresh installed models",()=>listModels(true));
  async function listModels(explicit=false){
    if(listTask)return listTask;
    refreshModels.disabled=true;
    if(explicit){
      // A refresh can reveal a removed or replaced model under the same name.
      // Never carry a prior ready receipt across the fresh catalog boundary.
      catalogRevision++;
      prepared=null;expires=null;wanted=null;clearTimeout(expiryTimer);
      catalogKnown=false;
      modelInfo.textContent="Checking installed models…";
    }
    listTask=(async()=>{
      try{
        const names=await api("live/models",{},AbortSignal.timeout(8000));
        const selected=models.value;
        defaultModel=names.default;
        const choices=[
          ["",defaultModel?"Default · "+defaultModel:"No verified default model"],
          ...names.installed.filter(name=>name!==defaultModel&&name!==defaultModel+":latest").map(name=>[name,name])
        ];
        missingModel=selected&&!names.installed.includes(selected)&&selected!==defaultModel?selected:null;
        if(selected&&!choices.some(([id])=>id===selected))
          choices.push([selected,missingModel?selected+" · not installed":selected]);
        window.voxSelect.sync(models,choices);
        menuLoaded=names.installed.length>0;
        if(missingPick())modelInfo.textContent=missingNotice();
        else if(explicit||!preparing&&(!prepared||prepared!==currentPick().key))modelInfo.textContent=menuLoaded
          ?"Choose a model to load it before you speak.":"No local model is configured.";
        syncModelControls();
        catalogKnown=true;
        return true;
      }catch(error){modelInfo.textContent=error.message;return false;}
      finally{refreshModels.disabled=false;listTask=null;}
    })();
    return listTask;
  }
  async function prepare(force=false,duringStartup=false){
    if(session||textRun||models.disabled&&!duringStartup)return;
    if(listTask&&!(await listTask))return;
    if(!catalogKnown&&!(await listModels()))return;
    if(session||textRun||models.disabled&&!duringStartup)return;
    if(missingPick()){modelInfo.textContent=missingNotice();return;}
    const choice=currentPick();if(!choice.model)return;
    if(!force&&!preparing&&prepared===choice.key&&stillWarm())return;
    wanted=choice;
    if(preparing){
      modelInfo.textContent="Preparing "+choice.model+"…";
      return preparing;
    }
    preparing=(async()=>{
      while(wanted){
        const {model,preset,key}=wanted;wanted=null;
        const observedCatalog=catalogRevision;
        // Another request can change which model is loaded even if it later
        // fails. Only a fresh confirmation can restore the ready indicator.
        prepared=null;expires=null;clearTimeout(expiryTimer);
        modelInfo.textContent="Preparing "+model+"…";
        try{
          const requestClock={wall:Date.now(),monotonic:performance.now()};
          const result=await api("live/prepare-model",{model,...(preset==="standard"?{}:{inference_preset:preset})});
          if(observedCatalog!==catalogRevision)continue;
          if(result.loaded!==model&&result.loaded!==model+":latest")throw Error("The selected model was not confirmed.");
          if(result.inference_preset!==preset)throw Error("The reply length was not confirmed.");
          if(!Number.isInteger(result.idle_seconds)||result.idle_seconds<1||result.idle_seconds>90)
            throw Error("The paired host did not confirm how long the model stays ready.");
          const wall=Date.now(), mono=performance.now();
          // Count the entire round trip conservatively; a slow receipt cannot
          // claim a fresh warm window. Wall time also catches host sleep.
          const windowMs=Math.max(0,Math.min(80000,result.idle_seconds*1000-
            Math.max(wall-requestClock.wall,mono-requestClock.monotonic)-500));
          prepared=key;expires={wall:wall+windowMs,monotonic:mono+windowMs};
          if(windowMs>0)expiryTimer=setTimeout(refreshWarmStatus,Math.ceil(windowMs));
          if(wanted?.key===key)wanted=null;
          if(currentPick().key===key&&!wanted)modelInfo.textContent=windowMs>0
            ?model+" · Ready to talk"+(preset==="standard"?"":" · "+presetLabels[preset])
            :MODEL_IDLE_MESSAGE;
        }catch(error){
          if(observedCatalog!==catalogRevision)continue;
          if(wanted?.key===key)wanted=null;
          if(currentPick().key===key&&!wanted)modelInfo.textContent="Couldn’t load "+model+". "+error.message;
        }
      }
    })();
    try{await preparing;}finally{preparing=null;}
  }
  models.onchange=()=>{syncModelControls();void prepare();};
  presets.onchange=()=>prepare();
  modelPane.addEventListener("toggle",()=>{if(modelPane.open&&!menuLoaded)listModels();});
  // Prepare only after an explicit conversation start or model choice. Loading
  // the page, checking services, and opening settings must stay passive.
  window.voxLive.waitForModel=async (onWait,isCurrent=()=>true)=>{
    if(!isCurrent())return;
    if(!catalogKnown){
      onWait?.();
      const listed=await listModels();
      if(!isCurrent())return;
      if(!listed)throw Error("Couldn’t check the conversation model. Try starting again.");
    }
    if(missingPick())throw Error(missingNotice());
    const choice=currentPick();
    if(!choice.model)return; // Let the host report its unconfigured/fixture state.
    if(preparing||prepared!==choice.key||!stillWarm()){
      onWait?.();
      await prepare(false,true);
    }
    if(!isCurrent())return;
    if(currentPick().key!==choice.key)throw Error("The model selection changed. Start again.");
    if(prepared!==choice.key||!stillWarm())throw Error(modelInfo.textContent+" Try starting again.");
    return choice.model;
  };
  const hintHolder=el("div");
  const spelling=field(hintHolder,"Use saved spellings for speech recognition","input","liveSpellingHints");
  spelling.type="checkbox";
  const spellingNote=el("p","Use written forms from this character’s Pronunciations for the next conversation. You’ll review each recognized message before sending.");
  spellingNote.className="hint";spellingNote.id="liveSpellingHelp";spelling.setAttribute("aria-describedby",spellingNote.id);
  hintHolder.append(spellingNote);
  byId("reviewSpeech").closest("label").after(hintHolder);
  let usedSpelling=false;
  window.voxLive.requestVocabulary=()=>spelling.checked;
  window.addEventListener("vox:live",e=>{
    if(e.detail)usedSpelling=e.detail.asr_vocabulary===true;
    else if(usedSpelling){usedSpelling=false;spelling.checked=false;}
  });
  window.addEventListener("vox:character",()=>{spelling.checked=false;});
  const mode=field(root,"Purpose of the next conversation","select","liveSessionMode");
  const modeLabels={neutral:"Conversation",reflect:"Reflect",challenge:"Challenge a premise",rehearse:"Practice an exchange"};
  for(const [id,label] of Object.entries(modeLabels)){
    const option=el("option",label);option.value=id;mode.append(option);
  }
  const modeHelp=el("p","The purpose changes how the character responds, not their identity, voice, or privacy settings.");
  modeHelp.className="hint";modeHelp.id="liveSessionModeHelp";mode.setAttribute("aria-describedby",modeHelp.id);
  const modeEffective=el("p");modeEffective.className="hint";modeEffective.id="liveSessionModeEffective";
  modeEffective.setAttribute("role","status");modeEffective.hidden=true;
  root.append(modeHelp,modeEffective);
  window.addEventListener("vox:character",()=>{mode.value="neutral";});
  const noHistory=field(root,"Use no history when starting a conversation","input","liveNoHistory");noHistory.type="checkbox";noHistory.checked=noHistory.disabled=true;
  const startPrivate=()=>!privacyReady||noHistory.checked;
  const recap=field(root,"Continuity notes for new conversations with this character","select","liveRecap");
  const privacyState=el("p");privacyState.className="hint";privacyState.id="livePrivacyState";
  privacyState.setAttribute("role","status");
  noHistory.setAttribute("aria-describedby",privacyState.id);
  const privacyHome=document.createComment("privacy status location");
  const modeHome=document.createComment("session purpose location");
  modeEffective.before(modeHome);root.append(privacyHome,privacyState);
  const recapPreview=el("p");recapPreview.hidden=true;recapPreview.style.overflowWrap="anywhere";root.append(recapPreview);
  const details=el("details");details.append(el("summary","Edit this character’s private profile"));root.append(details);
  const prompt=field(details,"Character instructions","textarea","profilePrompt");
  const terms=field(details,"Pronunciations: one per line, written = spoken","textarea","profilePronunciations");
  const defaultPrivate=field(details,"Default to no history","input","profileNoHistory");defaultPrivate.type="checkbox";
  const profileWrites=new Map();
  function paintProfileEditor(){
    const ready=styleView?.profileLoaded===true;
    prompt.disabled=terms.disabled=defaultPrivate.disabled=!ready;
    saveProfile.disabled=!ready||profileWrites.has(character);
  }
  const saveProfile=button(details,"Save character settings",async()=>{
    const view=styleView,speaker=character;
    if(!speaker||view?.speaker!==speaker||!view.profileLoaded||profileWrites.has(speaker))return;
    const draft={prompt:prompt.value,terms:terms.value,privateDefault:defaultPrivate.checked,activePrivacy:noHistory.checked};
    const isCurrent=()=>styleView===view&&character===speaker;
    let finishWrite;
    profileWrites.set(speaker,new Promise(resolve=>{finishWrite=resolve;}));paintProfileEditor();
    try{
      const pronunciation=draft.terms.split("\n").filter(l=>l.trim()).map(line=>{
        const i=line.indexOf("=");if(i<1)throw Error("Use written = spoken for each pronunciation.");
        return {text:line.slice(0,i).trim(),spoken:line.slice(i+1).trim()};
      });
      const saved=await api("profile/update",{speaker,settings:{prompt:draft.prompt,pronunciation,no_history:draft.privateDefault}},AbortSignal.timeout(10000));
      if(!isCurrent())return;
      if(typeof saved?.prompt!=="string"||!Array.isArray(saved.pronunciation)||typeof saved.no_history!=="boolean")
        throw Error("Dex Vox did not confirm the saved character settings.");
      noteSavedRehearsalRules(speaker,saved.pronunciation,true);
      // Normalize only fields that have not been edited during this save.
      // Its receipt must never reload another character or a newer draft.
      if(prompt.value===draft.prompt)prompt.value=saved.prompt;
      if(terms.value===draft.terms)terms.value=saved.pronunciation.map(x=>x.text+" = "+x.spoken).join("\n");
      if(defaultPrivate.checked===draft.privateDefault)defaultPrivate.checked=saved.no_history;
      if(!session&&!textRun&&!voiceStarting&&!textStarting&&!textClosing&&noHistory.checked===draft.activePrivacy){
        noHistory.checked=saved.no_history;
        paintActivation();loadBookmarks();
      }
      await loadCharacterRevisions();
      if(isCurrent())msg.textContent="Character settings saved. New conversations use these changes.";
    }catch(error){if(isCurrent())msg.textContent=error.message;}
    finally{profileWrites.delete(speaker);finishWrite();paintProfileEditor();}
  });
  const cadence=field(details,"Reply style for the next conversation","select","responsePolicy");
  cadence.parentElement.className="full";
  const styles={standard:"Standard",brief:"Brief and direct",deliberate:"Measured and deliberate"};
  addRecapChoice(cadence,"Reply style not loaded","");
  for(const [value,name] of Object.entries(styles))addRecapChoice(cadence,name,value);
  const styleStatus=el("p");styleStatus.id="responsePolicyStatus";
  styleStatus.className="hint";styleStatus.setAttribute("role","status");
  cadence.setAttribute("aria-describedby",styleStatus.id);
  const styleWrites=new Set();
  let styleView=null;
  const saveStyle=button(details,"Save reply style",async()=>{
    const speaker=character;
    if(!styleView?.ready||styleView.speaker!==speaker||styleWrites.has(speaker)||
        !Object.hasOwn(styles,cadence.value))return;
    const choice=cadence.value;
    styleWrites.add(speaker);paintStyle();
    styleStatus.textContent="Saving reply style…";
    try{
      const saved=await api("profile/response-policy",{speaker,response_policy:choice},AbortSignal.timeout(8000));
      if(saved.response_policy!==choice)throw Error("Dex Vox did not confirm that reply style.");
      if(styleView?.speaker===speaker){
        styleView.revision++;
        styleView.ready=true;
        cadence.value=choice;
        retryStyle.hidden=true;
        styleStatus.textContent="Reply style saved. It applies to new conversations and does not change the voice.";
      }
    }catch(error){
      if(styleView?.speaker===speaker)
        styleStatus.textContent=(error.name==="TimeoutError"?"Dex Vox did not confirm this save.":error.message)+" Try saving again.";
    }finally{styleWrites.delete(speaker);paintStyle();}
  });
  const retryStyle=button(details,"Retry loading reply style",async()=>{
    if(!styleView||styleView.ready||retryStyle.hidden)return;
    const failedView=styleView;
    retryStyle.hidden=true;
    styleStatus.textContent="Loading this character’s reply style…";
    try{
      await loadProfile({refreshSettings:!failedView.profileLoaded});
      if(styleView===failedView&&failedView.ready&&msg.textContent===failedView.initialError)msg.textContent="";
    }catch{}
  });
  retryStyle.hidden=true;
  details.append(styleStatus);
  function paintStyle(){
    cadence.disabled=saveStyle.disabled=!styleView?.ready||styleWrites.has(styleView.speaker);
  }
  function startStyleView(speaker){
    styleView={speaker,revision:0,ready:false};
    cadence.value="";
    retryStyle.hidden=true;
    styleStatus.textContent="Loading this character’s reply style…";
    paintStyle();
  }
  paintStyle();
  paintProfileEditor();
  const characterHistory=el("details");characterHistory.id="characterRevisionHistory";
  characterHistory.append(el("summary","Earlier instructions and pronunciations"));
  const historySelect=field(characterHistory,"Earlier version to compare","select","characterRevision");
  historySelect.parentElement.className="full";
  const historyStatus=el("p");historyStatus.setAttribute("role","status");
  const historyComparison=el("div");historyComparison.hidden=true;
  const historyBefore=field(historyComparison,"Earlier instructions and pronunciations","textarea","revisionOldText");
  const historyNow=field(historyComparison,"Current saved settings","textarea","revisionCurrentText");
  for(const input of [historyBefore,historyNow]){input.readOnly=true;input.rows=5;input.parentElement.className="full";}
  let revisionEpoch=0, chosenRevision=null, restoringRevision=false;
  function clearRevisionPreview(){
    revisionEpoch++;chosenRevision=null;historyComparison.hidden=true;historyBefore.value="";historyNow.value="";
    historyRestore.disabled=true;
  }
  const historyRestore=button(characterHistory,"Restore this saved version",async()=>{
    const receipt=chosenRevision,who=character;
    if(!receipt||restoringRevision||!confirm("Restore these instructions and pronunciations? Unsaved edits in the editor will be replaced. The voice and privacy settings will stay the same."))return;
    restoringRevision=true;historyRestore.disabled=true;
    try{
      const saved=await api("profile/restore-character-revision",{speaker:who,revision_id:receipt.id,expected_current:receipt.expected_current});
      if(character!==who)return;
      noteSavedRehearsalRules(who,saved?.pronunciation,true);
      await loadProfile({refreshSettings:true});await loadCharacterRevisions();
      historyStatus.textContent="Restored. The new settings apply when you start a conversation.";
    }catch(e){
      if(character===who){clearRevisionPreview();historyStatus.textContent=e.message;}
    }finally{restoringRevision=false;}
  });
  historyRestore.disabled=true;
  characterHistory.append(historyStatus,historyComparison,historyRestore);
  details.append(characterHistory);
  async function loadCharacterRevisions(){
    clearRevisionPreview();
    historySelect.replaceChildren();
    const first=el("option","Choose an earlier version");first.value="";historySelect.append(first);historySelect.disabled=true;
    if(!characterHistory.open||!character)return;
    const who=character,epoch=revisionEpoch;
    historyStatus.textContent="Loading saved versions…";
    try{
      const r=await api("profile/character-revisions",{speaker:who});
      if(epoch!==revisionEpoch||character!==who)return;
      for(const [i,revision] of r.revisions.entries()){
        const choice=el("option",String(i+1)+" · "+new Date(revision.saved_at).toLocaleString());choice.value=revision.id;historySelect.append(choice);
      }
      historySelect.disabled=!r.revisions.length;
      historyStatus.textContent=r.revisions.length?"Choose a version to compare it with current settings.":"No earlier versions yet.";
    }catch(e){if(epoch===revisionEpoch&&character===who)historyStatus.textContent=e.message;}
  }
  function formatRevision(s){
    const rules=s.pronunciation.map(row=>row.text+" = "+row.spoken).join("\n")||"None";
    return "Character instructions:\n"+s.prompt+"\n\nPronunciations:\n"+rules;
  }
  historySelect.onchange=async()=>{
    clearRevisionPreview();if(!character||!historySelect.value)return;
    const who=character,epoch=revisionEpoch;
    try{
      const r=await api("profile/preview-character-revision",{speaker:who,revision_id:historySelect.value});
      if(epoch!==revisionEpoch||character!==who)return;
      historyBefore.value=formatRevision(r.previous);historyNow.value=formatRevision(r.current);historyComparison.hidden=false;
      chosenRevision=r;historyRestore.disabled=!r.changed_fields.length;
      const labels={prompt:"character instructions",pronunciation:"pronunciations"};
      historyStatus.textContent=r.changed_fields.length?"Changes: "+r.changed_fields.map(x=>labels[x]).join(" and ")+".":"This version matches the current settings.";
    }catch(e){if(epoch===revisionEpoch&&character===who)historyStatus.textContent=e.message;}
  };
  characterHistory.addEventListener("toggle",loadCharacterRevisions);
  const portability=el("details");portability.id="portableSettings";
  portability.append(el("summary","Move reply settings between installations"),
    el("p","The file includes reply style by default. It never includes a voice, privacy preferences, recordings, notes or conversations."));
  const portablePrompt=field(portability,"Include private instructions","input","portablePrompt");portablePrompt.type="checkbox";
  const portableTerms=field(portability,"Include pronunciations","input","portableTerms");portableTerms.type="checkbox";
  const portableStatus=el("p");portableStatus.setAttribute("role","status");
  button(portability,"Download settings JSON",async()=>{
    const who=character;if(!who)return;
    const epoch=portableEpoch;
    try{
      const r=await api("profile/export-portable-settings",{speaker:who,
        include_instructions:portablePrompt.checked,include_pronunciation:portableTerms.checked});
      if(who!==character||portableEpoch!==epoch)return;
      download("dex-vox-reply-settings.json",r);
      portableStatus.textContent="Settings downloaded. Keep any private instructions in a private folder.";
    }catch(e){if(who===character&&portableEpoch===epoch)portableStatus.textContent=e.message;}
  });
  const portableFile=field(portability,"Choose a reply settings JSON file","input","portableFile");
  portableFile.type="file";portableFile.accept=".json,application/json";portableFile.parentElement.className="full";
  const portableCompare=el("div");portableCompare.hidden=true;
  const portableOld=field(portableCompare,"Current settings","textarea","portableCurrent");
  const portableNew=field(portableCompare,"Settings from file","textarea","portableIncoming");
  for(const box of [portableOld,portableNew]){box.readOnly=true;box.rows=4;box.parentElement.className="full";}
  let portableEpoch=0, portableReceipt=null, portableApplying=false;
  const previewPortable=button(portability,"Preview settings file",async()=>{
    const who=character,file=portableFile.files[0];discardPortablePreview();
    if(!who||!file||file.size>32768){portableStatus.textContent="Choose a settings JSON file up to 32 KiB.";return;}
    const epoch=portableEpoch;portableStatus.textContent="Checking the file…";
    try{
      let document;try{document=JSON.parse(await file.text());}
      catch{throw Error("Choose a valid Dex Vox settings JSON file.");}
      if(who!==character||portableEpoch!==epoch)return;
      const r=await api("profile/preview-portable-settings",{speaker:who,document});
      if(who!==character||portableEpoch!==epoch)return;
      portableReceipt={document,expected:r.expected_current};
      portableOld.value=formatPortableSettings(r.current);
      portableNew.value=formatPortableSettings(r.imported);
      portableCompare.hidden=false;portableApply.disabled=!r.changed_fields.length;
      portableStatus.textContent=r.changed_fields.length?"Review the change before applying. The current voice and privacy stay the same.":"These settings already match this character.";
    }catch(e){if(who===character&&portableEpoch===epoch)portableStatus.textContent=e.message;}
  });
  previewPortable.disabled=true;
  portability.append(portableStatus,portableCompare);
  const portableApply=button(portability,"Apply to this character",async()=>{
    const who=character,receipt=portableReceipt;if(!who||!receipt||portableApplying||
      !confirm("Apply this file to the selected character? Its existing voice and privacy do not change."))return;
    portableApplying=true;portableApply.disabled=true;
    const epoch=portableEpoch;
    try{
      const saved=await api("profile/apply-portable-settings",{speaker:who,document:receipt.document,expected_current:receipt.expected});
      noteSavedRehearsalRules(who,saved?.pronunciation,true);
      if(who!==character||portableEpoch!==epoch)return;
      resetPortable();await loadProfile({refreshSettings:true});await loadCharacterRevisions();
      portableStatus.textContent="Settings applied. New conversations use them.";
    }catch(e){
      if(who===character&&portableEpoch===epoch){discardPortablePreview();portableStatus.textContent=e.message;}
    }finally{portableApplying=false;}
  });
  portableApply.disabled=true;
  function formatPortableSettings(s){
    const names={standard:"Standard",brief:"Brief and direct",deliberate:"Measured and deliberate"};
    const rows=["Reply style: "+names[s.response_policy]];
    if(s.prompt!==undefined)rows.push("Character instructions:\n"+s.prompt);
    if(s.pronunciation!==undefined)rows.push("Pronunciations:\n"+(s.pronunciation.map(row=>row.text+" = "+row.spoken).join("\n")||"None"));
    return rows.join("\n\n");
  }
  function discardPortablePreview(){
    portableEpoch++;portableReceipt=null;portableApply.disabled=true;portableCompare.hidden=true;
    portableOld.value=portableNew.value="";
  }
  function resetPortable(){
    discardPortablePreview();portableFile.value="";previewPortable.disabled=true;portableStatus.textContent="";
    portablePrompt.checked=portableTerms.checked=false;
  }
  portableFile.onchange=()=>{discardPortablePreview();previewPortable.disabled=!portableFile.files.length;portableStatus.textContent="";};
  portability.addEventListener("toggle",()=>{if(!portability.open)resetPortable();});
  window.addEventListener("vox:away",resetPortable);
  window.addEventListener("pagehide",resetPortable);
  details.append(portability);
  const rehearsal=el("details");rehearsal.id="pronunciationRehearsal";
  rehearsal.append(el("summary","Check how this voice says a line"),
    el("p","Uses this character’s approved voice and saved pronunciations. Save edits above first. DexDiffusion may keep the generated clip."));
  details.append(rehearsal);
  const rehearsalInput=field(rehearsal,"Line to rehearse","input","rehearsalLine");
  rehearsalInput.type="text";rehearsalInput.maxLength=240;rehearsalInput.autocomplete="off";
  rehearsalInput.parentElement.className="full";
  const rehearsalStatus=el("p");rehearsalStatus.setAttribute("role","status");
  const rehearsalText=el("p");rehearsalText.className="rehearsal-result";rehearsalText.hidden=true;
  const rehearsalPlayer=el("audio");rehearsalPlayer.id="rehearsalPlayer";rehearsalPlayer.hidden=true;
  rehearsalPlayer.controls=true;rehearsalPlayer.preload="none";rehearsalPlayer.setAttribute("aria-label","Pronunciation rehearsal playback");
  let rehearsalUrl=null,rehearsalEpoch=0,rehearsing=false;
  let rehearsalRules=null,rehearsalNeedsNewClip=false;
  function noteSavedRehearsalRules(speaker,rules,confirmedWrite=false){
    if(speaker!==character||!Array.isArray(rules))return;
    const snapshot=JSON.stringify(rules.map(rule=>[rule.text,rule.spoken]));
    const previous=rehearsalRules?.speaker===speaker?rehearsalRules.snapshot:null;
    rehearsalRules={speaker,snapshot};
    if((previous!==null||confirmedWrite)&&previous!==snapshot&&(rehearsing||rehearsalUrl)){
      clearRehearsal();
      rehearsalNeedsNewClip=true;
      syncRehearsal();
    }
  }
  function clearRehearsal(removeDraft=false){
    rehearsalEpoch++;rehearsalNeedsNewClip=false;
    if(rehearsalUrl){
      rehearsalPlayer.pause();rehearsalPlayer.removeAttribute("src");rehearsalPlayer.load();
      URL.revokeObjectURL(rehearsalUrl);rehearsalUrl=null;
    }
    rehearsalText.textContent="";rehearsalText.hidden=true;rehearsalPlayer.hidden=true;
    rehearsalStatus.textContent="";
    if(removeDraft)rehearsalInput.value="";
  }
  function syncRehearsal(){
    const active=!!(session||textRun||textStarting||voiceStarting);
    if(active&&rehearsalUrl)clearRehearsal();
    rehearsalButton.disabled=active||rehearsing||!character||!rehearsalInput.value.trim();
    if(rehearsalNeedsNewClip)rehearsalStatus.textContent=rehearsing
      ?"Pronunciations changed. Waiting for the old render to finish; it won’t play."
      :"Pronunciations changed. Render this line again.";
  }
  const rehearsalSettings=byId("liveSettings");
  const retireClosedRehearsal=records=>{
    // Opening sets a boolean attribute that was absent; closing removes an
    // attribute that was present. Unlike `toggle`, these records preserve
    // the close even when the same disclosure reopens before delivery.
    if(records.some(record=>record.oldValue!==null))clearRehearsal();
  };
  const rehearsalScopes=new MutationObserver(retireClosedRehearsal);
  for(const container of [rehearsal,details,rehearsalSettings]){
    rehearsalScopes.observe(container,{attributes:true,attributeFilter:["open"],attributeOldValue:true});
  }
  const drainRehearsalClosures=()=>retireClosedRehearsal(rehearsalScopes.takeRecords());
  const rehearsalVisible=()=>rehearsal.open&&details.open&&rehearsalSettings.open&&!byId("talkView").hidden;
  const rehearsalButton=button(rehearsal,"Render a rehearsal",async()=>{
    drainRehearsalClosures();
    const speaker=character,line=rehearsalInput.value;
    if(!rehearsalVisible()||!speaker||!line.trim()||rehearsing||session||textRun||voiceStarting||textStarting)return;
    clearRehearsal();const epoch=rehearsalEpoch;
    rehearsing=true;syncRehearsal();rehearsalStatus.textContent="Rendering with the assigned voice…";
    // Shelf polls for up to 120 seconds, plus bounded verification, submission
    // and download calls. This retires the browser wait, not the host job.
    const receipt=AbortSignal.timeout(190000);
    try{
      const result=await api("profile/pronunciation-rehearsal",{speaker,text:line},receipt);
      drainRehearsalClosures();
      if(epoch!==rehearsalEpoch||speaker!==character||!rehearsalVisible())return;
      if(typeof result.wav!=="string"||result.wav.length>5_592_408)throw Error("The audio was not confirmed.");
      const bytes=Uint8Array.from(atob(result.wav),char=>char.charCodeAt(0));
      rehearsalUrl=URL.createObjectURL(new Blob([bytes],{type:"audio/wav"}));
      rehearsalText.textContent="Sent to the voice: "+result.spoken;
      rehearsalText.hidden=false;rehearsalPlayer.src=rehearsalUrl;rehearsalPlayer.hidden=false;
      rehearsalStatus.textContent="Ready to listen · "+result.voice;
    }catch(error){
      drainRehearsalClosures();
      if(epoch===rehearsalEpoch&&rehearsalVisible())rehearsalStatus.textContent=receipt.aborted
        ?"Didn’t receive the rehearsal audio in time. No retry was sent. Check DexDiffusion Job Center before rendering again."
        :error.message;
    }finally{rehearsing=false;syncRehearsal();}
  });
  rehearsalButton.disabled=true;
  rehearsal.append(rehearsalStatus,rehearsalText,rehearsalPlayer);
  rehearsalInput.oninput=()=>{clearRehearsal();syncRehearsal();};
  window.addEventListener("vox:away",()=>clearRehearsal(true));
  window.addEventListener("pagehide",()=>clearRehearsal(true));
  const recapSearch=field(details,"Find a saved recap","input","recapSearch");recapSearch.type="search";
  const recapEdit=field(details,"Recap to edit","select","recapEdit");
  const recapMatches=el("p");recapMatches.setAttribute("role","status");details.append(recapMatches);
  const recapName=field(details,"Recap name","input","recapName");
  const recapText=field(details,"Recap notes","textarea","recapText");
  recapSearch.maxLength=100;recapName.maxLength=70;recapText.maxLength=1600;
  const saveRecap=button(details,"Save recap",wrap(async()=>{
    const speaker=needCharacter();
    const result=await api("profile/save-recap",{speaker,name:recapName.value,text:recapText.value,recap_id:recapEdit.value||null});
    if(speaker!==character)return;
    await loadProfile({edit:result.id});
    msg.textContent="Continuity notes saved locally.";
  }));
  const removeRecap=button(details,"Remove selected recap",wrap(async()=>{
    const speaker=needCharacter();
    if(!recapEdit.value||!confirm("Remove this recap and its saved versions?"))return;
    await api("profile/remove-recap",{speaker,recap_id:recapEdit.value});
    if(speaker===character)await loadProfile({edit:""});
  }));
  const revisions=field(details,"Earlier version","select","recapRevisions");
  const revisionPreview=el("p");revisionPreview.hidden=true;revisionPreview.style.overflowWrap="anywhere";details.append(revisionPreview);
  const restore=button(details,"Restore this version",wrap(async()=>{
    const speaker=needCharacter(), selected=recapEdit.value, revision=revisions.value;
    if(!selected||!revision||!confirm("Restore this version as the current recap for future conversations?"))return;
    await api("profile/restore-recap",{speaker,recap_id:selected,revision_id:revision});
    if(speaker!==character)return;
    await loadProfile({edit:selected});
    msg.textContent="Recap restored. It will only be used when selected for a conversation.";
  }));
  button(details,"Export private character data",wrap(async()=>download("dex-vox-character.json",await api("profile/export",{speaker:needCharacter()}))));
  button(details,"Delete private character data",wrap(async()=>{
    const speaker=needCharacter();
    if(!confirm("Delete this character’s private settings, recaps, and older text chats? Scene recordings and voice binding stay intact."))return;
    await endText();
    await api("profile/delete",{speaker});if(speaker===character)await loadProfile({active:"",edit:"",refreshSettings:true});
    msg.textContent="Private character data deleted.";
  }));
  const discard=el("p","No-history avoids recall and storage of conversation turns. Named notes are only saved by hand. DexDiffusion may retain reply audio.");details.append(discard);
  const diag=el("details");diag.append(el("summary","Timing diagnostics (no conversation content)"));root.append(diag);
  const stats=el("pre");diag.append(stats);
  button(diag,"Check model and timing",wrap(async()=>{
    const token=session?.session||textRun?.session;if(!token)throw Error("Start a conversation first.");
    const result=await api("live/diagnostics",{session:token});stats.textContent=JSON.stringify(result,null,2);
  }));
  const exportReceipt=button(diag,"Download timing report",wrap(()=>{
    if(!lastReceipt)throw Error("End the voice conversation before exporting.");
    download("dex-vox-timing.json",lastReceipt);
  }));exportReceipt.disabled=true;
  const textSection=el("section");textSection.className="secondary";textSection.hidden=true;
  textSection.setAttribute("aria-label","Text chat");byId("textConversation").append(textSection);
  const textStatus=el("p");textStatus.setAttribute("role","status");textSection.append(textStatus);
  const openText=byId("openLiveText");
  openText.onclick=async()=>{
    textSection.hidden=false;
    openText.disabled=true;
    try{await startText();}catch(error){textStatus.textContent=error.message;}
    finally{openText.disabled=false;}
  };
  const form=el("form");form.hidden=true;
  const text=field(form,"Message","textarea","liveTranscriptInput");text.maxLength=700;text.parentElement.className="full";text.required=true;
  // Enter keeps newlines; Cmd/Ctrl+Enter sends, as the hint says.
  text.setAttribute("aria-keyshortcuts","Meta+Enter Control+Enter");
  text.addEventListener("keydown",e=>{if(e.key==="Enter"&&(e.metaKey||e.ctrlKey)&&!e.isComposing){e.preventDefault();form.requestSubmit();}});
  const sendHint=el("p","Press ⌘Enter or Ctrl+Enter to send.");sendHint.className="hint";sendHint.id="liveSendHint";text.setAttribute("aria-describedby",sendHint.id);text.parentElement.after(sendHint);
  let privateDraftRetained=false;
  const send=el("button","Send text");form.append(send);
  const failedBox=el("details");failedBox.hidden=true;
  failedBox.append(el("summary","Recover failed message"));
  const failedText=field(failedBox,"Failed message","textarea","liveFailedMessage");failedText.readOnly=true;
  const restoreFailed=button(failedBox,"Move to message box",()=>{
    if(!text.value&&!send.disabled){
      text.value=failedText.value;clearFailed();text.focus();
    }
  });
  failedBox.append(el("p","Copy the failed message if you already have a new draft. Nothing is sent automatically."));
  form.append(failedBox);
  function clearFailed(){failedBox.hidden=true;failedBox.open=false;failedText.value="";}
  function syncFailed(){restoreFailed.disabled=!!text.value||send.disabled;}
  text.addEventListener("input",syncFailed);
  const log=el("div"), textTranscript=byId("callTextTranscriptLog");textTranscript.append(log);
  const alternateBox=el("details");alternateBox.id="liveAlternateReply";alternateBox.hidden=true;
  alternateBox.append(el("summary","Try another reply"));
  const alternateHelp=el("p","One alternative for the last message. Keeping it replaces only the displayed reply. In a no-history conversation, neither reply is carried into the next turn.");
  alternateHelp.className="hint";alternateBox.append(alternateHelp);
  const alternateControls=el("div");alternateControls.className="actions";alternateBox.append(alternateControls);
  const makeAlternate=button(alternateControls,"Generate alternative",async()=>generateAlternate());
  const stopAlternate=button(alternateControls,"Cancel alternative",async()=>cancelAlternate());
  const alternateStatus=el("p");alternateStatus.setAttribute("role","status");alternateBox.append(alternateStatus);
  const alternateReview=el("div");alternateReview.hidden=true;
  const alternateText=el("p");alternateText.id="liveAlternateText";
  alternateText.style.overflowWrap="anywhere";
  alternateReview.append(el("h4","Alternative reply"),alternateText);
  const alternateActions=el("div");alternateActions.className="actions";alternateReview.append(alternateActions);
  const keepAlternate=button(alternateActions,"Keep alternative",()=>chooseAlternate(true));
  const keepOriginal=button(alternateActions,"Keep original",()=>chooseAlternate(false));
  alternateBox.append(alternateReview);
  const alternateAllowed=run=>run?.textOnly===true&&typeof run.no_history==="boolean";
  function syncTextActions(){
    const run=textRun;
    const current=alternateAllowed(run)&&run.lastTextReply;
    send.disabled=!!(run?.sending||run?.pending||run?.cancellingAlternate||run?.choosingAlternate||run?.alternateChoice);
    syncFailed();
    alternateBox.hidden=!current;
    alternateHelp.textContent=run?.no_history===false?
      "Try one alternative to the last message without changing earlier turns. Only the reply you keep is used in this ongoing conversation.":
      "One alternative for the last message. Keeping it replaces only the displayed reply. In a no-history conversation, neither reply is carried into the next turn.";
    keepAlternate.disabled=keepOriginal.disabled=!!run?.choosingAlternate;
    makeAlternate.disabled=!current||!!(run.sending||run.pending||run.cancellingAlternate||run.alternateChoice||current.used);
    stopAlternate.hidden=run?.pending?.kind!=="alternate";
    stopAlternate.disabled=!!run?.cancellingAlternate;
    alternateReview.hidden=!current||!run.alternateChoice;
    syncBookmarks();
  }
  function clearAlternateView(){
    alternateBox.open=false;alternateText.textContent="";alternateStatus.textContent="";
  }
  async function chooseAlternate(accept){
    const run=textRun,choice=run?.alternateChoice,last=run?.lastTextReply;
    if(!alternateAllowed(run)||!choice||choice.originalTurn!==last?.turn||run.choosingAlternate)return;
    run.choosingAlternate=true;syncTextActions();
    try{
      if(run.no_history===false){
        const chosen=await api("live/text-alternate-choice",{session:run.session,turn:choice.turn,keep:accept},AbortSignal.timeout(8000));
        if(run!==textRun)return;
        if(chosen.kept!==accept||chosen.bookmark_turn!==(accept?choice.turn:last.turn))throw Error("The branch choice could not be confirmed.");
        bookmarkTurn={session:run.session,turn:chosen.bookmark_turn};
      }
      if(accept)last.replyNode.textContent=choice.text;
      run.alternateChoice=null;alternateText.textContent="";
      alternateStatus.textContent=accept?(run.no_history?"Alternative kept in this view.":"Alternative kept for this conversation."):"Original reply kept.";
    }catch{
      if(run===textRun){
        textStatus.textContent="Couldn’t verify the reply choice. This text chat was closed rather than continuing with the wrong reply.";
        await endText(true);
      }
    }finally{
      run.choosingAlternate=false;
      if(run===textRun){syncTextActions();text.focus();}
    }
  }
  async function stopUncertainAlternate(run,originalTurn){
    try{
      const result=run.no_history
        ? await api("live/interrupt",{session:run.session},AbortSignal.timeout(8000))
        : await api("live/text-alternate-cancel",{session:run.session,turn:originalTurn},AbortSignal.timeout(8000));
      if(run===textRun)run.generation=result.turn;
    }catch{
      if(run===textRun){
        textStatus.textContent="Couldn’t confirm cancellation. This text chat was closed here.";
        await endText(true);
      }
    }
  }
  async function generateAlternate(){
    const run=textRun,last=run?.lastTextReply;
    if(!alternateAllowed(run)||!last||last.used||run.sending||run.pending||run.alternateChoice)return;
    const controlHadFocus=document.activeElement===makeAlternate;
    last.used=true;run.sending=true;syncTextActions();
    alternateStatus.textContent="Requesting one alternative…";
    try{
      const result=run.no_history
        ? await api("live/text",{session:run.session,text:last.input},AbortSignal.timeout(10000))
        : await api("live/text-alternate",{session:run.session,turn:last.turn},AbortSignal.timeout(10000));
      if(run!==textRun||run.lastTextReply!==last)return;
      if(!Number.isInteger(result.turn)||result.turn<=last.turn)throw Error("The alternative request could not be verified.");
      run.generation=result.turn;run.pending={kind:"alternate",turn:result.turn,originalTurn:last.turn};
      alternateStatus.textContent="Preparing one alternative. The original reply is unchanged.";
    }catch(error){
      if(run===textRun){
        if(!error.httpStatus)await stopUncertainAlternate(run,run.lastTextReply?.turn);
        if(run===textRun)alternateStatus.textContent="Couldn’t get an alternative. The original reply is unchanged.";
      }
    }finally{
      run.sending=false;
      if(run===textRun){
        syncTextActions();
        if(controlHadFocus&&!stopAlternate.hidden&&
          (document.activeElement===document.body||document.activeElement===makeAlternate))stopAlternate.focus();
      }
    }
  }
  async function cancelAlternate(){
    const run=textRun;
    if(!alternateAllowed(run)||run.pending?.kind!=="alternate"||run.cancellingAlternate)return;
    run.cancellingAlternate=true;syncTextActions();
    await stopUncertainAlternate(run,run.lastTextReply?.turn);
    if(run!==textRun)return;
    run.pending=null;run.cancellingAlternate=false;
    alternateStatus.textContent="Alternative canceled. Original reply kept.";
    syncTextActions();text.focus();
  }
  textSection.append(form,alternateBox);
  const endTextButton=button(textSection,"End text chat",wrap(async()=>{
    const owned=document.activeElement===endTextButton;
    await endText();
    // Chat by text is hidden while text chat is open, so focus it only once it is back.
    if(owned||document.activeElement===document.body)requestAnimationFrame(()=>{if(openText.checkVisibility())openText.focus({preventScroll:true});});
  }));
  endTextButton.hidden=true;endTextButton.id="liveEndText";
  const bookmarks=el("details");bookmarks.id="conversationBookmarks";bookmarks.className="secondary";
  const bookmarkStatus=el("p");bookmarkStatus.setAttribute("role","status");
  const bookmarkName=field(bookmarks,"Bookmark name","input","conversationBookmarkName");bookmarkName.maxLength=70;bookmarkName.parentElement.className="full";
  const bookmarkList=el("div");bookmarkList.id="conversationBookmarkList";
  let bookmarkTurn=null, bookmarkEpoch=0, bookmarkBusy=false;
  const bookmarkSave=button(bookmarks,"Save last completed exchange",async()=>{
    const active=session||textRun;
    if(!active||active.no_history!==false||bookmarkSave.disabled)return;
    const who=character, name=bookmarkName.value, savedTurn=bookmarkTurn.turn;
    bookmarkBusy=true;syncBookmarks();
    try{
      await api("live/bookmark",{session:active.session,name,turn:savedTurn});
      if(character!==who||(session||textRun)!==active)return;
      bookmarkName.value="";await loadBookmarks();bookmarkStatus.textContent="Saved locally for this character.";
    }catch(error){
      if(character===who&&(session||textRun)===active)bookmarkStatus.textContent=error.message;
    }finally{bookmarkBusy=false;syncBookmarks();}
  });
  bookmarks.prepend(el("summary","Conversation bookmarks"),el("p","Save a completed exchange only when you choose. Bookmarks never become conversation context."));
  bookmarks.append(bookmarkStatus,bookmarkList);
  byId("textConversation").append(bookmarks);
  function bookmarksPrivate(){
    const active=session||textRun;
    return active?active.no_history!==false:startPrivate();
  }
  function syncBookmarks(){
    const active=session||textRun, hidden=bookmarksPrivate()||textStarting||voiceStarting;
    bookmarkName.disabled=hidden||!active;
    bookmarkSave.disabled=bookmarkName.disabled||bookmarkBusy||bookmarkTurn?.session!==active?.session||!bookmarkName.value.trim()||
      !!(textRun?.pending?.kind==="alternate"||textRun?.alternateChoice||textRun?.choosingAlternate||textRun?.cancellingAlternate||textRun?.sending);
    if(hidden){bookmarkEpoch++;bookmarkList.replaceChildren();bookmarkName.value="";
      bookmarkStatus.textContent="Bookmarks are unavailable in no-history mode or while connecting.";}
    else if(bookmarkStatus.textContent.startsWith("Bookmarks are unavailable"))bookmarkStatus.textContent="";
  }
  async function loadBookmarks(){
    if(!bookmarks.open||bookmarksPrivate()||!character||textStarting||voiceStarting)return;
    const token=(session||textRun)?.session, speaker=character, epoch=++bookmarkEpoch;
    try{
      const r=await api("profile/bookmarks",{speaker,session:token});
      if(epoch!==bookmarkEpoch||character!==speaker||bookmarksPrivate())return;
      bookmarkList.replaceChildren();
      if(!r.bookmarks.length)bookmarkList.append(el("p","No bookmarks for this character yet."));
      for(const row of r.bookmarks){
        const item=el("details");item.append(el("summary",row.name),el("p","You: "+row.input),el("p","Reply: "+row.reply));
        button(item,"Remove bookmark",async()=>{
          if(bookmarksPrivate()||character!==speaker||!confirm("Remove this local bookmark?"))return;
          try{await api("profile/remove-bookmark",{speaker,bookmark_id:row.id,session:(session||textRun)?.session});await loadBookmarks();}
          catch(error){if(character===speaker&&!bookmarksPrivate())bookmarkStatus.textContent=error.message;}
        });
        bookmarkList.append(item);
      }
    }catch(error){if(epoch===bookmarkEpoch)bookmarkStatus.textContent=error.message;}
  }
  bookmarkName.oninput=syncBookmarks;
  bookmarks.addEventListener("toggle",()=>{if(bookmarks.open)loadBookmarks();else{bookmarkEpoch++;bookmarkList.replaceChildren();}});
  window.addEventListener("vox:heard",event=>{
    if(session?.session!==event.detail.session||bookmarksPrivate())return;
    bookmarkTurn=event.detail;syncBookmarks();
  });
  root.append(msg);
  window.voxLive.selectedOptions=()=>({model:models.value||null,recap_id:!startPrivate()&&recap.value||null,no_history:startPrivate(),
    ...(presets.value==="standard"?{}:{inference_preset:presets.value}),
    ...(mode.value==="neutral"?{}:{session_mode:mode.value})});
  function needCharacter(){if(!character)throw Error("Choose a character first.");return character;}
  function wrap(fn){return async(e)=>{try{await fn(e);}catch(error){msg.textContent=error.message;}};}
  function addRecapChoice(select,name,value){
    const option=el("option",name);option.value=value;select.append(option);
  }
  function renderEditor(choice=recapEdit.value){
    const query=recapSearch.value.trim().normalize("NFKC").toLocaleLowerCase();
    const matches=loadedRecaps.filter(row=>[row.name,row.text].some(
      text=>text.normalize("NFKC").toLocaleLowerCase().includes(query)
    ));
    recapEdit.replaceChildren();
    addRecapChoice(recapEdit,"New recap","");
    for(const row of matches)addRecapChoice(recapEdit,row.name,row.id);
    const selected=loadedRecaps.find(row=>row.id===choice);
    if(selected&&!matches.includes(selected))addRecapChoice(recapEdit,selected.name+" (current editor)",selected.id);
    recapEdit.value=selected?.id||"";
    recapMatches.textContent=matches.length+" of "+loadedRecaps.length+" recaps match";
  }
  function paintRevision(){
    const row=loadedRecaps.find(r=>r.id===recapEdit.value);
    const revision=row?.revisions?.find(r=>r.id===revisions.value);
    revisionPreview.hidden=!revision;
    revisionPreview.textContent=revision?revision.name+" — "+revision.text:"";
    restore.disabled=!revision||defaultPrivate.checked;
  }
  function paintRecap(){
    const row=loadedRecaps.find(r=>r.id===recapEdit.value);
    recapName.value=row?.name||"";recapText.value=row?.text||"";
    revisions.replaceChildren();
    addRecapChoice(revisions,"Choose an earlier version","");
    for(const r of row?.revisions||[]){
      const date=new Date(r.saved_at);
      addRecapChoice(revisions,date.toLocaleString()+" — "+r.name,r.id);
    }
    revisions.disabled=!row?.revisions?.length;
    removeRecap.disabled=!row;
    saveRecap.disabled=defaultPrivate.checked;
    paintRevision();
  }
  function paintActivation(){
    syncRehearsal();syncBookmarks();
    const selected=loadedRecaps.find(r=>r.id===recap.value);
    const active=session||textRun;
    const transcript=byId("callTranscript"), transcriptIntro=byId("callTranscriptEmpty");
    if(active){
      if(privacyState.parentElement!==transcript)transcriptIntro.before(privacyState,modeEffective,effectiveModel);
      if(session&&!bookmarksPrivate()&&bookmarks.parentElement!==transcript)transcript.append(bookmarks);
      else if(!session&&bookmarks.parentElement===transcript)byId("textConversation").append(bookmarks);
    }else{
      if(privacyState.parentElement===transcript){privacyHome.after(privacyState);modeHome.after(modeEffective);modelHome.after(effectiveModel);}
      if(bookmarks.parentElement===transcript)byId("textConversation").append(bookmarks);
    }
    const locked=!!active||textStarting||!!textClosing||voiceStarting;
    noHistory.disabled=locked||!privacyReady;
    recap.disabled=locked||startPrivate()||!loadedRecaps.length;
    recapPreview.hidden=locked||!selected||startPrivate();
    recapPreview.textContent=recapPreview.hidden?"":selected.text;
    privacyState.textContent=active
      ? (active.no_history===true ? "Active conversation: no history." : active.no_history===false
        ? "Active conversation: local context is available." : "Active conversation: privacy mode could not be confirmed.")
        +(textRun&&active===textRun?" End the text chat to change these settings.":" End the conversation to change these settings.")
      : textClosing?"Closing the text chat. Settings are locked."
        : locked?"Opening a conversation. Settings are locked."
        :!privacyReady?"Until this character’s privacy preference is confirmed, new conversations start without history or a recap."
        :"These choices apply to new conversations with this character. Clear the selected recap to stop using it.";
  }
  recap.onchange=paintActivation;
  recapEdit.onchange=paintRecap;
  recapSearch.oninput=()=>renderEditor();
  revisions.onchange=paintRevision;
  noHistory.onchange=()=>{paintActivation();loadBookmarks();};
  async function loadProfile({active=recap.value,edit=recapEdit.value,refreshSettings=false}={}){
    const who=character;if(!who)return;
    const version=++profileSerial;
    const style=styleView, styleRevision=style?.revision;
    const pendingWrite=refreshSettings&&profileWrites.get(who);
    // Coming back to this character while its earlier save is pending is
    // a new view. Don't populate it from the old store or unlock local history.
    if(pendingWrite){
      await pendingWrite;
      if(version!==profileSerial||who!==character||style!==styleView)return;
    }
    let result;
    try{result=await api("profile/read",{speaker:who},style&&!style.ready?AbortSignal.timeout(8000):undefined);}
    catch(error){
      if(version!==profileSerial||who!==character)return;
      if(styleView===style&&!style?.ready){
        styleStatus.textContent="Couldn’t load this reply style. Retry before saving.";
        retryStyle.hidden=false;
        paintStyle();
      }
      throw error;
    }
    if(version!==profileSerial||who!==character)return;
    const s=result.settings;
    if(style&&styleView===style&&refreshSettings)style.profileLoaded=true;
    if(style&&styleView===style&&style.revision===styleRevision&&(refreshSettings||!style.ready)){
      if(Object.hasOwn(styles,s.response_policy)){
        style.ready=true;
        cadence.value=s.response_policy;
        retryStyle.hidden=true;
        styleStatus.textContent=styleWrites.has(who)?"Saving reply style…":"";
      }else if(!style.ready){
        retryStyle.hidden=false;
        styleStatus.textContent="Couldn’t load this reply style. Retry before saving.";
      }
      paintStyle();
    }
    noteSavedRehearsalRules(who,s.pronunciation);
    if(refreshSettings){
      prompt.value=s.prompt||"";
      terms.value=s.pronunciation.map(x=>x.text+" = "+x.spoken).join("\n");
      privacyReady=typeof s.no_history==="boolean";
      noHistory.checked=defaultPrivate.checked=s.no_history!==false;
      paintProfileEditor();
    }
    loadedRecaps=result.recaps;
    recap.replaceChildren();
    addRecapChoice(recap,"No recap","");
    for(const row of loadedRecaps)addRecapChoice(recap,row.name,row.id);
    recap.value=loadedRecaps.some(row=>row.id===active)?active:"";
    renderEditor(edit);paintRecap();paintActivation();loadBookmarks();
  }
  async function startText(){
    if(window.voxLive.isCalibrating?.())throw Error("Finish or cancel the microphone check before starting a conversation.");
    if(textRun){text.focus();return;}
    if(textClosing)throw Error("Wait for the previous text chat to finish closing.");
    if(textStarting||voiceStarting)return;
    const speaker=needCharacter();
    const pane=byId("talkView");
    const revision=window.voxLive.handoffRevision();
    const stale=()=>speaker!==character||pane.hidden||revision!==window.voxLive.handoffRevision();
    const openingText="Opening local text chat…";
    textStarting=true;paintActivation();syncModelControls();textActivity();textStatus.textContent=openingText;
    try{
      const result=session?.session && window.voxLive.toTranscript
        ? await window.voxLive.toTranscript()
        : await (async()=>{
          const model=await window.voxLive.waitForModel(
            ()=>{textStatus.textContent="Preparing the conversation model. Mic off.";},()=>!stale());
          if(stale())return null;
          if(textStatus.textContent!==openingText)textStatus.textContent=openingText;
          return api("live/start",{speaker,...window.voxLive.selectedOptions(),...(model?{model}:{}),text_only:true});
        })();
      if(!result)return;
      if(stale()){await api("live/close",{session:result.session}).catch(()=>{});return;}
      const run={session:result.session,cursor:result.cursor||0,generation:result.turn||0,sending:false,pending:null,no_history:result.no_history,textOnly:result.text_only===true,
        model:result.model,inference_preset:result.inference_preset,inference_options:result.inference_options,session_mode:result.session_mode};
      textRun=run;window.voxLive.chamberMode("text");syncModelControls();form.hidden=endTextButton.hidden=false;log.replaceChildren();clearAlternateView();syncTextActions();
      textStatus.textContent="Text only. Microphone and voice playback are off.";text.focus();
      pollText(run);
    }catch(error){if(!stale())throw error;}
    finally{textStarting=false;paintActivation();syncModelControls();textActivity();}
  }
  form.onsubmit=async e=>{
    e.preventDefault();const run=textRun;if(!run||run.sending||run.pending||run.alternateChoice||run.choosingAlternate||run.cancellingAlternate)return;
    const submitted=text.value;
    run.sending=true;syncTextActions();
    // Send disables itself while the receipt is pending; keep focus on the draft field.
    if(document.activeElement===send||document.activeElement===document.body)text.focus({preventScroll:true});
    try{
      const accepted=await api("live/text",{session:run.session,text:submitted},AbortSignal.timeout(10000));
      if(run===textRun){
        if(!Number.isSafeInteger(accepted?.turn)||accepted.turn<=run.generation)
          throw Error("Text acceptance was not confirmed.");
        run.lastTextReply=null;clearAlternateView();
        run.generation=accepted.turn;run.pending={turn:accepted.turn,text:submitted};
        if(text.value===submitted)text.value="";
        textStatus.textContent="Preparing a reply…";
      }
    }catch(error){
      if(run!==textRun)return;
      if([400,403,413,415].includes(error.httpStatus)){
        textStatus.textContent=error.message+" Your draft is still here; nothing was retried.";
      }else{
        // The host may have accepted the turn despite a lost or incomplete receipt.
        // Reusing this session would let the user unknowingly duplicate that turn.
        const revision=window.voxLive.handoffRevision();
        const notice="The message may have reached the paired host. This text chat closed here without resending. Your draft is kept for a new chat.";
        textStatus.textContent=notice;
        const confirmed=await endText(true,true);
        if(confirmed===false&&revision===window.voxLive.handoffRevision())
          textStatus.textContent=notice+" The paired host couldn’t confirm the close.";
      }
    }finally{
      run.sending=false;
      if(run===textRun)syncTextActions();
    }
  };
  async function pollText(run){
    try{
      while(textRun===run){
        const results=await api("live/poll",{session:run.session,cursor:run.cursor});
        if(textRun!==run)return;
        if(results.closed)break;
        if((run.sending||run.cancellingAlternate)&&results.events.length){await new Promise(r=>setTimeout(r,40));continue;}
        run.cursor=results.cursor;
        for(const event of results.events){
          if(event.turn!==run.generation)continue;
          if(event.type==="transcript"){
            const completed=run.pending;
            if(!completed||completed.turn!==event.turn)continue;
            run.pending=null;
            if(completed?.kind==="alternate"){
              const last=run.lastTextReply;
              const preserveReviewFocus=document.activeElement===stopAlternate;
              if(alternateAllowed(run)&&last?.turn===completed.originalTurn&&event.input===last.input){
                run.alternateChoice={originalTurn:last.turn,turn:event.turn,text:event.reply};
                alternateText.textContent=event.reply;
                alternateStatus.textContent="Choose which reply to keep here.";
              }
              syncTextActions();
              if(preserveReviewFocus&&!alternateReview.hidden)keepAlternate.focus();
              continue;
            }
            textStatus.textContent="Text only. Microphone and voice playback are off.";
            const replyNode=el("p",event.reply), replyLine=el("div");
            replyLine.append(el("strong",byId("liveIdentity").textContent),replyNode);
            const follow=textTranscript.scrollHeight-textTranscript.clientHeight-textTranscript.scrollTop<52;
            log.append(el("p","You: "+event.input),replyLine);
            byId("callTranscriptEmpty").hidden=true;
            while(log.children.length>12){log.firstElementChild.remove();log.firstElementChild.remove();}
            if(follow)textTranscript.scrollTop=textTranscript.scrollHeight;
            if(alternateAllowed(run))run.lastTextReply={turn:event.turn,input:event.input,replyNode,used:false};
            syncTextActions();
            if(run.no_history===false){bookmarkTurn={session:run.session,turn:event.turn};syncBookmarks();}
          }
          if(event.type==="error"){
            const pending=run.pending;run.pending=null;
            if(pending?.kind==="alternate"){
              alternateStatus.textContent="The alternative didn’t finish. The original reply is unchanged.";
              syncTextActions();continue;
            }
            if(pending?.turn===event.turn){
              failedText.value=pending.text;failedBox.hidden=false;
            }
            syncTextActions();
            textStatus.textContent=event.detail+(pending?" Recover your message below.":"");
          }
        }
      }
    }catch(e){if(textRun===run){textStatus.textContent=e.message;await endText(true);}}
    if(textRun===run){textStatus.textContent="Text chat ended. Start a new conversation when you’re ready.";await endText(true);}
  }
  function retireTextView(run,keepDraft=false){
    textRun=null;
    privateDraftRetained=keepDraft&&run?.no_history!==false;
    if(run){window.voxLive.chamberMode(null);mode.value="neutral";if(bookmarkTurn?.session===run.session)bookmarkTurn=null;}
    syncModelControls();paintActivation();form.hidden=endTextButton.hidden=true;log.replaceChildren();if(!keepDraft)text.value="";
    clearFailed();clearAlternateView();syncTextActions();
  }
  async function endText(keepStatus=false,keepDraft=false){
    const run=textRun;
    if(!run&&textClosing)return textClosing.catch(()=>{});
    if(run)textClosing=api("live/close",{session:run.session},AbortSignal.timeout(8000));
    retireTextView(run,keepDraft);
    if(keepStatus!==true)textStatus.textContent=run?"Closing the text chat…":"";
    if(!run){if(!keepStatus)textSection.hidden=true;return;}
    textActivity();
    try{
      if((await textClosing)?.closed!==true)throw Error("Close receipt was not confirmed.");
      if(keepStatus!==true)textStatus.textContent="Text conversation closed.";
      return true;
    }catch{
      if(keepStatus!==true)textStatus.textContent="Text closed here, but the paired host couldn’t confirm it. If another conversation won’t open, check the host connection and try again.";
      return false;
    }finally{
      textClosing=null;paintActivation();syncModelControls();textActivity();
    }
  }
  window.addEventListener("vox:character",e=>{
    privacyReady=false;noHistory.checked=true;
    resetPortable();clearRehearsal(true);rehearsalRules=null;bookmarkEpoch++;bookmarkTurn=null;bookmarkName.value="";bookmarkStatus.textContent="";bookmarkList.replaceChildren();character=e.detail;endText();loadBookmarks();loadCharacterRevisions();loadedRecaps=[];recap.replaceChildren();
    recapSearch.value="";renderEditor("");paintRecap();paintActivation();
    startStyleView(character);
    const selectedStyleView=styleView;
    prompt.value=terms.value="";defaultPrivate.checked=false;
    paintProfileEditor();
    loadProfile({active:"",edit:"",refreshSettings:true}).catch(error=>{
      if(styleView===selectedStyleView){
        selectedStyleView.initialError=error.message;
        msg.textContent=error.message;
      }
    });
  });
  window.voxLive.isTextStarting=()=>textStarting||!!textClosing;
  window.voxLive.isTextActive=()=>!!textRun;
  window.addEventListener("vox:opening",e=>{voiceStarting=e.detail;syncModelControls();paintActivation();});
  window.addEventListener("vox:live",e=>{if(session&&!e.detail)mode.value="neutral";session=e.detail;if(session)endText();syncModelControls();paintActivation();loadBookmarks();});
  window.addEventListener("vox:away",()=>{endText();});
  window.addEventListener("vox:receipt",e=>{if(Array.isArray(e.detail)){lastReceipt=e.detail;exportReceipt.disabled=false;}});
  window.addEventListener("pagehide",()=>{
    if(!textRun){
      if(privateDraftRetained){privateDraftRetained=false;text.value="";syncFailed();}
      return;
    }
    const run=textRun;
    // The page may be cached before a late poll or close completes; a partial
    // receipt cannot make the browser retain text from the retired session.
    retireTextView(run);
    textStatus.textContent="Text chat ended. Start a new conversation when you’re ready.";
    fetch("/api/live/close",{method:"POST",keepalive:true,headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},body:JSON.stringify({session:run.session})}).catch(()=>{});
  });
  // Audition-only comparison: use the exact candidate the owner clicked and an
  // owner-supplied reference, decoded in this browser and never uploaded.
  let removeComparison=null;
  function clearComparison(){const remove=removeComparison;removeComparison=null;remove?.();}
  window.addEventListener("vox:audition-close",clearComparison);
  window.addEventListener("pagehide",clearComparison);
  window.voxVoiceComparison=(container,url)=>{
    if(!/^\/shelf-audio\/[a-f0-9]{64}$/.test(url))return;
    clearComparison();
    let context=null,comparison=null,playing=null,pending=null,revision=0;
    const panel=el("details");panel.id="voiceABComparison";panel.open=true;
    const summary=el("summary","Compare this take with your own recording");
    panel.append(summary,
      el("p","Use the same line in both takes. The reference stays in this tab. Switching keeps your place. Signal levels are matched, but use your ears to judge the voice."));
    const file=field(panel,"Your reference WAV","input","voiceABReference");file.type="file";file.accept=".wav,audio/wav";
    const feedback=el("p");feedback.setAttribute("role","status");panel.append(feedback);
    button(panel,"Play A · Your recording",()=>playAB(0));
    button(panel,"Play B · This take",()=>playAB(1));
    function detachPlayback(stop){
      const active=playing;playing=null;
      if(!active)return;
      if(stop)try{active.node.stop();}catch{}
      active.node.disconnect();active.gain.disconnect();
    }
    function clearAudio(){
      revision++;pending?.abort();pending=null;comparison=null;
      detachPlayback(true);
      const audio=context;context=null;
      if(audio && audio.state!=="closed")audio.close().catch(()=>{});
      feedback.textContent="";
    }
    removeComparison=()=>{clearAudio();panel.remove();};
    file.onchange=clearAudio;
    panel.addEventListener("toggle",()=>{if(!panel.open)clearAudio();});
    panel.addEventListener("keydown",event=>{
      if(event.key!=="Escape"||!panel.open)return;
      event.preventDefault();clearAudio();panel.open=false;summary.focus();
    });
    container.append(panel);
    async function playAB(i){
      const mine=++revision;let request=null;
      try{
        const own=file.files[0];if(!own||own.size>16_777_216)throw Error("Choose a reference WAV up to 16 MiB.");
        // Release the plain audition player before starting a matched sample.
        byId("player").pause();
        if(!context)context=new AudioContext();
        const audio=context;
        await audio.resume();
        if(mine!==revision||!panel.open)return;
        if(!comparison){
          pending?.abort();
          request=new AbortController();pending=request;
          const fetchResult=await fetch(url,{signal:request.signal});
          if(!fetchResult.ok)throw Error("The selected take is no longer available.");
          const buffers=await Promise.all([own.arrayBuffer(),fetchResult.arrayBuffer()].map(b=>b.then(bytes=>audio.decodeAudioData(bytes))));
          if(mine!==revision||!panel.open)return;
          if(buffers.some(b=>b.duration>120))throw Error("Use a clip up to 120 seconds.");
          const levels=buffers.map(level);
          if(levels.some(l=>!l.rms))throw Error("Both samples need audible speech.");
          const target=Math.min(.12,...levels.map(l=>.85*l.rms/l.peak));
          comparison={buffers,gains:levels.map(l=>target/l.rms),end:Math.min(...buffers.map(b=>b.duration))};
        }
        if(mine!==revision||!panel.open)return;
        const now=audio.currentTime;
        const carry=playing&&playing.side!==i?playing.offset+Math.max(0,now-playing.started):0;
        const offset=carry<comparison.end-.015?carry:0;
        detachPlayback(true);
        const node=audio.createBufferSource(),gain=audio.createGain();
        gain.gain.value=comparison.gains[i];node.buffer=comparison.buffers[i];node.connect(gain).connect(audio.destination);
        const playback={node,gain,offset,side:i,started:now};
        playing=playback;
        node.addEventListener("ended",()=>{
          if(playing!==playback)return;
          detachPlayback(false);feedback.textContent="Comparison playback ended.";
        },{once:true});
        node.start(0,offset,comparison.end-offset);
        feedback.textContent=i?"B playing at matched level.":"A playing at matched level.";
      }catch(e){
        if(mine===revision&&panel.open){detachPlayback(true);feedback.textContent=e.message;}
      }finally{
        if(request&&pending===request)pending=null;
      }
    }
  };
  function level(buffer){
    let power=0,active=0,peak=0;
    for(let c=0;c<buffer.numberOfChannels;c++){
      const data=buffer.getChannelData(c);
      for(const sample of data){const a=Math.abs(sample);peak=Math.max(a,peak);if(a>=.006){power+=a*a;active++;}}
    }
    return {rms:active?Math.sqrt(power/active):0,peak};
  }
})();
