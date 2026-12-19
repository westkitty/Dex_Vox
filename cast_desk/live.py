"""Continuous-mic browser transport. Text and audio stay on the host Mac."""
from concurrent.futures import ThreadPoolExecutor
from collections import deque
from dataclasses import dataclass
from contextlib import contextmanager
import base64
import json
from itertools import islice
import platform
from threading import Condition, Event, Lock
import time
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler
import uuid

from .asr_vocabulary import spelling_hints
from .engine_lifecycle import PASSIVE_TIMEOUT, reported_lease_seconds, resident_seconds
from .engine_ports import LiveEnginePorts, local_engine_ports
from .live_events import VoiceEvent, MAX_TRACE
from .live_caption_capture import LiveCaptionCapture
from .native_caption_host import configured_native_caption_host
from .local_model import configured_name, local_catalog, remote_metadata
from .profiles import DEFAULT_RESPONSE_POLICY, pronunciations_for
from .session_modes import DEFAULT_SESSION_MODE, select_session_mode, session_mode_guidance
from .speech_segments import sentences, text_reply
from .shelf import VoiceServiceUnavailable
from .studio import CAST, RATE, Problem, audio_info, dialogue


MIC_RATE = 16000
MAX_MIC = MIC_RATE * 2 * 15
IDLE_SECONDS = 90
MAX_VOICE_CHUNKS = 5
SHORT_VOICE_PHRASE_CHARS = 80
SHORT_VOICE_PHRASE_MAX_SAMPLES = 30 * RATE
STANDARD_INFERENCE_PRESET = "standard"
INFERENCE_OUTPUT_TOKENS = {STANDARD_INFERENCE_PRESET: 100, "quick": 56, "extended": 160}
LIVE_CONTEXT_TOKENS = 2048

REPLY_POLICY = {
    "brief": (
        "Response style: answer in one or two short, direct points. "
        "Do not steer into a new topic or ask a routine follow-up.",
        2, 650,
    ),
    "deliberate": (
        "Response style: use measured, well-separated thoughts and natural punctuation. "
        "Answer first; ask at most one useful follow-up when it helps.",
        4, 1600,
    ),
}


def _policy_text(parts, stop, limit):
    """Keep short policies bounded even when a model ignores the style request."""
    if limit is None:
        return text_reply(parts, stop)
    chunks = []
    for part in parts:
        if stop.is_set():
            return ""
        if not chunks:
            part = part.lstrip()
        if len(part) > limit:
            if limit:
                chunks.append(part[:limit])
            if part[limit:].strip():
                clipped = "".join(chunks)[:-1].rstrip()
                return clipped + "…" if clipped else ""
            # Padding beyond the visible limit is not truncation. Keep reading
            # only to distinguish end-of-stream from more visible content.
            limit = 0
        elif part:
            chunks.append(part)
            limit -= len(part)
    return "" if stop.is_set() else "".join(chunks).rstrip()


def inference_selection(preset):
    if not isinstance(preset, str) or preset not in INFERENCE_OUTPUT_TOKENS:
        raise Problem("Choose a valid model performance preset.")
    return {"inference_preset": preset, "inference_options": {
        "num_predict": INFERENCE_OUTPUT_TOKENS[preset], "num_ctx": LIVE_CONTEXT_TOKENS,
    }}


class VoiceNotReady(Problem):
    """A live start must not request the microphone for this voice."""


class ModelCatalogUnavailable(Problem):
    """Recoverable read-only transport failure, not a model mismatch."""


class LiveBackend:
    def __init__(self, studio, model, whisper, *, engines: LiveEnginePorts | None = None, prefix_recognizer=None):
        self.studio, self.model, self.whisper = studio, model, whisper
        self.engines = local_engine_ports(studio) if engines is None else engines
        # Only internal, explicitly supplied fixture/host capabilities may opt in.
        # The synchronous built-in MLX adapter does not prove bounded cancellation.
        self._prefix_recognizer = prefix_recognizer
        self.native_caption_host = (
            configured_native_caption_host(whisper,synthetic=bool(getattr(studio,"test_voices",True)),
                                           data_root=getattr(studio,"root",None))
            if prefix_recognizer is None and model and whisper is not None else None
        )
        self.asr_lock = Lock()
        self.tts_lock = Lock()

    @property
    def enabled(self):
        return bool(self.model and self.whisper)

    @property
    def caption_preview_available(self):
        return self.enabled and callable(self._prefix_recognizer)

    def hear_prefix(self, pcm, stop):
        recognize = self._prefix_recognizer
        if not callable(recognize) or stop.is_set() or not self.asr_lock.acquire(blocking=False):
            return ""  # A speculative decode never queues ahead of ordinary ASR.
        try:
            return "" if stop.is_set() else recognize(pcm, self.whisper, stop)
        finally:
            self.asr_lock.release()

    def preflight(self, speaker):
        if speaker not in CAST:
            raise Problem("Choose a character from the cast.")
        if not self.enabled:
            raise Problem("Start Dex Vox with your existing Ollama and MLX Whisper models to use Live Talk.")
        return self._voice(speaker)[0]

    def _voice(self, speaker):
        try:
            bound=self.studio.voice_binding(speaker)
            return bound, self.studio.shelf.validate_binding(bound) if bound else None
        except Problem as e:
            raise VoiceNotReady(str(e)) from e

    def voice_readiness(self, speaker):
        if not isinstance(speaker,str) or speaker not in CAST:
            raise Problem("Choose a character from the cast.")
        try:
            _, profile=self._voice(speaker)
        except VoiceNotReady as error:
            bound=self.studio.shelf and self.studio.shelf.binding(speaker)
            if bound and isinstance(error.__cause__, VoiceServiceUnavailable):
                return {"state":"unavailable","reason":"voice_service"}
            return {"state":"unavailable" if bound else "unassigned"}
        if not profile:
            return {"state":"unassigned"}
        # Exact identity lets the browser confirm the profile it assigned, not a same-named one.
        return {"state":"ready","name":profile["name"],"id":profile["id"],
                "engine":profile["engine"],"fingerprint":profile["fingerprint"]}

    def hear(self, pcm, stop, *, spelling=()):
        with self.asr_lock:
            if stop.is_set():
                return ""
            if spelling and self.engines.recognize_hinted is None:
                raise Problem("This speech recognizer does not support spelling hints.")
            try:
                if spelling:
                    return self.engines.recognize_hinted(pcm, self.whisper, spelling)
                return self.engines.recognize(pcm, self.whisper)
            except Exception as e:
                raise Problem("The local MLX Whisper model could not transcribe the turn.") from e

    def ollama(self, path, data=None, timeout=4):
        catalog_read=path=="/api/tags" and data is None
        req=Request("http://127.0.0.1:11434"+path, data=None if data is None else json.dumps(data).encode(),
                    headers={"Content-Type":"application/json"})
        try:
            with build_opener(ProxyHandler({})).open(req,timeout=timeout) as r:
                return json.loads(r.read(262144))
        except HTTPError as e:
            e.close()
            # Do not export broker response bodies or guess which resources
            # are constrained. Only the explicit empty preload uses this.
            if path=="/api/generate" and e.code in (429,503,507):
                raise Problem("Ollama is busy or short on resources. Wait for other model jobs to finish, then try Load selected model again.") from e
            if catalog_read and e.code in (408,429,500,502,503,504,507):
                raise ModelCatalogUnavailable("The local Ollama service could not confirm the model.") from e
            raise Problem("The local Ollama service could not confirm the model.") from e
        except OSError as e:
            failure=ModelCatalogUnavailable if catalog_read else Problem
            raise failure("The local Ollama service could not confirm the model.") from e
        except ValueError as e:
            raise Problem("The local Ollama service could not confirm the model.") from e

    def local_catalog(self):
        return local_catalog(self.ollama("/api/tags"))

    def models(self):
        return sorted(self.local_catalog())

    def model_identity(self, requested=None):
        name=self.model if requested is None else requested
        if not isinstance(name,str) or not 0<len(name)<=180:
            raise Problem("Choose an installed local Ollama model.")
        catalog=self.local_catalog()
        selected=configured_name(name,catalog)
        if selected is None:
            raise Problem("The selected model is not installed as a verified local model on this computer.")
        return selected,catalog[selected]

    def selected_model(self, requested=None):
        return self.model_identity(requested)[0]

    def verify_model_details(self, selected):
        details=self.ollama("/api/show",{"model":selected})
        if remote_metadata(details):
            raise Problem("The selected model must run locally on this computer.")
        capabilities=details.get("capabilities")
        if not isinstance(capabilities,list) or "completion" not in capabilities:
            raise Problem("Ollama did not confirm conversation support for this installed model.")

    def check_model_pin(self, selected, digest, *, preparing=False, text_turn_stop=None):
        try:
            observed=self.model_identity(selected)
        except ModelCatalogUnavailable:
            if text_turn_stop is None:
                raise
            # After accepting text, recover one transient catalog read only.
            # No chat request has been issued, and the exact pin must still match.
            if text_turn_stop.wait(.15):
                return
            try:
                observed=self.model_identity(selected)
            except ModelCatalogUnavailable as e:
                raise Problem("Ollama on the Dex Vox host did not answer the model check. No reply was requested.") from e
        if observed!=(selected,digest):
            if preparing:
                raise Problem("The selected local model changed while preparing. Refresh installed models and choose the model again.")
            raise Problem("The selected local model changed. End this conversation and start a new one.")

    def _loaded_lease(self, selected, digest=None):
        reply=self.ollama("/api/ps")
        if not isinstance(reply,dict) or not isinstance(reply.get("models"),list):
            raise Problem("Ollama could not verify the loaded model. Check local services, then try Load selected model again.")
        rows = [row for row in reply["models"] if isinstance(row, dict) and row.get("name") == selected]
        if len(rows) != 1:
            return None
        row = rows[0]
        # Older brokers reported only the name after an explicit load.
        # Accept that legacy response, but never ignore a contradictory
        # advertised lease, context or pin.
        if not (row.get("model", selected) == selected and not remote_metadata(row)
                and ("context_length" not in row or
                     type(row["context_length"]) is int and row["context_length"] == LIVE_CONTEXT_TOKENS)
                and (digest is None or "digest" not in row or local_catalog(reply).get(selected) == digest)):
            return None
        if "expires_at" not in row:
            return IDLE_SECONDS
        remaining = reported_lease_seconds(row)
        return min(remaining, IDLE_SECONDS) if remaining is not None and remaining > 0 else None

    def loaded(self, selected, digest=None):
        return self._loaded_lease(selected, digest) is not None

    def reuse_warm(self, selected, digest):
        try:
            records = self.ollama("/api/ps", None, PASSIVE_TIMEOUT)
        except Problem:
            return None  # The explicit checked preload still works on older brokers.
        seconds = resident_seconds(records, selected, digest, context=LIVE_CONTEXT_TOKENS)
        if seconds is None:
            return None
        return {"loaded": selected, "idle_seconds": min(IDLE_SECONDS, seconds), "reused": True}

    def warm(self, selected, digest):
        # An empty request loads only the selected installed model, with the
        # same context size as chat so the first turn does not reload it.
        answer=self.ollama("/api/generate",{
            "model":selected,"keep_alive":"90s","stream":False,
            "options":{"num_ctx":LIVE_CONTEXT_TOKENS},
        },timeout=75)
        remaining = self._loaded_lease(selected, digest) if isinstance(answer, dict) and not answer.get("error") else None
        if remaining is None:
            raise Problem("Ollama did not confirm a warm model. Check local services, then try Load selected model again.")
        return {"loaded":selected,"idle_seconds":remaining}

    def generate(self, messages, stop, model=None, warm=False, *, inference_preset=STANDARD_INFERENCE_PRESET):
        if stop.is_set():
            return
        yield from self.engines.stream({
            "model":model or self.model,"messages":messages,"stream":True,
            **({"keep_alive":"90s"} if warm else {}),
            "options":inference_selection(inference_preset)["inference_options"],
        },stop)

    def say(self, speaker, sentence, stop, pinned=None, *, on_phase=None):
        with self.tts_lock:
            if stop.is_set():
                return b""
            bound=self.studio.voice_binding(speaker)
            if pinned!=bound:
                raise Problem("The approved cast voice changed. Start a new conversation; no substitute was used.")
            if bound:
                if on_phase is not None and self.engines.render_observed is not None:
                    return self.engines.render_observed(speaker,sentence,bound,stop,on_phase)
                return self.engines.render_exact(speaker,sentence,bound,stop)
            return self.studio.renderer(speaker,sentence)


@dataclass
class _TextBranch:
    original_turn: int
    input: str
    original: str
    preceding: tuple
    alternate_turn: int | None = None
    alternate: str | None = None
    delivered: bool = False


class LiveSession:
    def __init__(self, character, backend, *, model=None, settings=None, recap="", no_history=False,
                 text_only=False, warm=False, synthetic=False, pinned_voice=None, capture_events=False,
                 inference_preset=STANDARD_INFERENCE_PRESET, spelling=(), model_digest=None,
                 session_mode=DEFAULT_SESSION_MODE, exclusive=False, caption_preview=False, native_caption=None):
        self.exclusive=exclusive
        self.session_mode=select_session_mode(session_mode)
        self.model_digest=model_digest
        self.spelling=tuple(spelling)
        self.character,self.backend=character,backend
        self.model,self.settings,self.recap=model,settings or {},recap
        self.inference_preset=inference_selection(inference_preset)["inference_preset"]
        self.no_history,self.text_only,self.warm=no_history,text_only,warm
        self.pinned_voice=pinned_voice
        self.synthetic=synthetic or platform.system()!="Darwin"
        self.opened=time.monotonic()
        self.receipt_id=uuid.uuid4().hex
        self.metrics={}
        self.latest_ack=None
        self.bookmark_passage=None
        self._text_branch=None
        self.cv=Condition()
        self.events = deque(maxlen=8)
        if capture_events and not synthetic:
            raise ValueError("Redacted capture is only available to explicitly synthetic fixtures.")
        self._trace = [] if capture_events else None
        self._trace_full = False
        self.seq=0
        self.turn=0
        self.done=False
        self.held=False
        self.review_turn=None
        self.review_ready=False
        self.review_presented=False
        self._caption=LiveCaptionCapture(self.receipt_id, character) if caption_preview else None
        self.native_caption=native_caption
        self._caption_client_seen=False
        self._caption_working=False
        self.active=False
        self.stop=Event()
        self.heard=deque(maxlen=6)
        self.pending=None
        self.last_use=time.monotonic()
        self.work=ThreadPoolExecutor(max_workers=1,thread_name_prefix="dex-live")
        self.worker_idle=Event()
        self.worker_idle.set()
        self.last_turn_mono=None

    def _foreground_work(self, fn, *args):
        with self.cv:
            # A Future may have started but not acquired this lock before
            # close. It must not run an engine or claim a drain in that case.
            if self.done:
                return
            self.worker_idle.clear()
        try:
            return fn(*args)
        finally:
            self.worker_idle.set()

    def _record_frame(self, row):
        if self._trace is not None:
            if len(self._trace)<MAX_TRACE:
                self._trace.append(row)
            else:
                self._trace_full=True

    def redacted_fixture(self):
        with self.cv:
            if self._trace is None or self._trace_full:
                raise ValueError("No complete synthetic trace is available.")
            return tuple(self._trace)

    def _event(self, kind, gen, **data):
        with self.cv:
            if self.done or gen!=self.turn:
                return
            if kind=="audio":
                # Bound queued audio if playback/client has stopped collecting.
                ok=self.cv.wait_for(lambda: self.done or gen!=self.turn or len(self.events)<6,timeout=8)
                if not ok:
                    raise Problem("Playback stopped collecting audio. No reply was marked heard.")
                if self.done or gen!=self.turn:
                    return
            branch=self._text_branch
            if kind in ("error","empty") and branch is not None and branch.alternate_turn == gen:
                self._text_branch=None
            event=VoiceEvent.make(self.receipt_id,gen,self.seq+1,kind,data)
            self.seq=event.seq
            self.events.append(event)
            self._record_frame(event.redacted())
            self.cv.notify_all()

    def _interrupt(self, *, sealing_native_caption=False):
        self.stop.set()
        if self.native_caption:
            if sealing_native_caption:
                self.native_caption.seal_preview()
            else:
                self.native_caption.interrupt()
        if self._caption:
            self._caption.reset()
        if self.active and self.turn in self.metrics:
            self._terminal(self.turn,"interrupted")
        self.turn+=1
        self._record_frame(("advance",self.turn,0))
        self.active=False
        self.events.clear()
        self._text_branch=None
        self.pending=None
        self.review_turn=None
        self.review_ready=False
        self.review_presented=False
        self.cv.notify_all()
        return self.turn

    def interrupt(self):
        with self.cv:
            if self.done:raise Problem("Conversation is closed.")
            return {"turn":self._interrupt()}

    def hold(self):
        with self.cv:
            if self.done or self.text_only:
                raise Problem("Only an open voice conversation can be held.")
            if not self.held:
                self.held=True
                self._interrupt()
                self.last_use=time.monotonic()
            return {"turn":self.turn,"held":True}

    def resume(self):
        with self.cv:
            if self.done or self.text_only or not self.held:
                raise Problem("This voice conversation is not on hold.")
        # Never reopen the mic for a changed or unavailable pinned voice.
        if isinstance(self.backend,LiveBackend):
            if self.backend.preflight(self.character)!=self.pinned_voice:
                raise VoiceNotReady("The cast voice changed while on hold. Start a new conversation.")
        with self.cv:
            if self.done or self.text_only or not self.held:
                raise Problem("This voice conversation is no longer on hold.")
            if self.native_caption:
                self.native_caption.assert_ready()
            self.held=False
            self.last_use=time.monotonic()
            return {"turn":self.turn,"held":False}

    def _caption_gate(self, turn):
        if not self._caption or (not self.native_caption and not self.backend.caption_preview_available):
            raise Problem("Live caption preview is not available for this conversation.")
        if (self.done or self.text_only or self.held or self.active or self.review_turn is not None
                or type(turn) is not int or turn != self.turn):
            raise Problem("Start captioning only in the current listening voice turn.")
        if self.native_caption:
            self.native_caption.assert_ready()

    def caption_begin(self, turn):
        with self.cv:
            self._caption_gate(turn)
        # The voice shelf may be slow. A hold/interrupt/close cannot wait on it.
        approved=self.backend.preflight(self.character)
        with self.cv:
            self._caption_gate(turn)
            if approved != self.pinned_voice:
                raise VoiceNotReady("The cast voice changed. Start a new conversation.")
            answer=self._caption.begin(turn)
            self._caption_client_seen=True
            self.last_use=time.monotonic()
            return answer

    def caption_append(self, turn, capture, offset, pcm):
        with self.cv:
            self._caption_gate(turn)
            answer, schedule=self._caption.append(turn,capture,offset,pcm)
            if schedule and not self._caption_working:
                self._caption_working=True
                self.work.submit(self._foreground_work,self._pump_captions)
            self.last_use=time.monotonic()
            return answer

    def _pump_captions(self):
        while True:
            with self.cv:
                revision=self._caption.revision
            if self._caption.run_next(self._native_prefix if self.native_caption else self.backend.hear_prefix):
                continue
            with self.cv:
                # Don't lose a threshold crossed while the worker was deciding to leave.
                if revision==self._caption.revision:
                    self._caption_working=False
                    return

    def _native_prefix(self, pcm, stop):
        if stop.is_set() or not self.backend.asr_lock.acquire(blocking=False):
            return ""
        try:
            return self.native_caption.preview(pcm,stop)
        finally:
            self.backend.asr_lock.release()

    def caption_read(self, turn, capture):
        with self.cv:
            self._caption_gate(turn)
            return self._caption.read(turn,capture)

    def caption_cancel(self, turn, capture):
        with self.cv:
            self._caption_gate(turn)
            self._caption.require(turn,capture)
            if self.native_caption:
                self.native_caption.interrupt()
            self._caption.reset()
            return {"turn":turn,"capture":capture,"cancelled":True}

    def submit(self, pcm, review=False, *, capture=None, capture_turn=None):
        if self.text_only:
            raise Problem("This conversation is transcript-only.")
        if not isinstance(pcm,bytes) or not MIC_RATE//2<=len(pcm)<=MAX_MIC or len(pcm)%2:
            raise Problem("Speak for at least a short phrase and no more than 15 seconds.")
        if self._caption:
            with self.cv:
                self._caption_gate(capture_turn)
                self._caption.validate_final(capture_turn,capture,pcm)
                # The ordinary worker uses fresh whole-turn ASR and the existing editable review.
                return self._submit(pcm,review=True)
        if capture is not None:
            raise Problem("Live caption preview is not available for this conversation.")
        return self._submit(pcm,review=review or bool(self.spelling))

    def submit_text(self, text):
        return self._submit(dialogue(text))

    def request_text_alternate(self, original_turn):
        with self.cv:
            branch=self._text_branch
            if (self.done or not self.text_only or self.no_history or self.active
                    or type(original_turn) is not int or branch is None or branch.alternate_turn is not None
                    or branch.original_turn != original_turn
                    or self.bookmark_passage != (original_turn, branch.input, branch.original)):
                raise Problem("Only the latest displayed text reply can try one alternative.")
            return self._submit(branch.input,branch=branch)

    def choose_text_alternate(self, turn, keep):
        with self.cv:
            branch=self._text_branch
            if (self.done or not self.text_only or self.no_history or type(keep) is not bool
                    or type(turn) is not int or turn != self.turn or branch is None
                    or branch.alternate_turn != turn or not branch.delivered or not branch.alternate
                    or not self.heard or self.heard[-1] != (branch.input,branch.original)):
                raise Problem("Only the current delivered alternative can be chosen once.")
            if keep:
                self.heard[-1]=(branch.input,branch.alternate)
                self.bookmark_passage=(turn,branch.input,branch.alternate)
            self._text_branch=None
            self.events.clear()
            self.last_use=time.monotonic()
            self.cv.notify_all()
            return {"kept":keep,"bookmark_turn":self.bookmark_passage[0]}

    def cancel_text_alternate(self, turn):
        with self.cv:
            branch=self._text_branch
            if (self.done or not self.text_only or self.no_history or type(turn) is not int
                    or branch is None or branch.alternate_turn is None
                    or turn not in (branch.original_turn,branch.alternate_turn)):
                raise Problem("The requested text alternative is no longer active.")
            self.last_use=time.monotonic()
            return {"turn":self._interrupt()}

    def confirm_review(self, turn, text):
        if type(turn) is not int:
            raise Problem("Choose the current speech draft.")
        return self._submit(dialogue(text),confirmed=turn)

    def _submit(self, value, *, review=False, confirmed=None, branch=None):
        with self.cv:
            if self.done:raise Problem("Conversation is closed.")
            if self.held:raise Problem("Resume the conversation before speaking or sending text.")
            if branch is None and self._text_branch is not None and self._text_branch.alternate_turn is not None:
                raise Problem("Choose a reply or cancel the alternative before sending new text.")
            if confirmed is not None:
                if (self.text_only or self.review_turn!=confirmed or not self.review_ready
                        or (self._caption and not self.review_presented)):
                    raise Problem("This speech draft has expired or was already sent.")
            elif self.review_turn is not None:
                raise Problem("Send or discard the current speech draft before speaking again.")
            if branch is None and confirmed is None and self.last_turn_mono is not None and time.monotonic()-self.last_turn_mono<.34:
                raise Problem("Wait a moment before sending another utterance.")
            self.last_turn_mono=time.monotonic()
            gen=self._interrupt(sealing_native_caption=(
                bool(self.native_caption) and review and isinstance(value,bytes)
            ))
            self.review_turn=gen if review else None
            self.stop=stop=Event()
            self.active=True
            self.last_use=time.monotonic()
            self.metrics[gen]={"utterance": "typed" if isinstance(value,str) else "mic"}
            if len(self.metrics)>300:
                del self.metrics[min(self.metrics)]
            if branch is not None:
                branch.alternate_turn=gen
                self._text_branch=branch
            past=branch.preceding if branch is not None else () if self.no_history else tuple(self.heard)
            # Bound pending work: stop/cancel older queued futures, not the running ASR.
            prior=getattr(self,"future",None)
            if prior:prior.cancel()
            self.future=self.work.submit(self._foreground_work,self._run,gen,stop,value,past,
                                         self.last_turn_mono,review,branch)
        return {"turn":gen}

    def _run(self,gen,stop,pcm,past,received,review=False,branch=None):
        then=time.monotonic()
        self._stat(gen,worker_wait_ms=round(1000*(then-received)))
        try:
            if stop.is_set():return
            if isinstance(pcm,str):
                text=pcm
            else:
                self._event("transcribing",gen)
                if self.native_caption:
                    with self.backend.asr_lock:
                        text=self.native_caption.final(pcm,stop).strip()
                else:
                    text=self.backend.hear(pcm,stop,**({"spelling":self.spelling} if self.spelling else {})).strip()
            if not isinstance(pcm,str):
                self._stat(gen,asr_ms=round(1000*(time.monotonic()-then)))
            if stop.is_set():return
            if not text:
                self._event("empty",gen)
                return
            text=dialogue(text[:700])
            if review:
                with self.cv:
                    if not self.done and gen==self.turn and not stop.is_set():
                        self.review_ready=True
                        self._event("review",gen,text=text)
                return
            self._event("thinking",gen)
            prompt=(self.settings.get("prompt") or CAST[self.character]["persona"])
            prompt+=(" This is a text chat. Reply directly and concisely."
                     if self.text_only else
                     " Speak briefly, in natural sentences. You are having a voice conversation; no gestures, markdown, or stage directions.")
            policy=REPLY_POLICY.get(self.settings.get("response_policy", DEFAULT_RESPONSE_POLICY))
            voice_limit,text_limit=MAX_VOICE_CHUNKS,None
            if policy:
                instruction,voice_limit,text_limit=policy
                prompt+=" " + instruction
            if self.session_mode!=DEFAULT_SESSION_MODE:
                prompt+=session_mode_guidance(self.session_mode, CAST[self.character]["name"])
            if self.recap and not self.no_history:
                prompt+="\nOwner-authored continuity notes: "+self.recap
            messages=[{"role":"system","content":prompt}]
            for u,a in past:
                messages.extend([{"role":"user","content":u},{"role":"assistant","content":a}])
            messages.append({"role":"user","content":text})
            spoken=[]
            count=0
            if isinstance(self.backend,LiveBackend):
                if self.model_digest is not None:
                    if self.text_only:
                        self.backend.check_model_pin(self.model,self.model_digest,text_turn_stop=stop)
                    else:
                        self.backend.check_model_pin(self.model,self.model_digest)
                if stop.is_set():
                    return
                overrides={} if self.inference_preset==STANDARD_INFERENCE_PRESET else {"inference_preset": self.inference_preset}
                parts=self.backend.generate(messages,stop,model=self.model,warm=self.warm,**overrides)
            else:
                parts=self.backend.generate(messages,stop)
            llm_started=time.monotonic()
            def observed_parts():
                first=True
                for piece in parts:
                    if first and piece.strip() and not stop.is_set():
                        self._stat(gen,first_model_delta_ms=round(1000*(time.monotonic()-llm_started)))
                        first=False
                    yield piece
            stream=observed_parts()
            reply=_policy_text(stream,stop,text_limit) if self.text_only else ""
            voice_chunks=() if self.text_only else islice(sentences(stream,stop),voice_limit)
            for sentence in voice_chunks:
                if stop.is_set():return
                line=pronunciations_for(sentence,self.settings.get("pronunciation",[]))
                synth_started=time.monotonic()
                def observe_phase(phase):
                    # First observation offsets, not internal driver timestamps or acoustic proof.
                    key={"loading-model":"first_voice_loading_observed_ms",
                         "generating":"first_voice_generating_observed_ms",
                         "transferring":"first_voice_transfer_observed_ms"}.get(phase) if isinstance(phase,str) else None
                    if key and not stop.is_set():
                        with self.cv:
                            if self.turn==gen and not self.done and gen in self.metrics:
                                self.metrics[gen].setdefault(key,round(1000*(time.monotonic()-synth_started)))
                observe={"on_phase":observe_phase} if not spoken and self.pinned_voice else {}
                wav=(self.backend.say(self.character,line,stop,pinned=self.pinned_voice,**observe)
                     if isinstance(self.backend,LiveBackend) else self.backend.say(self.character,line,stop))
                if stop.is_set():return
                n,audio=audio_info(wav)
                # Reject an abnormally long take rather than playing or acknowledging a trim.
                if len(line) <= SHORT_VOICE_PHRASE_CHARS and n > SHORT_VOICE_PHRASE_MAX_SAMPLES:
                    raise Problem("The voice engine returned unusually long audio for a short reply. Try again or switch to text.")
                count+=n
                if not spoken:
                    self._stat(gen,first_buffer_ms=round(1000*(time.monotonic()-received)),
                               first_synthesis_ms=round(1000*(time.monotonic()-synth_started)))
                self._event("audio",gen,wav=base64.b64encode(wav).decode("ascii"),samples=n,
                            first_ms=round(1000*(time.monotonic()-then)) if not spoken else None)
                spoken.append(sentence)
            if not stop.is_set() and self.text_only and reply:
                with self.cv:
                    if gen==self.turn and not self.done:
                        if branch is not None:
                            if self._text_branch is not branch:
                                return
                            branch.alternate=reply
                        elif not self.no_history:
                            self.heard.append((text,reply))
                            self._text_branch=_TextBranch(gen,text,reply,past)
                        self._terminal(gen,"transcript")
                        self.active=False
                        self._event("transcript",gen,input=text,reply=reply)
            elif not stop.is_set() and count:
                with self.cv:
                    if gen==self.turn and not self.done:
                        self.pending=(gen,count,text," ".join(spoken))
                self._event("drained",gen,samples=count)
            elif not stop.is_set():
                self._event("error",gen,detail="No playable reply was returned.")
        except Exception as e:
            self._event("error",gen,detail=str(e) if isinstance(e,Problem) else "The local voice pipeline stopped.")
        finally:
            with self.cv:
                if gen==self.turn and self.pending is None:
                    self.active=False
                    if branch is not None and self._text_branch is branch and branch.alternate is None:
                        self._text_branch=None
                    if review:
                        if not self.review_ready:self.review_turn=None
                        # Review-only timing is not a failed or completed voice reply.
                    else:self._terminal(gen,"failed")

    def _terminal(self, gen, outcome):
        if gen in self.metrics:
            row=self.metrics[gen]
            if "outcome" not in row:
                row.update(outcome=outcome,elapsed_ms=round(1000*(time.monotonic()-self.opened)))

    def _stat(self, gen, **values):
        with self.cv:
            if gen in self.metrics and self.turn==gen:
                self.metrics[gen].update(values)

    def expired(self, now):
        age=now-self.last_use
        return ((self.native_caption and not self._caption_client_seen and now-self.opened>25)
                or age>180 or (age>IDLE_SECONDS and not self.active))

    def transcript_mode(self):
        with self.cv:
            if self.done:
                raise Problem("Conversation is closed.")
            self.text_only=True
            self.held=False
            return {"turn":self._interrupt(),"text_only":True,"no_history":self.no_history,
                    "session_mode":self.session_mode}

    def diagnostics(self):
        with self.cv:
            return {"model":self.model,"warm_requested":self.warm,"active":self.active,
                    "session_mode":self.session_mode,
                    **inference_selection(self.inference_preset),
                    "turn_count":len(self.metrics),
                    "timings":[{"turn":number,**row} for number,row in list(self.metrics.items())[-12:]]}

    @staticmethod
    def _validate_timing(ms, stages):
        if ms is not None and (type(ms) is not int or not 0<ms<=120000):
            raise Problem("No valid first-audible output timing was supplied.")
        keys={"browser_first_decode_ms","browser_first_audio_poll_ms","browser_schedule_lead_ms"}
        if stages is not None and (not isinstance(stages,dict) or not stages.keys()<=keys or
            any(type(v) is not int or not 0<=v<=60000 for v in stages.values())):
            raise Problem("Invalid browser timing categories.")

    @staticmethod
    def _note_timing(row,ms,stages):
        if ms is not None:
            row.setdefault("mic_to_ear_ms",ms)
        for name,value in (stages or {}).items():
            row.setdefault(name,value)

    def measure(self, gen, ms, stages=None):
        # Compatibility for earlier clients. New clients send this in heard.
        with self.cv:
            row=self.metrics.get(gen)
            if not row or row.get("outcome")!="played" or row.get("utterance")!="mic":
                raise Problem("There is no acknowledged microphone playback for that turn.")
            if ms is None:
                raise Problem("No valid first-audible output timing was supplied.")
            self._validate_timing(ms,stages)
            self._note_timing(row,ms,stages)
            return {"accepted":True}

    def receipt(self):
        with self.cv:
            form={"kind":"session","receipt_version":2,"source":"synthetic" if self.synthetic else "hardware",
                  "session_id":self.receipt_id,"outcome":"closed","duration_ms":round(1000*(time.monotonic()-self.opened)),
                  "platform":platform.system(),"machine":platform.machine(),
                  "audio_path":"fixture" if self.synthetic else "physical",
                  "measurement":"fixture" if self.synthetic else "web-audio-output-clock"}
            turns=[{"kind":"turn","session_id":self.receipt_id,"turn_id":gen,"outcome":row["outcome"] if row["outcome"]!="played" or "mic_to_ear_ms" in row else "played_unmeasured",
                    "elapsed_ms":row["elapsed_ms"],
                    **({"mic_to_ear_ms":row["mic_to_ear_ms"]} if "mic_to_ear_ms" in row else {})}
                   for gen,row in self.metrics.items() if row.get("outcome") in ("played","interrupted","failed") and row["utterance"]=="mic"]
            return [form,*turns]

    def poll(self,cursor,wait_seconds=12):
        with self.cv:
            if not 0<=cursor<=self.seq:
                raise Problem("Live cursor is out of range.")
            if not self.done:
                self._caption_client_seen=True
            while self.events and self.events[0].seq<=cursor:self.events.popleft()
            self.cv.notify_all()
            self.cv.wait_for(lambda:self.done or bool(self.events) or cursor<self.seq,timeout=wait_seconds)
            if (self._caption and not self.done and self.review_ready and
                    any(event.kind=="review" and event.turn==self.review_turn for event in self.events)):
                self.review_presented=True
            if not self.done and not self.no_history:
                for event in self.events:
                    branch=self._text_branch
                    if event.kind == "transcript" and branch is not None and branch.alternate_turn == event.turn:
                        branch.delivered=True
                        continue
                    if event.kind == "transcript" and (
                        self.bookmark_passage is None or event.turn > self.bookmark_passage[0]
                    ):
                        # A generated transcript is not eligible until returned to this client.
                        self.bookmark_passage=(event.turn,event.payload.input,event.payload.reply)
            return {"turn":self.turn,"cursor":self.seq,"closed":self.done,"events":[event.wire() for event in self.events]}

    def ack(self,gen,samples,ms=None,stages=None,*,display_dialogue=False):
        with self.cv:
            if self.latest_ack==(gen,samples) and gen==self.turn:
                return {"heard":True}
            if self.pending and self.pending[:2]==(gen,samples) and gen==self.turn:
                self._validate_timing(ms,stages)
                _,_,u,a=self.pending
                if not self.no_history:
                    self.heard.append((u,a))
                    self.bookmark_passage=(gen,u,a)
                self.pending=None
                self.latest_ack=(gen,samples)
                self._record_frame(("ack",gen,samples))
                self.active=False
                self._terminal(gen,"played")
                row=self.metrics.get(gen)
                if row and row["utterance"]=="mic":
                    self._note_timing(row,ms,stages)
                reply={"heard":True}
                if display_dialogue is True:
                    # Return the acknowledged passage for the live view, without adding
                    # it to history, logs or repeated acknowledgements in private mode.
                    reply["dialogue"]={"input":u,"reply":a}
                return reply
            return {"heard":False}

    def save_bookmark(self, profiles, name, turn):
        """Explicitly save the newest delivered passage; never take passage text from the client."""
        with self.cv:
            if self.done or self.expired(time.monotonic()):
                raise Problem("Live session ended or expired. Start a new conversation.")
            if self.no_history:
                raise Problem("Bookmarks are off in a no-history conversation.")
            if self._text_branch is not None and self._text_branch.alternate_turn is not None:
                raise Problem("Choose a reply before saving a bookmark.")
            if type(turn) is not int or self.bookmark_passage is None or turn != self.bookmark_passage[0]:
                raise Problem("Only the latest acknowledged passage can be bookmarked.")
            _, spoken, reply = self.bookmark_passage
            return profiles.save_bookmark(self.character, name, spoken, reply)

    def close(self):
        with self.cv:
            self.done=True
            self._interrupt()
            self._record_frame(("close",self.turn,0))
            self.heard.clear()
            self.bookmark_passage=None
        self.work.shutdown(wait=False,cancel_futures=True)
        return self.native_caption.close() if self.native_caption else True


class LiveDesk:
    def __init__(self, backend, profiles=None, synthetic=False):
        self.backend,self.profiles,self.synthetic=backend,profiles,synthetic
        self.lock=Lock()
        self.sessions={}
        self.closing_sessions=0
        self._draining_workers=set()
        self.preparing=False
        self.native_preparing=False
        self.closed=False
        self.rehearsing=None

    def _prune_drained_workers(self):
        self._draining_workers={idle for idle in self._draining_workers if not idle.is_set()}

    def _remember_worker_drain(self, session):
        # Called under the desk lock after close. Keep only a signal, never
        # a closed session, its token, conversation content or engine future.
        self._prune_drained_workers()
        if not session.worker_idle.is_set():
            self._draining_workers.add(session.worker_idle)

    def _close_expired_locked(self, token):
        expired=self.sessions.pop(token)
        try:
            expired.close()
        finally:
            self._remember_worker_drain(expired)

    def release_occupancy(self):
        """Read aggregate blockers, including held, text-only, closing and draining work."""
        with self.lock:
            self._prune_drained_workers()
            return {
                "open_sessions": len(self.sessions)+self.closing_sessions+len(self._draining_workers),
                "model_preparations": int(self.preparing or self.native_preparing),
                "pronunciation_rehearsals": int(bool(self.rehearsing)),
            }

    def _check_rehearsing(self):
        if self.rehearsing:
            detail = ("A pronunciation rehearsal is running." if self.rehearsing == "pronunciation"
                      else "A voice or wording check is running.")
            raise Problem(detail + " Try again when it finishes.")

    @contextmanager
    def pronunciation_slot(self, kind="pronunciation"):
        """Admit a single voice or script check without locking through inference."""
        if kind not in ("pronunciation", "script check", "spoken roundtable", "voice preview"):
            raise ValueError("Unknown voice or wording check.")
        with self.lock:
            self._check_rehearsing()
            if self.closed or self.preparing or self.native_preparing:
                raise Problem("A model is loading. Try again when it finishes.")
            if self.sessions:
                detail = ("rehearsing" if kind == "pronunciation" else
                          "previewing a voice" if kind == "voice preview" else "checking the wording")
                raise Problem(f"End the current conversation before {detail}. If it was left open in a tab that closed or crashed, it ends by itself within 3 minutes.")
            # A closed token can still have a running model or voice worker.
            # All checks share that foreground capacity, not just the roundtable.
            self._prune_drained_workers()
            if self.closing_sessions or self._draining_workers:
                raise Problem("Wait for the previous voice activity to stop.")
            self.rehearsing=kind
        try:
            yield
        finally:
            with self.lock:
                self.rehearsing=None

    def get(self, token):
        with self.lock:
            s=self.sessions.get(token) if isinstance(token,str) else None
            if s and s.expired(time.monotonic()):
                self._close_expired_locked(token)
                s=None
            if not s:
                raise Problem("Live session ended or expired. Start a new conversation.")
            return s

    def prepare_model(self, requested=None, *, inference_preset=STANDARD_INFERENCE_PRESET):
        effective=inference_selection(inference_preset)
        if not isinstance(self.backend,LiveBackend) or not self.backend.model:
            raise Problem("The local model service is not configured.")
        with self.lock:
            if self.closed or self.preparing or self.native_preparing:
                raise Problem("A model is already loading. Try again when it finishes.")
            self._check_rehearsing()
            if self.sessions:
                raise Problem("End the current conversation before preparing another model.")
            self._prune_drained_workers()
            # A retired token can still own the local model until its
            # synchronous cleanup and asynchronous inference have unwound.
            if self.closing_sessions or self._draining_workers:
                raise Problem("The previous conversation is still closing. Try again when it finishes.")
            self.preparing=True
        try:
            model,digest=self.backend.model_identity(requested)
            self.backend.verify_model_details(model)
            self.backend.check_model_pin(model,digest,preparing=True)
            reused=self.backend.reuse_warm(model,digest)
            # Even a passive miss may have waited while the tag changed.
            # Never preload a now-stale selection or publish stale readiness.
            self.backend.check_model_pin(model,digest,preparing=True)
            if reused is not None:
                return {**reused,**effective}
            warmed=self.backend.warm(model,digest)
            if warmed is None:
                return None
            self.backend.check_model_pin(model,digest,preparing=True)
            return {**warmed,**effective}
        finally:
            with self.lock:
                self.preparing=False

    @property
    def caption_preview_available(self):
        if self.closed or not isinstance(self.backend,LiveBackend):
            return False
        if self.synthetic:
            return self.backend.caption_preview_available
        host=self.backend.native_caption_host
        return bool(host and host.available)

    def start(self,speaker,*,model=None,recap_id=None,no_history=False,text_only=False,warm=False,
              inference_preset=STANDARD_INFERENCE_PRESET, asr_vocabulary=False, session_mode=DEFAULT_SESSION_MODE, exclusive=False,
              comparison_pin=None, caption_preview=False):
        session_mode=select_session_mode(session_mode)
        if type(caption_preview) is not bool:
            raise Problem("Choose whether to preview live captions.")
        if caption_preview and (not self.caption_preview_available or text_only or no_history is not True
                                or asr_vocabulary or recap_id is not None):
            raise Problem("Live caption preview needs a compatible local recognizer and a private voice session without spelling hints.")
        if exclusive and (not text_only or not no_history or warm or recap_id is not None):
            raise Problem("Director turns require private text only.")
        effective=inference_selection(inference_preset)
        if type(asr_vocabulary) is not bool:
            raise Problem("Choose whether to use spelling hints.")
        if speaker not in CAST:
            raise Problem("Choose a character from the cast.")
        if inference_preset!=STANDARD_INFERENCE_PRESET and not isinstance(self.backend,LiveBackend):
            raise Problem("Performance presets require a compatible local model service.")
        selected=digest=None
        if isinstance(self.backend,LiveBackend):
            selected,digest=self.backend.model_identity(model)
            self.backend.verify_model_details(selected)
            self.backend.check_model_pin(selected,digest)
        pinned=None
        if not text_only or not isinstance(self.backend,LiveBackend):
            pinned=self.backend.preflight(speaker)
        settings,recap=self.profiles.live_settings(speaker,None if no_history else recap_id) if self.profiles else ({}, "")
        if comparison_pin is not None:
            # Internal call only. No client can override a profile through Live Talk.
            if (not exclusive or session_mode != DEFAULT_SESSION_MODE
                    or inference_preset != STANDARD_INFERENCE_PRESET
                    or (selected, digest, settings) != comparison_pin):
                raise Problem("The local model or character settings changed during comparison.")
            settings = {"prompt": settings.get("prompt"), "response_policy": DEFAULT_RESPONSE_POLICY}
        no_history=no_history or settings.get("no_history",False)
        spelling=()
        if asr_vocabulary and not text_only:
            if not isinstance(self.backend,LiveBackend) or self.backend.engines.recognize_hinted is None:
                raise Problem("This speech recognizer does not support spelling hints. Turn them off and start again.")
            spelling=spelling_hints(settings.get("pronunciation",[]))
            if not spelling:
                raise Problem("Save a written name under Character settings → Pronunciations, or turn spelling hints off.")
        if warm and isinstance(self.backend,LiveBackend):
            self.prepare_model(selected,inference_preset=inference_preset)
            self.backend.check_model_pin(selected,digest)
        sid=uuid.uuid4().hex
        native_host=self.backend.native_caption_host if caption_preview and not self.synthetic else None
        native=None
        admitted=False
        if native_host:
            with self.lock:
                self._check_rehearsing()
                if self.closed or self.preparing or self.native_preparing or self.sessions:
                    raise Problem("End the current local operation before starting native captions.")
                self._prune_drained_workers()
                if self.closing_sessions or self._draining_workers:
                    raise Problem("The previous conversation is still closing. Try again when it finishes.")
                self.native_preparing=True
        try:
            if native_host:
                if not self.backend.asr_lock.acquire(blocking=False):
                    raise Problem("Local speech recognition is busy. Try again when it finishes.")
                try:
                    native=native_host.open()
                    if self.backend.preflight(speaker)!=pinned:
                        raise VoiceNotReady("The cast voice changed during caption preparation. Microphone off.")
                    self.backend.check_model_pin(selected,digest)
                finally:
                    self.backend.asr_lock.release()
            with self.lock:
                if self.closed:
                    raise Problem("The local conversation service is stopping.")
                if self.preparing or (self.native_preparing and not native):
                    raise Problem("The model is still loading. Try again when it finishes.")
                self._check_rehearsing()
                for k,v in list(self.sessions.items()):
                    if v.expired(time.monotonic()):
                        self._close_expired_locked(k)
                if any(s.native_caption for s in self.sessions.values()):
                    raise Problem("End the private foreground conversation before opening another.")
                if any(s.exclusive for s in self.sessions.values()):
                    raise Problem("Wait for the Director turn to finish, or pause it first.")
                if exclusive or native:
                    if self.sessions:
                        raise Problem("End the current conversation before opening the private foreground lane.")
                    self._prune_drained_workers()
                    if self.closing_sessions or self._draining_workers:
                        raise Problem("The previous conversation is still closing. Try again when it finishes.")
                if len(self.sessions)>=3:
                    raise Problem("Close another live conversation first.")
                self.sessions[sid]=LiveSession(speaker,self.backend,model=selected,settings=settings,recap=recap,
                                               no_history=no_history,text_only=text_only,warm=warm,synthetic=self.synthetic,
                                               pinned_voice=pinned,inference_preset=inference_preset,spelling=spelling,model_digest=digest,
                                               session_mode=session_mode,exclusive=exclusive,caption_preview=caption_preview,
                                               native_caption=native)
                admitted=True
        finally:
            if native_host:
                if native and not admitted:
                    native.close()
                with self.lock:
                    self.native_preparing=False
        return {"session":sid,"model":selected,"text_only":text_only,"no_history":no_history,
                "idle_seconds":IDLE_SECONDS,"asr_vocabulary":bool(spelling),"session_mode":session_mode,
                **({"caption_preview":True} if caption_preview else {}),**effective}

    def close_character(self,speaker):
        with self.lock:
            tokens=[k for k,v in self.sessions.items() if v.character==speaker]
        for token in tokens:
            self.close(token)

    def reap(self):
        with self.lock:
            tokens=[k for k,v in self.sessions.items() if v.expired(time.monotonic())]
        for token in tokens:
            try:
                self._close(token, only_if_expired=True)
            except Problem:
                # The native host is quarantined; keep the background reaper running.
                pass

    def close(self,token):
        return self._close(token)

    def _close(self,token,*,only_if_expired=False):
        with self.lock:
            s=self.sessions.get(token)
            if s is not None:
                if only_if_expired:
                    # A request may have refreshed this session since the sweep.
                    # Recheck alongside the session lock used to refresh it.
                    with s.cv:
                        if not s.expired(time.monotonic()):
                            return {"closed":False}
                        self.sessions.pop(token)
                else:
                    self.sessions.pop(token)
                # The token is no longer usable, but any synchronous local
                # cleanup must keep foreground priority until the call returns.
                self.closing_sessions+=1
        if s is None:
            return {"closed":True}
        try:
            if not s.close():
                raise Problem("The native caption worker could not be verified closed. Restart the local host before using it.")
            return {"closed":True,"receipt":s.receipt()}
        finally:
            with self.lock:
                self.closing_sessions-=1
                self._remember_worker_drain(s)


    def shutdown(self):
        with self.lock:
            self.closed=True
            sessions=list(self.sessions.values())
            self.sessions.clear()
        host=getattr(self.backend,"native_caption_host",None)
        if host:
            host.shutdown()
        for s in sessions:s.close()
