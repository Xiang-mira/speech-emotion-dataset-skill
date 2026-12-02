"""Persist recording workspace drafts, manual reviews, and released batches."""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
import json
from pathlib import Path, PureWindowsPath
import re
import sqlite3
import tempfile

from .xlsx import HEADERS, recording_xlsx, text_problem

SKILL_PIPELINE = (Path(__file__).resolve().parents[1] / "skills"
                  / "speech-emotion-dataset" / "scripts" / "pipeline.py")
_SPEC = importlib.util.spec_from_file_location("recording_workspace_pipeline", SKILL_PIPELINE)
pipeline = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(pipeline)
MAX_HISTORY = 5
MAX_DATASET_BYTES = 8 * 1024 * 1024
AUDIT_FIELDS = ("text", "cue", "contrast")
SCHEMA = """
CREATE TABLE IF NOT EXISTS recent (
    sha TEXT PRIMARY KEY, raw BLOB NOT NULL, filename TEXT NOT NULL, check_json TEXT NOT NULL,
    audit_json TEXT NOT NULL, imported_at TEXT NOT NULL, sequence INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY, sha TEXT NOT NULL, title TEXT NOT NULL, created_at TEXT NOT NULL,
    audit_json TEXT NOT NULL
);
"""


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def sample_unit(row):
    return f"pair:{row['pair_id']}" if row["pair_id"] else f"sample:{row['sample_id']}"


def seeded_order(seed, key):
    value = 2166136261
    for byte in (seed + "\0" + key).encode("utf-8"):
        value = ((value ^ byte) * 16777619) & 0xffffffff
    return value, key


def warning(report, code, detail, rows):
    report["warnings"].append({"code": code, "detail": detail,
                               "sample_ids": list(dict.fromkeys(row["sample_id"] for row in rows))})


def draft_warnings(dataset, report):
    samples = dataset["samples"]
    existing = dataset["config"].get("existing_recording_groups", [])
    if not isinstance(existing, list):
        existing = []
    missing = [row for row in samples if row["group"] not in existing and not row["cue"].strip()]
    if missing:
        warning(report, "missing_cue", "新录任务缺少表演提示，录制前补齐。", missing)

    previous = defaultdict(list)
    for row in samples:
        normalized = pipeline.normalized_text(row["text"])
        if len(normalized) < 8:
            continue
        grams = frozenset(normalized[n:n + 2] for n in range(len(normalized) - 1))
        candidates = {item[0]["sample_id"]: item for gram in grams for item in previous[gram]}
        similar = []
        for other, key, other_grams in candidates.values():
            if key == normalized or (row["pair_id"] and row["pair_id"] == other["pair_id"]):
                continue
            overlap = len(grams & other_grams)
            if 5 * overlap >= 4 * (len(grams) + len(other_grams) - overlap):
                similar.append(other)
        if similar:
            warning(report, "near_duplicate", "组外中文二元字组相似度达到 80%，请核对是否重复考查。", [row, *similar])
        for gram in grams:
            previous[gram].append((row, normalized, grams))

    prefixes = defaultdict(list)
    by_label = defaultdict(list)
    scene_sizes = Counter(row["scene"] for row in samples)
    speakers = {row["speaker_id"] for row in samples if row["speaker_id"]}
    for row in samples:
        key = pipeline.normalized_text(row["text"])
        if len(key) >= 8:
            prefixes[(row["scene"], key[:4])].append(row)
        if row["intended_label"] and row["speaker_id"]:
            by_label[row["intended_label"]].append(row)
    for (scene, prefix), rows in prefixes.items():
        if len(rows) >= 4 and len(rows) * 4 >= scene_sizes[scene]:
            warning(report, "template_concentration", f"「{scene}」有 {len(rows)} 条以「{prefix}」开头，请核对句式覆盖。", rows)
    if len(speakers) > 1:
        for label, rows in by_label.items():
            if len(rows) >= 3 and len({row["speaker_id"] for row in rows}) == 1:
                warning(report, "speaker_concentration", f"「{label}」样本集中于同一说话人，请核对录制设计。", rows)


def inspection(root, dataset):
    report = {"errors": [], "warnings": [], "records": len(dataset["samples"])}
    rows = dataset["samples"]
    try:
        pipeline.inventory(root, rows, report)
        pipeline.check_design(dataset["config"], rows, report, enforce_scene=True)
    except (ValueError, RuntimeError, OSError) as exc:
        pipeline.issue(report, "input_error", str(exc))
    draft_warnings(dataset, report)
    report["ok"] = not report["errors"]
    return report


def audit_units(dataset, seed, percent, risk_ids):
    rows = dataset["samples"]
    groups = defaultdict(set)
    for row in rows:
        groups[(row["scene"], row["intended_label"])].add(sample_unit(row))
    ordered = sorted({sample_unit(row) for row in rows}, key=lambda key: seeded_order(seed, key))
    position = {key: i for i, key in enumerate(ordered)}
    mandatory = {sample_unit(row) for row in rows if row["pair_id"] or row["sample_id"] in risk_ids}
    for members in sorted(groups.values(), key=lambda values: min(position[key] for key in values)):
        if mandatory.isdisjoint(members):
            mandatory.add(min(members, key=position.get))
    remaining = [key for key in ordered if key not in mandatory]
    extra = (len(remaining) * percent + 99) // 100
    mandatory.update(remaining[:extra])
    return [key for key in ordered if key in mandatory]


def normalize_audit(sha, dataset, check, current, changes):
    if not isinstance(changes, dict):
        raise ValueError("人工抽检记录须为对象")
    seed = changes.get("seed", current.get("seed", sha[:12]))
    percent = changes.get("percent", current.get("percent", 20))
    if (not isinstance(seed, str) or not seed.strip() or len(seed) > 128
            or text_problem(seed) or type(percent) is not int or not 0 <= percent <= 100):
        raise ValueError("抽检 Seed 须为非空文本，比例须为 0 到 100 的整数")
    raw_risks = changes.get("risk_ids", current.get("risk_ids", []))
    known_ids = {row["sample_id"] for row in dataset["samples"]}
    if (not isinstance(raw_risks, list)
            or not all(isinstance(value, str) and value in known_ids for value in raw_risks)):
        raise ValueError("风险编号必须来自当前版本的数据集")
    risk_ids = sorted(set(raw_risks) | {sid for event in check["warnings"] for sid in event["sample_ids"]})
    notes = {**current.get("notes", {})}
    known_units = {sample_unit(row) for row in dataset["samples"]}
    submitted = changes.get("notes", {})
    if not isinstance(submitted, dict):
        raise ValueError("抽检意见须为对象")
    for key, note in submitted.items():
        if key not in known_units or not isinstance(note, dict):
            raise ValueError("抽检意见必须对应当前版本的样本或配对")
        existing = notes.get(key, {})
        fields = {field: note.get(field, existing.get(field, "")) for field in AUDIT_FIELDS}
        if any(value not in ("", "pass", "revise") for value in fields.values()):
            raise ValueError("抽检结论须为通过、需修订或待核对")
        remark = note.get("note", existing.get("note", ""))
        if not isinstance(remark, str) or len(remark) > 4000 or text_problem(remark):
            raise ValueError("抽检备注须为 4000 字以内的有效文本")
        notes[key] = dict(fields, note=remark)
    return {"seed": seed, "percent": percent, "risk_ids": risk_ids,
            "unit_ids": audit_units(dataset, seed, percent, set(risk_ids)), "notes": notes}


def carry_audit(previous, dataset, check):
    if previous is None:
        return {}
    prior, prior_audit = previous
    old_units, units = defaultdict(list), defaultdict(list)
    for row in prior["samples"]:
        old_units[sample_unit(row)].append(row)
    for row in dataset["samples"]:
        units[sample_unit(row)].append(row)
    same_audit_context = (prior["metadata"]["objective"] == dataset["metadata"]["objective"]
                          and prior["config"].get("labels") == dataset["config"].get("labels"))
    unchanged = {unit for unit, rows in units.items() if same_audit_context and rows == old_units.get(unit)}
    affected = [row for unit, rows in units.items() if unit not in unchanged for row in rows]
    if affected:
        warning(check, "revision_needs_review", "此版本的台词、对照、录制信息或目标有变更，请重新核对涉及的样本和整组。", affected)
    return {"seed": prior_audit["seed"], "percent": prior_audit["percent"],
            "risk_ids": [row["sample_id"] for row in dataset["samples"]
                         if row["sample_id"] in prior_audit["risk_ids"]],
            "notes": {unit: note for unit, note in prior_audit["notes"].items() if unit in unchanged}}


def audit_problems(audit):
    notes = audit["notes"]
    needs_revision = [key for key, entry in notes.items()
                      if any(entry.get(field) == "revise" for field in AUDIT_FIELDS)]
    pending = []
    for key in audit["unit_ids"]:
        fields = AUDIT_FIELDS if key.startswith("pair:") else AUDIT_FIELDS[:2]
        if key not in needs_revision and any(notes.get(key, {}).get(field) != "pass" for field in fields):
            pending.append(key)
    problems = []
    if needs_revision:
        problems.append("有需修订的人工意见：" + "、".join(needs_revision))
    if pending:
        problems.append("待完成人工核对：" + "、".join(pending))
    return problems


def recording_rows(dataset, roster):
    if not isinstance(roster, dict):
        raise ValueError("录制人员对照表须为对象")
    existing = dataset["config"].get("existing_recording_groups", [])
    if not isinstance(existing, list):
        existing = []
    tasks = [row for row in dataset["samples"] if row["group"] not in existing]
    roster_values, errors = {}, []
    for person in sorted({row["speaker_id"] for row in tasks}):
        entry = roster.get(person)
        if not person or not isinstance(entry, dict):
            errors.append(f"请填写录制人员：{person or '未分配人员编号'}")
            continue
        name, gender = entry.get("name"), entry.get("gender")
        if not isinstance(name, str) or not name.strip() or text_problem(name):
            errors.append(f"请填写有效录制人姓名：{person}")
            name = ""
        if gender not in ("男", "女"):
            errors.append(f"请按模板填写性别：{person}")
            gender = ""
        roster_values[person] = {"name": name.strip(), "gender": gender}

    rows, mapping = [], []
    if not tasks:
        errors.append("当前数据集没有新录任务")
    for sample in tasks:
        sid, person = sample["sample_id"], sample["speaker_id"]
        voice = sample["intended_label"]
        if sample["pair_id"]:
            kind = "同句对照"
        elif voice == "中性":
            kind = "中性录音"
        else:
            kind = "普通情绪录音"
        name = roster_values.get(person, {}).get("name", "")
        gender = roster_values.get(person, {}).get("gender", "")
        row = [sid, kind, name, gender, sample["text"], voice, sample["cue"], person]
        for column, value in zip(HEADERS, row):
            if problem := text_problem(value):
                errors.append(f"{sid} 的「{column}」{problem}")
        if not voice.strip() or not sample["cue"].strip():
            errors.append(f"{sid} 缺少语气要求或表演提示")
        rows.append(row)
        mapping.append({"sample_id": sid, "speaker_id": person, "recorder_name": name, "gender": gender,
                        "audio": sample["audio"], "pair_id": sample["pair_id"]})
    return rows, mapping, roster_values, errors


class WorkspaceStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.batches = self.root / "batches"
        self.batches.mkdir(parents=True, exist_ok=True)
        self.dbpath = self.root / "workspace.sqlite3"
        with closing(self.connect()) as db, db:
            db.executescript(SCHEMA)

    def connect(self):
        db = sqlite3.connect(self.dbpath, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def _read(self, db, sha):
        row = db.execute("SELECT * FROM recent WHERE sha = ?", (sha,)).fetchone()
        if row is None:
            raise FileNotFoundError("最近记录中找不到该版本，请重新导入原 JSON")
        return row

    def _record(self, db, row):
        dataset, audit, check = map(json.loads, (row["raw"], row["audit_json"], row["check_json"]))
        released = db.execute("SELECT batch_id FROM batches WHERE sha = ? AND audit_json = ? "
                              "ORDER BY created_at DESC, batch_id DESC LIMIT 1",
                              (row["sha"], row["audit_json"])).fetchone()
        if check["errors"] or "annotations" in dataset:
            status = "blocked"
        elif audit_problems(audit):
            status = "pending"
        else:
            status = "released" if released else "passed"
        return {"sha": row["sha"], "filename": row["filename"], "dataset": dataset,
                "audit": audit, "check": check, "status": status,
                "released_batch": released["batch_id"] if released else None,
                "imported_at": row["imported_at"]}

    def _prior_revision(self, db, dataset_id):
        for row in db.execute("SELECT raw, audit_json FROM recent ORDER BY sequence DESC"):
            prior = json.loads(row["raw"])
            if prior["dataset_id"] == dataset_id:
                return prior, json.loads(row["audit_json"])
        for row in db.execute("SELECT batch_id, audit_json FROM batches ORDER BY created_at DESC, batch_id DESC"):
            try:
                prior = json.loads((self.batch_path(row["batch_id"]) / "dataset.json").read_bytes())
            except (OSError, ValueError):
                continue
            if prior.get("dataset_id") == dataset_id:
                return prior, json.loads(row["audit_json"])
        return None

    def list_history(self):
        with closing(self.connect()) as db:
            records = [self._record(db, row) for row in db.execute("SELECT * FROM recent ORDER BY sequence DESC")]
        return [{"sha": row["sha"], "filename": row["filename"], "status": row["status"],
                 "released_batch": row["released_batch"], "imported_at": row["imported_at"],
                 "dataset_id": row["dataset"]["dataset_id"], "title": row["dataset"]["metadata"]["title"],
                 "samples": len(row["dataset"]["samples"])} for row in records]

    def list_batches(self):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute(
                "SELECT batch_id, sha, title, created_at FROM batches ORDER BY created_at DESC, batch_id DESC")]

    def import_dataset(self, raw, filename):
        if not raw or len(raw) > MAX_DATASET_BYTES:
            raise ValueError("待录 JSON 须为非空文件，最大 8 MiB")
        if not isinstance(filename, str) or not filename:
            raise ValueError("请提供 JSON 文件名")
        filename = PureWindowsPath(filename).name
        if not filename or text_problem(filename):
            raise ValueError("JSON 文件名无效")
        sha = sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory(dir=self.root) as temporary:
            path = Path(temporary) / "dataset.json"
            import_root = path.parent
            path.write_bytes(raw)
            try:
                dataset = pipeline.read_dataset(path)
                # Reject isolated Unicode surrogates before creating persistent state.
                json_bytes(dataset)
            except (UnicodeError, ValueError, RecursionError) as exc:
                raise ValueError(f"无法解析数据集 JSON：{exc}") from exc
            report = inspection(import_root, dataset)

        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT audit_json, check_json FROM recent WHERE sha = ?", (sha,)).fetchone()
            if previous:
                current_audit = json.loads(previous["audit_json"])
                report["warnings"].extend(item for item in json.loads(previous["check_json"])["warnings"]
                                          if item["code"] == "revision_needs_review")
            else:
                released = db.execute("SELECT audit_json FROM batches WHERE sha = ? "
                                      "ORDER BY created_at DESC, batch_id DESC LIMIT 1", (sha,)).fetchone()
                current_audit = (json.loads(released["audit_json"]) if released else
                                 carry_audit(self._prior_revision(db, dataset["dataset_id"]), dataset, report))
            audit = normalize_audit(sha, dataset, report, current_audit, {})
            sequence = db.execute("SELECT COALESCE(MAX(sequence), 0) + 1 FROM recent").fetchone()[0]
            db.execute("INSERT OR REPLACE INTO recent VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (sha, raw, filename, json_bytes(report), json_bytes(audit), timestamp(), sequence))
            db.execute("DELETE FROM recent WHERE sha IN (SELECT sha FROM recent ORDER BY sequence DESC LIMIT -1 OFFSET ?)",
                       (MAX_HISTORY,))
            return self._record(db, self._read(db, sha))

    def get_dataset(self, sha):
        with closing(self.connect()) as db:
            return self._record(db, self._read(db, sha))

    def save_audit(self, sha, payload):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            record = self._record(db, self._read(db, sha))
            audit = normalize_audit(sha, record["dataset"], record["check"], record["audit"], payload)
            db.execute("UPDATE recent SET audit_json = ? WHERE sha = ?", (json_bytes(audit), sha))
            return self._record(db, self._read(db, sha))

    @staticmethod
    def _preview(record, roster):
        dataset = record["dataset"]
        rows, mapping, roster_data, errors = recording_rows(dataset, roster)
        problems = [f"{'、'.join(item['sample_ids']) + ' ' if item['sample_ids'] else ''}{item['detail']}"
                    for item in record["check"]["errors"]]
        if "annotations" in dataset:
            problems.append("请选择待录 JSON 生成录制清单")
        problems.extend(audit_problems(record["audit"]))
        problems.extend(errors)
        preview = {"header": list(HEADERS), "rows": rows, "errors": problems, "ready": not problems,
                   "audit_units": record["audit"]["unit_ids"]}
        return preview, mapping, roster_data

    def preview(self, sha, roster):
        return self._preview(self.get_dataset(sha), roster)[0]

    def release(self, sha, roster):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._read(db, sha)
            record = self._record(db, row)
            preview, mapping, roster_data = self._preview(record, roster)
            if preview["errors"]:
                raise ValueError("录制清单未放行：" + "；".join(preview["errors"]))
            signature = json_bytes({"sha": sha, "audit": record["audit"], "roster": roster_data})
            identity = sha256(signature).hexdigest()[:24]
            directory = self.batches / identity
            if directory.exists():
                directory = self.batch_path(identity)
                metadata = json.loads((directory / "release.json").read_bytes())
                data = (directory / "recording-list.xlsx").read_bytes()
                if (metadata.get("sha") != sha or metadata.get("workbook_sha256") != sha256(data).hexdigest()
                        or sha256((directory / "dataset.json").read_bytes()).hexdigest() != sha):
                    raise ValueError("已保存的录制批次未通过完整性检查")
            else:
                data = recording_xlsx(preview["rows"])
                metadata = {"batch_id": identity, "sha": sha, "created_at": timestamp(),
                            "title": record["dataset"]["metadata"]["title"], "audit": record["audit"],
                            "roster": roster_data, "workbook_sha256": sha256(data).hexdigest()}
                exported = {item["sample_id"] for item in mapping}
                recording_map = {"dataset_sha256": sha, "task_ids": {item["sample_id"]: item["sample_id"] for item in mapping},
                                 "recording_rows": mapping, "stock_sample_ids": [
                                     sample["sample_id"] for sample in record["dataset"]["samples"]
                                     if sample["sample_id"] not in exported]}
                with tempfile.TemporaryDirectory(dir=self.batches, prefix=".pending-") as temp:
                    pending = Path(temp)
                    (pending / "dataset.json").write_bytes(row["raw"])
                    (pending / "recording-list.xlsx").write_bytes(data)
                    (pending / "release.json").write_bytes(json_bytes(metadata))
                    (pending / "recording-map.json").write_bytes(json_bytes(recording_map))
                    pending.rename(directory)
            db.execute("INSERT OR IGNORE INTO batches VALUES (?, ?, ?, ?, ?)",
                       (identity, sha, metadata["title"], metadata["created_at"], row["audit_json"]))
            return identity, data

    def batch_path(self, batch_id):
        if not isinstance(batch_id, str) or not re.fullmatch(r"[0-9a-f]{24}", batch_id):
            raise FileNotFoundError("录制批次号无效")
        path = (self.batches / batch_id).resolve()
        if path.parent != self.batches or not (path / "release.json").is_file():
            raise FileNotFoundError("没有找到该录制批次")
        return path
