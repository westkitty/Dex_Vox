"""Private character preferences and explicitly saved passages; no automatic transcript or audio storage."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock

from .studio import CAST, Problem, ident

MAX_PROFILE_BYTES = 128 * 1024
MAX_RECAPS = 12
MAX_RECAP_REVISIONS = 3
MAX_BOOKMARKS = 12
MAX_CHARACTER_REVISIONS = 5
CHARACTER_REVISION_FIELDS = ("prompt", "pronunciation")
DEFAULT_RESPONSE_POLICY = "standard"
RESPONSE_POLICIES = (DEFAULT_RESPONSE_POLICY, "brief", "deliberate")
PORTABLE_FORMAT = "dex-vox-character-settings"
PORTABLE_VERSION = 1
PORTABLE_FIELDS = ("response_policy", *CHARACTER_REVISION_FIELDS)
MAX_PORTABLE_BYTES = 32 * 1024
APOSTROPHES = "'’‘"
APOSTROPHE_RE = "[" + APOSTROPHES + "]"
NORMAL_APOSTROPHES = str.maketrans({"’": "'", "‘": "'"})


def _text(value, limit, label, *, optional=False):
    if not isinstance(value, str) or "\x00" in value:
        raise Problem(f"Enter valid {label}.")
    value = value.strip()
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise Problem(f"Enter valid {label}.") from exc
    if len(value) > limit or not value and not optional:
        raise Problem(f"{label.capitalize()} must be {0 if optional else 1}–{limit} characters.")
    return value


def _term_key(text):
    return text.translate(NORMAL_APOSTROPHES).lower()


def _term_pattern(text):
    return "".join(APOSTROPHE_RE if c in APOSTROPHES else re.escape(c) for c in text)


def _pronunciation_list(entries):
    if not isinstance(entries, list) or len(entries) > 30:
        raise Problem("Add at most 30 pronunciation entries.")
    terms = set()
    result = []
    for row in entries:
        if not isinstance(row, dict) or set(row) != {"text", "spoken"}:
            raise Problem("Each pronunciation needs text and a spoken form.")
        term = _text(row["text"], 60, "pronunciation term")
        spoken = _text(row["spoken"], 60, "spoken form")
        if any(ord(c) < 32 or ord(c) == 127 for c in term + spoken) or not any(c.isalnum() for c in term):
            raise Problem("Use a single-line word or phrase for pronunciation.")
        key = _term_key(term)
        if key in terms:
            raise Problem("A pronunciation term can be entered only once.")
        terms.add(key)
        result.append({"text": term, "spoken": spoken})
    return result


def pronunciations_for(text, entries):
    """Create a TTS-only string without mutating text, cascading or partial-word matches."""
    rules = sorted(_pronunciation_list(entries), key=lambda r: -len(r["text"]))
    if not rules:
        return text
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(
        f"(?P<p{i}>{_term_pattern(row['text'])})" for i, row in enumerate(rules)
    ) + r")(?!\w)", re.IGNORECASE)
    spoken = pattern.sub(lambda match: rules[int(match.lastgroup[1:])]["spoken"], text)
    if len(spoken) > 700:
        raise Problem("The spoken form is too long; shorten the pronunciation entries.")
    return spoken


class ProfileStore:
    """One independent record per cast ID. Binding privilege remains in Voice Shelf."""

    def __init__(self, root):
        self.root = Path(root) / "character-profiles"
        self.lock = RLock()

    @contextmanager
    def _guard(self, *, create=True):
        # The service owns a private subdirectory, not an arbitrary location named in a request.
        with self.lock:
            present = True
            try:
                if create:
                    self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
                try:
                    directory = self.root.lstat()
                except FileNotFoundError:
                    if create:
                        raise
                    present = False
                else:
                    if (not stat.S_ISDIR(directory.st_mode) or directory.st_mode & 0o077
                            or directory.st_uid != os.getuid()):
                        raise Problem("Character profiles need an owner-only directory.")
            except OSError as exc:
                raise Problem("Could not open private character profiles.") from exc
            yield present

    @staticmethod
    def _defaults(character):
        if ident(character) not in CAST:
            raise Problem("Choose a character from the cast.")
        return {
            "version": 1,
            "character": character,
            "settings": {
                "prompt": CAST[character]["persona"],
                "pronunciation": [
                    {"text": k, "spoken": v} for k, v in CAST[character].get("pronunciation", {}).items()
                ],
                "no_history": False,
                "response_policy": DEFAULT_RESPONSE_POLICY,
                "voice_slot": character,
            },
            "recaps": [],
        }

    def _load(self, character):
        data = self._defaults(character)
        path = self.root / f"{character}.json"
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return data
        except OSError as exc:
            raise Problem("Could not read this character profile.") from exc
        try:
            with os.fdopen(fd, "rb") as source:
                file_stat = os.fstat(source.fileno())
                if (not stat.S_ISREG(file_stat.st_mode) or file_stat.st_mode & 0o077
                        or file_stat.st_uid != os.getuid() or file_stat.st_size > MAX_PROFILE_BYTES):
                    raise ValueError
                saved = json.loads(source.read(MAX_PROFILE_BYTES + 1))
            if saved["version"] != 1 or saved["character"] != character:
                raise ValueError
            settings = saved["settings"]
            data["settings"].update(self._validate_patch({
                **{k: settings[k] for k in ("prompt", "pronunciation", "no_history")},
                "response_policy": settings.get("response_policy", DEFAULT_RESPONSE_POLICY),
            }))
            recaps = saved["recaps"]
            if not isinstance(recaps, list) or len(recaps) > MAX_RECAPS:
                raise ValueError
            for row in recaps:
                recap = self._recap(row["id"], row["name"], row["text"])
                if any(r["id"] == recap["id"] or r["name"].casefold() == recap["name"].casefold()
                       for r in data["recaps"]):
                    raise ValueError
                revisions = row.get("revisions", [])
                if not isinstance(revisions, list) or len(revisions) > MAX_RECAP_REVISIONS:
                    raise ValueError
                if revisions:
                    recap["revisions"] = [self._revision(r) for r in revisions]
                    if len({r["id"] for r in recap["revisions"]}) != len(revisions):
                        raise ValueError
                data["recaps"].append(recap)
            bookmarks = saved.get("bookmarks", [])
            if not isinstance(bookmarks, list) or len(bookmarks) > MAX_BOOKMARKS:
                raise ValueError
            if bookmarks:
                rows = [self._bookmark(row["id"], row["name"], row["input"], row["reply"]) for row in bookmarks]
                if len({r["id"] for r in rows}) != len(rows) or len({r["name"].casefold() for r in rows}) != len(rows):
                    raise ValueError
                data["bookmarks"] = rows
            revisions = saved.get("character_revisions", [])
            if not isinstance(revisions, list) or len(revisions) > MAX_CHARACTER_REVISIONS:
                raise ValueError
            if revisions:
                rows = [self._character_revision(row) for row in revisions]
                if len({row["id"] for row in rows}) != len(rows):
                    raise ValueError
                data["character_revisions"] = rows
            return data
        except (OSError, TypeError, KeyError, ValueError) as exc:
            raise Problem("Could not read this character profile; the saved file was not changed.") from exc

    @staticmethod
    def _validate_patch(patch):
        if not isinstance(patch, dict) or set(patch) - {"prompt", "pronunciation", "no_history", "response_policy"}:
            raise Problem("Only character instructions, pronunciation, response policy and no-history are editable here.")
        result = {}
        if "prompt" in patch:
            result["prompt"] = _text(patch["prompt"], 2400, "character instructions")
        if "pronunciation" in patch:
            result["pronunciation"] = _pronunciation_list(patch["pronunciation"])
        if "no_history" in patch:
            if type(patch["no_history"]) is not bool:
                raise Problem("No-history must be on or off.")
            result["no_history"] = patch["no_history"]
        if "response_policy" in patch:
            policy = patch["response_policy"]
            if not isinstance(policy, str) or policy not in RESPONSE_POLICIES:
                raise Problem("Choose standard, brief, or deliberate response style.")
            result["response_policy"] = policy
        return result

    @staticmethod
    def _recap(recap_id, name, text):
        return {
            "id": ident(recap_id),
            "name": _text(name, 70, "recap name"),
            "text": _text(text, 1600, "recap text"),
        }

    @staticmethod
    def _revision_stamp(row):
        timestamp = row["saved_at"]
        if not isinstance(timestamp, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}\+00:00", timestamp
        ):
            raise ValueError
        datetime.fromisoformat(timestamp)
        return {"id": ident(row["id"]), "saved_at": timestamp}

    @classmethod
    def _revision(cls, row):
        return {
            **cls._revision_stamp(row),
            "name": _text(row["name"], 70, "recap name"),
            "text": _text(row["text"], 1600, "recap text"),
        }

    @staticmethod
    def _with_revision(row, previous):
        if (row["name"], row["text"]) == (previous["name"], previous["text"]):
            return previous
        revision = {
            "id": uuid.uuid4().hex,
            "saved_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
            "name": previous["name"],
            "text": previous["text"],
        }
        row["revisions"] = [revision, *previous.get("revisions", [])][:MAX_RECAP_REVISIONS]
        return row

    def _write(self, data, *, trim_history=False, trim_character_history=False):
        raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        if trim_character_history:
            rows = data.get("character_revisions", [])
            while len(raw) > MAX_PROFILE_BYTES and len(rows) > 1:
                rows.pop()  # Keep the newly captured previous settings or reject the edit.
                raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        while trim_history and len(raw) > MAX_PROFILE_BYTES:
            rows = [r for r in data["recaps"] if r.get("revisions")]
            if not rows:
                break
            oldest = min(rows, key=lambda row: row["revisions"][-1]["saved_at"])
            oldest["revisions"].pop()
            if not oldest["revisions"]:
                del oldest["revisions"]
            raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        if len(raw) > MAX_PROFILE_BYTES:
            raise Problem("Character profile exceeds the storage limit.")
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", dir=self.root, delete=False) as target:
                temp = Path(target.name)
                target.write(raw)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temp, self.root / (data["character"] + ".json"))
        except OSError as exc:
            raise Problem("Could not save this character profile.") from exc
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def settings(self, character):
        with self._guard():
            return self._load(character)["settings"]

    def update_settings(self, character, data):
        patch = self._validate_patch(data)
        with self._guard():
            record = self._load(character)
            self._apply_character_settings(record, patch)
            return record["settings"]

    @staticmethod
    def _versioned_settings(settings):
        return {key: settings[key] for key in CHARACTER_REVISION_FIELDS}

    @classmethod
    def _character_revision(cls, row):
        if not isinstance(row, dict) or set(row) != {"id", "saved_at", *CHARACTER_REVISION_FIELDS}:
            raise ValueError
        tracked = cls._validate_patch(cls._versioned_settings(row))
        return {**cls._revision_stamp(row), **tracked}

    @staticmethod
    def _settings_digest(settings):
        canonical = json.dumps(settings, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("ascii")).hexdigest()

    def _apply_character_settings(self, record, patch):
        settings = record["settings"]
        previous = self._versioned_settings(settings)
        settings.update(patch)
        changed = previous != self._versioned_settings(settings)
        if changed:
            revision = {
                "id": uuid.uuid4().hex,
                "saved_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                **previous,
            }
            record["character_revisions"] = [
                revision, *record.get("character_revisions", []),
            ][:MAX_CHARACTER_REVISIONS]
        self._write(record, trim_character_history=changed)

    @staticmethod
    def _find_character_revision(record, revision_id):
        ident(revision_id)
        for row in record.get("character_revisions", []):
            if row["id"] == revision_id:
                return row
        raise Problem("This character does not have that settings revision.")

    def character_revisions(self, character):
        with self._guard():
            record = self._load(character)
            return [self._revision_stamp(row) for row in record.get("character_revisions", [])]

    def preview_character_revision(self, character, revision_id):
        with self._guard():
            record = self._load(character)
            revision = self._find_character_revision(record, revision_id)
            current = self._versioned_settings(record["settings"])
            previous = self._versioned_settings(revision)
            return {
                **self._revision_stamp(revision),
                "current": current,
                "previous": previous,
                "changed_fields": [key for key in CHARACTER_REVISION_FIELDS if current[key] != previous[key]],
                "expected_current": self._settings_digest(current),
            }

    def restore_character_revision(self, character, revision_id, expected_current):
        with self._guard():
            record = self._load(character)
            revision = self._find_character_revision(record, revision_id)
            current = self._versioned_settings(record["settings"])
            if expected_current != self._settings_digest(current):
                raise Problem("The settings changed. Open the preview again before restoring.")
            previous = self._versioned_settings(revision)
            if current != previous:
                self._apply_character_settings(record, previous)
            return record["settings"]

    def recaps(self, character):
        with self._guard():
            return self._load(character)["recaps"]

    def save_recap(self, character, name, text, recap_id=None):
        row = self._recap(uuid.uuid4().hex if recap_id is None else recap_id, name, text)
        with self._guard():
            record = self._load(character)
            if record["settings"]["no_history"]:
                raise Problem("Turn off no-history before saving a continuity recap.")
            rows = record["recaps"]
            index = next((i for i, old in enumerate(rows) if old["id"] == row["id"]), None)
            if recap_id is not None and index is None:
                raise Problem("This character does not have that recap.")
            if any(old["name"].casefold() == row["name"].casefold() and old["id"] != row["id"] for old in rows):
                raise Problem("Choose a distinct recap name for this character.")
            if index is None:
                if len(rows) >= MAX_RECAPS:
                    raise Problem("Delete an older recap before adding another.")
                rows.append(row)
            else:
                row = rows[index] = self._with_revision(row, rows[index])
            self._write(record, trim_history=True)
            return row

    def restore_recap(self, character, recap_id, revision_id):
        ident(recap_id)
        ident(revision_id)
        with self._guard():
            record = self._load(character)
            if record["settings"]["no_history"]:
                raise Problem("Turn off no-history before restoring a continuity recap.")
            rows = record["recaps"]
            index = next((i for i, row in enumerate(rows) if row["id"] == recap_id), None)
            if index is None:
                raise Problem("This character does not have that recap.")
            current = rows[index]
            revision = next((r for r in current.get("revisions", []) if r["id"] == revision_id), None)
            if revision is None:
                raise Problem("This recap revision is no longer available.")
            if any(other["id"] != recap_id and other["name"].casefold() == revision["name"].casefold()
                   for other in rows):
                raise Problem("Another recap now uses that name. Rename it before restoring this revision.")
            row = rows[index] = self._with_revision(
                self._recap(recap_id, revision["name"], revision["text"]), current
            )
            self._write(record, trim_history=True)
            return row

    def remove_recap(self, character, recap_id):
        ident(recap_id)
        with self._guard():
            record = self._load(character)
            rows = record["recaps"]
            record["recaps"] = [r for r in rows if recap_id != r["id"]]
            if len(record["recaps"]) == len(rows):
                return False
            self._write(record)
            return True

    @staticmethod
    def _bookmark(bookmark_id, name, input_text, reply):
        return {
            "id": ident(bookmark_id),
            "name": _text(name, 70, "bookmark name"),
            "input": _text(input_text, 700, "bookmarked input"),
            "reply": _text(reply, 3001, "bookmarked reply"),
        }

    def bookmarks(self, character):
        with self._guard():
            record = self._load(character)
            return [] if record["settings"]["no_history"] else record.get("bookmarks", [])

    def save_bookmark(self, character, name, input_text, reply):
        row = self._bookmark(uuid.uuid4().hex, name, input_text, reply)
        with self._guard():
            record = self._load(character)
            if record["settings"]["no_history"]:
                raise Problem("Bookmarks are off while this character uses no-history.")
            rows = record.setdefault("bookmarks", [])
            if any(old["name"].casefold() == row["name"].casefold() for old in rows):
                raise Problem("Choose a distinct bookmark name for this character.")
            if len(rows) >= MAX_BOOKMARKS:
                raise Problem("Remove an older bookmark before adding another.")
            rows.append(row)
            self._write(record)
            return row

    def remove_bookmark(self, character, bookmark_id):
        ident(bookmark_id)
        with self._guard():
            record = self._load(character)
            rows = record.get("bookmarks", [])
            remaining = [row for row in rows if row["id"] != bookmark_id]
            if len(remaining) == len(rows):
                return False
            if remaining:
                record["bookmarks"] = remaining
            else:
                record.pop("bookmarks")
            self._write(record)
            return True

    def live_settings(self, character, recap_id=None):
        """Take one consistent snapshot of the settings plus explicitly selected recap."""
        with self._guard():
            record = self._load(character)
            settings = record["settings"]
            if settings["no_history"] or recap_id is None:
                return settings, ""
            ident(recap_id)
            for recap in record["recaps"]:
                if recap["id"] == recap_id:
                    return settings, recap["text"]
            raise Problem("This character does not have that recap.")

    def comparison_snapshot(self, speakers):
        """Read both current character definitions and their change markers together."""
        with self._guard(create=False) as present:
            result = {}
            for speaker in speakers:
                record = self._load(speaker) if present else self._defaults(speaker)
                revisions = record.get("character_revisions", [])
                result[speaker] = (record["settings"], revisions[0]["id"] if revisions else None)
            return result

    def continuity(self, character, recap_id):
        return self.live_settings(character, recap_id)[1]

    @classmethod
    def _portable_patch(cls, document):
        if (not isinstance(document, dict) or set(document) != {"format", "version", "settings"}
                or document["format"] != PORTABLE_FORMAT
                or type(document["version"]) is not int or document["version"] != PORTABLE_VERSION):
            raise Problem("Choose a version 1 Dex Vox portable settings file.")
        settings = document["settings"]
        if (not isinstance(settings, dict) or "response_policy" not in settings
                or set(settings) - set(PORTABLE_FIELDS)):
            raise Problem("A portable file can contain response style, instructions and pronunciation only.")
        # Validate shape and per-field limits before measuring the canonical payload.
        patch = cls._validate_patch(settings)
        if len(json.dumps(patch, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_PORTABLE_BYTES:
            raise Problem("Portable character settings exceed the storage limit.")
        return patch

    def export_portable_settings(self, character, *, include_instructions=False, include_pronunciation=False):
        if type(include_instructions) is not bool or type(include_pronunciation) is not bool:
            raise Problem("Choose whether to include instructions or pronunciation.")
        with self._guard(create=False) as present:
            record = self._load(character) if present else self._defaults(character)
            settings = record["settings"]
            exported = {"response_policy": settings["response_policy"]}
            if include_instructions:
                exported["prompt"] = settings["prompt"]
            if include_pronunciation:
                exported["pronunciation"] = settings["pronunciation"]
            document = {"format": PORTABLE_FORMAT, "version": PORTABLE_VERSION, "settings": exported}
            self._portable_patch(document)
            return document

    def _portable_preview(self, record, patch):
        settings = record["settings"]
        # Bind preview to the exact target, normalized file and all editable portable
        # values. Privacy and voice do not participate because they are never applied.
        stamp = self._settings_digest({
            "format": PORTABLE_FORMAT,
            "version": PORTABLE_VERSION,
            "target": record["character"],
            "current": {key: settings[key] for key in PORTABLE_FIELDS},
            "imported": patch,
        })
        return {
            "current": {key: settings[key] for key in PORTABLE_FIELDS if key in patch},
            "imported": patch,
            "changed_fields": [key for key in PORTABLE_FIELDS if key in patch and patch[key] != settings[key]],
            "expected_current": stamp,
        }

    def preview_portable_settings(self, character, document):
        patch = self._portable_patch(document)
        with self._guard(create=False) as present:
            record = self._load(character) if present else self._defaults(character)
            return self._portable_preview(record, patch)

    def apply_portable_settings(self, character, document, expected_current):
        patch = self._portable_patch(document)
        with self._guard(create=False) as present:
            record = self._load(character) if present else self._defaults(character)
            preview = self._portable_preview(record, patch)
            if not isinstance(expected_current, str) or expected_current != preview["expected_current"]:
                raise Problem("The target or settings changed. Open the preview again before applying.")
            if preview["changed_fields"]:
                if present:
                    self._apply_character_settings(record, patch)
                else:
                    with self._guard():
                        # No folder existed when previewing the current values. Refuse
                        # the write if state has since appeared during directory setup.
                        record = self._load(character)
                        if self._portable_preview(record, patch)["expected_current"] != expected_current:
                            raise Problem("The settings changed. Open the preview again before applying.")
                        self._apply_character_settings(record, patch)
            return record["settings"]

    def export(self, character):
        with self._guard():
            return self._load(character)

    def delete(self, character):
        self._defaults(character)
        with self._guard():
            path = self.root / f"{character}.json"
            try:
                path.unlink()
                return True
            except FileNotFoundError:
                return False
            except OSError as exc:
                raise Problem("Could not delete this character profile.") from exc
