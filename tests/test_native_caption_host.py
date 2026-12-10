"""Local HTTP/worker doubles only: no Apple Silicon worker, voice, or physical microphone."""
import base64
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from pathlib import Path
from threading import Event
from time import monotonic, sleep
import tempfile
import unittest
from unittest.mock import Mock, patch

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.incremental_asr import FRAME_BYTES
from cast_desk.live import LiveBackend, VoiceNotReady
from cast_desk.native_caption_host import (
    CONFIG_PIN, ENABLE, WEIGHTS_PIN, NativeCaptionHost, configured_native_caption_host,
)
from cast_desk.server import App
from cast_desk.studio import Problem, Studio
from scripts.resident_prefix_bench import Result
from test_mcp_permissions import broker


FRAME=b"\x01\x00"*(FRAME_BYTES//2)
DRAFT="Synthetic native provider preview"
FINAL="Independent final from complete fixture input"
PIN={"voice":"separately verified test binding"}


class WorkerDouble:
    def __init__(self):
        self._owned=None
        self._poisoned=False
        self.stopped=Event()
        self.preview=Mock(return_value=Result(DRAFT,1.2))
        self.final=Mock(return_value=Result(FINAL,1.2))
        self.prepare=Mock(side_effect=self._prepare)
        self.close=Mock(side_effect=self._close)

    def _prepare(self, stop):
        if stop.is_set():
            return None
        self._owned=object()
        return 1.2

    def _close(self):
        if not self._poisoned:
            self._owned=None
        self.stopped.set()


class NativeCaptionHostTests(unittest.TestCase):
    def test_defaults_off_synthetic_and_noncanonical_model_stay_off(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        model=root/"whisper"
        model.mkdir()
        (model/"config.json").write_text("{}")
        (model/"weights.npz").write_bytes(b"fixture")
        env={ENABLE:"1",CONFIG_PIN:"a"*64,WEIGHTS_PIN:"b"*64}
        self.assertIsNone(configured_native_caption_host(model,synthetic=True,environ=env))
        with patch("cast_desk.native_caption_host.platform.system",return_value="Linux"):
            self.assertIsNone(configured_native_caption_host(model,synthetic=False,environ=env))
        with patch("cast_desk.native_caption_host.platform.system",return_value="Darwin"), \
             patch("cast_desk.native_caption_host.platform.machine",return_value="arm64"), \
             patch("cast_desk.native_caption_host.NativeCaptionHost") as factory:
            self.assertIsNone(configured_native_caption_host(model,synthetic=False,environ={}))
            self.assertIsNone(configured_native_caption_host(model,synthetic=False,environ={**env,WEIGHTS_PIN:"invalid"}))
            alias=root/"link"
            alias.symlink_to(model,target_is_directory=True)
            self.assertIsNone(configured_native_caption_host(alias,synthetic=False,environ=env))
            self.assertIs(configured_native_caption_host(model,synthetic=False,environ=env),factory.return_value)
            factory.assert_called_once_with(model,"a"*64,"b"*64)

    def test_host_shutdown_signals_exact_startup_and_waits_for_its_cleanup(self):
        worker=WorkerDouble()
        factory=Mock(return_value=worker)
        host=NativeCaptionHost(Path("/fixture"),"a"*64,"b"*64,worker_factory=factory)
        preparing=Event()

        def hold_start(stop):
            worker._owned=object()
            preparing.set()
            self.assertTrue(stop.wait(2))
            return None

        worker.prepare.side_effect=hold_start
        with ThreadPoolExecutor(max_workers=1) as pool:
            startup=pool.submit(host.open)
            self.assertTrue(preparing.wait(2))
            self.assertTrue(host.shutdown())
            self.assertTrue(worker.stopped.is_set())
            with self.assertRaisesRegex(Problem,"Microphone off"):
                startup.result(timeout=2)
        self.assertFalse(host.available)
        factory.assert_called_once()

    def test_failed_reap_quarantines_instead_of_hiding_poison_or_spawning_again(self):
        worker=WorkerDouble()
        factory=Mock(return_value=worker)
        host=NativeCaptionHost(Path("/fixture"),"a"*64,"b"*64,worker_factory=factory)
        lease=host.open()
        worker._poisoned=True
        self.assertFalse(lease.close())
        self.assertFalse(host.available)
        with self.assertRaisesRegex(Problem,"unavailable"):
            host.open()
        self.assertIsNotNone(worker._owned)
        factory.assert_called_once()
        worker.close.assert_called_once()


class NativeCaptionHTTPTests(unittest.TestCase):
    def setUp(self):
        directory=self.enterContext(tempfile.TemporaryDirectory())
        self.app=App(Studio(directory),model="fixture",whisper="/fixture-whisper")
        self.addCleanup(self.app.close)
        self.worker=WorkerDouble()
        self.factory=Mock(return_value=self.worker)
        self.real_asr=Mock(side_effect=AssertionError("Native preview cannot substitute the ordinary decoder"))
        self.reply=Mock(side_effect=lambda *_:iter(["Only explicit review can reach a reply."]))
        self.ports=LiveEnginePorts(self.real_asr,self.reply,Mock())
        self.backend=LiveBackend(self.app.studio,"fixture","/fixture-whisper",engines=self.ports)
        self.host=NativeCaptionHost(Path("/fixture-whisper"),"a"*64,"b"*64,worker_factory=self.factory)
        self.backend.native_caption_host=self.host
        self.backend.preflight=Mock(return_value=PIN)
        self.backend.ollama=Mock(side_effect=lambda path,*_:
            {"models":[{"name":"fixture:latest","digest":"d"*64}]} if path=="/api/tags"
            else {"capabilities":["completion"]})
        self.app.live.backend=self.backend
        self.port=self.enterContext(broker(self.app))

    def http(self, path, value=None, expected=200, *, headers=None):
        conn=HTTPConnection("127.0.0.1",self.port,timeout=4)
        try:
            conn.request("GET" if value is None else "POST",path,
                None if value is None else json.dumps(value),headers={
                    "Content-Type":"application/json","X-Dex-Vox":"desk",**(headers or {}),
                })
            response=conn.getresponse()
            self.assertEqual(response.getheader("Cache-Control"),"no-store")
            obj=json.loads(response.read())
            self.assertEqual(response.status,expected,obj)
            return obj
        finally:
            conn.close()

    def live(self, action, body, expected=200, **kwargs):
        return self.http("/api/live/"+action,body,expected,**kwargs)

    def start(self, **extra):
        return self.live("start",{"speaker":"dexgpt","no_history":True,"caption_preview":True,**extra})["session"]

    def prefix(self, session):
        started=self.live("caption-begin",{"session":session,"turn":0})
        scope={"session":session,"turn":0,"capture":started["capture"]}
        for offset in range(0,75,15):
            self.live("caption-append",{**scope,"offset":offset,"pcm":base64.b64encode(FRAME*15).decode()})
        return scope

    def test_capability_only_prepares_after_authorized_explicit_private_start_and_voice(self):
        self.assertTrue(self.http("/api/cast")["caption_preview_available"])
        self.factory.assert_not_called()
        base={"speaker":"dexgpt","caption_preview":True,"no_history":True}
        self.live("start",base,403,headers={"Origin":"https://example.invalid"})
        self.live("start",{**base,"no_history":False},400)
        self.live("start",{**base,"asr_vocabulary":True},400)
        self.live("start",{**base,"text_only":True},400)
        self.backend.preflight.side_effect=VoiceNotReady("Fixture approved voice missing")
        self.live("start",base,409)
        self.factory.assert_not_called()
        self.backend.preflight.side_effect=None
        session=self.start()
        self.worker.prepare.assert_called_once()
        self.assertTrue(self.app.live.get(session).no_history)
        self.live("start",base,400)
        self.live("start",{"speaker":"dexgpt","text_only":True},400)
        self.factory.assert_called_once()
        self.assertTrue(self.live("close",{"session":session})["closed"])
        self.assertTrue(self.worker.stopped.is_set())

    def test_retired_text_worker_blocks_native_caption_before_worker_open(self):
        entered, release = Event(), Event()

        def delayed_text(_request, _stop):
            entered.set()
            if not release.wait(4):
                raise AssertionError("fixture never released its conversation worker")
            yield "This ended conversation has no reply."

        self.reply.side_effect=delayed_text
        token=self.live("start",{"speaker":"dexgpt","no_history":True,"text_only":True})["session"]
        old=self.app.live.get(token)
        try:
            self.live("text",{"session":token,"text":"Fixture foreground turn."})
            self.assertTrue(entered.wait(2))
            self.live("close",{"session":token})
            denied=self.live("start",{"speaker":"dexgpt","no_history":True,"caption_preview":True},400)
            self.assertIn("previous conversation is still closing",denied["error"])
            self.factory.assert_not_called()
            self.real_asr.assert_not_called()
            self.assertEqual(self.app.live.release_occupancy(),
                             {"open_sessions":1,"model_preparations":0,"pronunciation_rehearsals":0})
        finally:
            release.set()
        old.future.result(timeout=3)
        ready=self.start()
        self.factory.assert_called_once()
        self.assertTrue(self.live("close",{"session":ready})["closed"])

    def test_soft_seal_drops_unpublished_prefix_without_killing_separate_final(self):
        entered,release=Event(),Event()
        seen_stop=[]
        def slow_prefix(pcm,stop):
            self.assertEqual(pcm,FRAME*75)
            seen_stop.append(stop)
            entered.set()
            release.wait(2)
            return Result(DRAFT,1.2)
        self.worker.preview.side_effect=slow_prefix
        self.addCleanup(release.set)
        session=self.start()
        with self.app.studio.connect() as db:
            before=tuple(db.iterdump())
        scope=self.prefix(session)
        self.assertTrue(entered.wait(2))
        full=FRAME*75+b"\x05\x00"*(10*FRAME_BYTES//2)
        admitted=self.live("utterance",{**scope,"pcm":base64.b64encode(full).decode()})
        self.assertFalse(seen_stop[0].is_set(),"A naturally finished prefix may safely drain without revoking the resident")
        self.worker.final.assert_not_called()
        self.live("caption-read",scope,400)
        self.live("confirm-review",{"session":session,"turn":admitted["turn"],"text":"too early"},400)
        release.set()
        deadline=monotonic()+2
        while not self.app.live.get(session).review_ready and monotonic()<deadline:
            sleep(.01)
        polled=self.live("poll",{"session":session,"cursor":0})
        self.assertEqual([event["text"] for event in polled["events"] if event["type"]=="review"],[FINAL])
        self.assertNotIn(DRAFT,str(polled))
        self.assertEqual(self.worker.final.call_args.args[0],full)
        self.real_asr.assert_not_called()
        self.reply.assert_not_called()
        self.live("close",{"session":session})
        with self.app.studio.connect() as db:
            self.assertEqual(tuple(db.iterdump()),before)

    def test_hold_cancels_only_running_preview_and_resume_never_reopens_native_lane(self):
        entered,stopped=Event(),Event()
        def slow(_pcm,stop):
            entered.set()
            limit=monotonic()+2
            while not stop.is_set() and monotonic()<limit:
                sleep(.005)
            if stop.is_set():
                stopped.set()
                self.worker._owned=None
            return None

        self.worker.preview.side_effect=slow
        session=self.start()
        scope=self.prefix(session)
        self.assertTrue(entered.wait(2))
        self.live("hold",{"session":session})
        self.assertTrue(stopped.wait(2))
        self.live("caption-read",scope,400)
        self.live("resume",{"session":session},400)
        self.live("close",{"session":session})
        self.worker.final.assert_not_called()
        self.factory.assert_called_once()

    def test_orphan_expiration_and_exact_voice_recheck_before_mic_admission(self):
        session=self.start()
        active=self.app.live.get(session)
        self.assertTrue(active.expired(active.opened+26))
        active.poll(0,wait_seconds=0)
        self.assertFalse(active.expired(active.opened+26))
        self.live("close",{"session":session})

        self.backend.preflight.side_effect=[PIN,{"voice":"changed"}]
        self.live("start",{"speaker":"dexgpt","caption_preview":True,"no_history":True},409)
        self.assertEqual(self.app.live.release_occupancy()["open_sessions"],0)
        self.assertEqual(self.worker.prepare.call_count,2)
        self.assertEqual(self.worker.close.call_count,2)
