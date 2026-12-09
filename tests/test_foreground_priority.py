"""Actual studio worker waits for a safe boundary between queued renders."""

from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest import TestCase

from cast_desk.server import App
from cast_desk.studio import Problem, Studio, canonical_wav
from test_live_conversation import Backend


class ForegroundPriority(TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.first = Event()
        self.finish = Event()
        self.rendered = []

        def render(speaker, text):
            self.rendered.append((speaker, text))
            if text == "First fixture line.":
                self.first.set()
                self.finish.wait(4)
            return canonical_wav(b"\x01\x00" * 1200)

        self.studio = Studio(home.name, renderer=render, test_voices=True)
        self.app = App(self.studio)
        self.app.live.backend = Backend()
        self.addCleanup(self.app.close)
        self.addCleanup(self.finish.set)

    def await_status(self, job, expected, timeout=3):
        until=monotonic()+timeout
        while monotonic()<until:
            if self.studio.status(job)["status"]==expected:
                return
            sleep(.025)
        self.assertEqual(self.studio.status(job)["status"],expected)

    def test_existing_render_finishes_but_next_waits_and_cancel_is_preserved(self):
        self.app.start("1","First fixture line.","first-fixture",None)
        self.assertTrue(self.first.wait(2))
        token=self.app.live.start("codec")["session"]
        self.app.start("2","Do not render.","cancel-fixture",None)
        self.app.start("3","Resume when idle.","resume-fixture",None)
        self.finish.set()
        self.await_status("first-fixture","complete")
        # Both pending jobs span a full scheduler tick while the call owns priority.
        sleep(.6)
        self.assertEqual(self.studio.status("cancel-fixture")["status"],"queued")
        self.assertEqual(self.studio.status("resume-fixture")["status"],"queued")
        self.assertIs(self.app.render_status("resume-fixture")["waiting_for_foreground"],True)
        self.assertEqual(len(self.rendered),1)
        self.studio.cancel("cancel-fixture")
        self.app.live.close(token)
        self.await_status("resume-fixture","complete")
        self.assertEqual(self.studio.status("cancel-fixture")["status"],"cancelled")
        self.assertEqual([t for _,t in self.rendered],["First fixture line.","Resume when idle."])

    def test_exclusive_director_turn_mutually_excludes_ordinary_sessions(self):
        ordinary=self.app.live.start("codec")["session"]
        with self.assertRaisesRegex(Problem,"End the current conversation"):
            self.app.live.start("codec",no_history=True,text_only=True,exclusive=True)
        self.app.live.close(ordinary)
        with self.assertRaisesRegex(Problem,"private text only"):
            self.app.live.start("codec",text_only=True,exclusive=True)
        turn=self.app.live.start("codec",text_only=True,no_history=True,exclusive=True)["session"]
        with self.assertRaisesRegex(Problem,"Director turn"):
            self.app.live.start("codec")
        self.app.live.close(turn)
        ordinary=self.app.live.start("codec")["session"]
        self.app.live.close(ordinary)
