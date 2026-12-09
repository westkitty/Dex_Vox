"""Explicit redacted observations, using fixture services only."""

import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cast_desk.shelf import Shelf
from cast_desk.studio import Problem, Studio
from cast_desk.voice_integrity import VoiceIntegrityMonitor
from test_voice_shelf import DexFixture


class IntegrityFixture(DexFixture):
    def __init__(self):
        super().__init__()
        self.accesses = []

    def __call__(self, path, body=None, binary=False):
        self.accesses.append(path)
        return super().__call__(path, body, binary)


class VoiceIntegrityTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.fx = IntegrityFixture()
        self.studio = Studio(folder.name)
        self.studio.shelf = self.shelf = Shelf(self.studio, 31337, request=self.fx)
        self.monitor = VoiceIntegrityMonitor(self.studio)

    def bind(self, character="codec"):
        self.shelf.bind(character, "ready-voice", "a" * 16, reviewed=True)
        self.fx.accesses.clear()

    def states(self, character="codec"):
        return [row["state"] for row in self.monitor.history(character)["history"]]

    def test_read_alone_never_creates_table_or_contacts_shelf(self):
        self.assertEqual(self.monitor.history("codec"), {"speaker": "codec", "history": []})
        self.assertEqual(self.fx.accesses, [])
        with self.studio.connect() as c:
            self.assertFalse(c.execute("SELECT 1 FROM sqlite_master WHERE name='voice_integrity'").fetchone())

    def test_exact_binding_transitions_then_recovery_without_private_values(self):
        self.bind()
        original_binding = self.shelf.binding("codec")
        first = self.monitor.check("codec")
        self.assertEqual(first["state"], "ready")
        self.assertTrue(first["changed"])
        self.assertFalse(self.monitor.check("codec")["changed"])
        self.assertEqual(self.monitor.history("codec")["history"], first["history"])
        self.fx.profiles["ready-voice"]["fingerprint"] = "c" * 16
        self.assertEqual(self.monitor.check("codec")["state"], "stale")
        self.fx.rev = "d" * 40
        self.assertEqual(self.monitor.check("codec")["state"], "unavailable")
        self.fx.rev = self.shelf.revisions[0]
        self.fx.profiles["ready-voice"]["fingerprint"] = "a" * 16
        self.assertEqual(self.monitor.check("codec")["state"], "ready")
        self.assertEqual(self.states(), ["ready", "unavailable", "stale", "ready"])
        self.assertEqual(VoiceIntegrityMonitor(self.studio).history("codec"), self.monitor.history("codec"))
        self.assertEqual(self.states("mabel"), [])
        self.assertEqual(self.fx.mutations, [])
        self.assertTrue(all(path in {"/api/version", "/api/voice/profiles/ready-voice"} for path in self.fx.accesses))
        self.assertEqual(self.shelf.binding("codec"), original_binding)
        with self.studio.connect() as c:
            self.assertEqual([r["name"] for r in c.execute("PRAGMA table_info(voice_integrity)")],
                             ["seq", "speaker", "state", "checked_at"])
            persisted = str([tuple(r) for r in c.execute("SELECT * FROM voice_integrity")])
        for marker in ("ready-voice", "Ready Voice", "qwen3-tts", "aaaaaaaa", "cccccccc", "/private"):
            self.assertNotIn(marker, persisted)
            self.assertNotIn(marker, str(first))
        self.assertRegex(first["history"][0]["checked_at"], r"\+00:00$")

    def test_unassigned_unreviewed_and_disconnected_fail_closed(self):
        self.assertEqual(self.monitor.check("mabel")["state"], "unassigned")
        self.assertEqual(self.fx.accesses, [])
        self.bind()
        with self.studio.connect() as c:
            c.execute("UPDATE shelf_binding SET reviewed=0 WHERE speaker='codec'")
        self.assertEqual(self.monitor.check("codec")["state"], "unreviewed")
        self.assertEqual(self.fx.accesses, [])
        self.studio.shelf = None
        self.assertEqual(self.monitor.check("codec")["state"], "unavailable")
        self.assertEqual(self.states(), ["unavailable", "unreviewed"])

    def test_journal_is_bounded_and_does_not_touch_other_tables(self):
        self.bind()
        with patch("cast_desk.voice_integrity.MAX_HISTORY_ROWS", 3):
            for i in range(7):
                self.fx.profiles["ready-voice"]["fingerprint"] = ("a" if i % 2 == 0 else "b") * 16
                self.monitor.check("codec")
        with self.studio.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM voice_integrity").fetchone()[0], 3)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM shelf_binding").fetchone()[0], 1)
        self.assertEqual(self.states(), ["ready", "stale", "ready"])

    def test_nonprivate_db_and_invalid_character_are_refused(self):
        with self.assertRaisesRegex(Problem, "cast"):
            self.monitor.check("../private")
        db = self.studio.db
        db.chmod(0o644)
        try:
            self.assertEqual(stat.S_IMODE(db.stat().st_mode), 0o644)
            with self.assertRaisesRegex(Problem, "owner-only"):
                self.monitor.check("codec")
        finally:
            db.chmod(0o600)
        self.assertEqual(self.fx.accesses, [])
