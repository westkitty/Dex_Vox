"""Continuous-mic browser transport. Text and audio stay on the host Mac."""
from concurrent.futures import ThreadPoolExecutor
from collections import deque
import base64
import json
from threading import Condition, Event, Lock
import time
from urllib.request import Request, build_opener, ProxyHandler
import uuid

from .studio import CAST, Problem, audio_info, dialogue


MIC_RATE = 16000
MAX_MIC = MIC_RATE * 2 * 15


def sentences(parts, stop):
    pending = ""
    for part in parts:
        if stop.is_set():
            return
        pending += part
        while True:
            match = next((i+1 for i,c in enumerate(pending[:-1]) if c in ".!?" and pending[i+1].isspace() and i>=16),0)
            if not match and len(pending)>155:
                match=pending.rfind(" ",75,155)
            if match<1:
                break
            text,pending=pending[:match].strip(),pending[match:].lstrip()
            if text:
                yield text
    if pending.strip() and not stop.is_set():
        yield pending.strip()


class LiveBackend:
    def __init__(self, studio, model, whisper):
        self.studio, self.model, self.whisper = studio, model, whisper
        self.asr_lock = Lock()
        self.tts_lock = Lock()

    @property
    def enabled(self):
        return bool(self.model and self.whisper)

    def preflight(self, speaker):
        if speaker not in CAST:
            raise Problem("Choose a character from the cast.")
        if not self.enabled:
            raise Problem("Start Dex Vox with your existing Ollama and MLX Whisper models to use Live Talk.")
        # Fail before opening a mic if a previously assigned voice is now disconnected.
        bound=self.studio.voice_binding(speaker)
        if bound:
            self.studio.shelf.verify()

    def hear(self, pcm, stop):
        with self.asr_lock:
            if stop.is_set():
                return ""
            try:
                import numpy as np
                import mlx_whisper
                audio=np.frombuffer(pcm,dtype="<i2").astype("float32")/32768
                out=mlx_whisper.transcribe(audio,path_or_hf_repo=str(self.whisper),
                                           language="en",condition_on_previous_text=False,verbose=None)
                return str(out.get("text","")).strip()
            except Exception as e:
                raise Problem("The local MLX Whisper model could not transcribe the turn.") from e

    def generate(self, messages, stop):
        req=Request("http://127.0.0.1:11434/api/chat",headers={"Content-Type":"application/json"},
                    data=json.dumps({"model":self.model,"messages":messages,"stream":True,
                                     "options":{"num_predict":100,"num_ctx":2048}}).encode())
        try:
            with build_opener(ProxyHandler({})).open(req,timeout=45) as r:
                for i,line in enumerate(r):
                    if stop.is_set():
                        return
                    if i>=350 or len(line)>32000:
                        raise Problem("The local model response exceeded the live limit.")
                    d=json.loads(line)
                    if d.get("error"):
                        raise Problem("The local model rejected the turn.")
                    piece=d.get("message",{}).get("content","")
                    if isinstance(piece,str):
                        yield piece
                    if d.get("done"):
                        return
        except (OSError,TypeError,ValueError) as e:
            if not stop.is_set():
                raise Problem("Local Ollama did not complete this turn.") from e

    def say(self, speaker, sentence, stop):
        with self.tts_lock:
            if stop.is_set():
                return b""
            bound=self.studio.voice_binding(speaker)
            if bound:
                return self.studio.shelf.render(speaker,sentence,bound,stop=stop)
            return self.studio.renderer(speaker,sentence)


class LiveSession:
    def __init__(self, character, backend):
        self.character,self.backend=character,backend
        self.cv=Condition()
        self.events = deque(maxlen=8)
        self.seq=0
        self.turn=0
        self.done=False
        self.active=False
        self.stop=Event()
        self.heard=deque(maxlen=6)
        self.pending=None
        self.last_use=time.monotonic()
        self.work=ThreadPoolExecutor(max_workers=1,thread_name_prefix="dex-live")
        self.last_turn_mono=0

    def _event(self, kind, gen, **data):
        with self.cv:
            if self.done or gen!=self.turn:
                return
            if kind=="audio":
                # Bound queued audio if playback/client has stopped collecting.
                ok=self.cv.wait_for(lambda: self.done or gen!=self.turn or len(self.events)<6,timeout=8)
                if not ok or self.done or gen!=self.turn:
                    return
            self.seq+=1
            self.events.append({"seq":self.seq,"turn":gen,"type":kind,**data})
            self.cv.notify_all()

    def _interrupt(self):
        self.stop.set()
        self.turn+=1
        self.active=False
        self.events.clear()
        self.pending=None
        self.cv.notify_all()
        return self.turn

    def interrupt(self):
        with self.cv:
            if self.done:raise Problem("Conversation is closed.")
            return {"turn":self._interrupt()}

    def submit(self, pcm):
        if not isinstance(pcm,bytes) or not MIC_RATE//2<=len(pcm)<=MAX_MIC or len(pcm)%2:
            raise Problem("Speak for at least a short phrase and no more than 15 seconds.")
        with self.cv:
            if self.done:raise Problem("Conversation is closed.")
            if time.monotonic()-self.last_turn_mono<.34:
                raise Problem("Wait a moment before sending another utterance.")
            self.last_turn_mono=time.monotonic()
            gen=self._interrupt()
            self.stop=stop=Event()
            self.active=True
            past=list(self.heard)
            # Bound pending work: stop/cancel older queued futures, not the running ASR.
            prior=getattr(self,"future",None)
            if prior:prior.cancel()
            self.future=self.work.submit(self._run,gen,stop,pcm,past)
        return {"turn":gen}

    def _run(self,gen,stop,pcm,past):
        then=time.monotonic()
        try:
            if stop.is_set():return
            self._event("transcribing",gen)
            text=self.backend.hear(pcm,stop).strip()
            if stop.is_set():return
            if not text:
                self._event("empty",gen)
                return
            text=dialogue(text[:700])
            self._event("thinking",gen)
            prompt=CAST[self.character]["persona"]+" Speak briefly, in natural sentences. You are having a voice conversation; no gestures, markdown, or stage directions."
            messages=[{"role":"system","content":prompt}]
            for u,a in past:
                messages.extend([{"role":"user","content":u},{"role":"assistant","content":a}])
            messages.append({"role":"user","content":text})
            spoken=[]
            count=0
            for sentence in sentences(self.backend.generate(messages,stop),stop):
                if stop.is_set() or len(spoken)>=5:break
                wav=self.backend.say(self.character,sentence,stop)
                if stop.is_set():return
                n,audio=audio_info(wav)
                count+=n
                self._event("audio",gen,wav=base64.b64encode(wav).decode("ascii"),samples=n,
                            first_ms=round(1000*(time.monotonic()-then)) if not spoken else None)
                spoken.append(sentence)
            if not stop.is_set() and count:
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
                if gen==self.turn:self.active=False

    def poll(self,cursor,wait_seconds=12):
        with self.cv:
            self.last_use=time.monotonic()
            if not 0<=cursor<=self.seq:
                raise Problem("Live cursor is out of range.")
            while self.events and self.events[0]["seq"]<=cursor:self.events.popleft()
            self.cv.notify_all()
            self.cv.wait_for(lambda:self.done or bool(self.events) or cursor<self.seq,timeout=wait_seconds)
            return {"turn":self.turn,"cursor":self.seq,"closed":self.done,"events":list(self.events)}

    def ack(self,gen,samples):
        with self.cv:
            if self.pending and self.pending[:2]==(gen,samples) and gen==self.turn:
                _,_,u,a=self.pending
                self.heard.append((u,a))
                self.pending=None
                return {"heard":True}
            return {"heard":False}

    def close(self):
        with self.cv:
            self.done=True
            self._interrupt()
            self.heard.clear()
        self.work.shutdown(wait=False,cancel_futures=True)


class LiveDesk:
    def __init__(self, backend):
        self.backend=backend
        self.lock=Lock()
        self.sessions={}

    def get(self, token):
        with self.lock:
            s=self.sessions.get(token) if isinstance(token,str) else None
            if not s:
                raise Problem("Live session ended. Start a new conversation.")
            return s

    def start(self,speaker):
        self.backend.preflight(speaker)
        sid=uuid.uuid4().hex
        with self.lock:
            for k,v in list(self.sessions.items()):
                if time.monotonic()-v.last_use>45:
                    v.close()
                    self.sessions.pop(k)
            if len(self.sessions)>=3:
                raise Problem("Close another live conversation first.")
            self.sessions[sid]=LiveSession(speaker,self.backend)
        return {"session":sid}

    def close(self,token):
        with self.lock:
            s=self.sessions.pop(token,None)
        if s:s.close()
        return {"closed":True}


    def shutdown(self):
        with self.lock:
            sessions=list(self.sessions.values())
            self.sessions.clear()
        for s in sessions:s.close()
