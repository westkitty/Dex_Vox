"""Local release identity and passive service capability checks."""
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
import hashlib
import os
from pathlib import Path
from threading import Lock
from time import monotonic
import re
import stat
import subprocess

from .local_model import configured_name, remote_metadata

PROTOCOL = 1
DIAGNOSTICS_SCHEMA = 3
CAPABILITY_MANIFEST_SCHEMA = 1

# Live and legacy speech input both pin the recognizer to English; this is
# the app contract, not a claim about what the upstream model could do.
SPEECH_INPUT_LANGUAGES = ("en",)

_RUNTIME_SOURCE = "cast_desk"
_MAX_RUNTIME_FILES = 256
_MAX_RUNTIME_BYTES = 16 * 1024 * 1024


def _file_stamp(info):
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("A runtime file is not regular.")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode


def _same_files(pins):
    try:
        return all(_file_stamp(path.lstat()) == stamp for path, stamp in pins)
    except (OSError, ValueError):
        return False


def _release_snapshot(root):
    """Check bounded tracked app bytes once, never a parent checkout or a write lock."""
    try:
        root = Path(root).resolve(strict=True)
        deadline = monotonic() + 2
        env = {"PATH": os.defpath, "LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        # macOS installations may provide git from an existing managed PATH.
        if "PATH" in os.environ:
            env["PATH"] = os.environ["PATH"]

        def git(*args):
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError()
            return subprocess.run(["git", "-C", str(root), *args], env=env, capture_output=True,
                                  timeout=remaining, check=True).stdout

        if Path(os.fsdecode(git("rev-parse", "--show-toplevel").rstrip(b"\n"))) != root:
            return None, ()
        release = git("rev-parse", "--verify", "HEAD").strip().decode("ascii")
        if not re.fullmatch("[a-f0-9]{40}", release):
            return None, ()
        tree = git("ls-tree", "-r", "-z", release, "--", _RUNTIME_SOURCE)
        rows = tree.rstrip(b"\0").split(b"\0") if tree else []
        if not 0 < len(rows) <= _MAX_RUNTIME_FILES:
            return None, ()
        budget, pins = _MAX_RUNTIME_BYTES, []
        for row in rows:
            info, filename = row.split(b"\t", 1)
            mode, kind, digest = info.split(b" ")
            relative = Path(os.fsdecode(filename))
            if (mode not in (b"100644", b"100755") or kind != b"blob" or relative.is_absolute()
                    or len(relative.parts) < 2 or relative.parts[0] != _RUNTIME_SOURCE or ".." in relative.parts):
                return None, ()
            path = root / relative
            if path.resolve(strict=True) != path:
                return None, ()
            stamp = _file_stamp(path.lstat())
            size = stamp[2]
            budget -= size
            if budget < 0 or monotonic() >= deadline:
                return None, ()
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as reader:
                if _file_stamp(os.fstat(reader.fileno())) != stamp:
                    return None, ()
                # Verify the exact Git blob bytes; status/index flags can hide edits.
                blob = hashlib.sha1(f"blob {size}\0".encode("ascii"), usedforsecurity=False)
                remaining = size
                while remaining:
                    if monotonic() >= deadline:
                        return None, ()
                    data = reader.read(min(remaining, 64 * 1024))
                    if not data:
                        return None, ()
                    blob.update(data)
                    remaining -= len(data)
                if (blob.hexdigest().encode("ascii") != digest or
                        _file_stamp(os.fstat(reader.fileno())) != stamp):
                    return None, ()
            pins.append((path, stamp))
        if git("rev-parse", "--verify", "HEAD").strip().decode("ascii") != release or not _same_files(pins):
            return None, ()
        return release, tuple(pins)
    except (OSError, ValueError, subprocess.SubprocessError):
        # A copied, dirty or missing checkout remains usable locally, but does
        # not advertise a verified release to a Dock wrapper.
        return None, ()


def build_identity(root):
    return _release_snapshot(root)[0]


class RuntimeStatus:
    """Never load a model, render audio, read private text or touch the mic."""
    def __init__(self, app, root):
        self.app = app
        self.build, self._runtime_pins = _release_snapshot(root)
        self.work = ThreadPoolExecutor(max_workers=3, thread_name_prefix="vox-readiness")
        self.lock = Lock()
        self.jobs = {}

    def identity(self):
        # No Git command, directory walk or file content read on the health
        # path. Static files are served from disk, so any change after boot
        # invalidates the runtime identity until a fresh process starts.
        if self.build is not None and not _same_files(self._runtime_pins):
            self.build = None
        return {"app":"Dex Vox", "protocol":PROTOCOL, "build":self.build,
                "diagnostics_schema":DIAGNOSTICS_SCHEMA,
                "synthetic":bool(self.app.studio.test_voices)}

    def close(self):
        self.work.shutdown(wait=False, cancel_futures=True)

    def _ollama(self):
        if not self.app.model:
            return {"state":"not_configured"}
        backend=self.app.live.backend
        catalog = backend.local_catalog()
        if not catalog:
            return {"state": "no_verified_local_models"}
        selected = configured_name(self.app.model, catalog)
        if selected is None:
            return {"state": "model_missing"}
        details = backend.ollama("/api/show", {"model": selected}, timeout=1.5)
        if not isinstance(details, dict):
            return {"state": "unavailable"}
        if remote_metadata(details):
            return {"state": "model_not_local"}
        capabilities = details.get("capabilities")
        if not isinstance(capabilities, list) or "completion" not in capabilities:
            return {"state": "model_incompatible"}
        # Do not turn successful metadata from a replaced local model into a
        # green light. Neither these catalog checks nor /api/show create a runner.
        if backend.local_catalog().get(selected) != catalog[selected]:
            return {"state": "model_changed"}
        return {"state": "available", "streaming": True, "execution_verified": False}

    def _asr(self):
        if not self.app.whisper:
            return {"state":"not_configured"}
        directory=Path(self.app.whisper)
        if not directory.is_dir() or not (directory/"config.json").is_file():
            return {"state":"model_missing"}
        if not find_spec("mlx_whisper"):
            return {"state":"runtime_missing"}
        return {"state":"configured", "languages":list(SPEECH_INPUT_LANGUAGES), "streaming":False, "execution_verified":False}

    def _shelf(self):
        if not self.app.studio.shelf:
            return {"state":"not_configured"}
        info=self.app.shelf_call("library",{})
        return {"state":"available",
                "bindings":{k:v["state"] for k,v in info["readiness"].items()}}

    @staticmethod
    def _safe(probe):
        try:
            return probe()
        except Exception:
            # Readiness never emits URLs, paths, selected voice metadata, or exception text.
            return {"state":"unavailable"}

    def _capabilities(self, services):
        # These facts distinguish a configured path from a passive observation.
        # None can be used to admit a live session or authorize an opt-in.
        checks = {}
        for name, configured, observed_state, evidence in (
            ("ollama", bool(self.app.model), "available", "model_metadata"),
            ("asr", bool(self.app.whisper), "configured", "model_files_and_runtime"),
            ("voice_shelf", bool(self.app.studio.shelf), "available", "binding_metadata"),
        ):
            state = services[name]["state"]
            observation = (
                "pending" if state == "checking"
                else evidence if state == observed_state
                else "not_observed"
            )
            checks[name] = {
                "configured": configured,
                "observation": observation,
                "execution_verified": False,
            }
        return {
            "schema": CAPABILITY_MANIFEST_SCHEMA,
            "checks": checks,
            "speech_input": {
                "languages": list(SPEECH_INPUT_LANGUAGES),
                "automatic_language_detection": False,
                "translation": False,
                "streaming": False,
                "live_speaker_labels": False,
            },
            "voice_output": {
                "requires_exact_approved_voice": True,
                "fallback_voice": False,
            },
            "opt_in": {
                "asr_vocabulary": "per_session",
                "model_warmup": "per_session",
                "speaker_label_evaluation": "offline_only_unanimous_opt_in",
            },
        }

    def readiness(self):
        checked = monotonic()
        with self.lock:
            result={}
            for name,probe in (("ollama",self._ollama),("asr",self._asr),("voice_shelf",self._shelf)):
                job,started=self.jobs.get(name,(None,0))
                if job is None or job.done() and checked-started>15:
                    job=self.work.submit(self._safe,probe)
                    started=checked
                    self.jobs[name]=(job,started)
                result[name]=job.result() if job.done() else {"state":"checking"}
            return {"identity":self.identity(),"services":result,"capabilities":self._capabilities(result)}
