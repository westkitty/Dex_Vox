"""Real process/pipe behavior with bounded synthetic PCM; no ASR or microphone."""

from collections import deque
import os
import signal
import unittest
from unittest.mock import patch

from scripts.asr_process_probe import MAX_EVENT_BYTES, MAX_PCM_BYTES, ProbeError, SyntheticASRProbe, run_probe


class ASRProcessBoundary(unittest.TestCase):
    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups required")
    def test_uncooperative_group_needs_kill_and_fresh_generation_has_no_stale_frames(self):
        report = run_probe()
        self.assertFalse(report["enabled"])
        self.assertEqual(report["admission"], "fixture_only")
        cancelled = report["cancel"]
        self.assertTrue(cancelled["required_sigkill"])
        self.assertEqual(cancelled["return_code"], -signal.SIGKILL)
        self.assertTrue(cancelled["fixture_descendant_ready"])
        self.assertTrue(cancelled["leader_reaped"] and cancelled["group_pipe_eof"])
        self.assertEqual(cancelled["revoked_queued_events"], 1)
        self.assertEqual(cancelled["events_after_cancel"], 0)
        self.assertEqual(report["new_generation"], [{"kind": "partial", "sequence": 1},
                                                     {"kind": "final", "sequence": 2}])

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups required")
    def test_exact_pcm_limit_can_be_fed_without_blocking_or_shared_process_group(self):
        with SyntheticASRProbe(bytes(MAX_PCM_BYTES)) as fixture:
            self.assertNotEqual(fixture._group, os.getpgrp())
            self.assertEqual(fixture.next_event()["kind"], "partial")
            self.assertEqual(fixture.next_event()["kind"], "final")
            fixture.finish()
            self.assertIsNone(fixture.next_event())

    def test_invalid_pcm_is_refused_before_any_process(self):
        for bad in ("pcm", bytes(319), bytes(321), bytes(MAX_PCM_BYTES + 2)):
            with self.subTest(size=len(bad)), patch("scripts.asr_process_probe.subprocess.Popen") as spawn:
                with self.assertRaisesRegex(ProbeError, "bounded synthetic"):
                    SyntheticASRProbe(bad)
                spawn.assert_not_called()

    def test_signal_never_addresses_unknown_or_parent_group(self):
        fixture = object.__new__(SyntheticASRProbe)
        with patch("scripts.asr_process_probe.os.killpg") as kill:
            fixture._group = os.getpgrp()
            fixture._group_owned = True
            with self.assertRaisesRegex(ProbeError, "did not create"):
                fixture._signal_worker_group(signal.SIGKILL)
            fixture._group = os.getpgrp() + 1
            fixture._group_owned = False
            with self.assertRaisesRegex(ProbeError, "did not create"):
                fixture._signal_worker_group(signal.SIGKILL)
            kill.assert_not_called()

    def test_parser_rejects_bad_frames_missing_order_duplicates_and_late_events(self):
        fixture = object.__new__(SyntheticASRProbe)
        fixture._events_read, fixture._final = 0, False
        fixture._saw_descendant, fixture._events = False, deque()
        for bad in (b" " * (MAX_EVENT_BYTES + 1), b'{"kind":"partial","sequence":2}',
                    b'{"kind":"partial","sequence":true}', b'{"kind":"partial","sequence":1,"sequence":1}',
                    b'{"kind":"partial","sequence":1,"text":"Untrusted"}'):
            with self.assertRaises(ProbeError):
                fixture._parse(bad)
        self.assertEqual(len(fixture._events), 0)
        fixture._parse(b'{"kind":"partial","sequence":1}')
        fixture._parse(b'{"kind":"final","sequence":2}')
        with self.assertRaises(ProbeError):
            fixture._parse(b'{"kind":"partial","sequence":3}')
