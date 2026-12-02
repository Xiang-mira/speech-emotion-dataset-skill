from io import BytesIO
from pathlib import Path
import itertools
import json
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from workspace.store import WorkspaceStore
from workspace.xlsx import SHEET_NS


FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "home-recording-list" / "dataset.json"
PUBLIC_170 = FIXTURE.parents[1] / "public-170" / "dataset.json"
NS = {"x": SHEET_NS}
HEADERS = ["样本编号", "采集类型", "录制人", "性别", "录制文本", "语气要求", "表演提示", "人员编号"]
ROSTER = {"SPK01": {"name": "测试人员", "gender": "女"}}


def fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def passing_notes(record):
    return {key: {"text": "pass", "cue": "pass",
                  **({"contrast": "pass"} if key.startswith("pair:") else {})}
            for key in record["audit"]["unit_ids"]}


def table(book):
    with ZipFile(BytesIO(book)) as archive:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        styles = ET.fromstring(archive.read("xl/styles.xml"))
    rows = [[cell.findtext("x:is/x:t", "", NS) for cell in row]
            for row in sheet.findall("x:sheetData/x:row", NS)]
    return workbook, sheet, styles, rows


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = WorkspaceStore(self.root)

    def test_history_reopens_review_and_keeps_five_exact_versions(self):
        raw = FIXTURE.read_bytes()
        first = self.store.import_dataset(raw, "录制.json")
        first = self.store.confirm_profile(first["sha"], {"profile_id": "custom"})
        first = self.store.save_audit(first["sha"], {"selected_unit_ids": ["sample:L01"]})
        saved = self.store.save_audit(first["sha"], {"notes": passing_notes(first)})
        self.assertEqual(saved["status"], "passed")
        self.assertEqual(saved["audit"]["selected_unit_ids"], ["sample:L01"])
        reopened = WorkspaceStore(self.root).get_dataset(first["sha"])
        self.assertEqual(reopened["audit"], saved["audit"])
        self.store.import_dataset(encode(fixture()), "同名录制.json")
        self.store.import_dataset(raw, "复检.json")
        self.assertEqual(len(self.store.list_history()), 2)
        self.assertEqual(self.store.list_history()[0]["filename"], "复检.json")
        for n in range(6):
            revised = fixture()
            revised["metadata"]["title"] += str(n)
            self.store.import_dataset(encode(revised), "同名录制.json")
        self.assertEqual(len(self.store.list_history()), 5)
        self.assertNotIn(first["sha"], [item["sha"] for item in self.store.list_history()])
        with self.assertRaises(ValueError):
            self.store.import_dataset(b"not a dataset", "broken.json")
        self.assertEqual(len(self.store.list_history()), 5)

    def test_release_requires_the_audit_and_writes_eight_literal_columns(self):
        draft = fixture()
        draft["samples"][0]["sample_id"] = "0001"
        draft["samples"][0]["audio"] = "audio/0001.wav"
        saved = self.store.import_dataset(encode(draft), "draft.json")
        sha = saved["sha"]
        self.assertEqual(saved["audit"]["unit_ids"], [])
        self.assertFalse(self.store.preview(sha, ROSTER)["ready"])
        self.store.confirm_profile(sha, {"profile_id": "custom"})
        self.assertTrue(self.store.preview(sha, ROSTER)["ready"])
        saved = self.store.save_audit(sha, {"selected_unit_ids": ["sample:0001", "pair:P01"]})
        self.assertEqual(saved["audit"]["unit_ids"], ["sample:0001", "pair:P01"])
        self.assertEqual(saved["audit"]["sample_count"], 3)
        with self.assertRaisesRegex(ValueError, "待完成人工核对"):
            self.store.release(sha, ROSTER)
        self.store.save_audit(sha, {"notes": passing_notes(saved)})
        self.assertFalse(self.store.preview(sha, {})["ready"])
        self.store.save_audit(sha, {"notes": {"pair:P01": {"contrast": "revise", "note": "两个读法太相似"}}})
        with self.assertRaisesRegex(ValueError, "需修订"):
            self.store.release(sha, ROSTER)
        self.store.save_audit(sha, {"notes": {"pair:P01": {"contrast": "pass", "note": "复核通过"}}})
        roster = {"SPK01": {"name": "=测试录制人", "gender": "男"}}
        preview = self.store.preview(sha, roster)
        batch_id, data = self.store.release(sha, roster)
        self.assertEqual(self.store.release(sha, roster), (batch_id, data))
        self.assertEqual(self.store.get_dataset(sha)["status"], "released")
        self.assertEqual(self.store.list_batches()[0]["batch_id"], batch_id)
        release = self.store.batch_path(batch_id)
        self.assertEqual((release / "dataset.json").read_bytes(), encode(draft))
        self.assertEqual((release / "recording-list.xlsx").read_bytes(), data)
        recording_map = json.loads((release / "recording-map.json").read_bytes())
        self.assertEqual(recording_map["acceptance_profile"], self.store.get_dataset(sha)["profile"])
        self.assertEqual(recording_map["task_ids"]["0001"], "0001")
        self.assertEqual(recording_map["recording_rows"][1]["pair_id"], "P01")
        workbook, sheet, styles, rows = table(data)
        self.assertEqual([v.attrib["name"] for v in workbook.findall(".//x:sheet", NS)], ["录制清单"])
        self.assertEqual(rows, [HEADERS, *preview["rows"]])
        self.assertEqual(rows[1], ["0001", "中性录音", "=测试录制人", "男", draft["samples"][0]["text"],
                                   "中性", draft["samples"][0]["cue"], "SPK01"])
        self.assertTrue(all(cell.attrib["t"] == "inlineStr" for cell in sheet.findall(".//x:c", NS)))
        self.assertEqual(sheet.find("x:autoFilter", NS).attrib["ref"], "A1:H7")
        self.assertEqual(sheet.find(".//x:pane", NS).attrib["topLeftCell"], "A2")
        self.assertEqual(sheet.findtext(".//x:formula1", "", NS), '"男,女"')
        self.assertIsNotNone(styles.find(".//x:fgColor[@rgb='FF184F38']", NS))

        for n in range(5):
            later = fixture()
            later["metadata"]["title"] += str(n)
            self.store.import_dataset(encode(later), "later.json")
        with self.assertRaises(FileNotFoundError):
            self.store.get_dataset(sha)
        self.assertEqual(self.store.batch_path(batch_id), release)
        self.assertEqual(self.store.import_dataset(encode(draft), "reopened.json")["released_batch"], batch_id)

    def test_stock_audio_is_tracked_but_excluded_from_recording_sheet(self):
        draft = fixture()
        config = draft["config"]
        config["existing_recording_groups"] = ["存量ASR"]
        config["total_quota"] += 1
        config["group_quotas"]["存量ASR"] = 1
        config["scene_quotas"]["灯光状态"] += 1
        draft["samples"].append(dict(draft["samples"][0], sample_id="OLD01", audio="audio/OLD01.wav",
                                     group="存量ASR", intended_label="", cue="", source_id="source01",
                                     text="楼道最里面还有一道门。"))
        record = self.store.import_dataset(encode(draft), "draft.json")
        record = self.store.confirm_profile(record["sha"], {"profile_id": "custom"})
        prepared = self.store.save_audit(record["sha"], {"notes": passing_notes(record)})
        self.assertEqual(prepared["status"], "passed")
        batch_id, data = self.store.release(record["sha"], ROSTER)
        self.assertEqual(len(table(data)[3]), 7)
        mapping = json.loads((self.store.batch_path(batch_id) / "recording-map.json").read_bytes())
        self.assertEqual(mapping["stock_sample_ids"], ["OLD01"])
        self.assertNotIn("OLD01", mapping["task_ids"])

    def test_machine_errors_survive_review_and_prevent_release(self):
        draft = fixture()
        draft["samples"][2]["text"] = "门灯亮了。"
        record = self.store.import_dataset(encode(draft), "bad.json")
        self.assertTrue(record["check"]["errors"])
        self.store.save_audit(record["sha"], {"notes": passing_notes(record)})
        self.assertFalse(self.store.preview(record["sha"], ROSTER)["ready"])
        self.assertEqual(self.store.list_batches(), [])

    def test_structure_only_never_passes_formal_170_targets(self):
        public = json.loads(PUBLIC_170.read_bytes())
        small = {**public, "config": {"labels": public["config"]["labels"]},
                 "samples": public["samples"][:1]}
        record = self.store.import_dataset(encode(small), "truncated.json")
        self.assertEqual(record["check"]["target_status"], "unconfirmed")
        self.store.save_audit(record["sha"], {"notes": passing_notes(record)})
        self.assertFalse(self.store.preview(record["sha"], ROSTER)["ready"])
        checked = self.store.confirm_profile(record["sha"], {"profile_id": "ser170-demo"})
        self.assertEqual(checked["check"]["target_status"], "mismatch")
        self.assertTrue(checked["check"]["errors"])
        self.assertFalse(self.store.preview(record["sha"], ROSTER)["ready"])

    def test_public_demo_profile_confirms_counts_and_survives_reimport(self):
        content = PUBLIC_170.read_bytes()
        record = self.store.import_dataset(content, "public-170.json")
        approved = self.store.confirm_profile(record["sha"], {"profile_id": "ser170-demo"})
        self.assertEqual(approved["check"]["target_status"], "matched")
        self.assertFalse(approved["check"]["errors"])
        self.assertEqual((approved["check"]["records"], approved["check"]["unique_texts"],
                          approved["check"]["pairs"]), (170, 155, 15))
        reopened = self.store.import_dataset(content, "same.json")
        self.assertEqual(reopened["profile"], approved["profile"])

    def test_revision_rechecks_entire_changed_pair_and_keeps_unchanged_notes(self):
        draft = fixture()
        initial = self.store.import_dataset(encode(draft), "draft.json")
        initial = self.store.confirm_profile(initial["sha"], {"profile_id": "custom"})
        initial = self.store.save_audit(initial["sha"], {"selected_unit_ids": ["pair:P01", "pair:P02"]})
        self.store.save_audit(initial["sha"], {"notes": passing_notes(initial)})
        self.store.release(initial["sha"], ROSTER)
        draft["samples"][1]["cue"] = "用轻快的声音招呼家人。"
        revised = self.store.import_dataset(encode(draft), "revised.json")
        self.assertNotEqual(revised["sha"], initial["sha"])
        self.assertEqual(revised["status"], "passed")
        self.assertIsNone(revised["released_batch"])
        self.assertEqual(revised["audit"]["unit_ids"], [])
        self.assertNotIn("pair:P01", revised["audit"]["notes"])
        self.assertEqual(revised["audit"]["notes"]["pair:P02"]["contrast"], "pass")
        event = next(row for row in revised["check"]["warnings"] if row["code"] == "revision_needs_review")
        self.assertEqual(event["sample_ids"], ["L02A", "L02B"])
        self.store.confirm_profile(revised["sha"], {"profile_id": "custom"})
        self.assertTrue(self.store.preview(revised["sha"], ROSTER)["ready"])
        self.store.save_audit(revised["sha"], {"selected_unit_ids": ["pair:P01"]})
        preview = self.store.preview(revised["sha"], ROSTER)
        self.assertFalse(preview["ready"])
        self.assertEqual(preview["errors"], ["待完成人工核对：pair:P01"])
        reopened = self.store.import_dataset(encode(draft), "same-revision.json")
        self.assertIn(event, reopened["check"]["warnings"])
        self.assertEqual(reopened["audit"]["unit_ids"], ["pair:P01"])

    def test_170_row_xlsx_preserves_approved_identity_text_and_order(self):
        labels = ["开心", "悲伤", "愤怒", "害怕", "厌恶", "惊讶"]
        rows = []

        def add(label, pair="", wording=""):
            i = len(rows) + 1
            rows.append({"sample_id": f"ER{i:04d}", "scene": "拟造项目", "group": "对照" if pair else "单句",
                         "speaker_id": "SPK01", "text": wording or f"房间门上贴的是第{i}号记事纸。",
                         "pair_id": pair, "intended_label": label, "cue": "按照当前语气平稳控制音量。",
                         "audio": f"audio/ER{i:04d}.wav"})

        for label in labels:
            for _ in range(20):
                add(label)
        for _ in range(20):
            add("中性")
        for n, combo in enumerate(itertools.combinations(labels, 2), start=1):
            for label in combo:
                add(label, f"P{n:02d}", f"第{n}个托盘先放在柜子左边。")
        draft = {"schema_version": 1, "dataset_id": "synthetic-170", "metadata": {"title": "构造测试",
                 "objective": "校验八列录制清单的较大批次"}, "config": {"labels": [*labels, "中性"],
                 "total_quota": 170, "group_quotas": {"对照": 30, "单句": 140},
                 "label_quotas": {"单句": {label: 20 for label in (*labels, "中性")},
                                  "对照": dict.fromkeys(labels, 5)},
                 "new_recording_groups": ["单句", "对照"],
                 "pair_groups": ["对照"]}, "samples": rows}
        record = self.store.import_dataset(encode(draft), "synthetic.json")
        self.assertTrue(record["check"]["ok"])
        record = self.store.confirm_profile(record["sha"], {"profile_id": "custom"})
        self.store.save_audit(record["sha"], {"notes": passing_notes(record)})
        _, book = self.store.release(record["sha"], ROSTER)
        _, sheet, _, actual = table(book)
        self.assertEqual(sheet.find("x:autoFilter", NS).attrib["ref"], "A1:H171")
        self.assertEqual(len(actual), 171)
        self.assertEqual([row[0] for row in actual[1:]], [row["sample_id"] for row in rows])
        self.assertEqual([row[4] for row in actual[1:]], [row["text"] for row in rows])


if __name__ == "__main__":
    unittest.main()
