"""Owner-reviewed references to existing private Desk-imported performances.

References are metadata, not new takes, voice approvals, synth controls or WAV
copies. The source remains in the private Desk store. Playback checks bytes and
character revision again; no existing voice bindings are consulted or modified.
"""
from argparse import ArgumentParser
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from uuid import uuid4

from .chapter_export import _outside_git
from .profiles import ProfileStore
from .studio import CAST, MAX_WAV, RATE, Problem, audio_info, ident

MAX_REFERENCES = 12
MAX_CANDIDATES = 100
MAX_SIGNATURE_SECONDS = 30
SELECTED_SOURCE = "User-imported WAV"
DIGEST = re.compile(r"[a-f0-9]{64}")


def _character(character):
    if ident(character) not in CAST:
        raise Problem("Choose an existing character.")
    return character


def _label(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 70:
        raise Problem("Use a reference label up to 70 characters.")
    value = value.strip()
    if len(value.splitlines()) != 1 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise Problem("Use a single-line reference label.")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise Problem("Use a valid reference label.") from exc
    return value


def _digest(value):
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise Problem("Refresh the exact reference checksum and revision before proceeding.")
    return value


class SignatureLibrary:
    def __init__(self, root, profiles=None):
        self.root = Path(root).expanduser().absolute()
        self.db = self.root / "studio.sqlite3"
        self.profiles = ProfileStore(self.root) if profiles is None else profiles

    @contextmanager
    def _db(self, *, write=False):
        try:
            physical = _outside_git(self.root)
        except Problem as exc:
            raise Problem("Keep the signature library in the private Dex Vox store outside Git.") from exc
        source = physical / self.db.name
        try:
            directory, database = physical.lstat(), source.lstat()
        except FileNotFoundError as exc:
            raise Problem("Choose the existing private Dex Vox data folder.") from exc
        if (not stat.S_ISDIR(directory.st_mode) or not stat.S_ISREG(database.st_mode)
                or any(value.st_uid != os.geteuid() or value.st_mode & 0o077 for value in (directory, database))):
            raise Problem("The signature library needs an owner-only directory and regular owner-only database.")
        db = sqlite3.connect(source.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True, timeout=4)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        finally:
            db.close()

    @contextmanager
    def _revision(self, character):
        card = CAST[_character(character)]
        with self.profiles._guard(create=False):
            settings = self.profiles._load(character)["settings"]
            current = {"character": character,
                       "cast": {name: card[name] for name in ("name", "role", "persona")},
                       "revision_fields": {name: settings[name] for name in ("prompt", "pronunciation")}}
            yield sha256(json.dumps(current, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @staticmethod
    def _has_library(db):
        return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='signature_performance'").fetchone() is not None

    @staticmethod
    def _source(db, character, take, *, selected=False):
        row = db.execute("""SELECT t.id,t.sha,t.n AS samples,length(t.wav) AS byte_count
            FROM take t JOIN line l ON l.id=t.line JOIN scene s ON s.id=l.scene
            WHERE t.id=? AND t.speaker=? AND l.speaker=? AND t.source=?""" +
            (""" AND l.active=t.id AND NOT EXISTS(
                SELECT 1 FROM archived_line a WHERE a.id=l.id
            )""" if selected else ""), (take, character, character, SELECTED_SOURCE)).fetchone()
        if (not row or type(row["samples"]) is not int
                or not RATE // 10 <= row["samples"] <= RATE * MAX_SIGNATURE_SECONDS):
            raise Problem("Choose an existing owner-imported take for this character, between 0.1 and 30 seconds.")
        if type(row["byte_count"]) is not int or not 0 < row["byte_count"] <= MAX_WAV:
            raise Problem("This signature source is not a bounded Desk WAV.")
        return row

    @staticmethod
    def _exact_wav(db, row, expected_sha):
        raw = db.execute("SELECT wav FROM take WHERE id=?", (row["id"],)).fetchone()["wav"]
        if not isinstance(raw, bytes) or row["sha"] != expected_sha or sha256(raw).hexdigest() != expected_sha:
            raise Problem("The exact recorded source changed. No substitute was used.")
        samples, _ = audio_info(raw)
        if samples != row["samples"]:
            raise Problem("The referenced audio no longer matches its source timing.")
        return raw

    def candidates(self, character):
        character = _character(character)
        with self._revision(character) as revision, self._db() as db:
            rows = db.execute("""SELECT t.id AS take_id,t.sha AS sha256,t.n AS samples,s.title AS scene,
                l.ord+1 AS line_number FROM take t JOIN line l ON l.id=t.line JOIN scene s ON s.id=l.scene
                WHERE t.speaker=? AND l.speaker=? AND t.source=? AND l.active=t.id
                AND NOT EXISTS(SELECT 1 FROM archived_line a WHERE a.id=l.id)
                AND t.n BETWEEN ? AND ? AND length(t.wav) BETWEEN 1 AND ?
                ORDER BY s.rowid,l.ord LIMIT ?""",
                (character, character, SELECTED_SOURCE, RATE // 10, RATE * MAX_SIGNATURE_SECONDS,
                 MAX_WAV, MAX_CANDIDATES)).fetchall()
            return {"character": character, "revision": revision,
                    "takes": [dict(row) for row in rows if isinstance(row["sha256"], str)
                              and DIGEST.fullmatch(row["sha256"])]}

    def preview_selected(self, character, take_id, *, expected_sha, expected_revision):
        """Read only the exact currently selected source for a local review."""
        character, take = _character(character), ident(take_id)
        _digest(expected_sha)
        _digest(expected_revision)
        with self._revision(character) as revision, self._db() as db:
            if revision != expected_revision:
                raise Problem("Character settings changed. Reopen the candidate list and review again.")
            row = self._source(db, character, take, selected=True)
            return self._exact_wav(db, row, expected_sha), row["samples"]

    def register(self, character, take_id, label, *, expected_sha, expected_revision, reviewed):
        if reviewed is not True:
            raise Problem("Listen to this exact selected take and explicitly confirm the reference.")
        character, take, label = _character(character), ident(take_id), _label(label)
        _digest(expected_sha)
        _digest(expected_revision)
        with self._revision(character) as revision, self._db(write=True) as db:
            if revision != expected_revision:
                raise Problem("Character settings changed. Reopen the candidate list and review again.")
            row = self._source(db, character, take, selected=True)
            self._exact_wav(db, row, expected_sha)
            db.execute("""CREATE TABLE IF NOT EXISTS signature_performance(
                id TEXT PRIMARY KEY, character TEXT NOT NULL, take_id TEXT NOT NULL, label TEXT NOT NULL,
                sha256 TEXT NOT NULL, revision TEXT NOT NULL, samples INTEGER NOT NULL,
                UNIQUE(character,take_id,revision)
            )""")
            prior = db.execute("""SELECT * FROM signature_performance
                WHERE character=? AND take_id=? AND revision=?""", (character, take, revision)).fetchone()
            if prior:
                if prior["label"] != label or prior["sha256"] != expected_sha:
                    raise Problem("That exact reference already exists. No label or source was replaced.")
                return {**dict(prior), "state": "current"}
            if db.execute("SELECT COUNT(*) FROM signature_performance WHERE character=?", (character,)).fetchone()[0] >= MAX_REFERENCES:
                raise Problem("Keep at most 12 signature references for each character.")
            rid = uuid4().hex
            db.execute("INSERT INTO signature_performance VALUES(?,?,?,?,?,?,?)",
                       (rid, character, take, label, expected_sha, revision, row["samples"]))
            return {"id": rid, "character": character, "take_id": take, "label": label, "sha256": expected_sha,
                    "revision": revision, "samples": row["samples"], "state": "current"}

    def list(self, character):
        character = _character(character)
        with self._revision(character) as revision, self._db() as db:
            rows = []
            if self._has_library(db):
                for row in db.execute("SELECT * FROM signature_performance WHERE character=? ORDER BY rowid", (character,)):
                    state = "stale_revision" if row["revision"] != revision else "current"
                    if state == "current":
                        try:
                            source = self._source(db, character, row["take_id"])
                            if (source["sha"], source["samples"]) != (row["sha256"], row["samples"]):
                                state = "source_unavailable"
                        except Problem:
                            state = "source_unavailable"
                    rows.append({**dict(row), "state": state})
            return {"character": character, "revision": revision, "references": rows}

    def read_exact(self, character, reference, *, expected_sha, expected_revision):
        character, reference = _character(character), ident(reference)
        _digest(expected_sha)
        _digest(expected_revision)
        with self._revision(character) as revision, self._db() as db:
            if revision != expected_revision:
                raise Problem("Character settings changed. No reference audio was returned.")
            row = (db.execute("SELECT * FROM signature_performance WHERE id=? AND character=?", (reference, character))
                   .fetchone() if self._has_library(db) else None)
            if row is None or (row["revision"], row["sha256"]) != (revision, expected_sha):
                raise Problem("No matching reviewed signature reference. No substitute was used.")
            source = self._source(db, character, row["take_id"])
            if source["samples"] != row["samples"]:
                raise Problem("The referenced audio length changed. No substitute was used.")
            return self._exact_wav(db, source, expected_sha)

    def remove(self, character, reference):
        character, reference = _character(character), ident(reference)
        with self._db(write=True) as db:
            if not self._has_library(db) or not db.execute(
                    "DELETE FROM signature_performance WHERE id=? AND character=?", (reference, character)).rowcount:
                raise Problem("This character has no such signature reference.")
            return {"removed": True, "id": reference}


def main():
    parser = ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", required=True, type=Path, help="Existing private Dex Vox data folder")
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("candidates", "list", "register", "remove"):
        command = actions.add_parser(name)
        command.add_argument("character")
        if name == "register":
            command.add_argument("take_id")
            command.add_argument("label")
            command.add_argument("--sha256", required=True)
            command.add_argument("--revision", required=True)
            command.add_argument("--reviewed", action="store_true", help="You listened to this exact take")
        if name == "remove":
            command.add_argument("reference")
    args = parser.parse_args()
    library = SignatureLibrary(args.data)
    try:
        if args.action == "register":
            value = library.register(args.character, args.take_id, args.label, expected_sha=args.sha256,
                                     expected_revision=args.revision, reviewed=args.reviewed)
        elif args.action == "remove":
            value = library.remove(args.character, args.reference)
        else:
            value = getattr(library, args.action)(args.character)
    except (Problem, sqlite3.Error, OSError) as exc:
        detail = str(exc) if isinstance(exc, Problem) else "Could not open the private signature library."
        parser.exit(1, detail + "\n")
    print(json.dumps(value, ensure_ascii=True))


if __name__ == "__main__":
    main()
