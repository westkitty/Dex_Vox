"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const panel = $("signatureReferences"), scene = $("sceneView"), audio = $("signatureAudio");
  const character = $("signatureCharacter"), take = $("signatureTake"), status = $("signatureStatus");
  const review = $("signatureReview"), name = $("signatureName"), heard = $("signatureHeard");
  const start = $("signaturePlay"), stop = $("signatureStop"), save = $("signatureSave"), saved = $("signatureSaved");
  const statusText = value => {status.textContent = value;};
  const api = (action, body, signal) => request("/api/signature/" + action, body, signal);
  const validTicket = value => typeof value === "string" && /^[a-f0-9]{32}$/.test(value);
  function cancelTicket(value) {
    if (validTicket(value)) api("cancel", {ticket:value}, AbortSignal.timeout(2500)).catch(() => {});
  }
  let epoch = 0, controller, revision, candidates = [], ticket, pin, mediaURL;
  let reviewComplete = false, ownerChecked = false, playingKind = null;

  const present = () => panel.open && !scene.hidden;
  const current = stamp => stamp === epoch && present();
  function retire() {
    epoch++;
    controller?.abort(); controller = null;
    const previous = ticket;
    ticket = pin = null; playingKind = null; reviewComplete = ownerChecked = false;
    review.hidden = true; heard.checked = false; name.value = ""; save.disabled = true; stop.hidden = true;
    audio.pause(); audio.removeAttribute("src"); audio.load();
    if (mediaURL) URL.revokeObjectURL(mediaURL);
    mediaURL = null;
    start.disabled = !take.value;
    cancelTicket(previous);
    return epoch;
  }
  function tracked() {
    controller = new AbortController();
    return AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]);
  }
  function choose(select, value, label) {
    const option = document.createElement("option");
    option.value = value; option.textContent = label;
    select.append(option);
  }
  function button(label, click) {
    const control = document.createElement("button");
    control.type = "button"; control.textContent = label; control.onclick = click;
    return control;
  }
  async function attach(result, checksum, stamp) {
    if (result.sha256 !== checksum || typeof result.wav !== "string" || result.wav.length > 2_000_000)
      throw Error("The exact take could not be verified. Reload references.");
    const bytes = Uint8Array.from(atob(result.wav), character => character.charCodeAt(0));
    const digest = [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))]
      .map(value => value.toString(16).padStart(2, "0")).join("");
    if (!current(stamp)) return false;
    if (digest !== checksum) throw Error("The audio checksum changed. No substitute was played.");
    stopAudio(); // This audition uses the same single-output Recording Desk convention.
    mediaURL = URL.createObjectURL(new Blob([bytes], {type:"audio/wav"}));
    audio.muted = false; audio.volume = 1; audio.playbackRate = 1; audio.src = mediaURL;
    await audio.play();
    return current(stamp);
  }

  function drawSaved(rows) {
    saved.replaceChildren();
    if (!rows.length) {
      const empty = document.createElement("p");
      empty.textContent = "No saved references for this character."; empty.className = "hint"; saved.append(empty);
      return;
    }
    const list = document.createElement("ul");
    for (const row of rows) {
      const item = document.createElement("li");
      const label = document.createElement("span");
      label.textContent = row.label + (row.state === "current" ? "" :
        row.state === "stale_revision" ? " · Character settings changed" : " · Original audio unavailable");
      item.append(label, " ");
      if (row.state === "current") {
        const listen = button("Play reference", () => playSaved(row));
        listen.setAttribute("aria-label", "Play reference: " + row.label);
        item.append(listen, " ");
      }
      const remove = button("Remove reference", async () => {
        if (!confirm("Remove this reference? Its original recording will stay.")) return;
        const stamp = retire();
        try {
          await api("remove", {character:row.character,reference:row.id}, tracked());
          if (current(stamp)) await reload("Reference removed. Original take kept.");
        } catch (error) {if (current(stamp)) statusText(error.message);}
      });
      remove.setAttribute("aria-label", "Remove reference: " + row.label);
      item.append(remove); list.append(item);
    }
    saved.append(list);
  }

  async function reload(message) {
    const stamp = retire();
    const previous = take.value;
    const signal = tracked();
    take.disabled = start.disabled = true;
    saved.replaceChildren();
    try {
      if (!character.options.length) {
        const castData = await request("/api/cast",undefined,signal);
        if (!current(stamp)) return;
        for (const member of castData.cast) choose(character,member.id,member.name);
        const openScene = typeof currentSceneForSignatures === "function" ? currentSceneForSignatures() : null;
        if (openScene && Array.from(character.options).some(option => option.value === openScene))
          character.value = openScene;
        character.disabled = !character.options.length;
      }
      if (!character.value) return;
      const data = await api("list",{character:character.value},signal);
      if (!current(stamp)) return;
      revision = data.revision; candidates = data.takes;
      take.replaceChildren();
      if (!candidates.length) choose(take,"","No selected imported takes");
      for (const row of candidates)
        choose(take,row.take_id,row.scene + " · Line " + row.line_number + " · " + (row.samples/24000).toFixed(1) + " s");
      if (candidates.some(row => row.take_id === previous)) take.value = previous;
      start.disabled = take.disabled = !take.value;
      drawSaved(data.references);
      statusText(message || (take.value ? "" : "Import an existing WAV in Recording Desk to use it as a reference."));
    } catch (error) {
      if (current(stamp)) statusText(error.message);
    }
  }

  async function playCandidate() {
    if (start.disabled) return;
    const row = candidates.find(item => item.take_id === take.value);
    if (!row) return;
    const stamp = retire();
    pin = {character:character.value,take_id:row.take_id,sha256:row.sha256,revision};
    playingKind = "candidate"; start.disabled = true; stop.hidden = false;
    statusText("Loading the exact original take…");
    try {
      // A preview can already have issued a host ticket when the view retires.
      // Keep this bounded response readable so a stale ticket can be canceled
      // without decoding its audio or making it eligible for review.
      const result = await api("preview",pin,AbortSignal.timeout(10000));
      if (!current(stamp)) {
        cancelTicket(result.ticket);
        return;
      }
      if (!validTicket(result.ticket)) throw Error("The exact listening review could not be confirmed.");
      ticket = result.ticket;
      if (await attach(result,pin.sha256,stamp) && !reviewComplete) statusText("Playing the exact take. Listen to the end.");
    } catch (error) {
      if (current(stamp)) {retire();statusText(error.message);}
    }
  }
  async function playSaved(row) {
    const stamp = retire();
    playingKind = "saved"; stop.hidden = false;
    statusText("Checking the saved original…");
    try {
      const result = await api("play",{character:row.character,reference:row.id,sha256:row.sha256,revision:row.revision},tracked());
      if (current(stamp) && await attach(result,row.sha256,stamp)) statusText("Playing saved reference.");
    } catch (error) {
      if (current(stamp)) {retire();statusText(error.message);}
    }
  }
  function updateSave() {save.disabled = !(reviewComplete && ownerChecked && heard.checked && name.value.trim());}
  function stopReview() {retire();statusText("Stopped. Play the whole take again before saving.");}
  audio.addEventListener("ended", async event => {
    if (!event.isTrusted || !audio.ended || !present() || !mediaURL) return;
    const stamp = epoch;
    if (playingKind === "saved") {retire();statusText("Reference finished.");return;}
    if (playingKind !== "candidate" || !ticket || audio.muted || audio.volume <= 0 || audio.playbackRate !== 1) return;
    try {
      const proof = await api("ended",{ticket},tracked());
      if (!current(stamp) || proof.ready !== true) return;
      reviewComplete = true; ownerChecked = false; heard.checked = false;
      review.hidden = false; stop.hidden = true; start.disabled = false;
      statusText("Playback finished. Name the reference and confirm that you listened.");
      updateSave();
    } catch (error) {
      if (current(stamp)) {retire();statusText(error.message);}
    }
  });
  audio.addEventListener("error", () => {if (mediaURL) {retire();statusText("This take did not play. Reload and try again.");}});
  heard.addEventListener("change",event => {ownerChecked = event.isTrusted && heard.checked;updateSave();});
  name.addEventListener("input",updateSave);
  review.addEventListener("submit",async event => {
    event.preventDefault();
    if (save.disabled || !ticket || !pin || !reviewComplete || !ownerChecked) return;
    const stamp = epoch;
    save.disabled = true; start.disabled = true;
    try {
      await api("save",{...pin,ticket,label:name.value,reviewed:true},tracked());
      if (current(stamp)) await reload("Saved as a private reference. The assigned voice was not changed.");
    } catch (error) {
      if (current(stamp)) {retire();statusText(error.message);}
    }
  });
  panel.addEventListener("toggle",()=>{if (present()) reload();else retire();});
  character.addEventListener("change",()=>reload());
  take.addEventListener("change",()=>{retire();statusText("");});
  $("signatureRefresh").addEventListener("click",()=>reload());
  start.addEventListener("click",playCandidate);
  stop.addEventListener("click",stopReview);
  $("player").addEventListener("play",()=>{if (playingKind || ticket) stopReview();});
  new MutationObserver(()=>{if (!present()) retire();else reload();}).observe(scene,{attributes:true,attributeFilter:["hidden"]});
  window.addEventListener("pagehide",retire);
})();
