"use strict";
(() => {
  // Keep native keyboard/form behavior. Never tear down an unchanged list:
  // Chromium closes an open native popup when its option nodes are replaced.
  function sync(select,choices,{fallback="",selected=select.value}={}){
    const options=Array.from(select.options);
    const same=options.length===choices.length&&choices.every(([id,label],i)=>
      options[i].value===id&&options[i].textContent===label);
    if(!same){
      select.replaceChildren(...choices.map(([id,label])=>new Option(label,id)));
    }
    const next=choices.some(([id])=>id===selected)?selected:fallback;
    if(select.value!==next)select.value=next;
  }
  // Base-select uses a different closed-picker arrow/Home/End behavior in Chromium.
  // Keep closed conversation settings consistent with a keyboard at every viewport.
  document.addEventListener("keydown",event=>{
    const select=event.target;
    if(!(select instanceof HTMLSelectElement)||select.disabled||select.multiple||select.size>1||
        !["ArrowUp","ArrowDown","Home","End"].includes(event.key)||event.altKey||event.ctrlKey||event.metaKey||event.shiftKey||
        (getComputedStyle(select).appearance!=="base-select"&&!select.closest("#modelSettings,#liveSettings"))||
        select.matches(":open"))return;
    const choices=Array.from(select.options).filter(o=>!o.disabled&&!o.hidden&&!o.closest("optgroup[disabled]"));
    const index=choices.findIndex(o=>o.index===select.selectedIndex);
    const next=Math.max(0,Math.min(choices.length-1,index+(event.key==="ArrowUp"?-1:1)));
    const option=event.key==="Home"?choices[0]:event.key==="End"?choices.at(-1):choices[next];
    if(!option)return;
    event.preventDefault();
    if(select.selectedIndex===option.index)return;
    select.selectedIndex=option.index;
    select.dispatchEvent(new Event("input",{bubbles:true}));
    select.dispatchEvent(new Event("change",{bubbles:true}));
  });
  window.voxSelect=Object.freeze({sync});
})();
