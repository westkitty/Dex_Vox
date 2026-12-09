#!/usr/bin/env python3
"""Private file-fed /start-to-final fixture and read-only caption model preflight.

The native recognition path is real. Capture, owner-voice admission, and Ollama
catalog are isolated test substitutes; no microphone, dialogue generation,
voice playback, service changes, or data from the installed app are used.
"""
from argparse import ArgumentParser
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
from threading import Thread
from time import monotonic, sleep
from unittest.mock import patch
import base64

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.incremental_asr import FRAME_BYTES
from cast_desk.native_caption_cache import CacheModelWorker, model_sources
from cast_desk.native_caption_host import CONFIG_PIN, ENABLE, WEIGHTS_PIN
from cast_desk.server import App, Handler
from cast_desk.studio import Studio
from scripts import mlx_hardware_acceptance as pinned


_HEADER = "X-Dex-Caption-Integration-Lab"
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")
_BLOB = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
_LIMITS = {"config.json":64 * 1024, "weights.npz":1024 ** 3}


class AcceptanceError(RuntimeError):
    """Static, redacted lab rejection."""


def _inspect_asset(root, name, maximum, digest):
    path = root/name
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"shape":"missing","pin_verified":False}
    if stat.S_ISLNK(info.st_mode):
        shape="snapshot_link"
        pieces=Path(os.readlink(path)).parts
        # Report eligibility only; never configure the native product to follow
        # a symlink. Restrict inspection to the expected sibling cache blob.
        if (root.parent.name!="snapshots" or len(pieces)!=4 or pieces[:3]!=("..","..","blobs")
                or not _BLOB.fullmatch(pieces[-1])):
            return {"shape":"unsupported_link","pin_verified":False}
        path=root.parent.parent/"blobs"/pieces[-1]
        try:
            if path.resolve(strict=True)!=path:
                return {"shape":"unsupported_link","pin_verified":False}
            info=path.lstat()
        except FileNotFoundError:
            return {"shape":"missing_blob","pin_verified":False}
    elif stat.S_ISREG(info.st_mode):
        shape="regular"
    else:
        return {"shape":"unsupported_file","pin_verified":False}
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
        return {"shape":"unsupported_file","pin_verified":False}
    if digest is None:
        return {"shape":shape,"pin_verified":False}
    try:
        pinned._scan(path,digest,maximum)
    except (OSError, ValueError):
        return {"shape":shape,"pin_verified":False}
    return {"shape":shape,"pin_verified":True}


def inspect_model(path, *, config_sha256=None, weights_sha256=None):
    """Read-only and aggregate; a recognized cache link never grants runtime admission."""
    model=Path(path)
    if not model.is_absolute() or model.resolve(strict=True)!=model or not model.is_dir():
        raise AcceptanceError("Use the exact existing absolute local model directory.")
    if (config_sha256 is None)!=(weights_sha256 is None):
        raise AcceptanceError("Supply both exact model checksums or neither for a shape-only inspection.")
    if config_sha256 is not None and not all(_DIGEST.fullmatch(pin) for pin in (config_sha256,weights_sha256)):
        raise AcceptanceError("Model checksums must be lowercase SHA-256.")
    pins={"config.json":config_sha256,"weights.npz":weights_sha256}
    assets={name:_inspect_asset(model,name,limit,pins[name]) for name,limit in _LIMITS.items()}
    shape={row["shape"] for row in assets.values()}
    alternative=os.path.lexists(model/"weights.safetensors")
    if alternative or not shape <= {"regular","snapshot_link"}:
        outcome="unsupported_layout"
    elif "snapshot_link" in shape:
        outcome="requires_regular_staging"
    elif not all(row["pin_verified"] for row in assets.values()):
        outcome="regular_layout_pins_unverified"
    else:
        outcome="regular_layout_pins_verified"
    return {"outcome":outcome,"assets":assets,"native_capture_or_model_execution_performed":False}


def load_approved_fixture(path, digest):
    source=pinned._absolute(path)
    cap=5*32000+8192
    identity=pinned._scan(source,digest,cap)
    descriptor=os.open(source,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(descriptor,"rb") as fixture:
        if pinned._identity(os.fstat(fixture.fileno()))!=identity:
            raise AcceptanceError("Synthetic fixture changed before reading.")
        raw=fixture.read(cap+1)
        if (pinned._identity(os.fstat(fixture.fileno()))!=identity or len(raw)>cap
                or sha256(raw).hexdigest()!=digest):
            raise AcceptanceError("Synthetic fixture changed during reading.")
    pcm=pinned.read_pcm(raw)
    if not 4*32000 <= len(pcm) <= 5*32000:
        raise AcceptanceError("Use a 4–5 second synthetic English PCM16 fixture.")
    # Preserve every source sample. Only zero padding may align its final
    # bytes to the same 20 ms frame size used by production browser capture.
    return pcm + bytes((-len(pcm))%FRAME_BYTES)


def _post(port, nonce, action, payload, expected=200, origin=None):
    conn=HTTPConnection("127.0.0.1",port,timeout=26 if action=="start" else 14)
    try:
        headers={"Content-Type":"application/json","X-Dex-Vox":"desk"}
        if nonce:
            headers[_HEADER]=nonce
        if origin:
            headers["Origin"]=origin
        conn.request("POST","/api/live/"+action,body=json.dumps(payload),headers=headers)
        reply=conn.getresponse()
        value=json.loads(reply.read())
        if reply.status!=expected or reply.getheader("Cache-Control")!="no-store":
            raise AcceptanceError("Private caption route rejected at "+action+".")
        return value
    finally:
        conn.close()


class PrivateFixtureHandler(Handler):
    def allowed(self, mcp=False):
        if mcp or not secrets.compare_digest(self.headers.get(_HEADER,""),self.server.nonce):
            return False
        return super().allowed(mcp)


@contextmanager
def loopback(app):
    with ThreadingHTTPServer(("127.0.0.1",0),PrivateFixtureHandler) as server:
        server.app,server.nonce=app,secrets.token_hex(24)
        task=Thread(target=server.serve_forever,daemon=True)
        task.start()
        try:
            yield server.server_port,server.nonce
        finally:
            server.shutdown()
            task.join(2)


def exercise(app, pcm, *, realtime=True, require_cache_lease=False):
    """Run exact production handlers. Report timing and booleans, not preview/final text."""
    native_host=app.live.backend.native_caption_host
    if not native_host or not app.live.caption_preview_available:
        raise AcceptanceError("The exact configured native caption provider was not exposed.")
    with loopback(app) as (port,nonce):
        startup={"speaker":"dexgpt","no_history":True,"caption_preview":True}
        _post(port,None,"start",startup,403)
        _post(port,nonce,"start",startup,403,origin="https://example.invalid")
        started=monotonic()
        result=_post(port,nonce,"start",startup)
        prepare_ms=round(1000*(monotonic()-started))
        session=result["session"]
        if result.get("caption_preview") is not True or result.get("no_history") is not True:
            raise AcceptanceError("Server did not admit exact private native caption scope.")
        stale=False
        closed=False
        scratch=None
        try:
            if require_cache_lease:
                worker=app.live.get(session).native_caption._worker
                if not isinstance(worker,CacheModelWorker):
                    raise AcceptanceError("No private cache clone lease served this session.")
                scratch=worker._model_lease.path
                if (stat.S_IMODE(scratch.stat().st_mode)!=0o700
                        or any(stat.S_IMODE((scratch/name).lstat().st_mode)!=0o400
                               or not stat.S_ISREG((scratch/name).lstat().st_mode) for name in _LIMITS)):
                    raise AcceptanceError("Private cache clone lease permissions were not verified.")
            opened=_post(port,nonce,"caption-begin",{"session":session,"turn":0})
            scope={"session":session,"turn":0,"capture":opened["capture"]}
            onset=monotonic()
            committed=first_draft=0
            preview_text=None

            def poll_preview():
                nonlocal first_draft,preview_text
                if first_draft or committed<75:
                    return
                value=_post(port,nonce,"caption-read",scope).get("caption")
                if value and value.get("stage")=="partial" and value.get("text","").strip():
                    first_draft=monotonic()
                    preview_text=value["text"]

            while committed<175:
                end=min(committed+15,175)
                when=onset+end*.02 if realtime else monotonic()
                while monotonic()<when:
                    poll_preview()
                    sleep(min(.04,max(0,when-monotonic())))
                batch=pcm[committed*FRAME_BYTES:end*FRAME_BYTES]
                receipt=_post(port,nonce,"caption-append",{
                    **scope,"offset":committed,"pcm":base64.b64encode(batch).decode("ascii"),
                })
                if receipt["offset"]!=end:
                    raise AcceptanceError("Prefix receipt advanced incorrectly.")
                committed=end
            final_at=max(onset+len(pcm)/32000 if realtime else monotonic(),monotonic()+(.04 if realtime else .5))
            while monotonic()<final_at:
                poll_preview()
                sleep(min(.04,max(0,final_at-monotonic())))
            if not first_draft:
                raise AcceptanceError("No partial was visible at the loopback receiver before whole-turn submit.")
            sent=monotonic()
            admitted=_post(port,nonce,"utterance",{**scope,"review":True,"pcm":base64.b64encode(pcm).decode("ascii")})
            _post(port,nonce,"caption-read",scope,400)
            _post(port,nonce,"confirm-review",{
                "session":session,"turn":admitted["turn"],"text":"Unreviewed synthetic fixture, reject before delivery.",
            },400)
            cursor=0
            deadline=monotonic()+8
            review=None
            while monotonic()<deadline and review is None:
                snapshot=_post(port,nonce,"poll",{"session":session,"cursor":cursor})
                cursor=snapshot["cursor"]
                for frame in snapshot["events"]:
                    if frame["type"]=="audio" or frame["type"]=="text" or frame["type"]=="transcript":
                        raise AcceptanceError("Fixture unexpectedly activated reply or voice output.")
                    if frame["type"]=="review" and frame["turn"]==admitted["turn"]:
                        review=frame
                    elif frame["type"] in ("empty","error"):
                        raise AcceptanceError("Fresh whole-turn recognition did not produce an editable review.")
            if review is None or not review.get("text","").strip():
                raise AcceptanceError("Fresh whole-turn recognition did not finish its editable review.")
            reviewed=monotonic()
            _post(port,nonce,"close",{"session":session})
            closed=True
            _post(port,nonce,"caption-read",scope,400)
            stale=True
            if not native_host.available or app.live.release_occupancy()["open_sessions"]:
                raise AcceptanceError("The native worker did not verify a clean private-session close.")
            if scratch is not None and os.path.lexists(scratch):
                raise AcceptanceError("Private cache clone lease remained after worker close.")
            return {"used_verified_temporary_cache_clone":scratch is not None,
                    "temporary_cache_clone_removed":scratch is not None,
                    "prepare_ms":prepare_ms, "onset_to_partial_ms":round(1000*(first_draft-onset)),
                    "fresh_final_after_submit_ms":round(1000*(reviewed-sent)),
                    "prefix_frames":committed,"complete_frames":len(pcm)//FRAME_BYTES,
                    "closed_owned_worker":closed,"stale_scope_refused":stale,
                    "partial_and_final_text_equal":preview_text==review["text"],
                    "no_microphone_or_reply_used":True}
        finally:
            if not closed:
                _post(port,nonce,"close",{"session":session})


def _no_reply(*_):
    raise AcceptanceError("Private native fixture cannot synthesize, reply, or substitute a decoder.")


def native_run(args):
    inspected=inspect_model(args.model_dir,config_sha256=args.config_sha256,weights_sha256=args.weights_sha256)
    if args.require_cache_lease:
        try:
            _, linked=model_sources(args.model_dir)
        except Exception:
            linked=False
        if not linked or not all(asset["pin_verified"] for asset in inspected["assets"].values()):
            raise AcceptanceError("The exact cache-backed model layout and both pins are required.")
    elif inspected["outcome"]!="regular_layout_pins_verified":
        raise AcceptanceError("Use an admitted regular model, or require the temporary cache clone explicitly.")
    if not args.authorized_synthetic_fixture or not args.fixture_wav or not args.fixture_sha256:
        raise AcceptanceError("Native proof requires an explicitly authorized synthetic WAV and exact checksum.")
    pcm=load_approved_fixture(args.fixture_wav,args.fixture_sha256)
    with tempfile.TemporaryDirectory(prefix="vox-native-caption-integration-") as folder, patch.dict(os.environ,{
            ENABLE:"1",CONFIG_PIN:args.config_sha256,WEIGHTS_PIN:args.weights_sha256,
    }):
        studio=Studio(Path(folder)/"fixture-store",renderer=_no_reply,test_voices=False)
        app=App(studio,model="synthetic-catalog",whisper=Path(args.model_dir))
        try:
            # Test-only approved actor/cast and LLM service metadata. Never
            # hand input to a character or render a reply in this lab.
            backend=app.live.backend
            backend.preflight=lambda speaker:{"voice":"synthetic-test-authorization"} if speaker=="dexgpt" else _no_reply()
            backend.ollama=lambda path,*_args,**_kwargs: (
                {"models":[{"name":"synthetic-catalog:latest","digest":"d"*64}]}
                if path=="/api/tags" else {"capabilities":["completion"]}
            )
            backend.engines=LiveEnginePorts(_no_reply,_no_reply,_no_reply)
            report=exercise(app,pcm,require_cache_lease=args.require_cache_lease)
            return {"scope":"native resident; simulated file-clock through exact private HTTP handlers",
                    "voice_and_llm_test_stubs_only":True,"physical_or_browser_acceptance":False,**report}
        finally:
            app.close()


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("inspect","acceptance"))
    parser.add_argument("--model-dir",required=True,type=Path)
    parser.add_argument("--config-sha256")
    parser.add_argument("--weights-sha256")
    parser.add_argument("--fixture-wav",type=Path)
    parser.add_argument("--fixture-sha256")
    parser.add_argument("--authorized-synthetic-fixture",action="store_true")
    parser.add_argument("--require-cache-lease",action="store_true")
    args=parser.parse_args()
    try:
        if args.mode=="inspect":
            result=inspect_model(args.model_dir,config_sha256=args.config_sha256,weights_sha256=args.weights_sha256)
        else:
            result=native_run(args)
        print(json.dumps(result,sort_keys=True))
    except AcceptanceError as error:
        parser.exit(2,str(error)+"\n")
    except Exception:
        parser.exit(2,"Private native caption acceptance could not be verified.\n")


if __name__=="__main__":
    main()
