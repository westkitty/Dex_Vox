"""Redacted snapshot inspection and real loopback protocol, synthetic worker only."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.incremental_asr import FRAME_BYTES
from cast_desk.native_caption_host import NativeCaptionHost
from cast_desk.server import App
from cast_desk.studio import Studio
from scripts.native_caption_integration_lab import exercise, inspect_model
from scripts.resident_prefix_bench import Result


class NativeCaptionAcceptanceLabTests(unittest.TestCase):
    def test_regular_and_cache_symlink_preflight_never_confuse_verified_bytes_with_admission(self):
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            repo=root/"private-fixture-cache"
            model=repo/"snapshots"/"owned-fixture-revision"
            model.mkdir(parents=True)
            blobs=repo/"blobs"
            blobs.mkdir()
            config=b"synthetic config"
            weights=b"synthetic weights"
            for name,data in (("config.json",config),("weights.npz",weights)):
                (model/name).write_bytes(data)
            pins={"config_sha256":sha256(config).hexdigest(),"weights_sha256":sha256(weights).hexdigest()}
            self.assertEqual(inspect_model(model)["outcome"],"regular_layout_pins_unverified")
            self.assertEqual(inspect_model(model,**pins)["outcome"],"regular_layout_pins_verified")
            self.assertEqual(inspect_model(model,**{**pins,"weights_sha256":"a"*64})["outcome"],
                             "regular_layout_pins_unverified")
            (model/"weights.npz").unlink()
            (blobs/("b"*64)).write_bytes(weights)
            (model/"weights.npz").symlink_to("../../blobs/"+"b"*64)
            info=inspect_model(model,**pins)
            self.assertEqual(info["outcome"],"requires_regular_staging")
            self.assertEqual(info["assets"]["weights.npz"],{"shape":"snapshot_link","pin_verified":True})
            self.assertNotIn("private-fixture",str(info))
            self.assertNotIn("b"*64,str(info))
            (model/"weights.npz").unlink()
            (model/"weights.npz").symlink_to("../../other-private-folder/"+("b"*64))
            self.assertEqual(inspect_model(model,**pins)["outcome"],"unsupported_layout")

    def test_full_integrated_protocol_requires_no_external_speaker_or_reply(self):
        pcm=b"\x02\0"*(FRAME_BYTES*200//2)
        fake_worker=Mock()
        fake_worker._poisoned=False
        fake_worker._owned=object()
        fake_worker.prepare.return_value=1.0
        fake_worker.preview.return_value=Result("synthetic partial not for confirmation",1.0)
        fake_worker.final.return_value=Result("independent full synthetic review",1.0)
        fake_worker.close.side_effect=lambda:setattr(fake_worker,"_owned",None)
        host=NativeCaptionHost(Path("/fixture"),"a"*64,"b"*64,worker_factory=Mock(return_value=fake_worker))

        def forbidden(*_):
            raise AssertionError("The fixture calls no production voice or fallback.")

        with TemporaryDirectory() as folder:
            app=App(Studio(folder,renderer=forbidden),model="synthetic-catalog",whisper="/test-fixture")
            try:
                backend=app.live.backend
                backend.native_caption_host=host
                backend.preflight=lambda who:{"voice":"fixture-authorized"} if who=="dexgpt" else forbidden()
                backend.engines=LiveEnginePorts(forbidden,forbidden,forbidden)
                backend.ollama=lambda path,*_,**__: (
                    {"models":[{"name":"synthetic-catalog:latest","digest":"d"*64}]}
                    if path=="/api/tags" else {"capabilities":["completion"]}
                )
                report=exercise(app,pcm,realtime=False)
                self.assertEqual(report["complete_frames"],200)
                self.assertEqual(report["prefix_frames"],175)
                self.assertTrue(report["closed_owned_worker"])
                self.assertTrue(report["stale_scope_refused"])
                self.assertEqual(fake_worker.final.call_args.args[0],pcm)
                fake_worker.close.assert_called_once()
            finally:
                app.close()


if __name__=="__main__":
    unittest.main()
