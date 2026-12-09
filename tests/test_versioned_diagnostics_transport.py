"""Real local HTTP and Dock shell paths with fixture-only data and boundaries."""
import base64
from contextlib import contextmanager
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import Mock, patch

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.runtime import DIAGNOSTICS_SCHEMA, PROTOCOL
from cast_desk.server import App
from cast_desk.studio import Studio, canonical_wav
import test_dock_launcher
from test_mcp_permissions import broker


_START=b"<!doctype html><title>Fixture release A</title>"
_REPLACED=b"<!doctype html><title>Fixture release B</title>"
_INPUT="Only the fixture recognized this private phrase."
_REPLY="The model's synthetic response is private."
_SECRET="The fixture connector token must stay private."
_PCM=b"\x21\x14"*8000
_WAV=canonical_wav(b"\x5a\xf0"*1600)


class VersionedDiagnosticsTransport(unittest.TestCase):
    def setUp(self):
        self.temp=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo=self.temp/"source"
        self.cast_dir=self.repo/"cast_desk"
        self.cast_dir.mkdir(parents=True)
        self.page=self.cast_dir/"index.html"
        self.page.write_bytes(_START)
        self.git("init","-q")
        self.git("add","cast_desk/index.html")
        self.git("-c","user.name=Fixture","-c","user.email=fixture@example.invalid",
                 "-c","core.hooksPath=/dev/null","commit","-qm","Pin fixture runtime")
        self.release=self.git("rev-parse","HEAD").strip()

    def git(self,*args):
        env={k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL="/dev/null")
        return subprocess.check_output(["git","-C",str(self.repo),*args],env=env,text=True)

    @contextmanager
    def fixture(self, *, synthetic=False, cast_dir=None):
        with patch("cast_desk.server.HERE",cast_dir or self.cast_dir):
            studio=Studio(self.temp/"data",test_voices=synthetic,renderer=Mock(return_value=_WAV))
            app=App(studio,key=_SECRET,model="fixture" if synthetic else None,whisper="/fixture" if synthetic else None)
            try:
                if synthetic:
                    app.live.backend.engines=LiveEnginePorts(
                        Mock(return_value=_INPUT),
                        Mock(side_effect=lambda *_:iter([_REPLY])),
                        Mock(),
                    )
                    app.live.backend.ollama=Mock(side_effect=lambda path,*_:
                        {"models":[{"name":"fixture:latest","digest":"a"*64}]} if path in ("/api/tags","/api/ps")
                        else {"capabilities":["completion"],"private_model_payload":_SECRET})
                with broker(app) as port:
                    yield app,port
            finally:
                app.close()

    def http(self,port,path,data=None,*,expected=200,headers=None,raw=False):
        conn=HTTPConnection("127.0.0.1",port,timeout=3)
        try:
            conn.request("GET" if data is None else "POST",path,None if data is None else json.dumps(data),
                         {"Content-Type":"application/json","X-Dex-Vox":"desk",**(headers or {})})
            reply=conn.getresponse()
            self.assertEqual(reply.getheader("Cache-Control"),"no-store")
            body=reply.read()
            self.assertEqual(reply.status,expected,body)
            return body if raw else json.loads(body)
        finally:
            conn.close()

    def launcher(self):
        lane=test_dock_launcher.DockLauncherTests(methodName="runTest")
        self.addCleanup(lane.doCleanups)
        lane.setUp()
        return lane

    def test_real_clean_build_schema_reaches_cli_and_stale_wrapper_refuses(self):
        lane=self.launcher()
        with self.fixture() as (_,port):
            identity=self.http(port,"/api/health")
            self.assertEqual(identity,{"app":"Dex Vox","protocol":PROTOCOL,"build":self.release,
                                       "diagnostics_schema":DIAGNOSTICS_SCHEMA,"synthetic":False})
            self.assertEqual(self.http(port,"/api/readiness")["identity"],identity)
            with patch("cast_desk.runtime.subprocess.run",side_effect=AssertionError("health must not spawn Git")):
                self.assertEqual(self.http(port,"/api/health"),identity)
                self.assertEqual(self.http(port,"/api/readiness")["identity"],identity)
            lane.write_resource("port",port)
            lane.write_resource("server-build",self.release)
            run,events=lane.launch_once("--check")
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertIn(f"Verified Dex Vox {self.release}",run.stdout)
            self.assertEqual(events,[])
            lane.write_resource("server-build","f"*40 if self.release!="f"*40 else "a"*40)
            lane.write_resource("ssh-host","fixture.invalid")
            lane.assert_rejected(("--check",),2,"builds don’t match")

    def test_non_checkout_copy_cannot_claim_the_outer_checkout_build(self):
        copied=self.repo/"detached"/"cast_desk"
        copied.mkdir(parents=True)
        (copied/"index.html").write_bytes(_REPLACED)
        with self.fixture(cast_dir=copied) as (_,port):
            self.assertEqual(self.http(port,"/",raw=True),_REPLACED,"unverified copy still serves locally")
            self.assertIsNone(self.http(port,"/api/health")["build"])

    def test_dirty_runtime_bytes_cannot_claim_the_commit_even_when_git_status_hides_them(self):
        self.git("update-index","--assume-unchanged","cast_desk/index.html")
        self.page.write_bytes(_REPLACED)
        self.assertEqual(self.git("status","--porcelain","--","cast_desk"),"")
        with self.fixture() as (_,port):
            self.assertEqual(self.http(port,"/",raw=True),_REPLACED)
            self.assertIsNone(self.http(port,"/api/health")["build"])

    def test_mutation_of_currently_served_source_invalidates_running_release_without_restart(self):
        lane=self.launcher()
        lane.write_resource("server-build",self.release)
        with self.fixture() as (_,port):
            lane.write_resource("port",port)
            self.assertEqual(self.http(port,"/api/health")["build"],self.release)
            # A private note outside running app source does not change the release.
            (self.repo/"local-note").write_text("Synthetic note.")
            self.assertEqual(self.http(port,"/api/health")["build"],self.release)
            self.page.write_bytes(_REPLACED)
            self.assertEqual(self.http(port,"/",raw=True),_REPLACED)
            lane.assert_rejected(("--check",),2,"builds don’t match")
            self.assertIsNone(self.http(port,"/api/health")["build"])
            self.page.write_bytes(_START)
            self.assertIsNone(self.http(port,"/api/readiness")["identity"]["build"],"only a restart can confirm a fresh source load")

    def test_active_voice_diagnostics_report_only_versioned_timing_after_real_transport(self):
        with self.fixture(synthetic=True) as (app,port):
            identity=self.http(port,"/api/health")
            self.assertTrue(identity["synthetic"])
            self.http(port,"/api/health",headers={"Host":"remote.invalid"},expected=403)
            session=self.http(port,"/api/live/start",{"speaker":"dexgpt","no_history":True})["session"]
            scope={"session":session}
            turn=self.http(port,"/api/live/utterance",{**scope,"pcm":base64.b64encode(_PCM).decode()})["turn"]
            seen=[]
            cursor=0
            end=monotonic()+3
            while monotonic()<end and not any(e["type"]=="drained" for e in seen):
                current=self.http(port,"/api/live/poll",{**scope,"cursor":cursor})
                seen.extend(current["events"])
                cursor=current["cursor"]
            sound=next(e for e in seen if e["type"]=="audio")
            self.assertEqual(base64.b64decode(sound["wav"]),_WAV)
            app.live.backend.engines.recognize.assert_called_once_with(_PCM,"/fixture")
            self.assertIn(_INPUT,str(app.live.backend.engines.stream.call_args))
            samples=next(e for e in seen if e["type"]=="drained")["samples"]
            self.assertTrue(self.http(port,"/api/live/heard",{**scope,"turn":turn,"samples":samples,
                                  "ms":52,"stages":{"browser_first_decode_ms":4}})["heard"])
            self.http(port,"/api/live/diagnostics",scope,headers={"Origin":"https://remote.invalid"},expected=403)
            self.http(port,"/api/live/diagnostics",scope,headers={"X-Dex-Vox":"other"},expected=403)
            self.http(port,"/api/live/diagnostics",{"session":"not-this-session"},expected=400)
            self.http(port,"/api/live/diagnostics",expected=404)
            result=self.http(port,"/api/live/diagnostics",scope)
            self.assertEqual(result["runtime"],identity)
            self.assertEqual(set(result),{"runtime","loaded","model","warm_requested","active","session_mode",
                                          "inference_preset","inference_options","turn_count","timings"})
            self.assertTrue(result["loaded"])
            self.assertEqual(result["turn_count"],1)
            measure=result["timings"][0]
            self.assertEqual(measure["mic_to_ear_ms"],52)
            self.assertEqual(measure["browser_first_decode_ms"],4)
            self.assertLessEqual(set(measure),{"turn","utterance","outcome","elapsed_ms","worker_wait_ms",
                "asr_ms","first_model_delta_ms","first_buffer_ms","first_synthesis_ms",
                "mic_to_ear_ms","browser_first_decode_ms"})
            for text in (_INPUT,_REPLY,_SECRET,session,str(self.temp),base64.b64encode(_PCM).decode(),
                         base64.b64encode(_WAV).decode(),"private_model_payload"):
                self.assertNotIn(text,json.dumps(result))
            self.http(port,"/api/live/close",scope)
            self.http(port,"/api/live/diagnostics",scope,expected=400)


if __name__=="__main__":
    unittest.main()
