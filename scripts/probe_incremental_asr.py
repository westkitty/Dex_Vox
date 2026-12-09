#!/usr/bin/env python3
"""Offline, no-install admission probe for a future Dex Vox MLX streaming ASR lane.

Checks existing source/model metadata only. The cancellation exercise uses a
controlled event, not audio or inference, and launches no service. It does not
enable microphone streaming, certify upstream packages, or alter host state.
"""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import platform
import stat
from threading import Event


PIN = "16aeaf84e041fec5922235f7136d4cc1a1791e5e"
UPSTREAM = f"https://github.com/QuentinFuxa/WhisperLiveKit/blob/{PIN}"
SOURCE_SHA256 = {
    "LICENSE": "fb30c09cd8a88d09b69354c481d64dc4120c9bb6a8a1b97cc0eec7406d163871",
    "pyproject.toml": "c4b016b5d80da8ab7d4c8f4f500bfee933d877fbbb9c60e2bb4a0211d64723d7",
    "docs/API.md": "ac1421bbe08970ab721ea8d7ddab16f8f415eabba711d7d6ced853eefd0e3fb9",
    "whisperlivekit/core.py": "1cb256a01c2c421884e97988ecb8b44e302e6ad5227108304fb8601077759ad9",
    "whisperlivekit/local_agreement/backends.py": "c7e9b3c0dae86bcbf8ad58e4ad771a85d02b235111e1ed256c88762e955de7e3",
    "whisperlivekit/local_agreement/whisper_online.py": "5cc557e702ea879230a5bc669edd5eddf5413ed1a2ffdfbf17b6ca3db771adb0",
    "whisperlivekit/model_paths.py": "5cea88c6148bcb200e389c4de1fed8e8421cfdc2c66846e2ecf49ec4168158cc",
    "whisperlivekit/simul_whisper/backend.py": "00c085e37bb6d4a869c7f4fc71054416db92b6822b0deb9d5a7b984217cfb4a8",
    "whisperlivekit/audio_processor.py": "803e6e16f92e83af9ba2f5588761d7e38b2d55c7d6cdc073e53ee7e80b78c496",
    "whisperlivekit/basic_server.py": "0246708d9fe70c201ad6276315acf83ffb9df41f82afb5e976f32555dd726307",
}
MAX_SOURCE_BYTES = 128 * 1024
FILE_FIELDS = ("config.json", "weights.npz", "weights.safetensors")


def source_readback(root):
    """Re-verify a pre-existing source snapshot without installing or fetching anything."""
    if root is None:
        return {"state": "not_supplied", "files": {}}
    try:
        folder = Path(root).resolve(strict=True)
    except (OSError, ValueError, RuntimeError):
        return {"state": "unavailable", "files": {}}
    files = {}
    for name, expected in SOURCE_SHA256.items():
        try:
            candidate = folder / name
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(folder) or resolved != candidate or not resolved.is_file():
                files[name] = "unsafe"
                continue
            with resolved.open("rb") as handle:
                raw = handle.read(MAX_SOURCE_BYTES + 1)
            if len(raw) > MAX_SOURCE_BYTES:
                files[name] = "too_large"
            else:
                files[name] = "match" if hashlib.sha256(raw).hexdigest() == expected else "mismatch"
        except (OSError, ValueError, RuntimeError):
            files[name] = "unavailable"
    return {"state": "verified" if all(v == "match" for v in files.values()) else "not_verified", "files": files}


def model_metadata(root):
    """Check candidate shape, without reading a config, weight file, bytes or full path."""
    if root is None:
        return {"state": "not_supplied"}
    folder = Path(root)
    if not folder.is_absolute():
        return {"state": "require_absolute_local_directory"}
    try:
        if not folder.is_dir():
            return {"state": "unavailable"}
        fields = {}
        for name in FILE_FIELDS:
            try:
                item = (folder / name).stat()
                fields[name] = stat.S_ISREG(item.st_mode) and item.st_size > 0
            except OSError:
                fields[name] = False
    except OSError:
        return {"state": "unavailable"}
    plausible = fields["config.json"] and (fields["weights.npz"] or fields["weights.safetensors"])
    return {"state": "candidate_shape_only" if plausible else "missing_expected_layout", "files_present": fields}


async def cleanup_fixture():
    """Demonstrate the upstream to_thread cancellation distinction without using its runtime."""
    loop = asyncio.get_running_loop()
    started, finished = asyncio.Event(), asyncio.Event()
    release, active = Event(), Event()

    def synthetic_decoder():
        active.set()
        loop.call_soon_threadsafe(started.set)
        try:
            if not release.wait(timeout=4):
                raise RuntimeError("Controlled fixture did not release the worker.")
        finally:
            active.clear()
            loop.call_soon_threadsafe(finished.set)

    task = asyncio.create_task(asyncio.to_thread(synthetic_decoder))
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        stopped_await = task.cancelled()
        still_active = active.is_set()
    finally:
        release.set()
        await asyncio.wait_for(finished.wait(), timeout=3)
    return {
        "kind": "controlled_thread_cancellation_fixture",
        "awaitable_cancelled": stopped_await,
        "compute_still_active_after_awaitable_cancel": still_active,
        "worker_quiescent_after_explicit_release": not active.is_set(),
    }


def build_report(*, source_root=None, model_dir=None):
    return {
        "version": 1,
        "admission": "not_admitted",
        "enabled": False,
        "evidence": "Source and model metadata plus controlled thread fixture only; no real ASR or microphone.",
        "host": {"system": platform.system(), "architecture": platform.machine()},
        "baseline": {"mlx_whisper_lock_version": "0.4.3", "shape": "whole-turn synchronous transcribe"},
        "upstream": {
            "revision": PIN,
            "version_at_revision": "0.2.28",
            "license": "Apache-2.0",
            "source": UPSTREAM,
            "observations": [
                {"file": "whisperlivekit/model_paths.py",
                 "finding": "Missing path is resolved as a Hugging Face repository and may download; no fallback is admissible."},
                {"file": "whisperlivekit/local_agreement/backends.py",
                 "finding": "LocalAgreement is the plausible exact-model spike: its local MLX path calls ModelHolder and the same mlx_whisper.transcribe library, but requests word timestamps and conditions on prior text. It has no per-decode stop argument."},
                {"file": "whisperlivekit/simul_whisper/backend.py",
                 "finding": "Standard SimulStreaming MLX uses a separate PyTorch decoder. Full MLX AlignAtt is opt-in and the source flags punctuation-generation issues."},
                {"file": "whisperlivekit/audio_processor.py",
                 "finding": "Cleanup cancels asyncio tasks, but recognition runs via asyncio.to_thread; cancellation alone does not prove compute quiescence."},
                {"file": "docs/API.md",
                 "finding": "Protocol offers tentative/committed text. Clearing input does not retract deltas already delivered."},
            ],
            "source_readback": source_readback(source_root),
        },
        "model_path": model_metadata(model_dir),
        "cancellation": asyncio.run(cleanup_fixture()),
        "requires_real_acceptance": [
            "Verify exact pinned dependencies and licensed local model bytes; deny network and prove absent path fails without fetch.",
            "Run only in an isolated opt-in process with translation, diarization and listeners disabled; prove process and child quiescence on cancel on the intended Mac.",
            "Match fixture audio and model for current and candidate; measure WER, first partial, last-input-to-final, and memory jointly.",
            "Cancel before first partial, while decoding, and during final drain; prove no stale generation reaches caption confirmation, recall, suggestions, or reply.",
            "Do not rewire the microphone until physical evaluation passes and caption confirmation/privacy remain equivalent.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream-root", type=Path, help="An already present pinned source checkout.")
    parser.add_argument("--model-dir", type=Path, help="An already present local model directory; metadata only.")
    args = parser.parse_args()
    print(json.dumps(build_report(source_root=args.upstream_root, model_dir=args.model_dir), indent=2))


if __name__ == "__main__":
    main()
