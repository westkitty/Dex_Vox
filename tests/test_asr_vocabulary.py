"""Vocabulary routing and review-only acceptance without a host microphone."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from cast_desk.asr_vocabulary import spelling_hints
from cast_desk.engine_ports import LiveEnginePorts, _recognize_mlx
from cast_desk.live import LiveBackend, LiveDesk
from cast_desk.studio import Problem, canonical_wav

PCM = b"\x0b\x00" * 6400

class VocabularyTest(TestCase):
    def setUp(self):
        self.profiles = Mock()
        self.profiles.live_settings.return_value = ({
            "prompt": "Do not send these instructions to recognition.",
            "pronunciation": [{"text": "Cwm Idwal", "spoken": "Koom Id-wal"}],
        }, "Also never send this recap.")
        self.plain = Mock(return_value="Come Idle")
        self.hinted = Mock(return_value="Cwm Idwal")
        self.stream = Mock(side_effect=lambda _payload,_stop:iter(["A synthetic reply."]))
        self.render = Mock(return_value=canonical_wav(b"\x10\x00" * 1600))
        studio=Mock()
        studio.voice_binding.return_value={"profile":"fixture", "fingerprint":"exact", "engine":"fixture"}
        studio.shelf.validate_binding.return_value={"name":"Approved fixture", "approval":"approved"}
        self.backend=LiveBackend(studio,"local",Path("/fixture"),
                                 engines=LiveEnginePorts(self.plain,self.stream,self.render,self.hinted))
        self.backend.ollama=Mock(side_effect=lambda path,*_: {"models":[{"name":"local:latest","digest":"1"*64}]} if path=="/api/tags" else {"capabilities":["completion"]})
        self.desk=LiveDesk(self.backend,self.profiles,synthetic=True)
        self.addCleanup(self.desk.shutdown)

    def test_strict_bounded_private_written_forms(self):
        names=[{"text":x,"spoken":"unused"} for x in ("Cwm Idwal","CWM IDWAL","Saoirse","Don’t.","set: roles",
                                                    "Tir na nÓg", "an\nother", "too  many", "L"*41)]
        self.assertEqual(spelling_hints(names),("Cwm Idwal","Saoirse","Tir na nÓg"))
        n=spelling_hints([{"text":"N"+"a"*35+chr(65+i)} for i in range(12)])
        self.assertLessEqual(len(", ".join(n)),160)
        self.assertLessEqual(len(n),8)

    def test_exact_spelling_only_when_opted_in_and_forces_approval_even_on_direct_request(self):
        start=self.desk.start("codec",asr_vocabulary=True,no_history=True)
        self.assertTrue(start["asr_vocabulary"])
        session=self.desk.get(start["session"])
        turn=session.submit(PCM,review=False)["turn"]
        session.future.result(2)
        self.hinted.assert_called_once_with(PCM,Path("/fixture"),("Cwm Idwal",))
        self.plain.assert_not_called()
        self.stream.assert_not_called()
        self.render.assert_not_called()
        self.assertTrue(any(e.get("text")=="Cwm Idwal" for e in session.poll(0,.02)["events"] if e["type"]=="review"))
        session.confirm_review(turn,"Cwm Idwal?")
        session.future.result(2)
        payload,_stop=self.stream.call_args.args
        self.assertEqual(payload["messages"][-1],{"role":"user","content":"Cwm Idwal?"})
        self.assertNotIn("spelling",session.diagnostics())
        self.assertFalse(session.heard)

    def test_default_unchanged_and_text_only_ignores_opt_in(self):
        start=self.desk.start("codec")
        self.assertFalse(start["asr_vocabulary"])
        session=self.desk.get(start["session"])
        session.submit(PCM,review=True)
        session.future.result(2)
        self.plain.assert_called_once_with(PCM,Path("/fixture"))
        self.hinted.assert_not_called()
        self.assertFalse(self.desk.start("codec",text_only=True,asr_vocabulary=True)["asr_vocabulary"])

    def test_reject_invalid_or_missing_compatibility_before_session(self):
        with self.assertRaisesRegex(Problem,"Choose whether"):
            self.desk.start("codec",asr_vocabulary="yes")
        self.backend.engines=LiveEnginePorts(self.plain,self.stream,self.render)
        with self.assertRaisesRegex(Problem,"does not support"):
            self.desk.start("codec",asr_vocabulary=True)
        self.backend.engines=LiveEnginePorts(self.plain,self.stream,self.render,self.hinted)
        self.profiles.live_settings.return_value=({}, "")
        with self.assertRaisesRegex(Problem,"Pronunciations"):
            self.desk.start("codec",asr_vocabulary=True)
        self.assertEqual(self.desk.release_occupancy()["open_sessions"],0)
        self.hinted.assert_not_called()

    def test_default_mlx_invocation_only_adds_hint_when_requested(self):
        import numpy  # noqa: F401  — Load before replacing the fixture-only MLX entry.
        module=Mock()
        module.transcribe.return_value={"text":" synthetic output "}
        with patch.dict("sys.modules",{"mlx_whisper":module}):
            self.assertEqual(_recognize_mlx(PCM,"/fixture"),"synthetic output")
            self.assertNotIn("initial_prompt",module.transcribe.call_args.kwargs)
            _recognize_mlx(PCM,"/fixture",("Cwm Idwal","Saoirse"))
            self.assertEqual(module.transcribe.call_args.kwargs["initial_prompt"],"Cwm Idwal, Saoirse")
            self.assertEqual(module.transcribe.call_args.kwargs["language"],"en")
            self.assertFalse(module.transcribe.call_args.kwargs["condition_on_previous_text"])
