"""Actual studio worker waits for a safe boundary between queued renders."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from tempfile import TemporaryDirectory
from threading import Event, current_thread
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from cast_desk.server import App
from cast_desk.studio import Problem, Studio, canonical_wav
from test_live_conversation import Backend
from test_mcp_permissions import broker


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

    def api(self, path, payload=None, *, status=200):
        conn=HTTPConnection("127.0.0.1",self.port,timeout=5)
        try:
            conn.request("GET" if payload is None else "POST","/api/"+path,
                         json.dumps(payload) if payload is not None else None,
                         {"Content-Type":"application/json","X-Dex-Vox":"desk"})
            result=conn.getresponse()
            body=json.loads(result.read())
            self.assertEqual(result.status,status,body)
            return body
        finally:
            conn.close()

    def queue(self, job, line, text):
        return self.api("start",{"line_id":line,"text":text,"render_id":job})

    def wait_http_status(self, job, status):
        end=monotonic()+3
        while monotonic()<end:
            row=self.api("status/"+job)
            if row["status"]==status:return row
            sleep(.02)
        self.assertEqual(self.api("status/"+job)["status"],status)

    def exercise_close_boundary(self, *, close_ok):
        self.port=self.enterContext(broker(self.app))
        self.queue("first-http","1","First fixture line.")
        self.assertTrue(self.first.wait(2),"existing render must already be running")
        token=self.api("live/start",{"speaker":"codec"})["session"]
        self.queue("cancel-http","2","Never render this canceled fixture.")
        self.queue("after-http","3","Render only once the close returns.")
        closing, release, worker_checked=Event(),Event(),Event()
        observed=[]
        session=self.app.live.get(token)
        original_close=session.close
        foreground=self.app.foreground_busy

        def held_close():
            closing.set()
            if not release.wait(4):
                raise AssertionError("fixture never released foreground cleanup")
            original_close()
            if close_ok is None:
                raise Problem("Fixture synchronous cleanup raised.")
            return close_ok

        def observe_admission():
            occupied=foreground()
            if current_thread() is self.app.worker_thread and closing.is_set() and not release.is_set():
                observed.append(occupied)
                worker_checked.set()
            return occupied

        with patch.object(session,"close",side_effect=held_close), patch.object(self.app,"foreground_busy",side_effect=observe_admission):
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending=pool.submit(self.api,"live/close",{"session":token},status=200 if close_ok else 400)
                try:
                    self.assertTrue(closing.wait(2),"the real HTTP close must enter synchronous cleanup")
                    self.finish.set()
                    self.wait_http_status("first-http","complete")
                    self.assertTrue(worker_checked.wait(2),"the worker must actually revisit the queue during close")
                    self.assertTrue(all(observed),"the render worker admitted work before foreground cleanup drained")
                    for job in ("after-http","cancel-http"):
                        row=self.api("status/"+job)
                        self.assertEqual(row["status"],"queued")
                        self.assertIs(row["waiting_for_foreground"],True)
                    self.assertIn("session ended",self.api("live/diagnostics",{"session":token},status=400)["error"])
                    self.assertIs(self.api("live/close",{"session":token})["closed"],True)
                    with self.assertRaisesRegex(Problem, "previous voice activity"):
                        with self.app.live.pronunciation_slot():
                            pass
                    with self.assertRaisesRegex(Problem, "previous conversation is still closing"):
                        self.app.live.start("codec", text_only=True, no_history=True, exclusive=True)
                    occupancy=self.api("release-occupancy",{})
                    self.assertEqual(occupancy,{"open_sessions":1,"model_preparations":0,"pronunciation_rehearsals":0})
                    self.assertEqual(self.api("cancel",{"render_id":"cancel-http"})["status"],"cancelled")
                    self.assertEqual([text for _,text in self.rendered],["First fixture line."])
                finally:
                    self.finish.set()
                    release.set()
                response=pending.result(timeout=4)
        if close_ok:
            self.assertIs(response["closed"],True)
        else:
            self.assertIn("Fixture synchronous cleanup raised" if close_ok is None else "could not be verified closed",
                          response["error"])
        self.assertEqual(self.api("release-occupancy",{})["open_sessions"],0)
        self.wait_http_status("after-http","complete")
        self.assertEqual(self.api("status/cancel-http")["status"],"cancelled")
        self.assertEqual([text for _,text in self.rendered],["First fixture line.","Render only once the close returns."])
        self.assertFalse(self.app.live.backend.seen.is_set())
        self.assertEqual(self.app.live.backend.inputs,[])

    def test_http_worker_defers_while_the_foreground_session_closes(self):
        self.exercise_close_boundary(close_ok=True)

    def test_http_worker_resumes_after_close_error_without_reviving_canceled_work(self):
        self.exercise_close_boundary(close_ok=False)

    def test_http_worker_resumes_if_synchronous_close_raises(self):
        self.exercise_close_boundary(close_ok=None)

    def exercise_async_close(self, *, expire=False, supersede=False):
        self.port=self.enterContext(broker(self.app))
        self.queue("first-async","1","First fixture line.")
        self.assertTrue(self.first.wait(2),"Studio is already rendering its previous turn")
        entered,release,worker_checked=Event(),Event(),Event()
        old_signal,observed,model_inputs=[],[],[]
        foreground=self.app.foreground_busy

        def delayed_text(messages,stop):
            model_inputs.append(messages[-1]["content"])
            old_signal.append(stop)
            entered.set()
            if not release.wait(4):
                raise AssertionError("fixture never released its asynchronous conversation worker")
            yield "This stopped fixture must not be delivered."

        def observe_admission():
            occupied=foreground()
            if current_thread() is self.app.worker_thread and entered.is_set() and not release.is_set():
                observed.append(occupied)
                worker_checked.set()
            return occupied

        with patch.object(self.app.live.backend,"generate",side_effect=delayed_text), \
                patch.object(self.app,"foreground_busy",side_effect=observe_admission):
            try:
                token=self.api("live/start",{"speaker":"codec","text_only":True,"no_history":True})["session"]
                self.api("live/text",{"session":token,"text":"Blocked conversation fixture."})
                self.assertTrue(entered.wait(2),"server started actual asynchronous text work")
                session=self.app.live.get(token)
                running=session.future
                if supersede:
                    # Solely advance the fixture's next-input throttle without a sleep.
                    with session.cv:session.last_turn_mono-=1
                    self.api("live/text",{"session":token,"text":"Queued replacement must never run."})
                    self.assertIsNot(session.future,running)
                    self.assertFalse(session.future.done())
                self.queue("cancel-async","2","Never revive this canceled render.")
                self.queue("after-async","3","Only render after the old text worker stops.")
                if expire:
                    # This request, not the Studio reaper (already blocked by the
                    # first render), takes the actual expired-token cleanup path.
                    with session.cv:session.last_use=monotonic()-181
                    self.assertIn("session ended",self.api("live/diagnostics",{"session":token},status=400)["error"])
                else:
                    self.assertIs(self.api("live/close",{"session":token})["closed"],True)
                self.assertTrue(old_signal[0].is_set(),"closing signals cooperative cancellation")
                self.assertFalse(running.done(),"the HTTP close does not wait for model cleanup")
                if supersede:self.assertTrue(session.future.cancelled())
                self.finish.set()
                self.wait_http_status("first-async","complete")
                self.assertTrue(worker_checked.wait(2),"the actual render scheduler revisited the queue")
                self.assertTrue(all(observed),"queued Studio work was admitted while closed inference was still running")
                self.assertEqual(self.api("release-occupancy",{}),
                                 {"open_sessions":1,"model_preparations":0,"pronunciation_rehearsals":0})
                for job in ("after-async","cancel-async"):
                    row=self.api("status/"+job)
                    self.assertEqual(row["status"],"queued")
                    self.assertIs(row["waiting_for_foreground"],True)
                self.assertIn("session ended",self.api("live/diagnostics",{"session":token},status=400)["error"])
                self.assertIs(self.api("live/close",{"session":token})["closed"],True)
                self.assertEqual(self.api("release-occupancy",{})["open_sessions"],1)
                self.assertEqual(self.api("cancel",{"render_id":"cancel-async"})["status"],"cancelled")
                self.assertEqual([text for _,text in self.rendered],["First fixture line."])
            finally:
                self.finish.set()
                release.set()
            running.result(timeout=3)
        self.wait_http_status("after-async","complete")
        self.assertEqual(self.api("release-occupancy",{})["open_sessions"],0)
        self.assertEqual(self.api("status/cancel-async")["status"],"cancelled")
        self.assertEqual(model_inputs,["Blocked conversation fixture."])
        self.assertFalse(session.heard)
        self.assertIsNone(session.pending)
        self.assertFalse(self.app.live.backend.seen.is_set(),"no inference path renders conversation audio")
        self.assertEqual([text for _,text in self.rendered],
                         ["First fixture line.","Only render after the old text worker stops."])
        # The close and its retired worker leave no sticky capacity blocker.
        later=self.api("live/start",{"speaker":"codec","text_only":True,"no_history":True})["session"]
        self.assertIs(self.api("live/close",{"session":later})["closed"],True)
        self.assertEqual(self.api("release-occupancy",{})["open_sessions"],0)

    def test_http_ended_text_worker_still_defers_render_with_canceled_replacement(self):
        self.exercise_async_close(supersede=True)

    def test_http_expired_text_worker_still_defers_render_until_drained(self):
        self.exercise_async_close(expire=True)

    def test_rehearsal_and_wording_wait_for_a_closed_text_worker(self):
        entered, release = Event(), Event()

        def delayed_text(messages, stop):
            entered.set()
            if not release.wait(4):
                raise AssertionError("fixture never released its conversation worker")
            yield "This ended turn must not be delivered."

        with patch.object(self.app.live.backend, "generate", side_effect=delayed_text):
            started = self.app.live.start("codec", text_only=True, no_history=True)
            session = self.app.live.get(started["session"])
            session.submit_text("Foreground fixture.")
            try:
                self.assertTrue(entered.wait(2))
                self.app.live.close(started["session"])
                self.assertFalse(session.future.done())
                for kind in ("pronunciation", "script check", "spoken roundtable"):
                    with self.subTest(kind=kind):
                        with self.assertRaisesRegex(Problem, "previous voice activity"):
                            with self.app.live.pronunciation_slot(kind):
                                pass
            finally:
                release.set()
            session.future.result(timeout=3)
        for kind in ("pronunciation", "script check", "spoken roundtable"):
            with self.app.live.pronunciation_slot(kind):
                self.assertEqual(self.app.live.release_occupancy()["pronunciation_rehearsals"], 1)
        self.assertEqual(self.app.live.release_occupancy(),
                         {"open_sessions": 0, "model_preparations": 0, "pronunciation_rehearsals": 0})

    def test_director_waits_for_the_old_conversation_worker_after_close(self):
        entered, release = Event(), Event()

        def delayed_text(messages, stop):
            entered.set()
            if not release.wait(4):
                raise AssertionError("fixture never released its conversation worker")
            yield "Ignore this retired turn."

        with patch.object(self.app.live.backend, "generate", side_effect=delayed_text):
            started = self.app.live.start("codec", text_only=True, no_history=True)
            old = self.app.live.get(started["session"])
            old.submit_text("Foreground fixture.")
            try:
                self.assertTrue(entered.wait(2))
                self.app.live.close(started["session"])
                self.assertFalse(old.future.done())
                with self.assertRaisesRegex(Problem, "previous conversation is still closing"):
                    self.app.live.start("codec", text_only=True, no_history=True, exclusive=True)
                self.assertEqual(len(self.app.live.sessions), 0)
            finally:
                release.set()
            old.future.result(timeout=3)
        new = self.app.live.start("codec", text_only=True, no_history=True, exclusive=True)
        self.assertTrue(self.app.live.close(new["session"])["closed"])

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
