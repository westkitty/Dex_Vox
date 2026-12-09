"""Unwired candidate: a private, bounded process for one short ASR prefix.

No runtime, CLI, server, download, or model choice calls this adapter. A trusted
host would explicitly construct it with an existing pinned local MLX layout.
Fresh subprocesses are not the warm in-process benchmark: native admission,
quality, process startup, and physical end-to-end latency still require proof.
"""

from dataclasses import dataclass, replace
import errno
import importlib.metadata
import json
import os
from pathlib import Path
import select
import signal
import stat
import subprocess
import sys
from threading import Lock
from time import monotonic
import unicodedata

if __package__:
    from . import mlx_hardware_acceptance as lab
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import mlx_hardware_acceptance as lab


_PREFIX_BYTES = frozenset(ms * 32 for ms in (1500, 2500, 3500))
_MAX_HEADER = 8192
_MAX_REPLY = 4600
_MAX_DISCARD = 1024 * 1024  # Drain only; rejected bytes never become a diagnostic.
_POLL = .02
_GRACE = .12
_KILL_BUDGET = .8
_WORKER_ARG = "--internal-prefix-decode"
# This candidate must prove the extra deny-write rule on the eventual real host.
_READ_ONLY_OFFLINE_PROFILE = lab.OFFLINE_PROFILE + " (deny file-write*)"


class PrefixWorkerError(RuntimeError):
    pass


class _Cancelled(Exception):
    pass


@dataclass(frozen=True)
class PrefixCleanupIssue:
    stage: str
    category: str


@dataclass(frozen=True)
class PrefixCleanupReport:
    """Privately exportable aggregates only; no paths, PIDs, bytes or raw errors."""

    trigger: str
    owned_group: bool
    leader_reaped: bool
    pipe_eof: bool
    sigterm: str
    sigkill: str
    grace_drain: str
    final_drain: str
    exit_category: str
    elapsed_ms: int
    issues: tuple[PrefixCleanupIssue, ...]

    @property
    def verified(self):
        return self.owned_group and self.leader_reaped and self.pipe_eof and not self.issues


def _failure_category(error):
    if isinstance(error, (subprocess.TimeoutExpired, TimeoutError)):
        return "timeout"
    if isinstance(error, PermissionError):
        return "permission_denied"
    if isinstance(error, ProcessLookupError):
        return "no_process"
    if isinstance(error, OSError):
        return {
            errno.EACCES: "permission_denied", errno.EPERM: "permission_denied",
            errno.ESRCH: "no_process", errno.EBADF: "bad_descriptor",
            errno.EINTR: "interrupted", errno.EINVAL: "invalid_argument",
        }.get(error.errno, "os_error")
    if isinstance(error, ValueError):
        return "invalid_state"
    return "other_error"


def _exit_category(status):
    if status is None:
        return "unreaped"
    return {0: "normal", -signal.SIGTERM: "terminated", -signal.SIGKILL: "killed"}.get(status, "other_exit")


def _check_text(text):
    if (type(text) is not str or len(text) > 700 or any(
        unicodedata.category(ch) in ("Cc", "Cs") and ch not in "\n\t" for ch in text
    )):
        raise PrefixWorkerError("Invalid prefix response.")
    return text.strip()


def _tick(deadline, stop):
    if stop.is_set():
        raise _Cancelled()
    remaining=deadline-monotonic()
    if remaining <= 0:
        raise TimeoutError()
    return min(_POLL,remaining)


class _OwnedChild:
    """Direct Popen handle only: never accept or discover another process's PID."""

    def __init__(self, child):
        self.child=child
        self.owned=False
        self.eof=False

    def admit(self):
        if self.child.pid == os.getpgrp() or os.getpgid(self.child.pid) != self.child.pid:
            raise PrefixWorkerError("Prefix worker was not isolated.")
        self.owned=True
        os.set_blocking(self.child.stdin.fileno(),False)
        os.set_blocking(self.child.stdout.fileno(),False)

    def close_pipes(self):
        issues = []
        for stage, stream in (("stdin_close", self.child.stdin), ("stdout_close", self.child.stdout)):
            try:
                stream.close()
            except Exception as error:
                issues.append(PrefixCleanupIssue(stage, _failure_category(error)))
        return tuple(issues)

    def exchange(self, request, stop, deadline):
        output=bytearray()
        sent=0
        infd,outfd=self.child.stdin.fileno(),self.child.stdout.fileno()
        while not self.eof or sent < len(request):
            ready,writeable,_=select.select([] if self.eof else [outfd],
                                            [infd] if sent<len(request) else [],[],_tick(deadline,stop))
            if writeable:
                try:
                    sent+=os.write(infd,request[sent:sent+4096])
                except BlockingIOError:
                    pass
                if sent==len(request):
                    self.child.stdin.close()
            if ready:
                try:
                    chunk=os.read(outfd,_MAX_REPLY+1-len(output))
                except BlockingIOError:
                    continue
                if chunk:
                    output.extend(chunk)
                    if len(output)>_MAX_REPLY:
                        raise PrefixWorkerError("Prefix response exceeded its bound.")
                else:
                    self.eof=True
        while True:
            # No poll/wait before the pipes naturally close or cancellation sends its last signal.
            # wait(timeout) only reaps a completed child; never signal its group afterward.
            try:
                status=self.child.wait(timeout=_tick(deadline,stop))
                break
            except subprocess.TimeoutExpired:
                continue
        if status != 0 or not self.eof:
            raise PrefixWorkerError("Prefix decoder did not finish normally.")
        result=json.loads(output,object_pairs_hook=lab._unique_fields)
        if type(result) is not dict or set(result)!={"text"}:
            raise PrefixWorkerError("Invalid prefix response.")
        value=_check_text(result["text"])
        if stop.is_set():
            raise _Cancelled()
        return value

    def _signal(self,sig):
        # Ownership was verified before any read/write, and the leader is not reaped.
        if not self.owned or self.child.returncode is not None or self.child.pid==os.getpgrp():
            raise PrefixWorkerError("Refusing to signal an unowned process group.")
        try:
            os.killpg(self.child.pid,sig)
        except ProcessLookupError:
            return "no_process"
        return "sent"

    def _discard(self,deadline):
        total=0
        if self.eof:
            return "eof"
        fd=self.child.stdout.fileno()
        while total <= _MAX_DISCARD:
            remaining=deadline-monotonic()
            if remaining <= 0 or not select.select([fd],[],[],remaining)[0]:
                return "deadline"
            try:
                data=os.read(fd,8192)
            except BlockingIOError:
                continue
            total+=len(data)
            if not data:
                self.eof=True
                return "eof"
        return "byte_limit"

    def report(self, trigger, started, issues, *, sigterm="not_attempted", sigkill="not_attempted",
               grace_drain="not_attempted", final_drain="not_attempted"):
        return PrefixCleanupReport(
            trigger, self.owned, self.child.returncode is not None, self.eof,
            sigterm, sigkill, grace_drain, final_drain, _exit_category(self.child.returncode),
            min(10_000, max(0, round((monotonic()-started)*1000))), tuple(issues),
        )

    def terminate(self, trigger, started):
        issues = []

        def attempt(stage, action, default="failed"):
            try:
                return action()
            except Exception as error:
                issues.append(PrefixCleanupIssue(stage, _failure_category(error)))
                return default

        # An early pipe failure still permits cleanup of the exact owned child.
        attempt("stdin_close", self.child.stdin.close)
        if not self.owned:
            # Failed group admission: only our direct child may be addressed.
            issues.append(PrefixCleanupIssue("admission", "ownership_unverified"))
            attempt("direct_kill", self.child.kill)
            attempt("leader_reap", lambda: self.child.wait(timeout=_KILL_BUDGET))
            return self.report(trigger, started, issues)

        term = attempt("sigterm", lambda: self._signal(signal.SIGTERM))
        grace = (attempt("grace_drain", lambda: self._discard(monotonic()+_GRACE))
                 if term != "failed" else "not_attempted")
        # Signal before reaping, including when a group member closed its pipes.
        kill = attempt("sigkill", lambda: self._signal(signal.SIGKILL))
        # A failed read or signal must never skip an attempted direct reap.
        deadline=monotonic()+_KILL_BUDGET
        waited = attempt("leader_reap", lambda: self.child.wait(timeout=max(.001,deadline-monotonic())))
        final = (attempt("final_drain", lambda: self._discard(deadline))
                 if waited != "failed" else "not_attempted")
        if final not in ("failed", "not_attempted", "eof"):
            issues.append(PrefixCleanupIssue("final_drain", final))
        return self.report(trigger, started, issues,
                           sigterm=term, sigkill=kill, grace_drain=grace, final_drain=final)


class PrefixWorker:
    """Internal adapter. Launch and spawn are trusted dependencies, not client inputs."""

    def __init__(self, launch, metadata, *, spawn=subprocess.Popen, validate=None, timeout=3.0,
                 cleanup_observer=None):
        if not .05 <= timeout <= 10:
            raise ValueError("Prefix deadline must be bounded.")
        self._launch=tuple(launch)
        self._metadata=dict(metadata)
        self._spawn=spawn
        self._validate=validate
        self._timeout=timeout
        self._cleanup_observer=cleanup_observer
        self._slot=Lock()
        self._poisoned=False

    def recognize(self, pcm, stop):
        if type(pcm) is not bytes or len(pcm) not in _PREFIX_BYTES:
            raise PrefixWorkerError("Use an exact 1.5, 2.5, or 3.5 second PCM prefix.")
        if stop.is_set() or not self._slot.acquire(blocking=False):
            return ""
        child=None
        error=None
        stage="admission"
        report=None
        try:
            try:
                if self._poisoned:
                    raise PrefixWorkerError("Prefix worker is no longer available.")
                deadline=monotonic()+self._timeout
                if self._validate:
                    self._validate()
                _tick(deadline,stop)
                header=json.dumps({**self._metadata,"pcm_bytes":len(pcm)},ensure_ascii=True,separators=(",",":")).encode("ascii")
                if len(header) > _MAX_HEADER:
                    raise PrefixWorkerError("Prefix configuration exceeded its bound.")
                child=_OwnedChild(self._spawn(self._launch,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,env={"HOME":"/var/empty","HF_HOME":"/var/empty","LANG":"C",
                        "HF_HUB_OFFLINE":"1","TRANSFORMERS_OFFLINE":"1"},
                    cwd="/",start_new_session=True,close_fds=True,bufsize=0))
                child.admit()
                stage="transport"
                value=child.exchange(header+b"\n"+pcm,stop,deadline)
                if self._validate:
                    self._validate()
                _tick(deadline,stop)
            except BaseException as caught:
                error=caught
                if child is not None and child.child.returncode is None:
                    trigger=("cancel" if isinstance(caught,_Cancelled)
                             else "deadline" if isinstance(caught,TimeoutError)
                             else stage)
                    started=monotonic()
                    try:
                        report=child.terminate(trigger,started)
                    except Exception as cleanup:
                        report=child.report(trigger,started,(
                            PrefixCleanupIssue("cleanup",_failure_category(cleanup)),
                        ))
            finally:
                if child is not None:
                    pipe_issues = child.close_pipes()
                    if pipe_issues:
                        report=(replace(report,issues=report.issues+pipe_issues) if report is not None
                                else child.report("pipe_close",monotonic(),pipe_issues))
            if report is not None:
                if not report.verified:
                    self._poisoned=True
                if self._cleanup_observer is not None:
                    try:
                        self._cleanup_observer(report)
                    except Exception:
                        pass  # A diagnostics consumer must not change the cleanup verdict.
                if not report.verified:
                    raise PrefixWorkerError("Prefix worker cleanup could not be verified.") from None
            if error is None:
                return value
            if isinstance(error,_Cancelled):
                return ""
            if isinstance(error,(KeyboardInterrupt,SystemExit)):
                raise error
            # No paths, wire bytes, recognizer text, or chained diagnostics leave the adapter.
            raise PrefixWorkerError("Local prefix decoding did not complete.") from None
        finally:
            self._slot.release()



def _launcher_stamp(path):
    info=path.lstat()
    if not (stat.S_ISLNK(info.st_mode) or stat.S_ISREG(info.st_mode)):
        raise PrefixWorkerError("Use the exact installed Python launcher.")
    return info.st_dev,info.st_ino,info.st_mtime_ns,info.st_ctime_ns


def _model_stamp(root):
    info=root.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise PrefixWorkerError("Use a pinned local model directory.")
    return info.st_dev,info.st_ino,info.st_mtime_ns,info.st_ctime_ns


def _validate_model(root,pins):
    if lab.authorize_model_shape(root)!=root or _model_stamp(root)!=tuple(pins["root"]):
        raise PrefixWorkerError("The pinned model directory changed.")
    for name in ("config.json","weights.npz"):
        lab._check(root/name,pins[name])


def native_prefix_recognizer(model_dir, *, config_sha256, weights_sha256, cleanup_observer=None):
    """Potential opt-in host seam, not an admission result.

    The installed Python invocation may be the owning venv's link; both it and
    its actual executable are pinned, with no requested launcher override.
    Model files are different: an HF snapshot symlink stays rejected. A later
    approval would need to constrain the exact snapshot link to one canonical
    in-cache blob and independently pin both identities and the blob SHA.
    """
    try:
        lab._require_seatbelt()
        root=lab.authorize_model_shape(model_dir)
        pins={"root":_model_stamp(root),
              "config.json":lab._scan(root/"config.json",config_sha256,64*1024),
              "weights.npz":lab._scan(root/"weights.npz",weights_sha256,lab.MAX_MODEL_BYTES)}
        launcher=Path(sys.executable)
        if not launcher.is_absolute():
            raise PrefixWorkerError("Use the exact installed Python launcher.")
        launcher_identity=_launcher_stamp(launcher)
        launcher_target=launcher.resolve(strict=True)
        script=lab._absolute(__file__)
        closed_pins=[(p,lab._identity(p.lstat())) for p in (launcher_target,script,lab.SEATBELT)]
        def validate():
            if (_launcher_stamp(launcher)!=launcher_identity or launcher.resolve(strict=True)!=launcher_target):
                raise PrefixWorkerError("The installed Python launcher changed.")
            for file,ident in closed_pins:
                lab._check(file,ident)
            _validate_model(root,pins)
        validate()
        adapter=PrefixWorker([str(lab.SEATBELT),"-p",_READ_ONLY_OFFLINE_PROFILE,
                              str(launcher),"-I","-B",str(script),_WORKER_ARG],
                             {"model":str(root),"pins":pins},validate=validate,
                             cleanup_observer=cleanup_observer)
    except Exception:
        raise PrefixWorkerError("Native prefix worker requires the verified offline host and a pinned local model.") from None

    def recognize(pcm, model_path, stop):
        # No per-request model switches, aliases, relative paths, or download fallback.
        if not isinstance(model_path,(str,Path)) or Path(model_path)!=root:
            raise PrefixWorkerError("The requested prefix model is not the admitted local model.")
        return adapter.recognize(pcm,stop)
    return recognize


def _prove_read_only():
    # Parent passes stderr already attached to /dev/null, then duplicates that fd.
    # A fresh write-capable open must be denied; never write a canary to disk.
    try:
        handle=os.open(os.devnull,os.O_WRONLY)
    except PermissionError:
        return
    os.close(handle)
    raise PrefixWorkerError("Could not verify the read-only worker boundary.")


def _child():
    with os.fdopen(os.dup(1),"wb",buffering=0) as response:
        os.dup2(2,1)  # Native stdout and stderr go to inherited DEVNULL, not the response pipe.
        try:
            lab._require_seatbelt()
            lab._network_denied()
            _prove_read_only()
            header=sys.stdin.buffer.readline(_MAX_HEADER+2)
            if not header.endswith(b"\n") or len(header)>_MAX_HEADER+1:
                raise PrefixWorkerError("Invalid prefix envelope.")
            request=json.loads(header,object_pairs_hook=lab._unique_fields)
            if (type(request) is not dict or set(request)!={"model","pins","pcm_bytes"}
                    or type(request["pcm_bytes"]) is not int or request["pcm_bytes"] not in _PREFIX_BYTES):
                raise PrefixWorkerError("Invalid prefix envelope.")
            pcm=sys.stdin.buffer.read(request["pcm_bytes"]+1)
            if len(pcm)!=request["pcm_bytes"]:
                raise PrefixWorkerError("Invalid prefix audio.")
            root=lab.authorize_model_shape(request["model"])
            _validate_model(root,request["pins"])
            if importlib.metadata.version("mlx-whisper")!=lab.PINNED_MLX_WHISPER:
                raise PrefixWorkerError("MLX Whisper version is not pinned.")
            import numpy as np
            import mlx_whisper
            audio=np.frombuffer(pcm,dtype="<i2").astype("float32")/32768
            result=mlx_whisper.transcribe(audio,path_or_hf_repo=str(root),language="en",
                                         condition_on_previous_text=False,verbose=None)
            _validate_model(root,request["pins"])
            output=json.dumps({"text":_check_text(result["text"])},ensure_ascii=False).encode("utf-8")
            if len(output)>_MAX_REPLY or response.write(output)!=len(output):
                raise PrefixWorkerError("Prefix response exceeded its bound.")
        except Exception:
            return 2
    return 0


if __name__=="__main__":
    raise SystemExit(_child() if sys.argv[1:]==[_WORKER_ARG] else 2)
