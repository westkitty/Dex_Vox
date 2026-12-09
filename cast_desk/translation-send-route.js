/* Explicit audio route policies; never captures, plays, or sends media. */
(function(root,factory){
  "use strict";
  const api=factory();
  if(typeof module==="object"&&module.exports)module.exports=api;
  else root.DexVoxTranslationSendRoute=api;
})(typeof window!=="undefined"?window:globalThis,function(){
  "use strict";
  const SEND_LABEL="BlackHole 2ch";
  // Browser metadata is not hardware attestation. First pilot supports only
  // exact known Apple-built-in and wired-monitor labels, never guessed USB/
  // Bluetooth names or an arbitrary label that happens to omit “virtual”.
  const INPUT_LABELS=new Set([
    "Built-in Microphone","MacBook Microphone","MacBook Air Microphone",
    "MacBook Pro Microphone","iMac Microphone","Studio Display Microphone"
  ]);
  const MONITOR_LABELS=new Set([
    "Built-in Output","Built-in Speakers","MacBook Speakers","MacBook Air Speakers",
    "MacBook Pro Speakers","iMac Speakers","Mac mini Speakers","Studio Display Speakers",
    "External Headphones"
  ]);
  const SEND_LABELS=new Set([SEND_LABEL]);
  // Receiving remote speech requires a separate wired headphone endpoint,
  // narrower than the private-playback/sending monitor allowlist.
  const RECEIVE_MONITOR_LABELS=new Set(["External Headphones","Built-in Headphones","Headphones"]);
  const VIRTUAL_LABEL=/blackhole|soundflower|loopback|voice\s*meeter|vb[ -]?(?:audio|cable)|virtual\s+(?:audio|cable)|multi[ -]output device|aggregate device/i;
  const DEVICE_KEYS=["kind","deviceId","label","groupId"];
  const KNOWN_PLANS=new WeakSet(), RECEIVE_PLANS=new WeakSet(), USED_ELEMENTS=new WeakSet();
  const error=message=>new Error(message);
  const realId=value=>typeof value==="string"&&/^[\x21-\x7e]{1,256}$/.test(value)&&
    !/^(?:default|communications|system[-_]?default)$/i.test(value);
  const validList=rows=>Array.isArray(rows)&&rows.length<=256;
  const virtualRows=rows=>rows.filter(row=>(row?.kind==="audioinput"||row?.kind==="audiooutput")&&
    typeof row.label==="string"&&VIRTUAL_LABEL.test(row.label));
  const exactOptions=value=>value&&typeof value==="object"&&
    Object.keys(value).sort().join(",")==="inputId,monitorId,sendId";

  function device(rows,id,kind,labels,message){
    const found=rows.filter(row=>row&&row.deviceId===id);
    if(found.length!==1)throw error(message);
    const d=found[0];
    if(d.kind!==kind||!labels.has(d.label)||!realId(d.groupId))throw error(message);
    return Object.freeze({kind,deviceId:id,label:d.label,groupId:d.groupId});
  }

  function plan(devices,selection){
    if(!validList(devices)||!exactOptions(selection))
      throw error("Choose the exact microphone, private playback and BlackHole 2ch send devices.");
    const {inputId,monitorId,sendId}=selection;
    if(![inputId,monitorId,sendId].every(realId)||new Set([inputId,monitorId,sendId]).size!==3)
      throw error("Choose three explicit devices. System default and device aliases cannot be used for Send.");
    const input=device(devices,inputId,"audioinput",INPUT_LABELS,
      "Choose a supported physical microphone in Audio settings. Virtual or unnamed inputs cannot be used for Send.");
    const monitor=device(devices,monitorId,"audiooutput",MONITOR_LABELS,
      "Choose a supported physical monitor in Audio settings. Private playback cannot use a virtual or unnamed device.");
    const send=device(devices,sendId,"audiooutput",SEND_LABELS,
      "Choose the exact BlackHole 2ch output. No other output can send the phrase.");
    if(virtualRows(devices).some(row=>[input.groupId,monitor.groupId].includes(row.groupId)))
      throw error("The microphone and private monitor must not share a virtual audio route.");
    const result=Object.freeze({input,monitor,send});
    KNOWN_PLANS.add(result);
    return result;
  }

  function isBlackHoleOutput(device){
    return device?.kind==="audiooutput"&&device.label===SEND_LABEL&&realId(device.deviceId)&&realId(device.groupId);
  }

  function isBlackHoleInput(device){
    return device?.kind==="audioinput"&&device.label===SEND_LABEL&&realId(device.deviceId)&&realId(device.groupId);
  }

  function uniqueNamedEndpoint(rows,endpoint){
    // Ignore reserved browser aliases, not alternate opaque IDs. A second
    // named endpoint is ambiguous even when its group has not been disclosed.
    return rows.filter(row=>row?.kind===endpoint.kind&&row.label===endpoint.label&&
      !(typeof row.deviceId==="string"&&/^(?:default|communications|system[-_]?default)$/i.test(row.deviceId))).length===1;
  }

  function receiveDispositionIsExact(rows,receive,monitor){
    return receive.deviceId!==monitor.deviceId&&receive.groupId!==monitor.groupId&&
      !virtualRows(rows).some(row=>row.groupId===monitor.groupId)&&
      [receive,monitor].every(endpoint=>{
        const seen=rows.filter(row=>row?.deviceId===endpoint.deviceId);
        return seen.length===1&&DEVICE_KEYS.every(key=>seen[0][key]===endpoint[key])&&
          uniqueNamedEndpoint(rows,endpoint);
      });
  }

  function planReceive(devices,selection){
    if(!validList(devices)||!selection||typeof selection!=="object"||
        Object.keys(selection).sort().join(",")!=="monitorId,receiveId")
      throw error("Choose the exact BlackHole 2ch return input and a separate physical headphone output.");
    const {receiveId,monitorId}=selection;
    if(!realId(receiveId)||!realId(monitorId)||receiveId===monitorId)
      throw error("Choose two different explicit devices. Default and device aliases cannot receive a phrase.");
    const receive=device(devices,receiveId,"audioinput",SEND_LABELS,
      "Choose the exact BlackHole 2ch input. No other device can receive the phrase.");
    const monitor=device(devices,monitorId,"audiooutput",RECEIVE_MONITOR_LABELS,
      "Choose supported wired headphones for private playback, not speakers or a virtual device.");
    if(!receiveDispositionIsExact(devices,receive,monitor))
      throw error("The return input or headphones are ambiguous or share a virtual route.");
    const result=Object.freeze({receive,monitor});
    RECEIVE_PLANS.add(result);
    return result;
  }

  function matchesReceive(expected,devices){
    return RECEIVE_PLANS.has(expected)&&validList(devices)&&
      receiveDispositionIsExact(devices,expected.receive,expected.monitor);
  }

  function privateOutputAllowed(devices,outputId){
    if(!validList(devices)||typeof outputId!=="string")return false;
    const audio=devices.filter(row=>row?.kind==="audioinput"||row?.kind==="audiooutput");
    const outputs=audio.filter(row=>row.kind==="audiooutput");
    const virtual=virtualRows(audio);
    const groups=new Set(virtual.filter(row=>realId(row.groupId)).map(row=>row.groupId));
    const dangerous=row=>virtual.includes(row)||groups.has(row.groupId);
    if(outputId===""){
      const defaults=outputs.filter(row=>/^(?:default|system[-_]?default)$/i.test(row.deviceId));
      if(defaults.some(dangerous))return false;
      if(!virtual.length)return true;   // No improved hardware claim for existing normal preview.
      if(defaults.length!==1||!realId(defaults[0].groupId))return false;
      const alias=defaults[0],label=typeof alias.label==="string"?
        alias.label.replace(/^(?:System )?Default\s*[-–—:]\s*/i,""):"";
      // Resolve a positively identifiable physical default to its exact named
      // group. When a bus exists, unknown/blank/ambiguous aliases fail closed.
      return MONITOR_LABELS.has(label)&&outputs.filter(row=>realId(row.deviceId)&&
        row.groupId===alias.groupId&&row.label===label&&!dangerous(row)).length===1;
    }
    if(!realId(outputId))return false;
    const selected=outputs.filter(row=>row.deviceId===outputId);
    return selected.length===1&&!dangerous(selected[0])&&
      (!virtual.length||(realId(selected[0].groupId)&&MONITOR_LABELS.has(selected[0].label)));
  }

  function matches(expected,devices){
    if(!KNOWN_PLANS.has(expected)||!validList(devices))return false;
    if(virtualRows(devices).some(row=>[expected.input.groupId,expected.monitor.groupId].includes(row.groupId)))return false;
    return [expected.input,expected.monitor,expected.send].every(original=>{
      const rows=devices.filter(row=>row&&row.deviceId===original.deviceId);
      return rows.length===1&&DEVICE_KEYS.every(key=>rows[0][key]===original[key]);
    });
  }

  function emptyAudio(element){
    return element&&element.localName==="audio"&&element.paused===true&&element.autoplay===false&&
      !element.src&&!element.currentSrc&&element.srcObject==null&&
      element.getAttribute?.("src")==null&&!element.querySelector?.("source");
  }

  async function bind({mediaDevices,element,plan:expected,current}={}){
    if(!KNOWN_PLANS.has(expected)||typeof current!=="function"||!current())
      throw error("The send selection is no longer current. Review the phrase and choose the devices again.");
    if(typeof mediaDevices?.enumerateDevices!=="function"||typeof element?.setSinkId!=="function")
      throw error("This browser cannot verify an exact output. The phrase was not sent.");
    if(!emptyAudio(element)||element.sinkId!==""||USED_ELEMENTS.has(element))
      throw error("Send requires a new empty audio player, separate from private playback.");
    // Reserve synchronously. Cancellation or failure cannot make a partly bound
    // element reusable for a newer phrase, preview, or alternate output.
    USED_ELEMENTS.add(element);
    const exact=expected.send.deviceId;
    function checkOwnership(){
      if(!current()||!emptyAudio(element))
        throw error("The send selection changed. The phrase was not sent.");
    }
    async function verifyDevices(){
      let rows;
      try{ rows=await mediaDevices.enumerateDevices(); }
      catch{ throw error("The selected audio devices could not be verified. The phrase was not sent."); }
      checkOwnership();
      if(!matches(expected,rows))throw error("An audio device changed or disappeared. Review the routing before sending.");
    }
    await verifyDevices();
    if(element.sinkId!=="")throw error("The send player was already routed. The phrase was not sent.");
    try{ await element.setSinkId(exact); }
    catch{ throw error("Could not route to the selected BlackHole 2ch output. The phrase was not sent."); }
    checkOwnership();
    if(element.sinkId!==exact)throw error("The browser did not confirm BlackHole 2ch. The phrase was not sent.");
    await verifyDevices();
    if(element.sinkId!==exact)throw error("The send output changed. The phrase was not sent.");
    return expected;
  }

  return Object.freeze({plan,matches,bind,isBlackHoleOutput,privateOutputAllowed,
    isBlackHoleInput,planReceive,matchesReceive});
});
