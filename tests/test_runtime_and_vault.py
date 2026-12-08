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
                app.live.backend.models=Mock(return_value=["fixture:latest"])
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
                app.live.backend.models.assert_called_once()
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
