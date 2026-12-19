from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from cast_desk.runtime import RuntimeStatus
from cast_desk.server import App
from cast_desk.studio import Studio
from scripts.dex_vox_vault import backup, verify, restore_preview

class RuntimeAndVault(unittest.TestCase):
    def test_readiness_is_bounded_independent_and_redacted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            app=App(Studio(root),model="fixture",whisper=root/"whisper")
            try:
                def broker(path, data=None, **kwargs):
                    if path == "/api/tags":
                        return {"models": [{"name": "fixture:latest", "digest": "a"*64}]}
                    self.assertEqual((path, data), ("/api/show", {"model":"fixture:latest"}))
                    return {"capabilities": ["completion"], "model_info": {"private": "PRIVATE_TEST_MARKER"}}
                app.live.backend.ollama = Mock(side_effect=broker)
                app.studio.shelf=object()
                app.shelf_call=Mock(side_effect=RuntimeError("PRIVATE_TEST_MARKER"))
                for _ in range(30):
                    values=app.runtime.readiness()
                    if all(x["state"]!="checking" for x in values["services"].values()):
                        break
                    time.sleep(.01)
                self.assertEqual(values["identity"]["protocol"],1)
                self.assertEqual(values["services"]["ollama"]["state"],"available")
                self.assertEqual(values["services"]["asr"]["state"],"model_missing")
                self.assertEqual(values["services"]["voice_shelf"]["state"],"unavailable")
                self.assertNotIn("PRIVATE_TEST_MARKER",str(values))
                app.runtime.readiness()
                self.assertEqual([call.args[0] for call in app.live.backend.ollama.call_args_list],
                                 ["/api/tags", "/api/show", "/api/tags"])
                self.assertFalse(values["services"]["ollama"]["execution_verified"])
            finally:
                app.close()

    def test_readiness_does_not_advertise_an_embedding_remote_or_changed_model(self):
        from types import SimpleNamespace
        tag = "fixture:latest"
        for case, details, updated, expected in (
            ("embedding", {"capabilities": ["embedding"]}, "a", "model_incompatible"),
            ("remote", {"capabilities": ["completion"], "details": {"remote_host": "PRIVATE"}}, "a", "model_not_local"),
            ("changed", {"capabilities": ["completion"]}, "b", "model_changed"),
            ("bad-response", [], "a", "unavailable"),
        ):
            with self.subTest(case=case):
                backend = Mock()
                backend.local_catalog.side_effect = [{tag: "a"*64}, {tag: updated*64}]
                backend.ollama.return_value = details
                status = RuntimeStatus(SimpleNamespace(model="fixture", live=SimpleNamespace(backend=backend)), Path.cwd())
                try:
                    self.assertEqual(status._ollama(), {"state": expected})
                    self.assertEqual([call.args[0] for call in backend.ollama.call_args_list], ["/api/show"])
                    backend.warm.assert_not_called()
                    backend.generate.assert_not_called()
                finally:
                    status.close()

    def test_empty_verified_catalog_differs_from_missing_selected_model_or_offline_broker(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=App(Studio(Path(tmp)), model="pinned:4b")
            try:
                for name, payload, expected in (
                    ("empty", {"models":[]}, "no_verified_local_models"),
                    ("remote_only", {"models":[{"name":"remote:latest","digest":"a"*64,"remote_host":"PRIVATE"}]}, "no_verified_local_models"),
                    ("missing_selection", {"models":[{"name":"unrelated:4b","digest":"b"*64}]}, "model_missing"),
                    ("malformed", {"models":"PRIVATE"}, "unavailable")
                ):
                    with self.subTest(name=name):
                        broker=Mock(return_value=payload)
                        app.live.backend.ollama=broker
                        self.assertEqual(app.runtime._safe(app.runtime._ollama), {"state":expected})
                        broker.assert_called_once_with("/api/tags")
                broker=Mock(side_effect=OSError("PRIVATE"))
                app.live.backend.ollama=broker
                self.assertEqual(app.runtime._safe(app.runtime._ollama), {"state":"unavailable"})
                broker.assert_called_once_with("/api/tags")
            finally:
                app.close()

    def test_snapshot_keeps_both_db_and_profiles_and_rejects_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            app=App(Studio(root/"live"))
            try:
                app.studio.add_scene("Fixture scene")
                app.routes("/api/profile/update",{"speaker":"dexgpt","settings":{"prompt":"Private fixture"}})
                dst=root/"saved"
                with patch("scripts.dex_vox_vault.shutil.disk_usage",return_value=Mock(free=10*1024**3)):
                    rows=backup(root/"live",dst)
                    self.assertEqual(restore_preview(dst,root/"preview"),rows)
                    with self.assertRaises(ValueError):
                        restore_preview(dst,root/"live")
                self.assertEqual(set(rows),{"studio.sqlite3","character-profiles/dexgpt.json"})
                self.assertEqual(verify(dst),rows)
                self.assertEqual((dst/"studio.sqlite3").stat().st_mode & 0o077,0)
                with self.assertRaises(ValueError):
                    backup(root/"live",dst)
                with self.assertRaises(ValueError):
                    backup(root/"live",root/"live"/"bad")
                (dst/"character-profiles"/"dexgpt.json").write_text("{}")
                with self.assertRaises(ValueError):
                    verify(dst)
            finally:
                app.close()

if __name__=="__main__":unittest.main()
