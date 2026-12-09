"""Local release identity and passive service capability checks."""
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path
from threading import Lock
from time import monotonic
import re
import subprocess

from .local_model import configured_name, remote_metadata

PROTOCOL = 1
DIAGNOSTICS_SCHEMA = 3

def build_identity(root):
    try:
        value = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=2, check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return value if re.fullmatch("[a-f0-9]{40}", value) else None

class RuntimeStatus:
    """Never load a model, render audio, read private text or touch the mic."""
    def __init__(self, app, root):
        self.app = app
        self.build = build_identity(root)
        self.work = ThreadPoolExecutor(max_workers=3, thread_name_prefix="vox-readiness")
        self.lock = Lock()
        self.jobs = {}

    def identity(self):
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
        return {"state":"configured", "languages":["en"], "streaming":False, "execution_verified":False}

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
            return {"identity":self.identity(),"services":result}
