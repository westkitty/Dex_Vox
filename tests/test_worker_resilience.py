"""The only background render/reap worker must survive unexpected failures.

A non-Problem exception (for example a transient sqlite3 error) used to
escape App.worker and silently kill the thread, which permanently stalled
renders and session expiry. The worker must log the failure and keep serving.
"""
import logging
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from cast_desk.server import App
from cast_desk.studio import Studio, canonical_wav


def tone(speaker, text):
    return canonical_wav(b"\x11\x01" * (1100 + len(text) * 8))


class WorkerResilienceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.studio = Studio(self.tmp.name, renderer=tone, test_voices=True)
        self.app = App(self.studio)
        self.addCleanup(self.app.close)
        self.addCleanup(self.tmp.cleanup)

    def wait_for(self, predicate, timeout=8.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.05)
        return False

    def test_worker_logs_and_continues_after_unexpected_database_error(self):
        armed = threading.Event()
        failed = threading.Event()
        original_pending = self.studio.pending

        def flaky_pending():
            if armed.is_set() and not failed.is_set():
                failed.set()
                raise sqlite3.OperationalError("simulated database failure")
            return original_pending()

        with patch.object(self.studio, "pending", flaky_pending):
            self.app.start("1", "The first page has been preserved.", "job-resilient", None)
            with self.assertLogs("cast_desk.server", level="ERROR") as captured:
                armed.set()
                self.app.wake.set()
                self.assertTrue(
                    self.wait_for(lambda: self.studio.status("job-resilient").get("status") == "complete"),
                    "worker never finished the render: %r" % (self.studio.status("job-resilient"),))
            self.assertTrue(failed.is_set(), "fixture never triggered the injected failure")
            formatter = logging.Formatter()
            logged = "\n".join(formatter.format(record) for record in captured.records)
            self.assertIn("Background Desk worker step failed", logged)
            self.assertIn("simulated database failure", logged)
            self.assertTrue(self.app.worker_thread.is_alive(), "worker thread died")
        self.assertEqual(self.studio.status("job-resilient")["status"], "complete")

    def test_worker_still_reports_render_failures_without_dying(self):
        self.studio.renderer = lambda *_: (_ for _ in ()).throw(RuntimeError("fixture renderer broke"))
        self.app.start("1", "This render must fail cleanly.", "job-fail", None)
        self.assertTrue(
            self.wait_for(lambda: self.studio.status("job-fail").get("status") == "failed"),
            "render failure was never recorded")
        self.assertTrue(self.app.worker_thread.is_alive(), "worker thread died on a render error")
        # The loop keeps serving afterwards: a second render still completes.
        self.studio.renderer = tone
        self.app.start("2", "The following page was preserved.", "job-after", None)
        self.assertTrue(
            self.wait_for(lambda: self.studio.status("job-after").get("status") == "complete"),
            "worker did not continue serving after a render error")
