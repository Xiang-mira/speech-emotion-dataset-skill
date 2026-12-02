"""ZIP intake and independent review are tested with constructed PCM only."""

import hashlib
import io
import json
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from zipfile import ZipFile

from review.store import ReviewStore
from workspace.recordings import _PIPELINE, import_recordings, list_revisions, revision_path


def wav(seed, channels=1):
    stream = io.BytesIO()
    values = [seed * 100 + c * 1000 for c in range(channels)]
    frame = struct.pack("<" + "h" * channels, *values)
    with wave.open(stream, "wb") as output:
        output.setparams((channels, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(frame * 600)
    return stream.getvalue()


class RecordingImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.batch = self.root / "batch"
        self.batch.mkdir()
        fields = [
            ("A1", "互动", "对照", "灯亮了。", "开心", "P"),
            ("A2", "互动", "对照", "灯亮了。", "惊讶", "P"),
            ("N1", "普通", "中性", "开灯吧。", "中性", ""),
        ]
        document = {
            "schema_version": 1, "dataset_id": "proof",
            "metadata": {"title": "语音听审", "objective": "样本归位"},
            "config": {"labels": ["开心", "惊讶", "中性"], "pair_groups": ["对照"]},
            "samples": [
                {"sample_id": sid, "scene": scene, "group": group, "speaker_id": "S01",
                 "text": text, "intended_label": label, "cue": "自然朗读。", "pair_id": pair,
                 "audio": "audio/" + sid + ".wav"}
                for sid, scene, group, text, label, pair in fields
            ],
        }
        raw = json.dumps(document, ensure_ascii=False).encode()
        (self.batch / "dataset.json").write_bytes(raw)
        mapping = {"dataset_sha256": hashlib.sha256(raw).hexdigest(),
                   "task_ids": {"T-01": "A1", "T-02": "A2", "T-03": "N1"}}
        (self.batch / "recording-map.json").write_text(json.dumps(mapping), encoding="utf-8")

    def make_zip(self, items, *, more=()):
        path = self.root / "return.zip"
        with ZipFile(path, "w") as package:
            for name, sid, task, payload, changed_hash in items:
                package.writestr(name + ".wav", payload)
                sidecar = {
                    "task_id": task, "source_labels": {"样本编号": sid},
                    "audio_sha256": changed_hash or hashlib.sha256(payload).hexdigest(),
                }
                package.writestr(name + ".json", json.dumps(sidecar, ensure_ascii=False))
            for name, payload in more:
                package.writestr(name, payload)
        return path

    def full(self, channels=1):
        return self.make_zip([
            ("a/b/c/platform-01", "A1", "T-01", wav(1, channels), ""),
            ("a/b/c/platform-02", "", "T-02", wav(2), ""),
            ("audio/N1", "", "", wav(3), ""),
        ])

    def test_nested_sidecar_channel_and_review_original_evidence(self):
        archive = self.full(8)
        preview = import_recordings(self.batch, archive)
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(preview["samples_count"], 3)
        self.assertEqual(preview["required_channel_count"], 1)
        self.assertEqual(list_revisions(self.batch), [])
        self.assertFalse(import_recordings(self.batch, archive, commit=True)["ok"])
        result = import_recordings(self.batch, archive, commit=True, channel=3)
        self.assertTrue(result["ok"], result)
        project = revision_path(self.batch, result["revision"])
        self.assertEqual(Path(result["project_dir"]), project)
        self.assertEqual((project / "audio" / "A1.wav").read_bytes(), wav(1, 8))
        store = ReviewStore(project)
        self.assertTrue(store.show_text)
        self.assertEqual(store.rows["A1"]["channel"], "3")
        player = store.playback_path("A1")
        with wave.open(str(player), "rb") as sound:
            self.assertEqual(sound.getnchannels(), 1)
            self.assertEqual(sound.readframes(1), struct.pack("<h", 3100))
        player.write_bytes(wav(6))
        self.assertTrue(store.audio_error("A1"))

    def test_missing_conflict_multitake_and_traversal_are_reported(self):
        target = self.make_zip([
            ("nested/01", "A1", "T-02", wav(1), ""),
            ("nested/02", "A2", "", wav(2), ""),
            ("nested/03", "A2", "", wav(3), ""),
            ("nested/04", "N1", "", wav(4), "1" * 64),
        ])
        report = import_recordings(self.batch, target, commit=True)
        self.assertFalse(report["ok"])
        self.assertTrue(
            {"unmatched_wav", "duplicate_take", "audio_hash_mismatch", "missing_wav"}
            <= {item["code"] for item in report["errors"]}
        )
        self.assertEqual(list_revisions(self.batch), [])
        hostile = self.make_zip([], more=[("../escape.wav", wav(4))])
        report = import_recordings(self.batch, hostile, commit=True)
        self.assertFalse(report["ok"])
        self.assertIn("路径", report["errors"][0]["message"])
        self.assertFalse((self.root / "escape.wav").exists())

    def test_content_check_rejects_damaged_and_identical_wavs(self):
        archive = self.make_zip([
            ("nested/01", "A1", "", wav(1), ""),
            ("nested/02", "A2", "", wav(1), ""),
            ("nested/03", "N1", "", wav(2)[:-4], ""),
        ])
        report = import_recordings(self.batch, archive, commit=True)
        self.assertFalse(report["ok"])
        self.assertEqual({item["code"] for item in report["errors"]}, {"invalid_wav", "identical_wav"})
        self.assertEqual(list_revisions(self.batch), [])

    def test_approved_targets_follow_revision_without_changing_source_dataset(self):
        source = self.batch / "dataset.json"
        document = json.loads(source.read_bytes())
        document["config"]["total_quota"] = 99
        document["config"]["checkpoint"] = 2
        raw = json.dumps(document, ensure_ascii=False).encode()
        source.write_bytes(raw)
        profile = _PIPELINE.inspection_rules.confirm_profile(document, {"profile_id": "custom", "targets": {
            "total_quota": 3, "group_quotas": {"对照": 2, "中性": 1},
            "label_quotas": {"对照": {"开心": 1, "惊讶": 1}, "中性": {"中性": 1}},
            "pair_combinations": [["开心", "惊讶"]], "gold_quotas": {"中性": {"中性": 1}},
            "require_pair_target_labels": True,
        }})
        mapping_file = self.batch / "recording-map.json"
        mapping = json.loads(mapping_file.read_bytes())
        mapping.update(dataset_sha256=hashlib.sha256(raw).hexdigest(), acceptance_profile=profile)
        mapping_file.write_text(json.dumps(mapping), encoding="utf-8")
        release = self.batch / "release.json"
        release.write_text(json.dumps({"acceptance_profile": profile}), encoding="utf-8")
        result = import_recordings(self.batch, self.full(), commit=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(source.read_bytes(), raw)
        project = Path(result["project_dir"])
        new = json.loads((project / "dataset.json").read_bytes())
        self.assertEqual(new["config"]["total_quota"], 3)
        self.assertEqual(new["config"]["gold_quotas"], {"中性": {"中性": 1}})
        self.assertTrue(new["config"]["require_pair_target_labels"])
        self.assertEqual(new["config"]["checkpoint"], 2)
        self.assertEqual(json.loads((project / "recordings.json").read_bytes())["dataset_sha256"],
                         hashlib.sha256(raw).hexdigest())
        self.assertEqual(ReviewStore(project).checkpoint, 2)
        release.write_text(json.dumps({"acceptance_profile": {"id": "ser170-new"}}), encoding="utf-8")
        mismatch = import_recordings(self.batch, self.full())
        self.assertFalse(mismatch["ok"])
        self.assertIn("验收目标不一致", mismatch["errors"][0]["message"])

    def test_supplement_keeps_independent_origins_and_resets_affected_pair(self):
        first = import_recordings(self.batch, self.full(), commit=True)
        self.assertTrue(first["ok"], first)
        store = ReviewStore(first["project_dir"])
        self.assertIsNone(store.manager_summary()["agreement"])
        for sid, label in (("A1", "开心"), ("A2", "惊讶")):
            store.vote("r1", [{"sample_id": sid, "label": label}])
        store.vote("r1", [{"sample_id": "N1", "label": "", "quality": "uncertain", "note": "无法确认"}])
        store.finish("r1")
        self.assertNotIn("agreement", store.state("r2"))
        for sid, label in (("A1", "惊讶"), ("A2", "惊讶"), ("N1", "中性")):
            store.vote("r2", [{"sample_id": sid, "label": label}])
        store.finish("r2")
        agreement = store.manager_summary()["agreement"]
        self.assertEqual(agreement["both_valid"], 2)
        self.assertEqual(agreement["initial_agreement_rate"], 0.5)
        self.assertEqual(agreement["quality_disagreements"], 1)
        self.assertEqual(agreement["uncertain"], 1)
        self.assertEqual(agreement["confusion"]["开心"]["惊讶"], 1)
        self.assertEqual(agreement["by_scene"]["互动"]["both_valid"], 2)
        store.resolve("r1", {"sample_id": "A1", "label": "开心", "reason": "复听", "version": 0})
        store.resolve("r2", {"sample_id": "A1", "version": 1}, confirm=True)
        self.assertEqual(store.manager_summary()["agreement"]["covered_target_pairs"], 1)
        self.assertEqual(store.manager_summary()["agreement"]["initial_agreement_rate"], 0.5)
        replacement = self.make_zip([("补录/01", "A1", "T-01", wav(4, 8), "")])
        next_version = import_recordings(self.batch, replacement, commit=True, replace=True, channel=3)
        self.assertTrue(next_version["ok"], next_version)
        self.assertEqual(next_version["changed_samples"], ["A1"])
        self.assertEqual(len(list_revisions(self.batch)), 2)
        after = ReviewStore(next_version["project_dir"]).manager_summary()
        self.assertEqual(after["progress"], {"r1": {"submitted": 1}, "r2": {"submitted": 1}})
        self.assertEqual(store.manager_summary()["agreement"]["covered_target_pairs"], 1)


if __name__ == "__main__":
    unittest.main()
