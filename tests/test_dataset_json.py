import csv
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import wave

from test_pipeline import ROOT, csv_file, invoke_pipeline, pipeline
from test_review import ReviewError, ReviewStore


class DatasetJsonTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name)
        self.path = self.project / "dataset.json"
        self.final_csv = self.project / "final.csv"
        self.final_json = self.project / "dataset.final.json"
        self.profile = self.project / "profile.json"
        self.manifest = self.project / "manifest.jsonl"
        fixture = ROOT / "evals" / "fixtures" / "parcel-and-family-travel"
        _, rows = pipeline.read_csv(fixture / "collection.csv", pipeline.PLAN_FIELDS)
        config = pipeline.read_json(fixture / "config.json")
        config["scene_label_quotas"] = {
            "包裹送达": {"中性": 2, "开心": 1, "惊讶": 1},
            "家人出行": {"中性": 2, "开心": 1, "悲伤": 1},
        }
        config["scene_pair_combinations"] = {
            "包裹送达": [["开心", "惊讶"]],
            "家人出行": [["开心", "悲伤"]],
        }
        self.document = {
            "schema_version": 1, "dataset_id": "parcel-travel-test",
            "metadata": {"title": "家庭陪伴语音评测", "objective": "评测场景内语气区分"},
            "config": config, "samples": rows,
        }
        self.save_dataset()

    def save_dataset(self):
        self.path.write_text(json.dumps(self.document, ensure_ascii=False), encoding="utf-8")

    def command(self, name, *options):
        return invoke_pipeline([name, "--project", str(self.project), *map(str, options)])

    def write_wavs(self):
        for row in self.document["samples"]:
            path = self.project / row["audio"]
            path.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(path), "wb") as audio:
                audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                audio.writeframes(b"\x01\x00" * 80)

    def test_draft_check_and_scene_assignment(self):
        status, report = self.command("check")
        self.assertEqual(status, 0, report["errors"])
        self.assertEqual((report["records"], report["unique_texts"], report["pairs"]), (8, 6, 2))
        self.assertEqual(report["scene_intended_counts"], self.document["config"]["scene_label_quotas"])
        self.assertNotIn("readable_audio", report)

        rows = self.document["samples"]
        surprised = next(row for row in rows if row["intended_label"] == "惊讶")
        sad = next(row for row in rows if row["intended_label"] == "悲伤")
        surprised["intended_label"], sad["intended_label"] = sad["intended_label"], surprised["intended_label"]
        self.save_dataset()
        status, report = self.command("check")
        self.assertEqual(status, 1)
        self.assertEqual((report["records"], report["unique_texts"], report["pairs"]), (8, 6, 2))
        scene_quotas = [issue for issue in report["errors"] if issue["detail"].startswith("scene_label_quotas.")]
        self.assertEqual(len(scene_quotas), 2)
        self.assertTrue(all(len(issue["sample_ids"]) == 4 for issue in scene_quotas))
        self.assertEqual(sum(issue["code"] == "scene_pair_combinations" for issue in report["errors"]), 2)

        surprised["scene"] = "家人出行"
        self.save_dataset()
        self.assertIn("pair_scene", {issue["code"] for issue in self.command("check")[1]["errors"]})

    def test_invalid_json_takes_precedence_over_legacy_and_rejects_prefilled_gold(self):
        csv_file(self.project / "collection.csv", pipeline.PLAN_FIELDS, self.document["samples"])
        (self.project / "config.json").write_text(json.dumps(self.document["config"]), encoding="utf-8")
        self.path.write_text('{"schema_version":1, "schema_version":2}', encoding="utf-8")
        status, report = self.command("check")
        self.assertEqual(status, 1)
        self.assertIn("duplicate JSON key", report["errors"][0]["detail"])
        with self.assertRaises(ReviewError):
            ReviewStore(self.project)

        self.document["samples"][0]["human_label"] = self.document["samples"][0]["intended_label"]
        self.save_dataset()
        status, report = self.command("check")
        self.assertEqual(status, 1)
        self.assertIn("samples[0].human_label", report["errors"][0]["detail"])

    def test_preloaded_inspector_preserves_json_and_escapes_script_delimiters(self):
        self.document["metadata"]["title"] = "检查页 </script><script>sentinel()</script>"
        self.save_dataset()
        original = self.path.read_bytes()
        status, report = self.command("inspect", "--offline")
        self.assertEqual(status, 0, report["errors"])
        self.assertEqual(self.path.read_bytes(), original)
        viewer = Path(report["inspector_html"])
        payload = pipeline.read_inspector_payload(viewer)
        self.assertEqual(payload["dataset"], self.document)
        self.assertEqual(payload["sha"], hashlib.sha256(original).hexdigest())
        self.assertEqual(payload["report"]["dataset_sha256"], payload["sha"])
        self.assertEqual(payload["report"]["target_status"], "unconfirmed")
        self.assertEqual(payload["report"]["rule_version"], report["rule_version"])
        self.assertNotIn("<script>sentinel()", viewer.read_text(encoding="utf-8"))

    def test_incomplete_validation_does_not_approve_quota_or_text_coverage(self):
        self.document["config"]["scene_label_quotas"] = []
        self.save_dataset()
        status, report = self.command("check", "--acceptance-profile", "custom")
        self.assertEqual(status, 1)
        self.assertEqual(report["target_status"], "not_checked")
        self.assertEqual(report["checked"]["text"], "not_checked")
        self.assertIn("input_error", {item["code"] for item in report["errors"]})

    def test_fixed_merged_profile_detects_missing_item_even_if_embedded_goal_changes(self):
        demo = ROOT / "examples" / "public-170" / "dataset.json"
        self.document = pipeline.read_dataset(demo)
        config = self.document["config"]
        groups = config["group_quotas"]
        ordinary = next(group for group, count in groups.items() if count == 120)
        neutral = next(group for group, count in groups.items() if count == 20)
        paired = next(group for group, count in groups.items() if count == 30)
        for row in self.document["samples"]:
            if row["group"] == neutral:
                row["group"] = ordinary
        config["group_quotas"] = {ordinary: 140, paired: 30}
        config["new_recording_groups"] = [ordinary, paired]
        config["label_quotas"][ordinary]["中性"] = 20
        config["label_quotas"].pop(neutral)
        self.save_dataset()
        status, report = self.command("check", "--acceptance-profile", "ser170-merged")
        self.assertEqual(status, 0, report["errors"])
        self.assertEqual(report["target_status"], "matched")
        self.document["samples"].remove(next(row for row in self.document["samples"]
                                             if row["intended_label"] == "中性"))
        config["total_quota"] = 169
        config["group_quotas"][ordinary] = 139
        config["label_quotas"][ordinary]["中性"] = 19
        self.save_dataset()
        status, report = self.command("check", "--acceptance-profile", "ser170-merged")
        self.assertEqual(status, 1)
        self.assertEqual(report["target_status"], "mismatch")
        self.assertIn("quota_mismatch", {item["code"] for item in report["errors"]})

    def test_question_form_concentration_is_a_review_warning(self):
        rows = [
            {"sample_id": f"TEST{i}", "text": "这个还在这儿？" if i < 8 else "这一份放书桌吧。",
             "scene": "家居设备" if i % 2 else "物品查找", "group": "普通情绪",
             "speaker_id": f"SPK{1+i%2}", "pair_id": "", "intended_label": "惊讶" if i < 10 else "中性"}
            for i in range(30)
        ]
        report = {"warnings": []}
        pipeline.inspection_rules.collect_risks(rows, pipeline.normalized_text, report)
        matches = [item for item in report["warnings"] if item["code"] == "question_pattern_concentration"]
        self.assertEqual(len(matches), 1)
        self.assertIn("8/10", matches[0]["detail"])
        self.assertIn("0/20", matches[0]["detail"])
        self.assertEqual(matches[0]["sample_ids"], [f"TEST{i}" for i in range(8)])

    def test_existing_pair_needs_source_ids_without_reading_presets(self):
        self.document["samples"] = [row for row in self.document["samples"] if row["pair_id"] == "P01"]
        for row in self.document["samples"]:
            row.update(intended_label="", cue="", source_id=f"source-{row['sample_id']}")
        self.document["config"] = {
            "labels": ["开心", "惊讶"],
            "existing_recording_groups": ["包裹对照"],
            "pair_groups": ["包裹对照"],
        }
        self.save_dataset()
        status, report = self.command("check")
        self.assertEqual(status, 0, report["errors"])
        self.assertEqual(report["pairs"], 1)

        del self.document["samples"][0]["source_id"]
        self.save_dataset()
        status, report = self.command("check")
        self.assertEqual(status, 1)
        self.assertEqual([issue["code"] for issue in report["errors"]], ["source_unconfirmed"])

    def test_review_finalize_and_export_from_embedded_annotations(self):
        self.document["samples"][0].update(text="桌上还留着一袋开心果。", cue="把它当作「不必急」的日常提醒。")
        self.document["config"].update(forbid_label_words=True, check_cue_quotes=True)
        self.save_dataset()
        status, report = self.command("check")
        self.assertEqual(status, 0, report["errors"])
        self.assertTrue({"label_boundary_review", "cue_word_missing"} <= {item["code"] for item in report["warnings"]})
        self.write_wavs()
        self.assertEqual(self.command("audio")[0], 0)
        store = ReviewStore(self.project)
        votes = [{"sample_id": row["sample_id"], "label": row["intended_label"],
                  "quality": "pass", "note": ""} for row in self.document["samples"]]
        opposite = {"开心": "惊讶", "惊讶": "开心"}
        for vote in votes:
            if vote["sample_id"] in {"H003", "H004"}:
                vote["label"] = opposite[vote["label"]]
        for reviewer in ("r1", "r2"):
            store.vote(reviewer, votes)
            store.finish(reviewer)
        fields, judgments = store.export("r1")
        csv_file(self.final_csv, fields, judgments)

        status, report = self.command("finalize", "--final", self.final_csv)
        self.assertEqual(status, 0, report["errors"])
        self.assertEqual(report["finalized"], 8)
        final = pipeline.read_dataset(self.final_json)
        self.assertEqual(final["samples"], self.document["samples"])
        self.assertEqual(final["annotation_source"]["sha256"],
                         hashlib.sha256(self.final_csv.read_bytes()).hexdigest())
        annotations = {row["sample_id"]: row for row in final["annotations"]}
        self.assertEqual(annotations["H003"]["human_label"], "惊讶")
        self.assertIs(annotations["H003"]["initial_disagreement"], False)
        self.assertEqual(self.command("check", "--dataset", self.final_json)[0], 0)

        self.profile.write_text(json.dumps({"fields": {
            "id": "sample_id", "wav": "audio", "gold": "human_label", "target": "intended_label",
        }}), encoding="utf-8")
        status, report = self.command("export", "--dataset", self.final_json, "--profile", self.profile,
                                      "--out", self.manifest)
        self.assertEqual(status, 0, report["errors"])
        actual = {row["id"]: row for row in pipeline.read_jsonl(self.manifest)}
        self.assertEqual(actual["H003"]["gold"], "惊讶")
        self.assertEqual(actual["H003"]["target"], "开心")

        previous = self.final_json.read_bytes()
        csv_file(self.final_csv, fields, judgments[:-1])
        status, report = self.command("finalize", "--final", self.final_csv)
        self.assertEqual(status, 1)
        self.assertIn("missing_final", {issue["code"] for issue in report["errors"]})
        self.assertEqual(self.final_json.read_bytes(), previous)

    def test_recording_csv_uses_utf8_bom_and_excludes_gold(self):
        destination = self.project / "recording-list.csv"
        status, report = self.command("recording-list", "--out", destination)
        self.assertEqual(status, 0, report["errors"])
        self.assertEqual(report["exported"], 8)
        self.assertTrue(destination.read_bytes().startswith(b"\xef\xbb\xbf"))
        with destination.open(encoding="utf-8-sig", newline="") as source:
            rows = list(csv.DictReader(source))
        self.assertEqual(rows, self.document["samples"])
