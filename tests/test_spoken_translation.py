"""Local HTTP, exact audition bridge and synthetic ASR/translation; no devices."""
import base64
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch
from uuid import uuid4
import unittest

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.server import App
from cast_desk.shelf import Shelf
from cast_desk.spoken_translation import LocalSpeechInput
from cast_desk.studio import Problem, Studio
from test_mcp_permissions import broker
from test_voice_shelf import DexFixture


class SpeechFixture:
    def __init__(self):
        self.recognize=Mock(side_effect=lambda _pcm,_pin,source,_stop:
                            "The letter is ready." if source=="en" else "La carta está lista.")

    def pin(self, model, source):
        assert model=="/existing-test-model"
        return model,source


class SpokenTranslationTests(unittest.TestCase):
    def setUp(self):
        root=self.enterContext(TemporaryDirectory())
        self.studio=Studio(root,renderer=Mock(side_effect=AssertionError("no stand-in")))
        self.voice=DexFixture()
        self.calls=[]
        def shelf(path,body=None,**options):
            self.calls.append((path,body))
            return self.voice(path,body,**options)
        self.studio.shelf=Shelf(self.studio,31337,request=shelf)
        self.studio.shelf.bind("codec","ready-voice","a"*16,True)
        self.app=App(self.studio,model="fixture",whisper="/existing-test-model")
        self.addCleanup(self.app.close)
        self.fake=SpeechFixture()
        self.app.spoken_translation.recognizer=self.fake
        backend=self.app.live.backend
        real_voice=backend.engines.render_exact
        self.synthesize=Mock(side_effect=real_voice)
        self.translate=Mock(side_effect=self._draft)
        backend.engines=LiveEnginePorts(Mock(side_effect=AssertionError("not the English-only lane")),
                                      self.translate,self.synthesize)
        backend.ollama=Mock(side_effect=lambda path,*_:
            {"models":[{"name":"fixture:latest","digest":"d"*64}]} if path=="/api/tags"
            else {"capabilities":["completion"]})
        self.port=self.enterContext(broker(self.app))

    def _draft(self,payload,stop):
        self.assertFalse(stop.is_set())
        text=json.loads(payload["messages"][1]["content"])["source_text"]
        result={"Reviewed English.":"Español provisional.","Español revisado.":"English draft."}[text]
        yield json.dumps({"translation":result},ensure_ascii=False)

    def post(self,action,payload,status=200,headers=None):
        connection=HTTPConnection("127.0.0.1",self.port,timeout=4)
        try:
            connection.request("POST","/api/spoken-translation/"+action,json.dumps(payload),
                         {"Content-Type":"application/json","X-Dex-Vox":"desk",**(headers or {})})
            response=connection.getresponse()
            self.assertEqual(response.getheader("Cache-Control"),"no-store")
            body=json.loads(response.read())
            self.assertEqual(response.status,status,body)
            return body
        finally:
            connection.close()

    def prepare(self,source="en",*,speaker="codec",**kwargs):
        request={"request_id":str(uuid4()),"speaker":speaker,"source":source,
                 "target":"es" if source=="en" else "en","acknowledged":True}
        response=self.post("prepare",request,**kwargs)
        self.assertEqual(response["voice"],"Ready Voice")
        self.assertEqual(response["capture_lease_ms"],120000)
        return request

    def audio(self,request,**kwargs):
        pcm=b"\x11\x02"*4800
        return self.post("asr",{"request_id":request["request_id"],"pcm":base64.b64encode(pcm).decode()},**kwargs)

    def test_both_directions_require_source_and_target_review_with_exact_voice(self):
        with self.studio.connect() as db:baseline=tuple(db.iterdump())
        for source,reference,edited,draft,spoken in (
            ("en","The letter is ready.","Reviewed English.","Español provisional.","Español aprobado."),
            ("es","La carta está lista.","Español revisado.","English draft.","Approved English."),
        ):
            prepared=self.prepare(source)
            token={"request_id":prepared["request_id"]}
            self.post("render",{**token,"text":spoken},status=400)
            self.assertEqual(self.audio(prepared),{"source":source,"text":reference})
            self.assertEqual(self.fake.recognize.call_args.args[2],source)
            self.post("render",{**token,"text":spoken},status=400)
            result=self.post("translate",{**token,"text":edited})
            self.assertEqual(result,{"source":source,"target":prepared["target"],"text":draft})
            self.assertNotIn(reference,str(self.translate.call_args))
            audio=self.post("render",{**token,"text":spoken})
            self.assertEqual(base64.b64decode(audio["wav"]),self.voice.voice)
            self.assertEqual(audio["target"],prepared["target"])
            body=[b for p,b in self.calls if p=="/api/voice/render"][-1]
            self.assertEqual(body,{"profile_id":"ready-voice","engine":"qwen3-tts-voice-design",
                                   "text":spoken,"save_prompts":False})
            self.post("prepare",prepared,status=400)
        self.assertEqual(self.fake.recognize.call_count,2)
        self.assertEqual(self.synthesize.call_count,2)
        self.studio.renderer.assert_not_called()
        with self.studio.connect() as db:self.assertEqual(tuple(db.iterdump()),baseline)

    def test_missing_approval_wrong_origin_consent_and_replaced_voice_fail_before_synthesis(self):
        request={"request_id":str(uuid4()),"speaker":"dexgpt","source":"en","target":"es","acknowledged":True}
        self.post("prepare",request,status=409)
        self.post("prepare",{**request,"speaker":"codec","acknowledged":False},status=400)
        self.post("prepare",{**request,"speaker":"codec"},status=403,headers={"Origin":"https://external.invalid"})
        self.fake.recognize.assert_not_called()
        prepared=self.prepare()
        self.audio(prepared)
        self.post("translate",{"request_id":prepared["request_id"],"text":"Reviewed English."})
        self.voice.profiles["ready-voice"]["fingerprint"]="b"*16
        self.post("render",{"request_id":prepared["request_id"],"text":"Español aprobado."},status=409)
        self.synthesize.assert_not_called()

    def test_active_spoken_turn_prevents_rollout_between_calls(self):
        def occupancy():
            connection=HTTPConnection("127.0.0.1",self.port,timeout=4)
            try:
                connection.request("POST","/api/release-occupancy","{}",
                    {"Content-Type":"application/json","X-Dex-Vox":"desk"})
                response=connection.getresponse()
                self.assertEqual(response.status,200)
                return json.loads(response.read())["open_sessions"]
            finally:
                connection.close()
        self.assertEqual(occupancy(),0)
        prepared=self.prepare()
        self.assertEqual(occupancy(),1)
        self.audio(prepared)
        self.assertEqual(occupancy(),1)
        self.post("cancel",{"request_id":prepared["request_id"]})
        self.assertEqual(occupancy(),0)

    def test_advertised_recording_window_matches_hard_server_expiry(self):
        with patch("cast_desk.spoken_translation.monotonic", return_value=500) as now:
            prepared=self.prepare()
            now.return_value=620
            response=self.audio(prepared,status=400)
            self.assertIn("stale",response["error"])
            self.fake.recognize.assert_not_called()
            self.translate.assert_not_called()

    def test_cancellation_withholds_late_asr_and_never_continues_to_translation(self):
        entered,release=Event(),Event()
        def blocked(_pcm,_pin,_source,_stop):
            entered.set()
            release.wait(4)
            return "Discard this stale source."
        self.fake.recognize.side_effect=blocked
        prepared=self.prepare()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending=pool.submit(self.audio,prepared,status=400)
            try:
                self.assertTrue(entered.wait(2))
                self.assertTrue(self.post("cancel",{"request_id":prepared["request_id"]})["cancelled"])
                self.post("prepare",{**prepared,"request_id":str(uuid4())},status=400)
            finally:
                release.set()
            failure=pending.result(timeout=3)
        self.assertNotIn("Discard this stale source.",str(failure))
        self.translate.assert_not_called()
        self.synthesize.assert_not_called()
        self.prepare("es")

    def test_native_runner_boundary_uses_pipe_and_explicit_language_without_model(self):
        code=(
            "import json,os,sys;"
            "assert os.environ['HF_HUB_OFFLINE']=='1' and os.environ['TRANSFORMERS_OFFLINE']=='1';"
            "assert sys.argv[1:]==['/fixture-canonical','es'];"
            "assert len(sys.stdin.buffer.read())==9600;"
            "print(json.dumps('Reconocimiento sintético.'))"
        )
        stop=Event()
        with patch("cast_desk.spoken_translation._ASR",code):
            self.assertEqual(LocalSpeechInput().recognize(b"\x01\x02"*4800,("/fixture-canonical",()),"es",stop),
                             "Reconocimiento sintético.")
        stop.set()
        with patch("cast_desk.spoken_translation.subprocess.Popen") as spawn:
            self.assertEqual(LocalSpeechInput().recognize(b"",("/fixture-canonical",()),"es",stop),"")
            spawn.assert_not_called()

    def test_slow_child_receives_complete_pcm_beyond_pipe_capacity(self):
        code=(
            "import json,sys,time;"
            "time.sleep(.3);"
            "raw=sys.stdin.buffer.read();"
            "assert len(raw)==192000 and raw.endswith(b'LAST');"
            "print(json.dumps('Complete synthetic draft.'))"
        )
        pcm=b"x"*191996+b"LAST"
        pin=("/fixture-canonical",())
        with patch("cast_desk.spoken_translation._ASR",code):
            self.assertEqual(LocalSpeechInput().recognize(pcm,pin,"en",Event()),
                             "Complete synthetic draft.")
        stop=Event()
        with patch("cast_desk.spoken_translation._ASR","import time; time.sleep(60)"):
            with ThreadPoolExecutor(max_workers=1) as pool:
                work=pool.submit(LocalSpeechInput().recognize,pcm,pin,"en",stop)
                try:
                    self.assertFalse(work.done())
                    with self.assertRaises(TimeoutError):
                        work.result(timeout=.2)
                finally:
                    stop.set()
                self.assertEqual(work.result(timeout=3),"")

    def test_exact_sharded_whisper_weights_are_verified_and_confined(self):
        from hashlib import sha256
        with TemporaryDirectory() as scratch, patch("cast_desk.spoken_translation.find_spec",return_value=object()):
            hub=Path(scratch).resolve()
            project=hub/"models--local--whisper"
            snapshot=project/"snapshots"/"exact"
            snapshot.mkdir(parents=True)
            conf=project/"blobs"/"cfg"
            conf.parent.mkdir()
            conf.write_text('{"n_vocab":51865}')
            (snapshot/"config.json").symlink_to(conf)
            data=b"a deterministic installed weights fixture"
            digest=sha256(b"a cache object identifier, not the file bytes").hexdigest()
            blob=hub/"blobs"/digest[:2]/digest
            blob.parent.mkdir(parents=True)
            blob.write_bytes(data)
            weights=snapshot/"weights.npz"
            weights.symlink_to(blob)
            local=LocalSpeechInput()
            original=local.pin(snapshot,"es")
            self.assertEqual(original[0],snapshot)
            self.assertEqual(original[1][1][-1],sha256(data).hexdigest())
            blob.write_bytes(b"changed content at the same object address")
            self.assertNotEqual(local.pin(snapshot,"es"),original)
            outside=hub/"other"/digest[:2]/digest
            outside.parent.mkdir(parents=True)
            outside.write_bytes(data)
            weights.unlink()
            weights.symlink_to(outside)
            with self.assertRaises(Problem):
                local.pin(snapshot,"en")

    def test_english_only_model_cannot_be_used_for_spanish_source(self):
        with TemporaryDirectory() as root, patch("cast_desk.spoken_translation.find_spec",return_value=object()):
            path=Path(root).resolve()
            (path/"config.json").write_text('{"n_vocab":51864}')
            (path/"weights.npz").write_bytes(b"fixture")
            local=LocalSpeechInput()
            self.assertEqual(local.pin(path,"en")[0],path)
            with self.assertRaisesRegex(Problem,"Spanish requires"):
                local.pin(path,"es")
            (path/"config.json").write_text('{"n_vocab":51865}')
            self.assertEqual(local.pin(path,"es")[0],path)


if __name__=="__main__":
    unittest.main()
