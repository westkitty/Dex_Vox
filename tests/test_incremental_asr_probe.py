"""Hardware-free guard proof for the non-admitted streaming ASR candidate."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.probe_incremental_asr import build_report, model_metadata, source_readback


class IncrementalASRProbe(unittest.TestCase):
    def test_fixture_distinguishes_cancelled_coroutine_from_active_compute(self):
        report = build_report()
        self.assertFalse(report["enabled"])
        self.assertEqual(report["admission"], "not_admitted")
        self.assertEqual(report["cancellation"], {
            "kind": "controlled_thread_cancellation_fixture",
            "awaitable_cancelled": True,
            "compute_still_active_after_awaitable_cancel": True,
            "worker_quiescent_after_explicit_release": True,
        })
        self.assertEqual(report["model_path"], {"state": "not_supplied"})

    def test_metadata_path_is_absolute_existing_and_redacted(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(model_metadata("owner/model")["state"], "require_absolute_local_directory")
            self.assertEqual(model_metadata(root / "missing")["state"], "unavailable")
            (root / "config.json").write_text("fixture config, not read")
            self.assertEqual(model_metadata(root)["state"], "missing_expected_layout")
            (root / "weights.npz").write_bytes(b"fixture bytes, not read")
            self.assertEqual(model_metadata(root)["state"], "candidate_shape_only")
            self.assertNotIn(temp, json.dumps(build_report(model_dir=root)))

    def test_source_reverification_rejects_changed_files_and_symlink(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            data = b"fixture upstream\n"
            (root / "fixture.txt").write_bytes(data)
            expected = hashlib.sha256(data).hexdigest()
            with patch("scripts.probe_incremental_asr.SOURCE_SHA256", {"fixture.txt": expected}):
                self.assertEqual(source_readback(root)["state"], "verified")
                (root / "fixture.txt").write_bytes(b"changed")
                self.assertEqual(source_readback(root)["files"], {"fixture.txt": "mismatch"})
                (root / "fixture.txt").unlink()
                (root / "different.txt").write_bytes(data)
                (root / "fixture.txt").symlink_to(root / "different.txt")
                self.assertEqual(source_readback(root)["files"], {"fixture.txt": "unsafe"})

    def test_cli_has_no_parameters_to_start_service_or_fetch_model(self):
        report = json.loads(subprocess.check_output([sys.executable, "scripts/probe_incremental_asr.py"]))
        self.assertEqual(report["admission"], "not_admitted")
        self.assertEqual(report["upstream"]["license"], "Apache-2.0")
        self.assertIn("no real ASR", report["evidence"])
