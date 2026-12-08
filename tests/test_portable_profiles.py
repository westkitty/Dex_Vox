"""Portable character settings must never carry authority or conversation data."""

import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cast_desk.profiles import ProfileStore
from cast_desk.studio import CAST, Problem


class PortableProfiles(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = ProfileStore(self.root)

    def test_default_redacted_export_and_preview_write_nothing(self):
        bundle = self.store.export_portable_settings("codec")
        self.assertEqual(bundle, {
            "format": "dex-vox-character-settings", "version": 1,
            "settings": {"response_policy": "standard"},
        })
        self.assertFalse(self.store.root.exists())
        preview = self.store.preview_portable_settings("mabel", bundle)
        self.assertEqual(preview["current"], {"response_policy": "standard"})
        self.assertEqual(preview["imported"], bundle["settings"])
        self.assertEqual(preview["changed_fields"], [])
        self.assertFalse(self.store.root.exists())
        self.store.apply_portable_settings("mabel", bundle, preview["expected_current"])
        self.assertFalse(self.store.root.exists())

    def test_explicit_opt_in_and_portable_apply_preserve_target_authority_and_private_data(self):
        authored = "Fixture-only custom instructions."
        terms = [{"text": "example", "spoken": "eg-zam-pull"}]
        self.store.update_settings("codec", {"prompt": authored, "pronunciation": terms, "response_policy": "brief"})
        self.store.save_recap("codec", "Private note", "Not part of any bundle.")
        self.store.save_bookmark("codec", "Private passage", "Not exported.", "Not exported either.")
        self.store.update_settings("codec", {"no_history": True})
        self.assertEqual(self.store.export_portable_settings("codec")["settings"], {"response_policy": "brief"})
        self.assertEqual(self.store.export_portable_settings("codec", include_instructions=True)["settings"],
                         {"response_policy": "brief", "prompt": authored})
        bundle = self.store.export_portable_settings("codec", include_instructions=True, include_pronunciation=True)
        self.assertEqual(bundle["settings"], {"response_policy": "brief", "prompt": authored, "pronunciation": terms})

        old_note = self.store.save_recap("mabel", "Keep this recap", "Target continuity.")
        old_passage = self.store.save_bookmark("mabel", "Keep this passage", "Target author.", "Target reply.")
        self.store.update_settings("mabel", {"no_history": True})
        current = self.store.settings("mabel")
        preview = self.store.preview_portable_settings("mabel", bundle)
        self.assertEqual(set(preview["changed_fields"]), {"response_policy", "prompt", "pronunciation"})
        self.assertEqual(self.store.settings("mabel"), current)
        settings = self.store.apply_portable_settings("mabel", bundle, preview["expected_current"])
        self.assertEqual(settings, {**current, **bundle["settings"]})
        self.assertTrue(settings["no_history"])
        self.assertEqual(settings["voice_slot"], "mabel")
        exported = self.store.export("mabel")
        self.assertEqual(exported["recaps"], [old_note])
        self.assertEqual(exported["bookmarks"], [old_passage])
        self.assertEqual(len(exported["character_revisions"]), 1)
        self.assertEqual(self.store.settings("codec")["prompt"], authored)

    def test_preview_rejects_unrecognized_schema_or_authority_fields_before_writes(self):
        bundle = self.store.export_portable_settings("codec")
        for invalid in (
            {**bundle, "version": True}, {**bundle, "version": 2}, {**bundle, "format": "other"},
            {**bundle, "transcript": []},
            {**bundle, "settings": {}},
            {**bundle, "settings": {"response_policy": "ultrafast"}},
            {**bundle, "settings": {"response_policy": "brief", "voice_slot": "tiger"}},
            {**bundle, "settings": {"response_policy": "brief", "no_history": False}},
            {**bundle, "settings": {"response_policy": "brief", "pronunciation": [None]}},
            {**bundle, "settings": {"response_policy": "brief", "prompt": "x" * 2401}},
        ):
            with self.assertRaises(Problem):
                self.store.preview_portable_settings("codec", invalid)
        with self.assertRaises(Problem):
            self.store.export_portable_settings("codec", include_instructions=1)
        self.assertFalse(self.store.root.exists())

    def test_apply_token_pins_target_document_and_current_state(self):
        self.store.update_settings("codec", {"response_policy": "brief"})
        bundle = self.store.export_portable_settings("codec")
        preview = self.store.preview_portable_settings("mabel", bundle)
        token = preview["expected_current"]
        with self.assertRaisesRegex(Problem, "preview again"):
            self.store.apply_portable_settings("dexgpt", bundle, token)
        alternate = copy.deepcopy(bundle)
        alternate["settings"]["response_policy"] = "deliberate"
        with self.assertRaisesRegex(Problem, "preview again"):
            self.store.apply_portable_settings("mabel", alternate, token)
        self.store.update_settings("mabel", {"prompt": "A more recent draft."})
        with self.assertRaisesRegex(Problem, "preview again"):
            self.store.apply_portable_settings("mabel", bundle, token)
        self.assertEqual(self.store.settings("mabel")["response_policy"], "standard")
        self.assertNotEqual(self.store.settings("mabel")["prompt"], CAST["mabel"]["persona"])
