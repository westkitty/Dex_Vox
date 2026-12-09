"""Explicit reviewed speech turns, separate from Live Talk or a call overlay."""
import base64
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from hashlib import file_digest
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from threading import Event, Lock, Thread, Timer
from time import monotonic

from .live import LiveBackend
from .studio import CAST, Problem, audio_info
from .text_translation import _Request, _plain_text, _request_id, TRANSLATION_INPUT_LIMIT


_PCM_LIMIT = 8 * 32000
SPOKEN_BODY_LIMIT = (_PCM_LIMIT + 2) // 3 * 4 + 2048
_WAV_LIMIT = 4 * 1024 * 1024
_IDLE = 120
_ASR = r"""
import os,sys
with os.fdopen(os.dup(1),"wb") as output:
    os.dup2(2,1)
    import json,numpy as np,mlx_whisper
    raw=sys.stdin.buffer.read(256001)
    if not 8000<=len(raw)<=256000 or len(raw)%2:
        raise SystemExit(2)
    audio=np.frombuffer(raw,dtype="<i2").astype("float32")/32768
    result=mlx_whisper.transcribe(audio,path_or_hf_repo=sys.argv[1],language=sys.argv[2],
                                  task="transcribe",condition_on_previous_text=False,verbose=None)
    text=result.get("text")
    if result.get("language")!=sys.argv[2] or type(text) is not str or len(text)>400:
        raise SystemExit(2)
    output.write(json.dumps(text,ensure_ascii=False).encode("utf-8"))
"""


def _stamp(path):
    st=path.stat()
    if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=1024**3:
        raise ValueError()
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns


@lru_cache(maxsize=4)
def _sharded_blob_digest(path, stamp):
    with path.open("rb") as reader:
        digest=file_digest(reader,"sha256").hexdigest()
    if _stamp(path)!=stamp:
        raise ValueError()
    return digest


class LocalSpeechInput:
    def configured(self, path):
        return bool(path and find_spec("mlx_whisper"))

    def pin(self, path, source):
        try:
            if not self.configured(path):
                raise ValueError()
            root=Path(path)
            if not root.is_absolute() or root.resolve(strict=True)!=root:
                raise ValueError()
            config=root/"config.json"
            weights=[root/name for name in ("weights.npz","weights.safetensors") if (root/name).is_file()]
            if not config.is_file() or len(weights)!=1:
                raise ValueError()
            identities=[]
            for filename in (config,*weights):
                resolved=filename.resolve(strict=True)
                stamp=_stamp(resolved)
                digest=None
                if resolved.parent!=root:
                    project=root.parent.parent
                    if root.parent.name!="snapshots" or not project.name.startswith("models--"):
                        raise ValueError()
                    if resolved.parent!=project/"blobs":
                        # A shared HF cache may use sharded object IDs, not raw-byte digests.
                        shared=project.parent/"blobs"
                        if (filename==config or resolved.parent.parent!=shared or
                                not re.fullmatch(r"[0-9a-f]{64}",resolved.name) or
                                resolved.parent.name!=resolved.name[:2]):
                            raise ValueError()
                        digest=_sharded_blob_digest(resolved,stamp)
                identities.append((resolved,*stamp,digest))
            with identities[0][0].open("rb") as reader:
                raw=reader.read(65537)
                if len(raw)>65536:raise ValueError()
                config_data=json.loads(raw)
            vocab=config_data.get("n_vocab")
            # Same multilingual threshold as MLX Whisper's Whisper.is_multilingual.
            if type(vocab) is not int or vocab<51864 or (source=="es" and vocab<51865):
                raise ValueError()
            return root,tuple(identities)
        except (OSError,ValueError,TypeError,AttributeError):
            raise Problem("Set up the existing local Whisper model for this input language. Spanish requires a multilingual model.") from None

    def recognize(self, pcm, pin, source, stop):
        if stop.is_set():return ""
        args=[sys.executable,"-I","-B","-c",_ASR,str(pin[0]),source]
        env={key:os.environ[key] for key in ("PATH","HOME","LANG","TMPDIR") if key in os.environ}
        env.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1")
        with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              env=env,close_fds=True) as child:
            finishes=Event()
            result=[]
            def exchange():
                try:
                    result.append(child.communicate(pcm)[0])
                except OSError:
                    pass
                finally:
                    finishes.set()
            # communicate() must own the complete write. Retrying communicate(None)
            # after a timeout can drop the remaining stdin write on macOS.
            transport=Thread(target=exchange,daemon=True)
            transport.start()
            deadline=monotonic()+30
            while not finishes.wait(.05):
                if stop.is_set() or monotonic()>=deadline:
                    try:
                        child.kill()
                    except ProcessLookupError:
                        pass
                    transport.join(timeout=2)
                    return ""
            if stop.is_set():
                return ""
            output=result[0] if len(result)==1 else b""
            if child.returncode!=0 or not output or len(output)>4096:
                raise Problem("The configured local recognizer did not return a draft in the chosen language.")
            return json.loads(output)


@dataclass
class _Turn:
    request: _Request
    source: str
    target: str
    speaker: str
    expires: float
    phase: str = "preparing"
    voice: dict | None = None
    speech: tuple | None = None


class SpokenTranslation:
    def __init__(self, live, translation, *, recognizer=None):
        self.live,self.translation=live,translation
        self.recognizer=recognizer if recognizer is not None else LocalSpeechInput()
        self._lock=Lock()
        self._turn=None
        self._busy=False
        self._closed=False
        self._cancelled=deque(maxlen=32)

    def busy(self):
        with self._lock:
            return self._busy or bool(self._turn and monotonic() < self._turn.expires)

    def close(self):
        with self._lock:
            self._closed=True
            if self._turn:self._turn.request.stop.set()
            self._turn=None

    def cancel(self, args):
        if set(args)!={"request_id"}:raise Problem("Choose the exact spoken turn to stop.")
        identifier=_request_id(args["request_id"])
        with self._lock:
            self._cancelled.append(identifier)
            current=self._turn
            if not current or current.request.identifier!=identifier:
                return {"cancelled":False}
            current.request.stop.set()
            self._turn=None
            return {"cancelled":True}

    def _voice(self, backend, speaker):
        bound, profile=backend._voice(speaker)
        if not bound or bound.get("reviewed")!=1 or not profile or profile["approval"]!="approved":
            raise Problem("Assign this character's exact, human-approved Voice Shelf voice before recording. No substitute will be used.")
        return bound,profile

    def _run(self, turn, execute, phase, timeout):
        timer=Timer(timeout,turn.request.expire)
        timer.daemon=True
        try:
            timer.start()
            request=turn.request
            request.check()
            with self.live.pronunciation_slot(kind="script check"):
                if not self.translation.talk_lock.acquire(blocking=False):
                    raise Problem("Wait for the current conversation before starting a spoken translation turn.")
                try:
                    if self.translation.other_foreground_busy():
                        raise Problem("End the current Director turn or comparison first.")
                    request.check()
                    result=execute()
                finally:
                    self.translation.talk_lock.release()
            with self._lock:
                request.check()
                if self._turn is not turn:raise Problem("Spoken translation was stopped.")
                turn.phase=phase
                turn.expires=monotonic()+_IDLE
                if phase=="done":
                    self._cancelled.append(request.identifier)
                    self._turn=None
                return result
        except Problem:
            with self._lock:
                if self._turn is turn:self._turn=None
            raise
        except Exception:
            with self._lock:
                if self._turn is turn:self._turn=None
            raise Problem("The local spoken-translation stage did not complete. Start a new turn.") from None
        finally:
            timer.cancel()
            with self._lock:self._busy=False

    def prepare(self,args):
        if (set(args)!={"request_id","source","target","speaker","acknowledged"} or args["acknowledged"] is not True
                or type(args["speaker"]) is not str or args["speaker"] not in CAST
                or (args["source"],args["target"]) not in (("en","es"),("es","en"))):
            raise Problem("Choose a direction and confirm consent and the exact voice in the output language.")
        identifier=_request_id(args["request_id"])
        backend=self.live.backend
        if not isinstance(backend,LiveBackend) or not self.translation.enabled:
            raise Problem("Connect the installed local conversation model and exact Voice Shelf voice first.")
        turn=_Turn(_Request(identifier),args["source"],args["target"],args["speaker"],monotonic()+_IDLE)
        with self._lock:
            if self._closed or identifier in self._cancelled:raise Problem("Spoken translation was stopped.")
            if self._busy or self._turn and monotonic()<self._turn.expires:
                raise Problem("Finish or cancel the current spoken translation first.")
            self._turn,self._busy=turn,True
        def check():
            turn.voice,profile=self._voice(backend,turn.speaker)
            turn.speech=self.recognizer.pin(backend.whisper,turn.source)
            return {"request_id":identifier,"source":turn.source,"target":turn.target,
                    "voice":profile["name"],"max_seconds":8,"capture_lease_ms":int(_IDLE*1000)}
        return self._run(turn,check,"capture",20)

    def step(self,kind,args):
        field="pcm" if kind=="asr" else "text"
        if set(args)!={"request_id",field}:
            raise Problem("Supply only the current spoken-turn request and its input.")
        identifier=_request_id(args["request_id"])
        need={"asr":"capture","translate":"source","render":"target"}[kind]
        value=args[field]
        if kind=="asr":
            if not isinstance(value,str) or len(value)>SPOKEN_BODY_LIMIT:
                raise Problem("Record one short turn of at most 8 seconds.")
            value=base64.b64decode(value,validate=True)
            if not 8000<=len(value)<=_PCM_LIMIT or len(value)%640 or not any(value):
                raise Problem("Record a short audible turn of at most 8 seconds.")
        elif not _plain_text(value,TRANSLATION_INPUT_LIMIT if kind=="translate" else 700):
            raise Problem("Enter a short, complete text draft before continuing.")
        with self._lock:
            turn=self._turn
            if (not turn or turn.request.identifier!=identifier or turn.phase!=need
                    or self._busy or monotonic()>=turn.expires):
                raise Problem("This spoken turn is stale or not ready for that action.")
            self._busy=True
        def perform():
            backend=self.live.backend
            bound,_=self._voice(backend,turn.speaker)
            if bound!=turn.voice:
                raise Problem("The exact approved voice changed. No substitute was used.")
            if kind=="asr":
                if self.recognizer.pin(backend.whisper,turn.source)!=turn.speech:
                    raise Problem("The configured speech model changed. Record a new turn.")
                with backend.asr_lock:
                    turn.request.check()
                    recognized=self.recognizer.recognize(value,turn.speech,turn.source,turn.request.stop)
                if (self.recognizer.pin(backend.whisper,turn.source)!=turn.speech or
                        not _plain_text(recognized,TRANSLATION_INPUT_LIMIT)):
                    raise Problem("No complete source draft came back. Record a shorter, clear turn.")
                return {"source":turn.source,"text":recognized.strip()}
            if kind=="translate":
                # Reuse exact model pinning and structured translation under the same foreground
                # lease and cancellation Event. There is no LiveSession or persistent transcript.
                return self.translation._translate(turn.request,turn.source,turn.target,value.strip())
            wav=backend.say(turn.speaker,value.strip(),turn.request.stop,turn.voice)
            if self._voice(backend,turn.speaker)[0]!=turn.voice or len(wav)>_WAV_LIMIT:
                raise Problem("The approved voice changed or its clip exceeded the limit. No playback returned.")
            audio_info(wav)
            return {"target":turn.target,"wav":base64.b64encode(wav).decode("ascii")}
        return self._run(turn,perform,{"asr":"source","translate":"target","render":"done"}[kind],
                         {"asr":35,"translate":55,"render":75}[kind])
