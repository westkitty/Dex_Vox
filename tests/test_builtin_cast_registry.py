"""Stable data-driven cast metadata cannot approve or replace a voice."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cast_desk.cast_registry import BUILTIN_CAST_IDS, REGISTRY_PATH, CastRegistryError, load_builtin_cast
from cast_desk.studio import CAST, Problem, Studio, cast_list, load_cast, synth


class BuiltinCastRegistry(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.registry = self.root / "registry.json"
        self.document = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))

    def write(self, data):
        self.registry.write_text(json.dumps(data, ensure_ascii=True), encoding="utf-8")

    def test_current_registry_is_fresh_metadata_and_keeps_stable_order(self):
        cards = load_builtin_cast()
        self.assertEqual(tuple(cards), ("tiger", "dexgpt", "codec", "projector", "mabel"))
        self.assertEqual(tuple(cards), BUILTIN_CAST_IDS)
        for character, card in cards.items():
            self.assertEqual(set(card), {"name", "role", "persona"})
            self.assertEqual(card, {key: CAST[character][key] for key in card})
        self.assertEqual(cards["tiger"]["name"], "Shard-God Tiger")
        cards["tiger"]["name"] = "Fixture mutation"
        self.assertEqual(load_builtin_cast()["tiger"]["name"], "Shard-God Tiger")
        self.assertEqual(CAST["tiger"]["name"], "Shard-God Tiger")

    def test_registry_fails_closed_for_invalid_identity_or_protected_fields(self):
        for value in (False, "1", 2):
            with self.subTest(version=value), self.assertRaises(CastRegistryError):
                self.write({**self.document, "version": value})
                load_builtin_cast(self.registry)
        for key in ("model", "voice", "engine", "approval", "fingerprint", "audio", "custom"):
            with self.subTest(field=key), self.assertRaises(CastRegistryError):
                data = copy.deepcopy(self.document)
                data["characters"][0][key] = "untrusted fixture"
                self.write(data)
                load_builtin_cast(self.registry)
        for invalid_rows in (
            self.document["characters"][::-1],
            self.document["characters"][:-1],
            [self.document["characters"][0]] * 5,
            [{**self.document["characters"][0], "persona": "\x00"}, *self.document["characters"][1:]],
            [{**self.document["characters"][0], "persona": "\ud800"}, *self.document["characters"][1:]],
        ):
            with self.subTest(count=len(invalid_rows)), self.assertRaises(CastRegistryError):
                self.write({**self.document, "characters": invalid_rows})
                load_builtin_cast(self.registry)

    def test_bounded_json_rejects_duplicate_keys_and_missing_data(self):
        with self.assertRaises(CastRegistryError):
            load_builtin_cast(self.registry)
        self.registry.write_text('{"version":1,"version":1,"characters":[]}', encoding="utf-8")
        with self.assertRaises(CastRegistryError):
            load_builtin_cast(self.registry)
        self.registry.write_bytes(b" " * (64 * 1024))
        with self.assertRaises(CastRegistryError):
            load_builtin_cast(self.registry)

    def test_registered_character_and_synthetic_fixture_never_approve_a_live_voice(self):
        rows = cast_list()
        self.assertEqual(tuple(r["id"] for r in rows), BUILTIN_CAST_IDS)
        self.assertTrue(all(r["voice"] == "No approved voice assigned" for r in rows))
        self.assertEqual(cast_list(test_voices=True)[0]["voice"], "Tiger requires his own approved voice")
        self.assertEqual(CAST["dexgpt"]["flite"], "kal16")
        self.assertEqual(CAST["dexgpt"]["say"], "Alex")
        self.assertEqual(CAST["dexgpt"]["rate"], 175)
        with self.assertRaisesRegex(Problem, "No stand-in"):
            synth("tiger", "Fixture")
        with self.assertRaises(Problem):
            Studio(self.root / "runtime").voice_binding("tiger")

    def test_existing_owner_startup_overlay_cannot_replace_stable_ids(self):
        self.write([{"id": "tiger", "name": "Untrusted Tiger", "role": "Fixture", "persona": "Fixture",
                     "say": "Alex", "flite": "kal"}])
        with self.assertRaisesRegex(Problem, "cannot be replaced"):
            load_cast(self.registry)
        self.write([{"id": "custom-fixture", "name": "Owner fixture", "role": "Fixture", "persona": "Fixture",
                     "say": "Alex", "flite": "kal"}])
        with patch.dict(CAST):
            load_cast(self.registry)
            self.assertEqual(tuple(CAST), (*BUILTIN_CAST_IDS, "custom-fixture"))
            self.assertTrue(CAST["custom-fixture"]["custom"])
            self.assertNotIn("custom-fixture", load_builtin_cast())
