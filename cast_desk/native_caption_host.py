"""Owner-opted-in native caption leases. No microphone, history, or downloads here."""
from dataclasses import dataclass, field
import os
from pathlib import Path
import platform
import re
from threading import Event, Lock

from .native_caption_cache import CacheModelLease, CacheModelWorker, model_sources
from .native_caption_preference import caption_pins
from .studio import Problem


ENABLE = "DEX_VOX_NATIVE_CAPTION_PREVIEW"
CONFIG_PIN = "DEX_VOX_NATIVE_CAPTION_CONFIG_SHA256"
WEIGHTS_PIN = "DEX_VOX_NATIVE_CAPTION_WEIGHTS_SHA256"
_SHUTDOWN_BUDGET = 12
_PIN = re.compile(r"[a-f0-9]{64}\Z")
RESTART = "The native caption worker stopped. End this conversation and start a new one."


def _native_worker(path, *, config_sha256, weights_sha256, stop):
    # The default application and unsupported hosts never import the lab
    # launcher. The pinned native transport independently owns sandbox,
    # no-fork, executable/model-pinning, protocol, and process-reap checks.
    from scripts.native_resident_prefix_lab import NativeResidentLab
    _,linked=model_sources(path)
    staged=None
    try:
        if linked:
            staged=CacheModelLease(path,{"config.json":config_sha256,"weights.npz":weights_sha256},stop)
        if stop.is_set():
            raise Problem("Native caption preparation was stopped.")
        worker=NativeResidentLab(staged.path if staged else path,config_sha256=config_sha256,
                                weights_sha256=weights_sha256,language="en")
        return CacheModelWorker(worker,staged) if staged else worker
    except BaseException:
        if staged is not None:
            staged.close()
        raise


def configured_native_caption_host(model, *, synthetic, environ=None, data_root=None):
    environ = os.environ if environ is None else environ
    explicit=environ.get(ENABLE)
    if (synthetic or model is None or platform.system()!="Darwin" or platform.machine()!="arm64"
            or explicit not in (None,"1")):
        return None
    try:
        root=Path(model)
        if not root.is_absolute():
            return None
        if explicit is None:
            if data_root is None:
                return None
            # No directory/model read or worker initialization during startup.
            private=Path(data_root)
            return NativeCaptionHost(root,None,None,pin_provider=lambda:caption_pins(private,root))
        config,weights=environ.get(CONFIG_PIN,""),environ.get(WEIGHTS_PIN,"")
        if not _PIN.fullmatch(config) or not _PIN.fullmatch(weights):
            return None
        model_sources(root)
        return NativeCaptionHost(root,config,weights)
    except (OSError,ValueError,TypeError,RuntimeError):
        return None


@dataclass
class _Decode:
    preview: bool
    caller_stop: Event
    hard_stop: Event = field(default_factory=Event)
    drain_for_final: bool = False


class _WorkerStop:
    def __init__(self, lease, job):
        self.lease, self.job = lease, job

    def is_set(self):
        with self.lease._lock:
            return self.job.hard_stop.is_set() or (
                self.job.caller_stop.is_set() and not self.job.drain_for_final
            )


class NativeCaptionLease:
    """One prepared resident owned by one no-history voice session."""

    def __init__(self, host, worker):
        self._host, self._worker = host, worker
        self._lock, self._close_lock = Lock(), Lock()
        self._active = None
        self._unusable = False
        self._closed = False
        self._verified_close = False

    def assert_ready(self):
        with self._lock:
            if self._closed or self._unusable:
                raise Problem(RESTART)

    def seal_preview(self):
        with self._lock:
            job=self._active
            if job is not None and job.preview and not job.caller_stop.is_set():
                # The logical caption scope is about to be invalidated. Let
                # its already-running native decode drain, but never publish it.
                job.drain_for_final=True

    def interrupt(self):
        with self._lock:
            if self._active is not None:
                self._unusable=True
                self._active.hard_stop.set()

    def preview(self, pcm, stop):
        return self._decode("preview", pcm, stop)

    def final(self, pcm, stop):
        return self._decode("final", pcm, stop)

    def _decode(self, kind, pcm, stop):
        with self._lock:
            if stop.is_set():
                return ""
            if self._closed or self._unusable or self._active is not None:
                raise Problem(RESTART)
            job=self._active=_Decode(kind=="preview",stop)
        result=None
        failed=False
        try:
            result=getattr(self._worker, kind)(pcm,_WorkerStop(self,job))
        except Exception:
            failed=True
        finally:
            with self._lock:
                self._active=None
                self._unusable=self._unusable or failed or result is None
                unusable=self._unusable or self._closed
        if stop.is_set() or job.hard_stop.is_set():
            return ""
        if unusable:
            raise Problem(RESTART)
        return result.text

    def close(self):
        with self._close_lock:
            with self._lock:
                if self._closed:
                    return self._verified_close
                self._closed=True
                if self._active is not None:
                    self._active.hard_stop.set()
            self._verified_close=self._host._retire(self._worker)
            self._host._released(self,self._verified_close)
            return self._verified_close


class NativeCaptionHost:
    """Supervisor gate: one resident, no automatic restart, quarantine after uncertain cleanup."""

    def __init__(self, path, config, weights, *, worker_factory=_native_worker, pin_provider=None):
        self._path,self._config,self._weights=path,config,weights
        self._factory,self._pin_provider=worker_factory,pin_provider
        self._lock=Lock()
        self._preparing=None
        self._preparation_done=None
        self._lease=None
        self._closed=False
        self._quarantined=False
        self._unreaped=None

    @property
    def available(self):
        with self._lock:
            return not self._closed and not self._quarantined and self._read_pins() is not None

    def _read_pins(self):
        return self._pin_provider() if self._pin_provider is not None else (self._config,self._weights)

    def open(self):
        with self._lock:
            if self._closed or self._quarantined or self._lease is not None or self._preparing is not None:
                raise Problem("Native captions are unavailable or already in use.")
            pins=self._read_pins()
            if pins is None:
                raise Problem("Native captions are unavailable. Enable them locally first.")
            stop=self._preparing=Event()
            done=self._preparation_done=Event()
        worker=None
        accepted=False
        try:
            kwargs={"config_sha256":pins[0],"weights_sha256":pins[1]}
            if self._factory is _native_worker:
                kwargs["stop"]=stop
            worker=self._factory(self._path,**kwargs)
            if worker.prepare(stop) is None or stop.is_set():
                raise Problem("The native caption worker did not become ready.")
            with self._lock:
                if self._closed or stop.is_set() or self._read_pins()!=pins:
                    raise Problem("Native caption preparation was stopped.")
                lease=self._lease=NativeCaptionLease(self,worker)
                accepted=True
                return lease
        except Exception:
            raise Problem("The exact local caption model could not be prepared. Microphone off.") from None
        finally:
            if worker is not None and not accepted and not self._retire(worker):
                with self._lock:
                    self._quarantined=True
                    self._unreaped=worker
            with self._lock:
                self._preparing=None
                self._preparation_done=None
                done.set()

    @staticmethod
    def _retire(worker):
        try:
            worker.close()
            # The existing worker's close() is non-throwing when already
            # poisoned. Do not mistake that for a verified reap or reuse it.
            return worker._owned is None and not worker._poisoned
        except Exception:
            return False

    def _released(self, lease, verified):
        with self._lock:
            if lease is self._lease:
                self._lease=None
            if not verified:
                self._quarantined=True
                self._unreaped=lease._worker

    def shutdown(self):
        with self._lock:
            self._closed=True
            if self._preparing is not None:
                self._preparing.set()
            lease=self._lease
            done=self._preparation_done
        if lease is not None:
            lease.close()
        if done is not None and not done.wait(_SHUTDOWN_BUDGET):
            # Never start another native worker when an exact startup reap
            # could not be established within the bounded shutdown window.
            with self._lock:
                self._quarantined=True
            return False
        with self._lock:
            return not self._quarantined
