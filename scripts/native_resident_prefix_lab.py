"""Opt-in fixture-fed native resident MLX lab; not a Dex Vox runtime provider."""
import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import sys
from threading import Event, Timer
from time import monotonic, sleep

if not __package__:
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from resident_prefix_bench import ResidentPrefixBench, ResidentError, _frame, _PREAMBLE, _stdio_exact, _serve_requests
    import prefix_asr_worker as isolated
else:
    from .resident_prefix_bench import ResidentPrefixBench, ResidentError, _frame, _PREAMBLE, _stdio_exact, _serve_requests
    from . import prefix_asr_worker as isolated

lab=isolated.lab
_READY=b"DEXVOX-RESIDENT-MLX-READY-1\n"
_INIT_LIMIT=8192


class NativeResidentLab(ResidentPrefixBench):
    """Creates one explicit worker for a single short bench. No auto-prepare."""
    def __init__(self, model_dir, *, config_sha256, weights_sha256, language="en"):
        lab._require_seatbelt()
        if type(language) is not str or language not in lab.FIXTURES:
            raise ResidentError("Choose a pinned English or Spanish fixture.")
        super().__init__(timeout=8)
        self._root=lab.authorize_model_shape(model_dir)
        self._pins={"root":isolated._model_stamp(self._root),
                    "config.json":lab._scan(self._root/"config.json",config_sha256,64*1024),
                    "weights.npz":lab._scan(self._root/"weights.npz",weights_sha256,lab.MAX_MODEL_BYTES)}
        self._launcher=Path(sys.executable)
        if not self._launcher.is_absolute():
            raise ResidentError("Use the exact installed Python launcher.")
        self._launcher_stamp=isolated._launcher_stamp(self._launcher)
        self._target=self._launcher.resolve(strict=True)
        script=lab._absolute(__file__)
        libraries=[lab._absolute(x.__file__) for x in (lab,isolated)]
        transport=script.with_name("resident_prefix_bench.py")
        self._trusted={p:lab._identity(p.lstat()) for p in (script,self._target,lab.SEATBELT,transport,*libraries)}
        self._verify_request_identity()
        self._init=json.dumps({"model":str(self._root),"pins":self._pins,"language":language},ensure_ascii=True,separators=(",",":")).encode("ascii")
        if not 0<len(self._init)<=_INIT_LIMIT:
            raise ResidentError("Resident configuration exceeded its bound.")

    def _command(self):
        self._verify_request_identity()
        return (str(lab.SEATBELT),"-p",isolated._READ_ONLY_OFFLINE_PROFILE,str(self._launcher),"-I","-B",str(Path(__file__).resolve()),"--native-worker")

    def _verify_request_identity(self):
        if (isolated._launcher_stamp(self._launcher)!=self._launcher_stamp
                or self._launcher.resolve(strict=True)!=self._target):
            raise ResidentError("The pinned resident launcher changed.")
        for path,pin in self._trusted.items():
            lab._check(path,pin)
        isolated._validate_model(self._root,self._pins)

    def _retire(self, trigger):
        if self._owned is not None and self._owned.no_descendants_verified:
            try:
                self._verify_request_identity()
            except Exception:
                # A pin change invalidates the cleanup shortcut, not the
                # obligation to terminate the already-owned direct child.
                self._owned.no_descendants_verified=False
                self._poisoned=True
        super()._retire(trigger)

    def _read_ready(self, stop, deadline):
        self._owned.verify_native_admission(stop,deadline)
        self._verify_request_identity()
        self._owned.no_descendants_verified=True
        self._write_exact(_frame(self._init),stop,deadline)
        if self._read_exact(len(_READY),stop,deadline)!=_READY:
            raise ResidentError("Native resident preparation did not finish.")


def _native_worker():
    with os.fdopen(os.dup(1),"wb",buffering=0) as reply:
        os.dup2(2,1)
        try:
            lab._require_seatbelt()
            lab._network_denied()
            isolated._prove_read_only()
            isolated._prove_no_descendants()
            reply.write(isolated._NATIVE_ADMISSION)
            stream=sys.stdin.buffer
            header=_stdio_exact(stream,_PREAMBLE.size)
            if header is None:
                return 2
            size,=_PREAMBLE.unpack(header)
            if not 0<size<=_INIT_LIMIT:
                return 2
            data=_stdio_exact(stream,size)
            if data is None:
                return 2
            config=json.loads(data,object_pairs_hook=lab._unique_fields)
            if type(config) is not dict or set(config)!={"model","pins","language"}:
                return 2
            language=config["language"]
            if type(language) is not str or language not in lab.FIXTURES:
                return 2
            root=lab.authorize_model_shape(config["model"])
            pins=config["pins"]
            isolated._validate_model(root,pins)
            if importlib.metadata.version("mlx-whisper")!=lab.PINNED_MLX_WHISPER:
                return 2
            import mlx_whisper
            import numpy as np

            def decode(_kind,pcm):
                isolated._validate_model(root,pins)
                audio=np.frombuffer(pcm,dtype="<i2").astype("float32")/32768
                result=mlx_whisper.transcribe(audio,path_or_hf_repo=str(root),language=language,
                                             condition_on_previous_text=False,verbose=None)
                isolated._validate_model(root,pins)
                return isolated._check_text(result["text"])

            # Neutral zeros preload the model; no fixture or microphone PCM arrives before READY.
            decode(b"F",bytes(48_000))
            reply.write(_READY)
            _serve_requests(stream,reply,decode)
        except Exception:
            return 2
    return 0


def fixture_spec(language, wav_sha):
    if type(language) is not str or language not in lab.FIXTURES:
        raise ResidentError("Choose a pinned English or Spanish fixture.")
    exact=lab.FIXTURE_AUDIO_SHA256.get(language)
    if exact is not None and wav_sha!=exact:
        raise ResidentError("Use the exact published Spanish WAV.")
    return lab.FIXTURES[language]


def _matches_anchor(words, reference):
    length=min(4,len(words))
    return length>=2 and words[:length]==lab._tokens(reference)[:length]


def run_lab(args):
    lab._require_seatbelt()
    fixture=fixture_spec(args.fixture_language,args.wav_sha256)
    if not args.wav_sha256:
        raise ResidentError("The fixture requires an exact checksum.")
    wav=lab._absolute(args.wav)
    pin=lab._scan(wav,args.wav_sha256,lab.MAX_WAV_BYTES)
    payload=lab.read_pcm(wav.read_bytes())
    lab._check(wav,pin)
    worker=NativeResidentLab(args.model_dir,config_sha256=args.config_sha256,weights_sha256=args.weights_sha256,language=args.fixture_language)
    try:
        prepared=worker.prepare()
        onset=monotonic()
        report=[]
        for ms in (1500,2500,3500):
            sleep(max(0,ms/1000-(monotonic()-onset)))
            result=worker.preview(payload[:ms*32],Event())
            words=lab._tokens(result.text)
            if not _matches_anchor(words,fixture):
                raise ResidentError("Resident prefix failed the neutral fixture anchors.")
            report.append({"prefix_input_ms":ms,"onset_to_result_ms":round((monotonic()-onset)*1000),
                           "roundtrip_ms":result.decode_roundtrip_ms,"output_words":len(words)})
        final_at=len(payload)/32000
        sleep(max(0,final_at-(monotonic()-onset)))
        started=monotonic()
        final=worker.final(payload,Event())
        accuracy=lab.score_words(fixture,final.text)
        final_ms=round((monotonic()-started)*1000)
        cancel=None
        if args.check_cancel:
            stop=Event()
            timer=Timer(.04,stop.set)
            cancel_started=monotonic()
            timer.start()
            try:
                result=worker.preview(payload[:112000],stop)
            finally:
                timer.cancel()
            if result is None:
                cancel={"scope":"after resident readiness, exact native phase not measured",
                        "cancel_total_ms":round((monotonic()-cancel_started)*1000),
                        "ready_to_use_after_cancel":False}
                try:
                    worker.preview(payload[:48000],Event())
                except ResidentError:
                    pass
                else:
                    raise ResidentError("A cancelled worker was reused without explicit preparation.")
                cancel["restart_prepare_ms"]=worker.prepare()
                if not _matches_anchor(lab._tokens(worker.preview(payload[:48000],Event()).text),fixture):
                    raise ResidentError("Resident restart failed the neutral fixture anchors.")
                cancel["restarted"]=True
            else:
                cancel={"scope":"inconclusive: the warm prefix completed before the scheduled cancellation"}
        return {"enabled":False,"fixture_language":args.fixture_language,"method":"pinned native MLX; simulated file-fed capture, not browser or microphone",
                "prepare_ms":prepared,"prefixes":report,
                "final_after_capture_ms":final_ms,"cancel":cancel,**accuracy}
    finally:
        worker.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model-dir",required=True,type=Path)
    p.add_argument("--wav",required=True,type=Path)
    p.add_argument("--check-cancel",action="store_true")
    p.add_argument("--fixture-language",choices=tuple(lab.FIXTURES),default="en")
    for kind in ("config","weights","wav"):
        p.add_argument(f"--{kind}-sha256",required=True)
    try:
        print(json.dumps(run_lab(p.parse_args()),indent=2))
    except (ResidentError,isolated.PrefixWorkerError,lab.LabError,OSError,ValueError):
        p.exit(2,"Resident lab did not pass its exact local proof.\n")


if __name__=="__main__":
    if sys.argv[1:]==["--native-worker"]:
        raise SystemExit(_native_worker())
    main()
