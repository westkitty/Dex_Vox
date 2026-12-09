"use strict";
(()=>{
  const $=id=>document.getElementById(id);
  const panel=$("translateTextPanel"), view=$("talkView");
  const form=$("translationForm"), direction=$("translationDirection"), input=$("translationInput"),
    submit=$("translationSubmit"), stop=$("translationStop"), status=$("translationStatus"),
    draft=$("translationDraft"), output=$("translationOutput");
  let check=null, active=null;
  const isOpen=()=>panel.open&&!view.hidden&&!view.hasAttribute("data-focus-mode");
  const bodyOptions=body=>({method:"POST",headers:{"Content-Type":"application/json","X-Dex-Vox":"desk"},body:JSON.stringify(body)});

  function clearOutput(){
    draft.hidden=true;
    output.value="";
    output.removeAttribute("lang");
  }
  function paint(){
    direction.disabled=!!active;
    input.readOnly=!!active;
    submit.disabled=!!active||form.hidden||!direction.value||!input.value.trim();
    stop.hidden=!active&&!input.value&&!output.value;
    stop.textContent=active?"Stop and clear":"Clear text";
  }
  function cancelAttempt(attempt){
    attempt.controller.abort();
    fetch("/api/translate-text/cancel",{...bodyOptions({request_id:attempt.id}),keepalive:true}).catch(()=>{});
  }
  function clear(message=""){
    const abandoned=active;
    active=null;
    if(abandoned){
      clearTimeout(abandoned.timer);
      clearTimeout(abandoned.modelHint);
      cancelAttempt(abandoned);
    }
    form.reset();
    clearOutput();
    status.textContent=message;
    paint();
  }
  function close(){
    check?.abort();
    check=null;
    form.hidden=true;
    clear();
  }
  async function checkConfiguration(){
    if(check||!isOpen())return;
    const run=new AbortController(), deadline=setTimeout(()=>run.abort(),8000);
    check=run;
    status.textContent="Checking text translation…";
    try{
      const response=await fetch("/api/cast",{cache:"no-store",signal:run.signal});
      if(!response.ok)throw Error();
      const config=await response.json();
      if(check!==run||!isOpen())return;
      const capable=config.text_translation_enabled===true&&typeof crypto.randomUUID==="function";
      form.hidden=!capable;
      status.textContent=capable?"":"Text translation is unavailable. Check the local model setup, then reopen this panel.";
      paint();
    }catch{
      if(check===run&&isOpen())status.textContent="Couldn’t check text translation. Reopen this panel when Dex Vox is reachable.";
    }finally{
      clearTimeout(deadline);
      if(check===run)check=null;
    }
  }
  panel.addEventListener("toggle",()=>{if(isOpen())checkConfiguration();else close();});
  const leave=()=>{panel.open=false;close();};
  panel.addEventListener("keydown",event=>{
    if(event.key!=="Escape"||event.isComposing||event.defaultPrevented||!isOpen())return;
    event.preventDefault();
    leave();
    panel.querySelector("summary").focus();
  });
  window.addEventListener("vox:away",leave);
  window.addEventListener("pagehide",leave);
  $("enterFocus").addEventListener("click",()=>{if(view.hasAttribute("data-focus-mode"))leave();});
  direction.addEventListener("change",()=>{clearOutput();status.textContent="";paint();});
  input.addEventListener("input",()=>{clearOutput();status.textContent="";paint();});
  stop.addEventListener("click",()=>{clear("Text cleared.");direction.focus();});

  form.addEventListener("submit",async event=>{
    event.preventDefault();
    if(active||!isOpen()||form.hidden)return;
    if(!["en-es","es-en"].includes(direction.value))return;
    const text=input.value.trim();
    if(!text)return;
    if([...text].length>400){status.textContent="Keep the text to 400 characters or fewer.";input.focus();return;}
    const [source,target]=direction.value.split("-");
    const id=crypto.randomUUID(), controller=new AbortController(), hadFocus=document.activeElement===submit;
    const attempt={id,controller,timer:setTimeout(()=>controller.abort(),65000)};
    active=attempt;
    clearOutput();
    status.textContent="Translating with the local model…";
    paint();
    if(hadFocus)stop.focus({preventScroll:true});
    const current=()=>active===attempt&&isOpen();
    attempt.modelHint=setTimeout(()=>{
      if(current())status.textContent="Still translating. The first draft can take longer while the local model loads.";
    },3500);
    try{
      const response=await fetch("/api/translate-text",{
        ...bodyOptions({request_id:id,source,target,text}),signal:controller.signal
      });
      const result=await response.json().catch(()=>null);
      if(!current())return;
      if(!response.ok){
        status.textContent=typeof result?.error==="string"&&result.error?
          result.error:"Text translation is unavailable on this Dex Vox server.";
        return;
      }
      if(result?.source!==source||result?.target!==target||typeof result?.text!=="string"||!result.text.trim()){
        status.textContent="No complete translation came back. Try again.";
        return;
      }
      output.value=result.text;
      output.lang=target;
      draft.hidden=false;
      status.textContent="Draft ready to check.";
      if(hadFocus&&document.activeElement===stop)output.focus({preventScroll:true});
    }catch{
      if(!current())return;
      status.textContent=controller.signal.aborted?
        "Translation took too long. Check the local model and try again.":"Couldn’t reach Dex Vox. Try again when it’s available.";
      cancelAttempt(attempt);
    }finally{
      if(active===attempt){
        clearTimeout(attempt.timer);
        clearTimeout(attempt.modelHint);
        active=null;
        paint();
      }
    }
  });
})();
