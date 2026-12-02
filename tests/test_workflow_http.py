"""Use distinct HTTP clients to exercise the managed recording handoff."""

import csv
import hashlib
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener
import wave
from zipfile import ZipFile

from workspace.handoff import import_for_inspection, publish_runtime
from workspace.server import AdminHandler, RoleHandler, Workspace


ROOT = Path(__file__).resolve().parents[1]
HEADERS = ["样本编号", "采集类型", "录制人", "性别", "录制文本", "语气要求", "表演提示", "人员编号"]


def listener(handler, workspace):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.workspace = workspace
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def client():
    return build_opener(HTTPCookieProcessor(CookieJar()))


class ManagedWorkflowTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Workspace(Path(directory.name))
        servers = [
            listener(AdminHandler, self.workspace),
            listener(RoleHandler, self.workspace),
        ]
        for server, _ in servers:
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        self.admin_url, self.review_url = [url for _, url in servers]
        self.workspace.review_origin = self.review_url
        self.admin = client()
        self.dataset_bytes = (ROOT / "examples/home-recording-list/dataset.json").read_bytes()
        self.dataset = json.loads(self.dataset_bytes)
        self.samples = self.dataset["samples"]
        self.roster = {sid: {"name": f"测试录制人 {number}", "gender": "女"}
                       for number, sid in enumerate(dict.fromkeys(row["speaker_id"] for row in self.samples), 1)}

    def request(self, client_, url, data=None, headers=None, status=200):
        h = dict(headers or {})
        if isinstance(data, dict):
            h["Content-Type"] = "application/json"
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        request = Request(url, data=data, headers=h)
        try:
            response = client_.open(request, timeout=15)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            self.assertEqual(response.status, status, (url.split("?")[0], raw[:1000]))
            return json.loads(raw) if response.headers.get_content_type() == "application/json" else raw

    def admin_request(self, path, data=None, status=200):
        return self.request(self.admin, self.admin_url + path, data,
                            {"X-Workspace-Action": "1", "X-Filename": "dataset.json"}, status)

    def archive(self):
        output = io.BytesIO()
        with ZipFile(output, "w") as zip_file:
            for number, row in enumerate(self.samples, 1):
                buffer = io.BytesIO()
                with wave.open(buffer, "wb") as wav:
                    wav.setparams((2, 2, 16000, 0, "NONE", "not compressed"))
                    wav.writeframes(struct.pack("<hh", 80 + number, -250 - number) * 1600)
                raw = buffer.getvalue()
                path = f"平台导出/现场/任务/track-{number}"
                zip_file.writestr(path + ".wav", raw)
                zip_file.writestr(path + ".json", json.dumps(
                    {"source_labels": {"样本编号": row["sample_id"]},
                     "audio_sha256": hashlib.sha256(raw).hexdigest()}, ensure_ascii=False))
        return output.getvalue()

    def test_automatic_import_links_exact_version_and_reuses_history(self):
        directory = self.workspace.store.root
        port = urlsplit(self.admin_url).port
        publish_runtime(directory, port, self.workspace.runtime_secret)
        first = import_for_inspection("dataset.json", directory, port, raw=self.dataset_bytes)
        second_bytes = self.dataset_bytes + b"\n"
        second = import_for_inspection("dataset.json", directory, port, raw=second_bytes)
        again = import_for_inspection("dataset.json", directory, port, raw=second_bytes)
        self.assertEqual(again["sha"], second["sha"])
        self.assertEqual([row["sha"] for row in self.workspace.store.list_history()],
                         [second["sha"], first["sha"]])
        with self.admin.open(first["url"], timeout=5) as page:
            self.assertEqual(urlsplit(page.geturl()).fragment, "dataset=" + first["sha"])
            self.assertIn(b'data-workspace="1"', page.read())
        saved = self.admin_request("/api/workspace/datasets/" + first["sha"])
        self.assertEqual(saved["dataset"], self.dataset)

    def test_xlsx_zip_two_reviews_and_verified_delivery(self):
        self.admin_request("/api/workspace/history", status=401)
        page = self.admin_request("/?key=" + self.workspace.admin_token)
        self.assertIn(b'data-workspace="1"', page)
        api = "/api/workspace"
        candidate = json.loads(self.dataset_bytes)
        candidate["config"]["total_quota"] = 5
        draft = self.admin_request(api + "/datasets", json.dumps(candidate, ensure_ascii=False).encode())
        prefix = api + "/datasets/" + draft["sha"]
        self.assertEqual(self.admin_request(api + "/history")["history"][0]["sha"], draft["sha"])
        self.assertFalse(self.admin_request(prefix + "/preview", {"roster": self.roster})["ready"])
        self.admin_request(prefix + "/release", {"roster": self.roster}, status=400)
        draft = self.admin_request(prefix + "/profile", {"profile_id": "custom", "targets": {"total_quota": 6}})
        self.assertEqual(draft["audit"]["unit_ids"], [])
        self.assertTrue(self.admin_request(prefix + "/preview", {"roster": self.roster})["ready"])
        draft = self.admin_request(prefix + "/audit", {"selected_unit_ids": ["pair:P01"]})
        self.assertEqual(draft["audit"]["sample_count"], 2)
        self.assertFalse(self.admin_request(prefix + "/preview", {"roster": self.roster})["ready"])
        audit = draft["audit"]
        notes = {unit: {"text": "pass", "cue": "pass", "contrast": "pass", "note": ""}
                 for unit in audit["unit_ids"]}
        self.admin_request(prefix + "/audit", {**audit, "notes": notes})
        preview = self.admin_request(prefix + "/preview", {"roster": self.roster})
        self.assertEqual(preview["header"], HEADERS)
        self.assertTrue(preview["ready"], preview["errors"])
        self.assertEqual(len(preview["rows"]), 6)
        release = self.admin_request(prefix + "/release", {"roster": self.roster})
        workbook = self.admin_request(release["workbook_url"])
        with ZipFile(io.BytesIO(workbook)) as archive:
            xml = archive.read("xl/worksheets/sheet1.xml").decode()
            self.assertIn("人员编号", xml)
            self.assertNotIn('xl/worksheets/sheet2.xml', archive.namelist())
        batch = api + "/batches/" + release["batch_id"]
        raw_zip = self.archive()
        preflight = self.admin_request(batch + "/archive?commit=0", raw_zip)
        self.assertEqual(preflight["required_channel_count"], 6, preflight)
        recorded = self.admin_request(batch + "/archive?commit=1&channel=1", raw_zip)
        self.assertTrue(recorded["ok"], recorded)
        current = self.admin_request(batch + "/status")["latest"]
        reviewers = {role: client() for role in ("r1", "r2")}
        urls = {role: link.split("?")[0] for role, link in current["review_links"].items()}
        self.request(reviewers["r1"], self.review_url + api + "/history", status=404)
        for role, actor in reviewers.items():
            self.request(actor, urls[role] + "api/state", status=401)
            self.assertIn(b"<html", self.request(actor, current["review_links"][role]).lower())
            initial = self.request(actor, urls[role] + "api/state")
            self.assertTrue(all("votes" not in row and "intended_label" not in row and "cue" not in row
                                for row in initial["samples"]))
            self.assertEqual(self.request(actor, urls[role] + "audio/" + self.samples[0]["sample_id"],
                                          headers={"Range":"bytes=0-3"}, status=206), b"RIFF")
        changed = self.samples[1]
        for role, actor in reviewers.items():
            for row in self.samples:
                label = "中性" if role == "r2" and row == changed else row["intended_label"]
                self.request(actor, urls[role] + "api/vote", {
                    "sample_id": row["sample_id"], "label": label, "quality": "pass", "note": "",
                })
            self.request(actor, urls[role] + "api/finish", {})
            if role == "r1":
                pending = self.admin_request(batch + "/status")["latest"]["stats"]
                self.assertIsNone(pending["agreement"])
                self.assertEqual(pending["progress"]["r2"]["submitted"], 0)
        summary = self.admin_request(batch + "/status")["latest"]["stats"]["agreement"]
        self.assertEqual((summary["both_valid"], summary["agree_valid"], summary["emotion_disagreements"]), (6, 5, 1))
        self.admin_request(batch + "/finalize", {"revision": recorded["revision"]}, status=400)
        issue = {"sample_id": changed["sample_id"], "label": changed["intended_label"],
                 "quality": "pass", "version": 0, "reason": "重复试听后确认"}
        self.request(reviewers["r1"], urls["r1"] + "api/propose", issue)
        self.request(reviewers["r2"], urls["r2"] + "api/confirm", {"sample_id": issue["sample_id"], "version": 1})
        profile = {"fields": {"sample_id": "sample_id", "audio": "audio", "human_label": "human_label"},
                   "required": ["sample_id", "audio", "human_label"], "audio_base": "manifest"}
        generated = self.admin_request(batch + "/finalize", {"revision": recorded["revision"], "profile": profile})
        files = {row["name"]: row["url"] for row in generated["artifacts"]}
        with ZipFile(io.BytesIO(self.admin_request(files["delivery.zip"]))) as delivery:
            packed_manifest = [json.loads(line) for line in delivery.read("manifest.jsonl").splitlines()]
            self.assertEqual(len(packed_manifest), 6)
            for row in packed_manifest:
                with wave.open(io.BytesIO(delivery.read(row["audio"])), "rb") as wav:
                    self.assertEqual(wav.getnchannels(), 2)
            final = json.loads(delivery.read("dataset.final.json"))
            self.assertEqual(final["config"]["total_quota"], 6)
            self.assertEqual(sum(item["initial_disagreement"] for item in final["annotations"]), 1)
        audit = self.admin_request(files["audit.csv"]).decode("utf-8-sig")
        self.assertGreater(len(list(csv.DictReader(io.StringIO(audit)))), 6)
        final_metrics = self.admin_request(batch + "/status")["latest"]["stats"]["agreement"]
        self.assertEqual((final_metrics["agree_valid"], final_metrics["valid_gold"]), (5, 6))


if __name__ == "__main__":
    unittest.main()
