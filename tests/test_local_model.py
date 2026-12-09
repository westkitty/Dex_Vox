"""Privacy boundary fixtures; never contact a remote model or real host."""

from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend, LiveDesk
from cast_desk.local_model import local_catalog
from cast_desk.server import App
from cast_desk.studio import Problem, Studio


LOCAL={"name":"known:latest","digest":"1"*64}
REMOTE={"name":"upstream-alias:latest","digest":"2"*64,"remote_host":"fixture-only"}
CLOUD={"name":"promoted:cloud","digest":"3"*64}

class LocalModels(TestCase):
    def setUp(self):
        self.rows=[LOCAL.copy(),REMOTE,CLOUD,{"name":"unknown:latest"}]
        self.remote_show=False
        self.chat=Mock(return_value=iter(("Local fixture.",)))
        self.backend=LiveBackend(Mock(),"known","/fixture",engines=LiveEnginePorts(Mock(),self.chat,Mock()))
        self.backend.preflight=Mock(return_value=None)
        self.backend.ollama=Mock(side_effect=self.api)
        self.desk=LiveDesk(self.backend,synthetic=True)
        self.addCleanup(self.desk.shutdown)

    def api(self,path,data=None,timeout=4):
        if path=="/api/tags":
            return {"models":self.rows}
        if path=="/api/show":
            self.assertEqual(data,{"model":"known:latest"})
            return {"capabilities":["completion"],**({"remote_model":"fixture-only"} if self.remote_show else {})}
        self.fail("Unexpected model operation: "+path)

    def test_catalog_rejects_duplicate_remote_markers_or_unverified_local_ids(self):
        self.assertEqual(local_catalog({"models":[*self.rows,{"name":"dup","digest":"4"*64},
                                                 {"name":"dup","digest":"5"*64,"remote_model":"fixture"},
                                                 {"name":"hidden","digest":"6"*64,"details":{"remote_model":"fixture"}}]}),
                         {"known:latest":"1"*64})
        for preset in ("standard","quick","extended"):
            for name in ("upstream-alias","promoted:cloud","unknown"):
                self.backend.ollama.reset_mock()
                for text_only in (True,False):
                    with self.assertRaisesRegex(Problem,"verified local model"):
                        self.desk.start("codec",model=name,text_only=text_only,inference_preset=preset)
                with self.assertRaisesRegex(Problem,"verified local model"):
                    self.desk.prepare_model(name,inference_preset=preset)
                self.assertTrue(all(c.args[0]=="/api/tags" for c in self.backend.ollama.call_args_list))
        self.assertEqual(self.desk.release_occupancy()["open_sessions"],0)
        self.chat.assert_not_called()

    def test_standard_does_not_bypass_remote_details(self):
        self.remote_show=True
        with self.assertRaisesRegex(Problem,"must run locally"):
            self.desk.start("codec",text_only=True)
        with self.assertRaisesRegex(Problem,"must run locally"):
            self.desk.prepare_model()
        self.chat.assert_not_called()

    def test_tag_replacement_during_session_never_receives_prompt(self):
        start=self.desk.start("codec",text_only=True)
        s=self.desk.get(start["session"])
        self.rows[0]["digest"]="7"*64
        s.submit_text("Synthetic text must not leave this session.")
        s.future.result(2)
        events=s.poll(0,.01)["events"]
        self.assertTrue(any(e["type"]=="error" and "model changed" in e["detail"] for e in events))
        self.chat.assert_not_called()

    def test_legacy_typed_speech_rejects_a_remote_configured_model(self):
        with TemporaryDirectory() as root:
            studio=Studio(root)
            app=App(studio,model="upstream-alias")
            try:
                app.live.backend.ollama=Mock(side_effect=self.api)
                studio.turn=Mock(side_effect=AssertionError("Legacy speech must not send a prompt."))
                self.assertIsNone(app.routes("/api/live/models",{})["default"])
                with self.assertRaisesRegex(Problem,"verified local model"):
                    app.routes("/api/talk",{"speaker":"codec","session":"fixture","text":"Synthetic fixture"})
                studio.turn.assert_not_called()
            finally:
                app.close()
