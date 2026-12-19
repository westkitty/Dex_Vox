"""A failed post-synthesis write must neither strand a slot nor publish an orphan take."""
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from cast_desk.server import App
from cast_desk.studio import Studio, canonical_wav


def tone(*_):
    return canonical_wav(b"\x12\x02" * 1200)


class RenderFinalizationTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.studio = Studio(work.name, renderer=tone, test_voices=True)
        self.app = App(self.studio)
        self.addCleanup(self.app.close)

    def await_status(self, job_id, expected):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            row = self.studio.status(job_id)
            if row.get("status") == expected:
                return row
            time.sleep(.01)
        self.fail(f"{job_id}: expected {expected}, got {self.studio.status(job_id)}")

    def prepare_line(self):
        return self.studio.import_take("1", "Keep this known take.", tone())

    def test_worker_finalization_rollback_closes_slot_and_keeps_prior_take(self):
        known = self.prepare_line()
        save = self.studio._store
        crossed = threading.Event()

        def lose_storage_ack(c, line, tid, *data):
            result = save(c, line, tid, *data)
            if tid == "failed-finalization":
                crossed.set()
                raise sqlite3.OperationalError("fixture: after INSERT and active update")
            return result

        with patch.object(self.studio, "_store", lose_storage_ack):
            self.app.start("1", "Never publish this take.", "failed-finalization", known)
            self.assertTrue(crossed.wait(2))
            row = self.await_status("failed-finalization", "failed")
            self.assertIn("previous take preserved", row["error"])
            self.assertNotIn("take", row)
            again = self.app.start("1", "Publish the following take.", "following", known)
            self.assertEqual(again["status"], "queued")
            self.assertEqual(self.await_status("following", "complete")["take"]["id"], "following")

    def test_cancelled_render_remains_cancelled_after_engine_returns(self):
        entered = threading.Event()
        release = threading.Event()

        def pause(*args):
            entered.set()
            release.wait(2)
            return tone(*args)

        self.addCleanup(release.set)
        self.studio.renderer = pause
        known = self.prepare_line()
        self.app.start("1", "Briefly enter the renderer.", "cancelled", known)
        self.assertTrue(entered.wait(2))
        self.assertEqual(self.studio.cancel("cancelled")["status"], "cancelled")
        release.set()
        self.app.start("1", "A new take may proceed.", "following", known)
        self.assertEqual(self.await_status("following", "complete")["take"]["id"], "following")
        final = self.studio.status("cancelled")
        self.assertEqual(final["status"], "cancelled")
        self.assertNotIn("take", final)
