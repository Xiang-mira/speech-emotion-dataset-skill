"""Check a speech-emotion collection and export verified human labels. Python 3.10+."""

import argparse
import collections
import csv
from functools import lru_cache
import hashlib
import importlib.util
import io
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys
import tempfile
from typing import NamedTuple
import unicodedata
import wave


PLAN_FIELDS = ("sample_id", "scene", "group", "speaker_id", "text", "intended_label",
               "cue", "pair_id", "audio")
FINAL_FIELDS = ("sample_id", "human_label", "version", "quality")
ANNOTATION_FIELDS = (*FINAL_FIELDS, "initial_disagreement")
QUOTED = re.compile(r'“([^”\n]+)”|「([^」\n]+)」|‘([^’\n]+)’|"([^"\n]+)"')
SKILL_ROOT = Path(__file__).resolve().parent.parent
INSPECTOR_TEMPLATE = SKILL_ROOT / "assets" / "speech_emotion_dataset_inspector.html"
INSPECTOR_MARKER = "<!-- PRELOADED_DATASET -->"
INSPECTOR_PAYLOAD = '<script type="application/json" id="preloaded-dataset">'


@lru_cache(maxsize=None)
def load_sibling(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


inspection_rules = load_sibling("inspection")


class ProjectInput(NamedTuple):
    config: dict
    fields: list
    rows: list
    document: dict | None
    path: Path


def read_json(path, raw=None):
    def unique_keys(items):
        obj = {}
        for key, value in items:
            if key in obj:
                raise ValueError(f"{path.name}: duplicate JSON key {key!r}")
            obj[key] = value
        return obj
    def reject_constant(value):
        raise ValueError(f"{path.name}: invalid JSON value {value}")

    source = path.read_text(encoding="utf-8-sig") if raw is None else raw.decode("utf-8-sig")
    obj = json.loads(source, object_pairs_hook=unique_keys, parse_constant=reject_constant)
    if not isinstance(obj, dict):
        raise ValueError(f"{path.name}: expected a JSON object")
    return obj


def read_csv(path, required):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return parse_csv(f, path.name, required)


def parse_csv(stream, name, required):
    reader = csv.DictReader(stream, strict=True)
    fields = reader.fieldnames or []
    if not all(fields) or len(fields) != len(set(fields)):
        raise ValueError(f"{name}: empty or duplicate column names")
    missing = set(required) - set(fields)
    if missing:
        raise ValueError(f"{name}: missing columns {', '.join(sorted(missing))}")
    rows = []
    for row in reader:
        if None in row or None in row.values():
            raise ValueError(f"{name}: invalid cell count at line {reader.line_num}")
        rows.append(row)
    if not rows:
        raise ValueError(f"{name}: no data rows")
    return fields, rows


def read_dataset(path, raw=None):
    document = read_json(path, raw)
    if type(document.get("schema_version")) is not int or document["schema_version"] != 1:
        raise ValueError(f"{path.name}: schema_version must be 1")
    dataset_id = document.get("dataset_id")
    if not isinstance(dataset_id, str) or not dataset_id.strip() or dataset_id != dataset_id.strip():
        raise ValueError(f"{path.name}: dataset_id must be a nonempty, unpadded string")
    metadata = document.get("metadata")
    if not isinstance(metadata, dict):
        raise ValueError(f"{path.name}: metadata must be an object")
    for key in ("title", "objective"):
        if not isinstance(metadata.get(key), str) or not metadata[key].strip():
            raise ValueError(f"{path.name}: metadata.{key} must be a nonempty string")
    if not isinstance(document.get("config"), dict):
        raise ValueError(f"{path.name}: config must be an object")

    samples = document.get("samples")
    if not isinstance(samples, list) or not samples:
        raise ValueError(f"{path.name}: samples must be a nonempty array")
    for index, sample in enumerate(samples):
        location = f"{path.name}: samples[{index}]"
        if not isinstance(sample, dict):
            raise ValueError(f"{location} must be an object")
        for key in PLAN_FIELDS:
            if not isinstance(sample.get(key), str):
                raise ValueError(f"{location}.{key} must be a string")
        if "human_label" in sample:
            raise ValueError(f"{location}.human_label belongs in annotations")
        for key, value in sample.items():
            if key == "channel":
                if ((type(value) is not int or value < 0)
                        and (not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9][0-9]*)?", value))):
                    raise ValueError(f"{location}.{key} must be a zero-based integer or an empty string")
            elif not isinstance(value, str):
                raise ValueError(f"{location}.{key} must be a string")

    if "annotations" in document:
        if not isinstance(document["annotations"], list):
            raise ValueError(f"{path.name}: annotations must be an array")
        for index, entry in enumerate(document["annotations"]):
            location = f"{path.name}: annotations[{index}]"
            if not isinstance(entry, dict):
                raise ValueError(f"{location} must be an object")
            for key in FINAL_FIELDS:
                if not isinstance(entry.get(key), str):
                    raise ValueError(f"{location}.{key} must be a string")
            if ("initial_disagreement" not in entry or (
                    entry["initial_disagreement"] is not None
                    and type(entry["initial_disagreement"]) is not bool)):
                raise ValueError(f"{location}.initial_disagreement must be a boolean or null")
    if "annotation_source" in document:
        source = document["annotation_source"]
        if ("annotations" not in document or not isinstance(source, dict)
                or not isinstance(source.get("file"), str) or not source["file"].strip()
                or PureWindowsPath(source["file"]).name != source["file"]
                or not isinstance(source.get("sha256"), str)
                or not re.fullmatch(r"[a-f0-9]{64}", source["sha256"])):
            raise ValueError(f"{path.name}: annotation_source requires annotations, a file name and a SHA-256")
    return document


def load_project(root, dataset_path=None, required=("sample_id", "audio"), raw=None):
    path = (dataset_path or root / "dataset.json").resolve()
    if dataset_path is not None or (root / "dataset.json").exists() or (root / "dataset.json").is_symlink():
        document = read_dataset(path, raw)
        fields = list(PLAN_FIELDS)
        fields.extend(dict.fromkeys(
            key for sample in document["samples"] for key in sample if key not in PLAN_FIELDS
        ))
        rows = [{key: str(sample.get(key, "")) for key in fields} for sample in document["samples"]]
        return ProjectInput(document["config"], fields, rows, document, path)
    config = read_json(root / "config.json")
    fields, rows = read_csv(root / "collection.csv", required)
    return ProjectInput(config, fields, rows, None, root / "collection.csv")


def normalized_text(text):
    clean = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in clean if not c.isspace()
                   and not unicodedata.category(c).startswith("P"))


def labels_for(config):
    labels = config.get("labels")
    if (not isinstance(labels, list) or not labels or
            any(not isinstance(v, str) or not v or v != v.strip() for v in labels)
            or len(set(labels)) != len(labels)):
        raise ValueError("config.labels must be a nonempty list of distinct label strings")
    return set(labels)


def strings(config, field):
    value = config.get(field, [])
    if not isinstance(value, list) or any(not isinstance(s, str) or not s for s in value):
        raise ValueError(f"{field}: expected a list of nonempty strings")
    return value


def flag(config, name, default):
    value = config.get(name, default)
    if not isinstance(value, bool):
        raise ValueError(f"{name}: expected a boolean")
    return value


def issue(report, code, detail, ids=(), *, scope=None):
    item = {"code": code, "sample_ids": list(ids), "detail": detail}
    if scope is not None:
        item["scope"] = scope
    report["errors"].append(item)


def local_wav(root, audio):
    if not audio.strip() or "\\" in audio or PureWindowsPath(audio).drive:
        raise ValueError("use a project-relative WAV path with forward slashes")
    path = Path(audio)
    if path.is_absolute() or ".." in path.parts or path.suffix.lower() != ".wav":
        raise ValueError("expected a WAV below the project root")
    full = (root / path).resolve()
    if not full.is_relative_to(root):
        raise ValueError("audio path resolves outside the project")
    return full


def inventory(root, rows, report):
    seen_ids, paths = set(), {}
    resolved = {}
    for row in rows:
        sid = row["sample_id"]
        if not sid or sid != sid.strip() or any(ord(char) < 32 for char in sid):
            issue(report, "invalid_id", "empty, padded or invalid sample ID", [sid])
        if sid in seen_ids:
            issue(report, "duplicate_id", "sample ID used more than once", [sid])
        seen_ids.add(sid)
        try:
            path = local_wav(root, row["audio"])
        except (ValueError, OSError, RuntimeError) as exc:
            issue(report, "invalid_audio_path", str(exc), [sid])
            continue
        key = path.relative_to(root).as_posix().casefold()
        if key in paths:
            issue(report, "shared_audio_path", row["audio"], [paths[key], sid])
        paths[key] = sid
        resolved[sid] = path
    return resolved


def check_quota(report, name, actual, wanted, ids=()):
    if not isinstance(wanted, dict):
        raise ValueError(f"{name}: expected a count object")
    for key, target in wanted.items():
        if type(target) is not int or target < 0:
            raise ValueError(f"{name}.{key}: expected a nonnegative integer")
        if actual[key] != target:
            issue(report, "quota_mismatch", f"{name}.{key}: expected {target}, got {actual[key]}", ids,
                  scope=f"{name}.{key}")


def pair_sets(rows):
    result = collections.defaultdict(list)
    for row in rows:
        if row.get("pair_id"):
            result[row["pair_id"]].append(row)
    return result


def check_pairs(report, pairs, planning, enforce_scene=False, existing_groups=()):
    for pid, pair in pairs.items():
        ids = [r["sample_id"] for r in pair]
        if pid != pid.strip() or len(pair) != 2:
            issue(report, "pair_size_or_id", f"{pid!r}: expected exactly two members", ids)
            continue
        first, second = pair
        for key in ("speaker_id", "text"):
            if not first.get(key, "").strip() or first.get(key) != second.get(key):
                issue(report, f"pair_{key}", f"{pid}: must be present and exactly equal", ids)
        if first.get("group") != second.get("group"):
            issue(report, "pair_group", f"{pid}: inconsistent group", ids)
        if enforce_scene and first.get("scene") != second.get("scene"):
            issue(report, "pair_scene", f"{pid}: inconsistent scene", ids)
        a, b = first.get("intended_label", ""), second.get("intended_label", "")
        must_have_presets = planning and first.get("group") not in existing_groups
        if (must_have_presets or a or b) and (not a or not b or a == b):
            issue(report, "pair_preset", f"{pid}: expected two distinct presets", ids)


def check_pair_combinations(report, key, requested, pairs, labels, ids=()):
    if (not isinstance(requested, list) or any(not isinstance(pair, list) or len(pair) != 2
            or any(not isinstance(label, str) or label not in labels for label in pair)
            or pair[0] == pair[1] for pair in requested)):
        raise ValueError(f"{key}: expected an array of two-label combinations")
    pairs = list(pairs)
    observed = collections.Counter(tuple(sorted(row["intended_label"] for row in pair))
                                   for pair in pairs if len(pair) == 2)
    expected = collections.Counter(tuple(sorted(pair)) for pair in requested)
    if observed != expected:
        extra = set(observed - expected)
        affected = [row["sample_id"] for pair in pairs if
                    tuple(sorted(row["intended_label"] for row in pair)) in extra for row in pair]
        issue(report, key.split(".")[0], f"{key}: missing: {list((expected - observed).elements())}; "
              f"extra: {list((observed - expected).elements())}", ids or affected, scope=key)


def check_design(config, rows, report, enforce_scene=False, *, legacy_text_checks=True):
    labels = labels_for(config)
    pairs = pair_sets(rows)
    targets, forms = collections.defaultdict(collections.Counter), collections.defaultdict(list)
    scene_targets = collections.defaultdict(collections.Counter)
    scene_ids = collections.defaultdict(list)
    groups, scenes = collections.Counter(), collections.Counter()
    pair_groups = set(strings(config, "pair_groups"))
    new_groups = set(strings(config, "new_recording_groups"))
    existing_groups = set(strings(config, "existing_recording_groups"))
    if new_groups & existing_groups:
        raise ValueError("new_recording_groups and existing_recording_groups overlap")
    check_pairs(report, pairs, True, enforce_scene, existing_groups if enforce_scene else ())
    forbid = flag(config, "forbid_label_words", False)
    check_quotes = flag(config, "check_cue_quotes", True)
    forbidden = labels | set(strings(config, "label_aliases"))
    for row in rows:
        sid = row["sample_id"]
        for col in ("group", "scene", "text"):
            if not row[col].strip():
                issue(report, "missing_value", col, [sid])
        text = row["text"]
        groups[row["group"]] += 1
        scenes[row["scene"]] += 1
        scene_ids[row["scene"]].append(sid)
        if row["intended_label"]:
            targets[row["group"]][row["intended_label"]] += 1
            scene_targets[row["scene"]][row["intended_label"]] += 1
            if row["intended_label"] not in labels:
                issue(report, "invalid_preset", row["intended_label"], [sid])
        if row["group"] in new_groups and not row["intended_label"]:
            issue(report, "missing_preset", row["group"], [sid])
        if row["group"] in existing_groups:
            if row["intended_label"]:
                issue(report, "unexpected_preset", "existing recordings use actual transcriptions", [sid])
            if not row.get("source_id", "").strip():
                issue(report, "source_unconfirmed", "expected an existing audio source ID", [sid])
        if row["group"] in pair_groups and not row["pair_id"]:
            issue(report, "missing_pair_id", row["group"], [sid])
        if pair_groups and row["group"] not in pair_groups and row["pair_id"]:
            issue(report, "unexpected_pair_id", row["group"], [sid])
        if legacy_text_checks and forbid:
            matches = sorted(w for w in forbidden if w.casefold() in text.casefold())
            if matches:
                issue(report, "label_in_text", ", ".join(matches), [sid])
        if legacy_text_checks and check_quotes:
            for match in QUOTED.finditer(row["cue"]):
                word = next(w for w in match.groups() if w is not None)
                if word not in text:
                    issue(report, "cue_word_missing", word, [sid])
        key = normalized_text(text)
        if not key:
            issue(report, "empty_text", "text contains no spoken content", [sid])
        forms[key].append(row)
    for same in forms.values():
        if len(same) > 1 and not (len(same) == 2 and same[0]["pair_id"]
                                  and same[0]["pair_id"] == same[1]["pair_id"]):
            issue(report, "unexpected_text_duplicate", "same normalized text",
                  [r["sample_id"] for r in same])
    for name, counts in (("group_quotas", groups), ("scene_quotas", scenes)):
        check_quota(report, name, counts, config.get(name, {}))
    quotas = config.get("label_quotas", {})
    if not isinstance(quotas, dict):
        raise ValueError("label_quotas: expected group -> label -> count")
    for group, by_label in quotas.items():
        check_quota(report, f"label_quotas.{group}", targets[group], by_label)
    scene_quotas = config.get("scene_label_quotas", {})
    if not isinstance(scene_quotas, dict):
        raise ValueError("scene_label_quotas: expected scene -> label -> count")
    for scene, by_label in scene_quotas.items():
        check_quota(report, f"scene_label_quotas.{scene}", scene_targets[scene],
                    by_label, scene_ids[scene])
    if "total_quota" in config:
        check_quota(report, "total_quota", {"all": len(rows)}, {"all": config["total_quota"]})
    if "pair_combinations" in config:
        check_pair_combinations(report, "pair_combinations", config["pair_combinations"],
                                pairs.values(), labels)
    scene_combinations = config.get("scene_pair_combinations", {})
    if not isinstance(scene_combinations, dict):
        raise ValueError("scene_pair_combinations: expected scene -> array of combinations")
    for scene, requested in scene_combinations.items():
        scene_pairs = [pair for pair in pairs.values() if all(row["scene"] == scene for row in pair)]
        check_pair_combinations(report, f"scene_pair_combinations.{scene}", requested,
                                scene_pairs, labels, scene_ids[scene])
    report.update(unique_texts=len(forms), pairs=len(pairs), group_counts=dict(groups),
                  scene_counts=dict(scenes), intended_counts={k: dict(v) for k, v in targets.items()},
                  scene_intended_counts={scene: dict(values) for scene, values in scene_targets.items()})


def wav_info(path):
    with wave.open(str(path), "rb") as w:
        channels, width, rate, frames = (w.getnchannels(), w.getsampwidth(),
                                         w.getframerate(), w.getnframes())
        if w.getcomptype() != "NONE" or not (channels and width and rate and frames):
            raise ValueError("expected nonempty uncompressed PCM")
        frame_bytes = channels * width
        remaining = frames
        signal = False
        silent_byte = 128 if width == 1 else 0
        while remaining:
            n = min(remaining, 16384)
            block = w.readframes(n)
            if len(block) != n * frame_bytes:
                raise ValueError("truncated PCM payload")
            remaining -= n
            signal = signal or block.count(silent_byte) != len(block)
        if w.readframes(1):
            raise ValueError("partial trailing PCM frame")
        if not signal:
            raise ValueError("all PCM samples are silent")
        return {"channels": channels, "sample_width_bytes": width,
                "sample_rate_hz": rate, "frames": frames}


def check_audio(root, resolved, report):
    files = {}
    for sid, path in resolved.items():
        if not path.is_file():
            issue(report, "missing_audio", path.relative_to(root).as_posix(), [sid])
            continue
        try:
            files[sid] = wav_info(path)
        except (OSError, ValueError, EOFError, wave.Error) as exc:
            issue(report, "invalid_wav", str(exc) or "incomplete WAV header", [sid])
    registered = set(resolved.values())
    extras = []
    for directory, _, names in os.walk(root, followlinks=False):
        for name in names:
            path = Path(directory) / name
            if path.suffix.lower() == ".wav" and path.resolve() not in registered:
                extras.append(path.relative_to(root).as_posix())
    report.update(readable_audio=len(files), audio_info=files, unlisted_audio=sorted(extras))


def profile_rules(profile, available):
    fields = profile.get("fields")
    if not isinstance(fields, dict) or not fields or any(
            not key or not isinstance(value, str) or value not in available
            for key, value in fields.items()):
        raise ValueError("profile.fields must map target names to available source column names")
    required = strings(profile, "required")
    if not set(required) <= fields.keys():
        raise ValueError("profile.required must contain target names from profile.fields")
    for source in ("audio", "human_label"):
        if source not in fields.values():
            raise ValueError(f"profile.fields must include a target for {source}")
    mapping = profile.get("label_map")
    if mapping is not None:
        if (not isinstance(mapping, dict) or any(not isinstance(v, str) or not v for v in mapping.values())
                or len(set(mapping.values())) != len(mapping)):
            raise ValueError("label_map must map local labels to distinct nonempty target labels")
    if profile.get("audio_base", "project") not in ("project", "manifest"):
        raise ValueError("audio_base must be project or manifest")
    return fields, set(required), mapping


def receiver_audio_rules(profile):
    rules = profile.get("audio_rules", {})
    if not isinstance(rules, dict) or rules.keys() - {"max_seconds", "require_channel_for_multichannel"}:
        raise ValueError("audio_rules supports max_seconds and require_channel_for_multichannel")
    limit = rules.get("max_seconds")
    if limit is not None and (type(limit) not in (float, int) or not math.isfinite(limit) or limit <= 0):
        raise ValueError("audio_rules.max_seconds must be a positive finite number")
    return limit, flag(rules, "require_channel_for_multichannel", False)


def validate_annotations(config, rows, resolved, judgments, report):
    labels = labels_for(config)
    pairs = pair_sets(rows)
    by_id = {}
    for judgment in judgments:
        sid = judgment["sample_id"]
        if sid in by_id:
            issue(report, "duplicate_final", "duplicate final ID", [sid])
        by_id[sid] = judgment
        if sid not in resolved:
            issue(report, "unknown_final", "no matching valid audio path in collection", [sid])
        if judgment["human_label"] not in labels:
            issue(report, "invalid_gold", judgment["human_label"], [sid])
        if not judgment["version"].strip() or judgment["quality"] != "pass":
            issue(report, "unfinished_or_bad_quality", "version and quality=pass required", [sid])
    gold_counts = collections.defaultdict(collections.Counter)
    for row in rows:
        sid = row["sample_id"]
        if sid not in by_id:
            issue(report, "missing_final", "no finalized label for this sample", [sid])
            continue
        gold_label = by_id[sid]["human_label"]
        if gold_label in labels and by_id[sid]["quality"] == "pass" and by_id[sid]["version"].strip():
            gold_counts[row.get("group", "")][gold_label] += 1
    report["gold_counts"] = {group: dict(counts) for group, counts in gold_counts.items()}
    gold_quotas = config.get("gold_quotas", {})
    if not isinstance(gold_quotas, dict):
        raise ValueError("gold_quotas: expected an object keyed by group")
    for group, quotas in gold_quotas.items():
        check_quota(report, f"gold_quotas.{group}", gold_counts[group], quotas)
    match_targets = flag(config, "require_pair_target_labels", False)
    for pid, pair in pairs.items():
        golds = [by_id.get(r["sample_id"], {}).get("human_label") for r in pair]
        if len(golds) == 2 and golds[0] and golds[0] == golds[1]:
            issue(report, "same_pair_gold", f"{pid}: same final label on both sides",
                  [r["sample_id"] for r in pair])
        if match_targets and len(golds) == 2 and all(golds):
            targets = {r.get("intended_label") for r in pair}
            if set(golds) != targets:
                issue(report, "pair_gold_targets", f"{pid}: confirmed labels do not cover the planned combination",
                      [r["sample_id"] for r in pair])
    return by_id


def output_path(path, project, root, protected, suffix):
    destination = path.resolve()
    inputs = {source.resolve() for source in (
        project.path, root / "dataset.json", root / "collection.csv", root / "config.json", *protected
    )}
    if destination in inputs or destination.suffix.lower() != suffix:
        raise ValueError(f"output must be a separate {suffix} file")
    return destination


def write_verified(destination, content, read_back, original, encoding="utf-8"):
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding=encoding, newline="", delete=False,
                                         dir=destination.parent) as f:
            temporary = Path(f.name)
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        if read_back(temporary) != original:
            raise ValueError(f"{destination.suffix} read-back mismatch")
        digest = hashlib.sha256(temporary.read_bytes()).hexdigest()
        os.replace(temporary, destination)
        return digest
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_jsonl(path):
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def read_inspector_payload(path):
    html = path.read_text(encoding="utf-8")
    _, start, content = html.partition(INSPECTOR_PAYLOAD)
    payload, end, _ = content.partition("</script>")
    if not start or not end:
        raise ValueError("检查页缺少数据")
    return json.loads(payload)


def prepare_inspection(root, dataset_path=None, out=None, *, profile=None):
    """Check the original bytes and generate a self-contained inspection page."""
    root = root.resolve()
    path = (dataset_path or root / "dataset.json").resolve()
    raw = path.read_bytes()
    project = load_project(root, path, raw=raw)
    digest = hashlib.sha256(raw).hexdigest()
    report = plan_report(project, root, "inspect", profile=profile, digest=digest)
    destination = output_path(out or root / "dataset.inspector.html", project, root,
                              {INSPECTOR_TEMPLATE}, ".html")
    html = INSPECTOR_TEMPLATE.read_text(encoding="utf-8")
    if html.count(INSPECTOR_MARKER) != 1:
        raise ValueError("检查页模板缺少唯一的数据位置")
    payload = {"filename": path.name, "sha": digest, "dataset": project.document, "report": report}
    # HTML parses script element contents as raw text, even for application/json.
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    escaped = data.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    html = html.replace(INSPECTOR_MARKER, f"{INSPECTOR_PAYLOAD}{escaped}</script>", 1)
    write_verified(destination, html, read_inspector_payload, payload)
    return {**report, "ok": not report["errors"], "dataset": str(path),
            "sha256": payload["sha"], "inspector_html": str(destination)}, raw


def workspace_runner():
    local_setting = SKILL_ROOT / "workspace.local"
    if local_setting.is_file():
        root = Path(local_setting.read_text(encoding="utf-8-sig").strip()).expanduser()
        if root.is_absolute() and (root / "workspace" / "handoff.py").is_file() and (root / "run.py").is_file():
            return root / "run.py"
    root = SKILL_ROOT.parent.parent
    if (root / "workspace" / "handoff.py").is_file() and (root / "run.py").is_file():
        return root / "run.py"
    return None


def deliver(args, project, root, resolved, report):
    embedded = project.document is not None and "annotations" in project.document
    if embedded and args.final is not None:
        raise ValueError("choose either embedded annotations or --final CSV")
    if embedded:
        finals_fields = ANNOTATION_FIELDS
        judgments = project.document["annotations"]
    elif args.final is not None:
        finals_fields, judgments = read_csv(args.final, FINAL_FIELDS)
    else:
        raise ValueError("export requires a finalized dataset or --final CSV")
    if project.document is None:
        check_pairs(report, pair_sets(project.rows), False)
    by_id = validate_annotations(project.config, project.rows, resolved, judgments, report)
    profile = read_json(args.profile)
    fields, required, mapping = profile_rules(profile, set(project.fields) | set(finals_fields) | {"channel"})
    limit, require_channel = receiver_audio_rules(profile)
    omit_empty = flag(profile, "omit_empty", False)
    exported = []
    for row in project.rows:
        sid = row["sample_id"]
        if sid not in by_id:
            continue
        # The collection is authoritative for recording metadata. Only review fields
        # may come from a richer final CSV that repeats collection columns.
        source = {**by_id[sid], **row}
        for key in ANNOTATION_FIELDS:
            if key in by_id[sid]:
                source[key] = by_id[sid][key]
        if embedded:
            disagreement = source["initial_disagreement"]
            source["initial_disagreement"] = "" if disagreement is None else str(disagreement).lower()
        if profile.get("audio_base") == "manifest" and sid in resolved:
            source["audio"] = Path(os.path.relpath(resolved[sid], args.out.resolve().parent)).as_posix()
        info = report["audio_info"].get(sid)
        source["channel"] = row.get("channel", "")
        if info:
            if limit is not None and info["frames"] > limit * info["sample_rate_hz"]:
                issue(report, "receiver_duration_limit", f"receiver maximum {limit} seconds", [sid])
            if source["channel"] and ("channel" in fields.values() or require_channel):
                number = source["channel"]
                if not re.fullmatch(r"0|[1-9][0-9]*", number) or int(number) >= info["channels"]:
                    issue(report, "invalid_channel", "channel must be a valid zero-based index", [sid])
                else:
                    source["channel"] = int(number)
            if info["channels"] > 1 and require_channel and (
                    source["channel"] == "" or "channel" not in fields.values()):
                issue(report, "missing_channel", "receiver needs a mapped speech channel", [sid])
        output = {}
        for target, key in fields.items():
            value = source.get(key, "")
            if key in ("intended_label", "human_label") and value and mapping is not None:
                if value not in mapping:
                    issue(report, "missing_label_mapping", value, [sid])
                else:
                    value = mapping[value]
            empty = isinstance(value, str) and not value.strip()
            if target in required and empty:
                issue(report, "missing_target_field", target, [sid])
            if empty and omit_empty:
                continue
            output[target] = value
        exported.append(output)
    if report["errors"]:
        return
    protected = {args.profile.resolve(), *resolved.values()}
    if args.final is not None:
        protected.add(args.final.resolve())
    destination = output_path(args.out, project, root, protected, ".jsonl")
    content = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in exported)
    digest = write_verified(destination, content, read_jsonl, exported)
    report.update(exported=len(exported), verified_jsonl=True, sha256=digest)


def finalize(args, project, root, resolved, report):
    if project.document is None or "annotations" in project.document:
        raise ValueError("finalize requires a draft dataset JSON")
    source_bytes = args.final.read_bytes()
    source = io.StringIO(source_bytes.decode("utf-8-sig"), newline="")
    _, judgments = parse_csv(source, args.final.name, FINAL_FIELDS)
    by_id = validate_annotations(project.config, project.rows, resolved, judgments, report)
    if report["errors"]:
        return

    annotations = []
    dispute_values = {"": None, "true": True, "1": True, "false": False, "0": False}
    for row in project.rows:
        sid = row["sample_id"]
        entry = by_id[sid]
        dispute = entry.get("initial_disagreement", "").strip().lower()
        if dispute not in dispute_values:
            issue(report, "invalid_initial_disagreement", "expected true, false, 1, 0 or a blank", [sid])
            continue
        annotations.append({**{key: entry[key] for key in FINAL_FIELDS},
                            "initial_disagreement": dispute_values[dispute]})
    if report["errors"]:
        return

    result = {**project.document, "annotations": annotations, "annotation_source": {
        "file": args.final.name, "sha256": hashlib.sha256(source_bytes).hexdigest()
    }}
    destination = output_path(args.out or root / "dataset.final.json", project, root,
                              {args.final.resolve(), *resolved.values()}, ".json")
    digest = write_verified(destination, json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                            read_dataset, result)
    report.update(finalized=len(annotations), verified_json=True, output=str(destination), sha256=digest)


def recording_list(args, project, root, report):
    if report["errors"]:
        return
    fields = [key for key in (*PLAN_FIELDS, "source_id", "channel") if key in project.fields]
    rows = [{key: row[key] for key in fields} for row in project.rows]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fields)
    writer.writeheader()
    writer.writerows(rows)
    destination = output_path(args.out, project, root, set(), ".csv")
    digest = write_verified(destination, buffer.getvalue(), lambda path: read_csv(path, fields),
                            (fields, rows), encoding="utf-8-sig")
    report.update(exported=len(rows), output=str(destination), sha256=digest)


def check_recording_design(config, rows, report, profile):
    new = set(strings(config, "new_recording_groups"))
    existing = set(strings(config, "existing_recording_groups"))
    sources = collections.defaultdict(list)
    for row in rows:
        sample_id, group = row["sample_id"], row["group"]
        if (new or existing or profile) and group not in new | existing:
            issue(report, "undeclared_group", f"「{group}」未声明为新录或存量分组。", [sample_id], scope=group)
        if group in existing:
            if source := row.get("source_id", "").strip():
                sources[source].append(sample_id)
        else:
            if group not in new and not row["intended_label"].strip():
                issue(report, "missing_preset", "新录任务未填写朗读预设。", [sample_id])
            if not row["cue"].strip():
                issue(report, "missing_cue", "新录任务未填写表演提示。", [sample_id])
            if not row["speaker_id"].strip():
                issue(report, "missing_speaker", "新录任务未分配说话人。", [sample_id])
    for source, sample_ids in sources.items():
        if len(sample_ids) > 1:
            issue(report, "duplicate_source", f"存量来源「{source}」重复使用。", sample_ids, scope=source)


def canonical_inspection(root, document, digest=None, profile=None):
    config = inspection_rules.validation_config(document, profile)
    rows = document["samples"]
    report = {"rule_version": inspection_rules.RULE_VERSION, "dataset_sha256": digest,
              "profile": profile, "records": len(rows), "errors": [], "warnings": [], "information": [],
              "stage": "annotated" if "annotations" in document else "draft"}
    checked = dict.fromkeys(("structure", "quota", "text", "pair", "cue"), "not_checked")
    report["checked"] = checked
    pairs = pair_sets(rows)
    inventory(root.resolve(), rows, report)
    try:
        if profile and set(labels_for(document["config"])) != set(labels_for(config)):
            issue(report, "profile_labels", "导入标签集合与已确认验收目标不一致。")
        if profile:
            declared = document["config"]
            for field, opposite in (("new_recording_groups", "existing_recording_groups"),
                                    ("existing_recording_groups", "new_recording_groups")):
                conflicting = set(strings(declared, field)) & set(strings(config, opposite))
                if conflicting:
                    issue(report, "profile_source", "下列分组的录音来源与已确认目标相反：" + "、".join(sorted(conflicting)),
                          [row["sample_id"] for row in rows if row["group"] in conflicting], scope=field)
        check_design(config, rows, report, enforce_scene=True, legacy_text_checks=False)
        checked["quota"] = "checked" if profile else "unconfirmed"
        checked["pair"] = "checked" if (
            pairs or config.get("pair_groups") or config.get("pair_combinations") or config.get("scene_pair_combinations")
        ) else "not_applicable"
        check_recording_design(config, rows, report, profile)
        checked["structure"] = "checked"
        text_module = load_sibling("text_quality")
        for item in text_module.text_findings(rows, config):
            report["warnings" if item.get("severity") == "warning" else "errors"].append(item)
        if flag(config, "check_cue_quotes", True):
            for row in rows:
                for match in QUOTED.finditer(row["cue"]):
                    reference = next(word for word in match.groups() if word is not None)
                    if reference not in row["text"]:
                        report["warnings"].append({"code": "cue_word_missing", "sample_ids": [row["sample_id"]],
                                                   "detail": f"提示中的「{reference}」未出现在台词中，请核对。"})
        inspection_rules.collect_risks(rows, normalized_text, report)
        checked["text"] = checked["cue"] = "checked"
    except (OSError, ValueError, RuntimeError) as exc:
        issue(report, "input_error", str(exc))
    if checked["quota"] == "unconfirmed":
        report["information"].append({"code": "target_unconfirmed", "sample_ids": [],
                                      "detail": "文件结构可以检查，正式验收目标待负责人确认。"})
    quota_mismatch = any(item["code"] in {
        "quota_mismatch", "profile_labels", "profile_source", "undeclared_group",
        "pair_combinations", "scene_pair_combinations",
    } for item in report["errors"])
    report["target_status"] = checked["quota"] if checked["quota"] != "checked" else (
        "mismatch" if quota_mismatch else "matched"
    )
    report["metrics"] = inspection_rules.metrics_for(document, pairs, report, config, normalized_text)
    return inspection_rules.refresh_findings(report)


def plan_report(project, root, command, *, profile=None, digest=None):
    if project.document is not None:
        digest = digest or hashlib.sha256(project.path.read_bytes()).hexdigest()
        report = canonical_inspection(root, project.document, digest, profile)
        return {"command": command, **report}
    report = {"command": command, "errors": []}
    labels_for(project.config)
    report["records"] = len(project.rows)
    inventory(root, project.rows, report)
    check_design(project.config, project.rows, report, enforce_scene=project.document is not None)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "audio", "export", "finalize", "recording-list", "inspect"):
        command = sub.add_parser(name)
        command.add_argument("--project", required=True, type=Path)
        command.add_argument("--dataset", type=Path, help="override the project's dataset.json")
        if name in ("check", "inspect"):
            command.add_argument("--acceptance-profile", choices=inspection_rules.PROFILE_LABELS,
                                 help="explicitly verify a known target or the complete declared custom target")
        if name == "export":
            command.add_argument("--final", type=Path)
            for param in ("profile", "out"):
                command.add_argument("--" + param, required=True, type=Path)
        if name == "finalize":
            command.add_argument("--final", required=True, type=Path)
            command.add_argument("--out", type=Path, help="defaults to dataset.final.json in the project")
        if name == "recording-list":
            command.add_argument("--out", required=True, type=Path)
        if name == "inspect":
            command.add_argument("--out", type=Path, help="defaults to dataset.inspector.html in the project")
            command.add_argument("--offline", action="store_true", help="prepare only the standalone page")
    args = parser.parse_args(argv)
    report = {"command": args.command, "errors": []}
    try:
        root = args.project.resolve()
        if args.command == "inspect":
            runner = None if args.offline or args.acceptance_profile else workspace_runner()
            if runner is not None:
                command = [sys.executable, "-B", str(runner), "inspect", "--project", str(root)]
                for key, path in (("--dataset", args.dataset), ("--out", args.out)):
                    if path is not None:
                        command.extend((key, str(path.resolve())))
                return subprocess.run(command, check=False).returncode
            profile = (inspection_rules.confirm_profile(read_dataset(args.dataset or root / "dataset.json"),
                                                        {"profile_id": args.acceptance_profile})
                       if args.acceptance_profile else None)
            report, _ = prepare_inspection(root, args.dataset, args.out, profile=profile)
        else:
            required = PLAN_FIELDS if args.command in ("check", "recording-list") else ("sample_id", "audio")
            project = load_project(root, args.dataset, required)
            if args.command == "check":
                profile = None
                if args.acceptance_profile:
                    if project.document is None:
                        raise ValueError("验收目标只支持数据集 JSON")
                    profile = inspection_rules.confirm_profile(project.document, {"profile_id": args.acceptance_profile})
                report = plan_report(project, root, "check", profile=profile)
            else:
                labels_for(project.config)
                report["records"] = len(project.rows)
                resolved = inventory(root, project.rows, report)
                if project.document is not None or args.command == "recording-list":
                    check_design(project.config, project.rows, report, enforce_scene=project.document is not None,
                                 legacy_text_checks=project.document is None)
                if args.command in ("audio", "export", "finalize"):
                    check_audio(root, resolved, report)
                if args.command == "audio" and project.document is not None and "annotations" in project.document:
                    validate_annotations(project.config, project.rows, resolved, project.document["annotations"], report)
                if args.command == "export":
                    deliver(args, project, root, resolved, report)
                if args.command == "finalize":
                    finalize(args, project, root, resolved, report)
                if args.command == "recording-list":
                    recording_list(args, project, root, report)
    except (OSError, csv.Error, ValueError, RuntimeError) as exc:
        issue(report, "input_error", str(exc))
    report["ok"] = not report["errors"]
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
