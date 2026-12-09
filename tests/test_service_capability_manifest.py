"""A readiness lookup must never act as an execution or authorization check."""
from concurrent.futures import Future
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cast_desk.runtime import RuntimeStatus
from cast_desk.server import App
from cast_desk.studio import Studio
from test_mcp_permissions import broker


class PassiveCapabilityManifest(unittest.TestCase):
    def test_pending_check_reports_limits_and_opt_ins_without_granting_them(self):
        app = SimpleNamespace(
            model="private-model-selection",
            whisper="/private/whisper-path",
            studio=SimpleNamespace(shelf=object(), test_voices=False),
        )
        status = RuntimeStatus(app, Path.cwd())
        self.addCleanup(status.close)
        with patch.object(status.work, "submit", side_effect=lambda *_: Future()):
            snapshot = status.readiness()
        self.assertEqual(set(snapshot["services"]), {"ollama", "asr", "voice_shelf"})
        self.assertTrue(all(x == {"state": "checking"} for x in snapshot["services"].values()))
        capabilities = snapshot["capabilities"]
        self.assertEqual(capabilities["schema"], 1)
        for detail in capabilities["checks"].values():
            self.assertTrue(detail["configured"])
            self.assertEqual(detail["observation"], "pending")
            self.assertFalse(detail["execution_verified"])
        self.assertEqual(capabilities["speech_input"], {
            "languages": ["en"], "automatic_language_detection": False,
            "translation": False, "streaming": False, "live_speaker_labels": False,
        })
        self.assertEqual(capabilities["opt_in"], {
            "asr_vocabulary": "per_session",
            "model_warmup": "per_session",
            "speaker_label_evaluation": "offline_only_unanimous_opt_in",
        })
        self.assertNotIn("private-", json.dumps(capabilities))
        self.assertNotIn("/private/", json.dumps(capabilities))

    def test_successful_passive_checks_do_not_become_runtime_proof(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(tmp)
        whisper = root / "private-asr-fixture"
        whisper.mkdir()
        (whisper / "config.json").write_text("{}", encoding="utf-8")
        renderer = Mock()
        shelf = Mock()
        studio = Studio(root / "desk", renderer=renderer)
        studio.shelf = shelf
        shelf.library.return_value = [{"id": "private-profile-id", "name": "private-name"}]
        shelf.bindings.return_value = {"tiger": {"profile": "private-profile-id"}}
        shelf.matches_binding.return_value = True
        app = App(studio, model="private-model", whisper=whisper, key="private-fixture-key")
        self.addCleanup(app.close)
        backend = app.live.backend
        backend.ollama = Mock(side_effect=[
            {"models": [{"name": "private-model:latest", "digest": "a" * 64}]},
            {"capabilities": ["completion"], "other": "private-provider-data"},
            {"models": [{"name": "private-model:latest", "digest": "a" * 64}]},
        ])
        backend.hear = Mock()
        backend.warm = Mock()
        status = app.runtime
        submit = status.work.submit

        def eager(*args):
            future = submit(*args)
            future.result(timeout=2)
            return future

        with patch.object(status.work, "submit", side_effect=eager), patch("cast_desk.runtime.find_spec", return_value=object()):
            snapshot = status.readiness()
            status.readiness()  # A repeat read must reuse the passive checks.
        self.assertEqual(snapshot["services"]["asr"]["state"], "configured")
        self.assertEqual(snapshot["services"]["voice_shelf"]["bindings"], {"tiger": "ready"})
        self.assertEqual(snapshot["capabilities"]["checks"], {
            "ollama": {"configured": True, "observation": "model_metadata", "execution_verified": False},
            "asr": {"configured": True, "observation": "model_files_and_runtime", "execution_verified": False},
            "voice_shelf": {"configured": True, "observation": "binding_metadata", "execution_verified": False},
        })
        self.assertEqual(snapshot["capabilities"]["voice_output"], {
            "requires_exact_approved_voice": True, "fallback_voice": False,
        })
        self.assertNotIn("private-", json.dumps(snapshot))
        self.assertEqual([call.args[0] for call in backend.ollama.call_args_list], [
            "/api/tags", "/api/show", "/api/tags",
        ])
        backend.hear.assert_not_called()
        backend.warm.assert_not_called()
        renderer.assert_not_called()
        shelf.render.assert_not_called()
        shelf.approve.assert_not_called()
        shelf.bind.assert_not_called()

    def test_failed_probe_can_remain_configured_without_observed_metadata(self):
        app = SimpleNamespace(
            model="private-absent-model", whisper="/private/absent-path",
            studio=SimpleNamespace(shelf=object(), test_voices=False),
        )
        status = RuntimeStatus(app, Path.cwd())
        self.addCleanup(status.close)
        snapshot = status._capabilities({
            "ollama": {"state": "model_missing"},
            "asr": {"state": "runtime_missing"},
            "voice_shelf": {"state": "unavailable"},
        })
        for check in snapshot["checks"].values():
            self.assertEqual(check, {
                "configured": True, "observation": "not_observed", "execution_verified": False,
            })

    def test_loopback_http_access_does_not_change(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        app = App(Studio(tmp))
        self.addCleanup(app.close)
        with broker(app) as port:
            for origin, expected in (
                (f"http://127.0.0.1:{port}", 200),
                ("https://untrusted.example", 403),
            ):
                conn = HTTPConnection("127.0.0.1", port, timeout=3)
                try:
                    conn.request("GET", "/api/readiness", headers={"Origin": origin})
                    response = conn.getresponse()
                    data = json.loads(response.read())
                finally:
                    conn.close()
                self.assertEqual(response.status, expected)
                if expected == 403:
                    self.assertNotIn("capabilities", data)
                else:
                    self.assertEqual(data["identity"]["protocol"], 1)
                    self.assertEqual(data["services"]["ollama"]["state"], "not_configured")
                    for check in data["capabilities"]["checks"].values():
                        self.assertFalse(check["configured"])
                        self.assertFalse(check["execution_verified"])


if __name__ == "__main__":
    unittest.main()
