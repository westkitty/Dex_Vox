"use strict";
(() => {
  const $=id=>document.getElementById(id);
  const start=$("liveStart"),end=$("liveEnd"),interrupt=$("liveInterrupt"),phones=$("liveHeadphones"),state=$("liveStatus");
  let run=null, available=false, character=null, cast=[], busy=false, testVoices=false;
  const supported=()=>!!(window.AudioContext&&window.AudioWorkletNode&&navigator.mediaDevices?.getUserMedia);
  const action=(name,args,keepalive=false)=>fetch("/api/live/"+name,{method:"POST",keepalive,headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},body:JSON.stringify(args)}).then(async r=>{
    const v=await r.json(); if(!r.ok)throw Error(v.error||"Live connection unavailable.");return v;
  });
  function show(phase,detail=""){
    state.dataset.phase=phase;state.textContent=detail||phase;
    const speaking=["Thinking","Speaking","Transcribing"].includes(phase);
    interrupt.hidden=!run;interrupt.disabled=!speaking;
  }
  function voiceReady(){const c=cast.find(x=>x.id===character);return testVoices||c?.approved===true;}
  function refresh(){
    const c=cast.find(x=>x.id===character);
    $("liveIdentity").textContent=c?c.name:"Choose a character";
    $("liveVoice").textContent=c?.role||"";
    $("liveVoiceSource").textContent=c?.voice||"";
    start.hidden=!!run;end.hidden=!run;start.disabled=!available||!supported()||busy||!voiceReady();
    if(!run&&!busy)show("Mic off",available?(supported()?(voiceReady()?"Mic off. Start when you’re ready.":"Mic off. Assign a voice you have approved by ear in Voice Shelf."):"This browser can’t open live microphone audio."):"Live Talk is not configured on this computer.");
  }
  function clearAudio(s){
    for(const n of s.nodes){try{n.stop();}catch{}}
    s.nodes.clear();s.playhead=s.audio.currentTime;s.received=0;s.finish=null;
  }
  async function stopRun(quiet=false){
    const s=run;if(!s)return;
    run=null;clearAudio(s);s.stream.getTracks().forEach(t=>t.stop());
    try { await s.audio.close(); }catch{}
    action("close",{session:s.token},true).catch(()=>{});
    refresh();
    if(!quiet)show("Mic off","Conversation ended. Mic off.");
  }
  function onSpeech(s,frame){
    if(s!==run)return;
    const phase=state.dataset.phase;
    let energy=0;for(const i of frame)energy+=i*i;
    const rms=Math.sqrt(energy/frame.length)/32768;
    const playing=phase==="Speaking"||s.nodes.size>0;
    if(playing&&!phones.checked){s.loud=0;s.pre=[];return;}
    s.pre.push(frame);if(s.pre.length>9)s.pre.shift();
    const loud=rms>Math.max(playing?.052:.018,s.floor*3.6);
    if(!s.chunk){
      s.loud=loud?s.loud+1:0;
      if(!loud)s.floor=s.floor*.97+Math.min(.025,rms)*.03;
      if(s.loud<5)return;
      if(playing||phase==="Thinking"||phase==="Transcribing"){
        clearAudio(s);s.block=true;s.gate++;
        const epoch=s.gate;
        s.interruptPromise=action("interrupt",{session:s.token}).then(r=>{
          if(s===run&&epoch===s.gate)s.generation=Math.max(s.generation,r.turn);
        }).catch(()=>{});
      }
      s.chunk=s.pre.slice();s.quiet=0;s.captureGate=Date.now();
      show("Listening","Listening…");
      return;
    }
    s.chunk.push(frame);s.quiet=loud?0:s.quiet+1;
    if(s.quiet<28&&s.chunk.length<725)return;
    const frames=s.chunk;s.chunk=null;s.pre=[];s.loud=0;s.quiet=0;
    if(frames.length>=19)sendUtterance(s,frames);else show("Listening");
  }
  async function sendUtterance(s,frames){
    const epoch=++s.gate;s.block=true;clearAudio(s);
    const bytes=new Uint8Array(frames.length*640);
    frames.forEach((f,i)=>{const v=new DataView(bytes.buffer,i*640,640);for(let j=0;j<f.length;j++)v.setInt16(j*2,f[j],true);});
    let raw="";for(let i=0;i<bytes.length;i+=8192)raw+=String.fromCharCode(...bytes.subarray(i,i+8192));
    try{
      show("Transcribing","Processing your turn…");
      await s.interruptPromise;
      const v=await action("utterance",{session:s.token,pcm:btoa(raw)});
      if(run!==s||epoch!==s.gate)return;
      s.generation=Math.max(s.generation,v.turn);s.block=false;
    }catch(e){if(run===s&&epoch===s.gate){s.block=false;show("Listening",e.message);}}
  }
  async function processEvent(s,event){
    if(run!==s||event.turn!==s.generation||s.block)return;
    if(event.type==="thinking"||event.type==="transcribing"){
      show(event.type==="thinking"?"Thinking":"Transcribing",event.type==="thinking"?"Preparing a reply…":"Processing your turn…");
    }else if(event.type==="audio"){
      const epoch=s.gate;
      const raw=Uint8Array.from(atob(event.wav),c=>c.charCodeAt(0));
      const pcm=await s.audio.decodeAudioData(raw.buffer);
      if(run!==s||event.turn!==s.generation||s.block||epoch!==s.gate)return;
      if(Math.abs(pcm.duration-event.samples/24000)>.03){show("Listening","Reply audio could not be verified.");clearAudio(s);return;}
      // Never accumulate unbounded audio while a device is paused.
      if(s.playhead-s.audio.currentTime>24){await stopRun(true);show("Mic off","Playback fell behind. Start a new conversation.");return;}
      const node=s.audio.createBufferSource();node.buffer=pcm;node.connect(s.audio.destination);
      s.playhead=Math.max(s.audio.currentTime+.03,s.playhead);
      s.nodes.add(node);s.received+=event.samples;
      node.onended=()=>{
        s.nodes.delete(node);
        if(run===s&&!s.nodes.size&&event.turn===s.generation&&epoch===s.gate)complete(s);
      };
      node.start(s.playhead);s.playhead+=pcm.duration;
      show("Speaking",characterLabel()+" is speaking");
    }else if(event.type==="drained"){s.finish=event.samples;complete(s);}
    else if(event.type==="empty"){show("Listening","No speech detected. Try again.");}
    else if(event.type==="error"){clearAudio(s);show("Listening",event.detail);}
  }
  function complete(s){
    if(s.nodes.size||s.finish===null||s.received!==s.finish)return;
    const actual=s.finish;s.finish=null;s.received=0;
    action("heard",{session:s.token,turn:s.generation,samples:actual}).catch(()=>{});
    show("Listening","Listening…");
  }
  async function pump(s){
    let failures=0;
    while(run===s){
      try{
        const data=await action("poll",{session:s.token,cursor:s.cursor});
        if(run!==s)return;
        failures=0;if(data.closed)break;
        if(s.block && data.events.length){
          // An utterance acknowledgement may race with poll. Keep the cursor
          // unchanged until the sender tells us exactly which generation won.
          await new Promise(r=>setTimeout(r,35));continue;
        }
        if(!s.block&&data.turn>s.generation){clearAudio(s);s.generation=data.turn;}
        s.cursor=data.cursor;
        for(const event of data.events)await processEvent(s,event);
      }catch{
        if(run!==s)return;
        if(++failures>=3){await stopRun(true);show("Mic off","Connection lost. Start again when the local app is ready.");return;}
        await new Promise(r=>setTimeout(r,300));
      }
    }
    if(run===s)await stopRun();
  }
  function characterLabel(){return cast.find(c=>c.id===character)?.name||"Character";}
  start.onclick=async()=>{
    if(busy||run)return;
    busy=true;refresh();show("Connecting","Opening a local conversation…");
    let audio,stream,token;
    try {
      $("player").pause();
      audio=new AudioContext();await audio.resume();
      const chosen=character;
      const live=await action("start",{speaker:chosen});token=live.session;
      stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true,channelCount:1}});
      if(chosen!==character||$("talkView").hidden)throw Error("Character or view changed. Start again.");
      if(audio.sampleRate<16000)throw Error("This device’s microphone sample rate is not supported.");
      await audio.audioWorklet.addModule("/capture.js");
      const mic=audio.createMediaStreamSource(stream),tap=new AudioWorkletNode(audio,"vox-capture",{numberOfOutputs:0});
      mic.connect(tap);
      const s={audio,stream,token,mic,tap,nodes:new Set(),cursor:0,generation:0,gate:0,block:false,floor:.004,loud:0,quiet:0,pre:[],chunk:null,playhead:audio.currentTime,received:0,finish:null};
      run=s;tap.port.onmessage=e=>onSpeech(s,e.data);
      for(const tr of stream.getTracks())tr.addEventListener("ended",()=>{if(run===s){stopRun(true);show("Mic off","Microphone disconnected.");}});
      show("Listening","Listening…");pump(s);
    }catch(e){stream?.getTracks().forEach(t=>t.stop());if(audio)await audio.close().catch(()=>{});
      if(token)action("close",{session:token}).catch(()=>{});
      show("Mic off",e.name==="NotAllowedError"?"Microphone access was denied. Allow it in the browser and try again.":e.message);
    }finally{busy=false;if(run)refresh();else start.disabled=!available||!supported()||!voiceReady();}
  };
  end.onclick=()=>stopRun();
  interrupt.onclick=async()=>{
    const s=run;if(!s)return;
    clearAudio(s);s.block=true;s.gate++;
    try{const r=await action("interrupt",{session:s.token});if(run===s){s.generation=Math.max(s.generation,r.turn);show("Listening","Interrupted. Listening…");}}
    catch{if(run===s)await stopRun(true);}
    finally{s.block=false;}
  };
  window.addEventListener("pagehide",()=>{if(run){run.stream.getTracks().forEach(t=>t.stop());action("close",{session:run.token},true).catch(()=>{});}});
  window.voxLive={
    configure(enabled,cards,fixture=false){available=enabled;cast=cards;testVoices=fixture;refresh();},
    character(id){if(character===id)return;stopRun(true);character=id;refresh();},
    away(){stopRun(true);}
  };
})();
