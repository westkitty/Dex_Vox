"""Owner record, unchanged Live Talk authority and exact revocation; no device."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from cast_desk.native_caption_host import ENABLE, configured_native_caption_host
from cast_desk.native_caption_preference import (
    MARKER, CaptionPreferenceError, caption_pins, disable, enable,
)
from cast_desk.server import App
from cast_desk.studio import Problem, Studio
from test_mcp_permissions import broker
from test_native_caption_host import WorkerDouble


PINS=("a"*64,"b"*64)


class OwnerPreferenceTests(unittest.TestCase):
    def setUp(self):
        home=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root=home/"owner-studio"
        self.root.mkdir(mode=0o700)
        self.model=home/"configured-model"
        self.model.mkdir()
        self.marker=self.root/MARKER
        self.verify=Mock()

    def enable(self):
        return enable(self.root,self.model,*PINS,verify=self.verify)

    def test_only_private_exact_model_receives_a_marker_and_reversal(self):
        self.assertIsNone(caption_pins(self.root,self.model))
        self.verify.side_effect=ValueError("model rejected")
        with self.assertRaisesRegex(ValueError,"rejected"):
            self.enable()
        self.assertEqual(list(self.root.iterdir()),[])
        self.verify.side_effect=None
        self.assertTrue(self.enable())
        self.assertEqual(caption_pins(self.root,self.model),PINS)
        self.assertEqual(list(self.root.iterdir()),[self.marker])
        self.assertEqual(stat.S_IMODE(self.marker.stat().st_mode),0o600)
        self.assertEqual(self.marker.stat().st_nlink,1)
        self.assertFalse(self.enable())
        self.assertEqual(self.verify.call_count,3)
        self.assertIsNone(caption_pins(self.root,self.model.parent/"other"))
        self.assertTrue(disable(self.root))
        self.assertFalse(disable(self.root))
        self.assertEqual(list(self.root.iterdir()),[])

    def test_public_root_and_redirected_or_unowned_records_are_never_used_or_changed(self):
        self.root.chmod(0o755)
        with self.assertRaisesRegex(CaptionPreferenceError,"owner-only"):
            self.enable()
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode),0o755)
        self.root.chmod(0o700)
        foreign=self.model/"unrelated"
        foreign.write_bytes(b"unrelated bytes")
        foreign.chmod(0o600)
        for install in (lambda:self.marker.symlink_to(foreign),lambda:os.link(foreign,self.marker)):
            install()
            self.assertIsNone(caption_pins(self.root,self.model))
            with self.assertRaisesRegex(CaptionPreferenceError,"private owner file"):
                self.enable()
            with self.assertRaisesRegex(CaptionPreferenceError,"private owner file"):
                disable(self.root)
            self.assertEqual(foreign.read_bytes(),b"unrelated bytes")
            self.marker.unlink()
        self.assertTrue(self.enable())
        self.marker.chmod(0o644)
        self.assertIsNone(caption_pins(self.root,self.model))
        with self.assertRaisesRegex(CaptionPreferenceError,"private owner file"):
            disable(self.root)
        self.assertEqual(stat.S_IMODE(self.marker.stat().st_mode),0o644)

    def test_owner_only_corrupt_marker_fails_closed_without_silent_overwrite(self):
        self.assertTrue(self.enable())
        bad=b'{"version":1,"version":1}'
        self.marker.write_bytes(bad)
        self.assertIsNone(caption_pins(self.root,self.model))
        with self.assertRaisesRegex(CaptionPreferenceError,"Invalid"):
            self.enable()
        self.assertEqual(self.marker.read_bytes(),bad)
        self.assertTrue(disable(self.root))

    def test_no_startup_read_then_live_toggle_without_worker_or_network_widening(self):
        key="cast_desk.native_caption_host."
        with patch(key+"platform.system",return_value="Darwin"), \
             patch(key+"platform.machine",return_value="arm64"), \
             patch(key+"caption_pins",wraps=caption_pins) as passive, \
             patch.dict(os.environ,{},clear=True):
            app=App(Studio(self.root,renderer=Mock(),test_voices=False),model="fixture",whisper=self.model)
            self.addCleanup(app.close)
            passive.assert_not_called()
            port=self.enterContext(broker(app))

            def cast(host=None):
                conn=HTTPConnection("127.0.0.1",port,timeout=3)
                try:
                    conn.request("GET","/api/cast",headers={"Host":host} if host else {})
                    response=conn.getresponse()
                    return response.status,json.loads(response.read())
                finally:
                    conn.close()

            status,initial=cast()
            self.assertEqual(status,200)
            self.assertFalse(initial["caption_preview_available"])
            self.assertTrue(self.enable())
            self.assertTrue(cast()[1]["caption_preview_available"])
            self.assertEqual(cast("unauthorized.test")[0],403)
            self.assertFalse(app.live.release_occupancy()["open_sessions"])
            self.assertTrue(disable(self.root))
            self.assertFalse(cast()[1]["caption_preview_available"])

    def test_environment_disables_marker_and_early_revocation_blocks_mic_token(self):
        self.assertTrue(self.enable())
        key="cast_desk.native_caption_host."
        with patch(key+"platform.system",return_value="Darwin"), \
             patch(key+"platform.machine",return_value="arm64"):
            self.assertIsNone(configured_native_caption_host(self.model,synthetic=False,
                              environ={ENABLE:"0"},data_root=self.root))
            self.assertIsNone(configured_native_caption_host(self.model,synthetic=True,
                              environ={},data_root=self.root))
            host=configured_native_caption_host(self.model,synthetic=False,environ={},data_root=self.root)
        worker=WorkerDouble()
        host._factory=Mock(return_value=worker)

        def prepare(stop):
            self.assertTrue(disable(self.root))
            return worker._prepare(stop)

        worker.prepare.side_effect=prepare
        self.assertTrue(host.available)
        with self.assertRaisesRegex(Problem,"Microphone off"):
            host.open()
        self.assertTrue(worker.stopped.is_set())
        self.assertFalse(host.available)
        self.assertTrue(host.shutdown())
