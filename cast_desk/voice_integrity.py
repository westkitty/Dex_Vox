"""Explicit local voice-integrity observations; no voice data or authority is stored."""

from datetime import datetime, timezone
import os
import stat
from threading import Lock

from .shelf import VoiceBindingStale
from .studio import CAST, Problem


MAX_HISTORY_ROWS = 128
RECENT_PER_CHARACTER = 12
_TABLE = """
CREATE TABLE IF NOT EXISTS voice_integrity (
    seq INTEGER PRIMARY KEY,
    speaker TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('ready','stale','unavailable','unassigned','unreviewed')),
    checked_at TEXT NOT NULL
)
"""


class VoiceIntegrityMonitor:
    """An owner-triggered check or readback, never a background or rendering task."""

    def __init__(self, studio):
        self.studio = studio
        self.check_lock = Lock()

    def _admit(self, speaker):
        if not isinstance(speaker, str) or speaker not in CAST:
            raise Problem("Choose a character from the cast.")
        try:
            info = self.studio.db.lstat()
        except OSError as exc:
            raise Problem("Voice integrity needs an owner-only local data file.") from exc
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise Problem("Voice integrity needs an owner-only local data file.")

    @staticmethod
    def _rows(db, speaker):
        return [dict(row) for row in db.execute(
            "SELECT state, checked_at FROM voice_integrity WHERE speaker=? ORDER BY seq DESC LIMIT ?",
            (speaker, RECENT_PER_CHARACTER),
        )]

    def history(self, speaker):
        """Return existing observations; do not initialize storage or call Voice Shelf."""
        self._admit(speaker)
        with self.studio.connect() as db:
            table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='voice_integrity'").fetchone()
            return {"speaker": speaker, "history": self._rows(db, speaker) if table else []}

    def _observe(self, speaker):
        shelf = self.studio.shelf
        if shelf is None:
            return "unavailable"
        bound = shelf.binding(speaker)
        if not bound:
            return "unassigned"
        if bound.get("reviewed") != 1:
            return "unreviewed"
        try:
            # The existing validator checks audited revision, exact profile,
            # engine, fingerprint and readiness. Its result stays in memory.
            shelf.validate_binding(bound)
            state = "ready"
        except VoiceBindingStale:
            state = "stale"
        except (Problem, AttributeError, KeyError, TypeError):
            state = "unavailable"
        return state if self.studio.shelf is shelf and shelf.binding(speaker) == bound else "unavailable"

    def check(self, speaker):
        """Record a baseline or a state transition; repeated observations do not grow history."""
        self._admit(speaker)
        if not self.check_lock.acquire(blocking=False):
            raise Problem("A voice integrity check is already running.")
        try:
            state = self._observe(speaker)
            self._admit(speaker)
            with self.studio.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(_TABLE)
                latest = db.execute(
                    "SELECT state FROM voice_integrity WHERE speaker=? ORDER BY seq DESC LIMIT 1", (speaker,),
                ).fetchone()
                changed = latest is None or latest["state"] != state
                if changed:
                    checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    db.execute(
                        "INSERT INTO voice_integrity(speaker, state, checked_at) VALUES (?, ?, ?)",
                        (speaker, state, checked_at),
                    )
                    # Bound only this monitor's metadata, including old custom cast slots.
                    db.execute(
                        "DELETE FROM voice_integrity WHERE seq IN "
                        "(SELECT seq FROM voice_integrity ORDER BY seq DESC LIMIT -1 OFFSET ?)",
                        (MAX_HISTORY_ROWS,),
                    )
                return {"speaker": speaker, "state": state, "changed": changed, "history": self._rows(db, speaker)}
        finally:
            self.check_lock.release()
