import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from cast_desk.production_groups import MAX_PRODUCTIONS, ProductionGroups
from cast_desk.studio import Problem, Studio, canonical_wav


class ProductionGroupTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.studio = Studio(home.name)
        self.ready = self.studio.add_scene("Existing Ready")["id"]
        ready_line = self.studio.add_line(self.ready, "projector", "Private fixture dialogue.", 0)["lines"][0]["id"]
        self.take = self.studio.import_take(ready_line, "Private fixture dialogue.", canonical_wav(b"\x01\x00" * 2400))
        self.open = self.studio.add_scene("Still drafting")["id"]
        self.open_line = self.studio.add_line(self.open, "codec", "Unrecorded fixture dialogue.", 100)["lines"][0]["id"]
        self.empty = self.studio.add_scene("No lines yet")["id"]

    def test_migrates_without_grouping_existing_scenes_and_lists_read_only(self):
        before = self.studio.scene(self.ready)
        group_store = ProductionGroups(self.studio)
        # The list includes legacy ungrouped scenes but never creates a project or writes on read.
        db_after_migration = self.studio.db.read_bytes()
        result = group_store.list()
        self.assertEqual(result["productions"], [])
        catalog = {row["id"]: row for row in result["scenes"]}
        self.assertIn("the-empty-box", catalog)
        self.assertEqual(catalog[self.ready], {
            "id": self.ready, "title": "Existing Ready", "state": "ready", "line_count": 1, "ready_count": 1,
        })
        self.assertEqual(catalog[self.open]["state"], "incomplete")
        self.assertEqual(catalog[self.empty]["state"], "incomplete")
        self.assertEqual(catalog[self.empty]["line_count"], 0)
        self.assertNotIn("fixture dialogue", repr(result))
        self.assertNotIn(self.take, repr(result))
        self.assertEqual(self.studio.scene(self.ready), before)
        self.assertEqual(self.studio.db.read_bytes(), db_after_migration)
        self.assertEqual(ProductionGroups(self.studio).list(), result)

    def test_order_shared_reference_and_exact_revision(self):
        store = ProductionGroups(self.studio)
        original = store.create("  Broadcast assembly  ", [self.open, self.ready])
        other = store.create("Retake notes", [self.ready])
        self.assertEqual(original["name"], "Broadcast assembly")
        self.assertEqual([row["id"] for row in original["scenes"]], [self.open, self.ready])
        updated = store.update(original["id"], original["revision"], "Evening replay", [self.ready, self.open, self.empty])
        self.assertNotEqual(original["revision"], updated["revision"])
        self.assertEqual([row["id"] for row in updated["scenes"]], [self.ready, self.open, self.empty])
        loaded = ProductionGroups(self.studio).list()["productions"]
        self.assertEqual(loaded, [updated, other])

    def test_stale_edit_or_delete_never_replaces_newer_configuration(self):
        store = ProductionGroups(self.studio)
        initial = store.create("Original", [self.ready])
        group = store.update(initial["id"], initial["revision"], "Updated", [self.open])
        with self.assertRaisesRegex(Problem, "changed"):
            store.update(initial["id"], initial["revision"], "Wrong", [self.ready])
        with self.assertRaisesRegex(Problem, "changed"):
            store.delete(initial["id"], initial["revision"])
        self.assertEqual(store.list()["productions"], [group])
        # ABA: returning to an earlier name/order must not resurrect its token.
        group = store.update(group["id"], group["revision"], "Original", [self.ready])
        self.assertNotEqual(group["revision"], initial["revision"])

    def test_deletion_only_removes_group_and_its_associations(self):
        store = ProductionGroups(self.studio)
        selected = store.create("First assembly", [self.ready, self.open])
        remaining = store.create("Alternate assembly", [self.open])
        original = self.studio.scene(self.ready)
        original_wav = self.studio.wav(self.take)
        self.assertEqual(store.delete(selected["id"], selected["revision"]), {"deleted": True, "id": selected["id"]})
        self.assertEqual(store.list()["productions"], [remaining])
        self.assertEqual(self.studio.scene(self.ready), original)
        self.assertEqual(self.studio.wav(self.take), original_wav)
        self.assertEqual({r["id"] for r in self.studio.scenes()}, {"the-empty-box", self.ready, self.open, self.empty})

    def test_groups_observe_live_scene_readiness_and_keep_missing_reference(self):
        store = ProductionGroups(self.studio)
        group = store.create("Collection", [self.open, self.empty])
        self.studio.import_take(self.open_line, "Completed fixture.", canonical_wav(b"\x01\x00" * 2400))
        with self.studio.connect() as db:
            db.execute("DELETE FROM scene WHERE id=?", (self.empty,))  # external/legacy inconsistent store
        current, = store.list()["productions"]
        self.assertEqual(current["revision"], group["revision"])
        self.assertEqual([row["state"] for row in current["scenes"]], ["ready", "missing"])
        self.assertEqual(current["scenes"][1]["id"], self.empty)
        repair = store.update(current["id"], current["revision"], "Collection", [self.open])
        self.assertEqual([row["state"] for row in repair["scenes"]], ["ready"])

    def test_ready_counts_exclude_archived_lines_and_unapproved_standins(self):
        store = ProductionGroups(self.studio)
        store.create("State reporting", [self.ready, self.open])
        with self.studio.connect() as db:
            db.execute("UPDATE take SET source='Synthetic fixture · not approved' WHERE id=?", (self.take,))
        scene = self.studio.scene(self.open)
        self.studio.edit_scene(self.open, scene["edit_revision"], "remove", self.open_line)
        result = store.list()["productions"][0]["scenes"]
        self.assertEqual([(x["line_count"], x["ready_count"], x["state"]) for x in result],
                         [(1, 0, "incomplete"), (0, 0, "incomplete")])

    def test_unsafe_or_invalid_updates_are_atomic(self):
        store = ProductionGroups(self.studio)
        group = store.create("Zulu", [self.ready])
        for scenes in ([self.ready, self.ready], ["not-found"], ["../outside"], [self.ready] * 25, "not-a-list"):
            with self.subTest(scenes=scenes):
                with self.assertRaises(Problem):
                    store.update(group["id"], group["revision"], "Balanced", scenes)
        for name in ("", "a" * 91, "Twice\nHere", "zULU"):
            with self.subTest(name=name):
                with self.assertRaises(Problem):
                    store.create(name, [])
        self.assertEqual(store.list()["productions"], [group])

    def test_chapter_cli_uses_named_production_without_mutating_store(self):
        store = ProductionGroups(self.studio)
        self.studio.import_take(self.open_line, "Completed fixture.", canonical_wav(b"\x02\x00" * 2400))
        group = store.create("Saved edit decision", [self.open, self.ready])
        before = self.studio.db.read_bytes()
        out = self.studio.root / "fixture-delivery"
        command = [sys.executable, "-m", "cast_desk.chapter_export", "--data", str(self.studio.root),
                   "--production", group["name"], "--output", str(out)]
        result = subprocess.run(command + ["--max-new", "1"], timeout=12, text=True, capture_output=True, check=True)
        self.assertFalse(json.loads(result.stdout)["complete"])
        self.assertEqual(self.studio.db.read_bytes(), before)
        plan = json.loads((out / "plan.json").read_text())
        self.assertEqual(plan["production"], {k: group[k] for k in ("id", "name", "revision")})
        self.assertEqual([row["scene_id"] for row in plan["chapters"]], [self.open, self.ready])
        by_id = [group["id"] if value == group["name"] else value for value in command]
        result = subprocess.run(by_id + ["--resume"], timeout=12, text=True, capture_output=True, check=True)
        self.assertTrue(json.loads(result.stdout)["complete"])
        self.assertEqual(self.studio.db.read_bytes(), before)
        self.assertTrue((out / "manifest.json").is_file())
        store.update(group["id"], group["revision"], group["name"], [self.ready, self.open])
        result = subprocess.run(command + ["--resume"], timeout=12, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("changed", result.stderr)
        self.assertEqual(json.loads((out / "plan.json").read_text()), plan)

    def test_production_cli_does_not_migrate_or_accept_conflicting_selection(self):
        before = self.studio.db.read_bytes()
        out = Path(self.studio.root) / "no-export"
        command = [sys.executable, "-m", "cast_desk.chapter_export", "--data", str(self.studio.root),
                   "--production", "No production", "--output", str(out)]
        missing = subprocess.run(command, timeout=12, text=True, capture_output=True)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("No production library", missing.stderr)
        conflicting = subprocess.run(command + [self.ready], timeout=12, text=True, capture_output=True)
        self.assertEqual(conflicting.returncode, 2)
        self.assertIn("not both", conflicting.stderr)
        self.assertEqual(self.studio.db.read_bytes(), before)
        self.assertFalse(out.exists())

    def test_private_store_isolation_and_bounded_groups(self):
        store = ProductionGroups(self.studio)
        for i in range(MAX_PRODUCTIONS):
            store.create(f"Fixture {i}", [])
        with self.assertRaisesRegex(Problem, str(MAX_PRODUCTIONS)):
            store.create("Overflow", [])
        with tempfile.TemporaryDirectory() as home:
            isolated = ProductionGroups(Studio(home))
            self.assertEqual(isolated.list()["productions"], [])
