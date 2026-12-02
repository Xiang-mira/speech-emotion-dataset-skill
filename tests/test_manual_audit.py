from contextlib import closing
import json
from tempfile import TemporaryDirectory
import unittest

from test_workspace import FIXTURE, ROSTER
from workspace.store import WorkspaceStore, json_bytes


class ManualAuditTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = WorkspaceStore(directory.name)
        self.content = FIXTURE.read_bytes()
        draft = self.store.import_dataset(self.content, "draft.json")
        self.sha = draft["sha"]
        self.store.confirm_profile(self.sha, {"profile_id": "custom"})

    def test_removing_a_unit_keeps_notes_without_blocking_release(self):
        self.assertTrue(self.store.preview(self.sha, ROSTER)["ready"])
        note = {"text": "revise", "note": "两条表达需要再比较"}
        active = self.store.save_audit(self.sha, {
            "selected_unit_ids": ["pair:P01", "pair:P01"],
            "notes": {"pair:P01": note},
        })["audit"]
        self.assertEqual(active["unit_ids"], ["pair:P01"])
        self.assertEqual(active["sample_count"], 2)
        self.assertFalse(self.store.preview(self.sha, ROSTER)["ready"])
        with self.assertRaisesRegex(ValueError, "样本或配对编号"):
            self.store.save_audit(self.sha, {"selected_unit_ids": ["sample:L02A"]})
        removed = self.store.save_audit(self.sha, {"selected_unit_ids": []})["audit"]
        self.assertEqual(removed["unit_ids"], [])
        self.assertEqual(removed["notes"]["pair:P01"]["note"], note["note"])
        self.assertTrue(self.store.preview(self.sha, ROSTER)["ready"])

    def test_legacy_automatic_queue_only_restores_actual_work(self):
        legacy = {
            "seed": "old", "percent": 20,
            "unit_ids": ["pair:P01", "pair:P02", "sample:L01"],
            "notes": {"pair:P02": {"text": "pass"}, "sample:L01": {"note": ""}},
        }
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE recent SET audit_json = ? WHERE sha = ?", (json_bytes(legacy), self.sha))
        migrated = self.store.get_dataset(self.sha)["audit"]
        self.assertEqual(migrated["selected_unit_ids"], ["pair:P02"])
        self.assertEqual(migrated["notes"]["pair:P02"]["text"], "pass")

    def test_archived_legacy_release_keeps_its_identifier_and_audit(self):
        batch, xlsx = self.store.release(self.sha, ROSTER)
        release_path = self.store.batch_path(batch) / "release.json"
        legacy = {
            "seed": "old", "percent": 20, "unit_ids": ["sample:L01"],
            "notes": {"sample:L01": {"text": "pass", "cue": "pass"}},
        }
        metadata = json.loads(release_path.read_bytes())
        metadata["audit"] = legacy
        frozen_metadata = json_bytes(metadata)
        release_path.write_bytes(frozen_metadata)
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE batches SET audit_json = ? WHERE batch_id = ?", (json_bytes(legacy), batch))
            db.execute("DELETE FROM recent WHERE sha = ?", (self.sha,))
        restored = self.store.import_dataset(self.content, "restored.json")
        self.assertEqual(restored["audit"], legacy)
        self.assertEqual(restored["released_batch"], batch)
        with self.assertRaisesRegex(ValueError, "已放行"):
            self.store.save_audit(self.sha, {"selected_unit_ids": []})
        self.assertEqual(self.store.release(self.sha, ROSTER), (batch, xlsx))
        self.assertEqual(release_path.read_bytes(), frozen_metadata)
