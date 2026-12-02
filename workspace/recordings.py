"""Validate recording-platform archives and publish immutable listening revisions."""

import hashlib
import json
import math
import re
import shutil
import stat
import tempfile
import threading
import uuid
import wave
import zipfile
from collections import defaultdict
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path

from review.store import ReviewStore, _PIPELINE, audio_digest


CHUNK = 256 * 1024
MAX_MEMBERS = 2_000
MAX_ARCHIVE_BYTES = 1024 ** 3
MAX_EXPANDED_BYTES = 3 * 1024 ** 3
MAX_SIDECAR_BYTES = 2 * 1024 ** 2
REVISION = re.compile(r"r-[a-f0-9]{16}")
SHA256 = re.compile(r"[a-f0-9]{64}")
PUBLISH_LOCK = threading.Lock()


def entry_path(info):
    name = info.orig_filename.rstrip("/") if info.is_dir() else info.orig_filename
    parts = name.split("/")
    file_type = stat.S_IFMT(info.external_attr >> 16)
    if (
        not name
        or any(not part or part in (".", "..") or part.endswith((" ", ".")) for part in parts)
        or any(char in name for char in '\\:<>"|?*')
        or any(ord(char) < 32 for char in name)
        or file_type not in (0, stat.S_IFREG, stat.S_IFDIR)
        or info.flag_bits & 1
    ):
        raise ValueError(f"ZIP 路径、文件类型或加密状态不受支持：{name}")
    return "/".join(parts)


def archive_entries(package):
    files = {}
    members = package.infolist()
    if len(members) > MAX_MEMBERS or sum(item.file_size for item in members) > MAX_EXPANDED_BYTES:
        raise ValueError("ZIP 超过条目数或展开容量上限")
    seen = set()
    for item in members:
        name = entry_path(item).casefold()
        if name in seen:
            raise ValueError(f"ZIP 内有重名路径：{item.filename}")
        seen.add(name)
        if not item.is_dir():
            files[name] = item
    return files


def read_sidecar(package, item):
    if item is None:
        return {}
    if item.file_size > MAX_SIDECAR_BYTES:
        raise ValueError("同名 JSON 元数据过大")
    with package.open(item) as stream:
        raw = stream.read(MAX_SIDECAR_BYTES + 1)
    if len(raw) > MAX_SIDECAR_BYTES:
        raise ValueError("同名 JSON 元数据过大")

    def unique_keys(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("同名 JSON 元数据包含重复字段")
        return result

    def invalid_constant(value):
        raise ValueError(f"同名 JSON 元数据包含无效数值：{value}")

    parsed = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_keys, parse_constant=invalid_constant)
    if not isinstance(parsed, dict):
        raise ValueError("同名 JSON 元数据须为对象")
    return parsed


def add(report, code, message, *, sample_id="", path="", severity="error"):
    bucket = "errors" if severity == "error" else "warnings"
    report[bucket].append({"code": code, "message": message, "sample_id": sample_id, "path": path})


def identity(value):
    if isinstance(value, str):
        return value.strip()
    return str(value) if type(value) is int else ""


def match_sample(item, meta, rows, paths, task_ids):
    """Return a verified original ID; file order and transcript are never keys."""
    labels = meta.get("source_labels", {})
    if labels is None:
        labels = {}
    if not isinstance(labels, dict):
        raise ValueError("source_labels 须为对象")
    source = identity(labels.get("样本编号"))
    match = {}
    if source:
        if source not in rows:
            raise ValueError(f"原样本编号 {source} 不在放行批次中")
        match["编号"] = source
    for key in ("task_id", "id"):
        task = identity(meta.get(key))
        if task in task_ids:
            match[key] = task_ids[task]
    named = paths.get(entry_path(item).casefold())
    if named:
        match["相对路径"] = named
    if len(set(match.values())) > 1:
        raise ValueError("辅助文件样本编号、任务号映射或 WAV 路径相互冲突")
    if not match:
        raise ValueError("找不到原样本编号、任务号映射或已确认的 WAV 相对路径")
    return next(iter(match.values()))


def chunk_digest(package, item, target):
    digest = hashlib.sha256()
    size = 0
    with package.open(item) as source, target.open("wb") as out:
        while block := source.read(CHUNK):
            size += len(block)
            if size > item.file_size:
                raise ValueError("WAV 展开大小与归档索引不符")
            digest.update(block)
            out.write(block)
    if size != item.file_size:
        raise ValueError("WAV 展开大小与归档索引不符")
    return digest.hexdigest()


def channel_data(frames, count, width, channel):
    frame_width = count * width
    output = bytearray(len(frames) // count)
    first = channel * width
    for i in range(width):
        output[i::width] = frames[first + i::frame_width]
    return output


def measure_wav(path, selected, playback):
    """Check all frame lengths and zero samples. Report sampled signal heuristics."""
    with wave.open(str(path), "rb") as source:
        channels = source.getnchannels()
        width = source.getsampwidth()
        rate = source.getframerate()
        frames = source.getnframes()
        if not all((channels, width, rate, frames)) or width not in (1, 2, 3, 4):
            raise ValueError("WAV 没有可读的 PCM 音频帧")
        if selected is not None and not 0 <= selected < channels:
            raise ValueError("确认的送评通道超出 WAV 声道范围")
        derived = playback if channels > 1 and selected is not None else None
        signal = {
            "duration_seconds": round(frames / rate, 4), "sample_rate": rate, "channels": channels,
            "sample_width_bits": width * 8, "channel": selected if channels > 1 else 0,
        }
        full_scale = 1 << (width * 8 - 1)
        silent_value = 128 if width == 1 else 0
        sampled = square_sum = clips = received = 0
        first_loud = last_loud = None
        check_signal = channels == 1 or selected is not None
        heard = False
        with (wave.open(str(derived), "wb") if derived else nullcontext()) as output:
            if derived:
                output.setparams((1, width, rate, 0, "NONE", "not compressed"))
            while received < frames:
                chunk = source.readframes(min(32768, frames - received))
                frame_width = channels * width
                if not chunk or len(chunk) % frame_width:
                    raise ValueError("WAV 音频帧截断")
                first_frame = received
                received += len(chunk) // frame_width
                data = channel_data(chunk, channels, width, selected) if channels > 1 and selected is not None else chunk
                if derived:
                    output.writeframesraw(data)
                heard = heard or data.count(silent_value) != len(data)
                if check_signal:
                    for i in range(0, len(data), width * 97):
                        value = (data[i] - 128 if width == 1
                                 else int.from_bytes(data[i:i + width], "little", signed=True))
                        square_sum += value * value
                        clips += value <= -full_scale + 1 or value >= full_scale - 1
                        sampled += 1
                        if abs(value) >= full_scale / 200:
                            last_loud = first_frame + i // width
                            if first_loud is None:
                                first_loud = last_loud
        if not heard:
            raise ValueError("WAV 全段静音，或选定通道全段静音")
        signal["rms_dbfs"] = round(10 * math.log10(square_sum / sampled / full_scale ** 2), 2) if square_sum else None
        signal["peak_clip_ratio"] = round(clips / sampled, 5) if sampled else None
        signal["leading_quiet_seconds"] = round(first_loud / rate, 4) if first_loud is not None else None
        signal["trailing_quiet_seconds"] = round((frames - last_loud - 1) / rate, 4) if last_loud is not None else None
    return signal


def revision_path(batch_dir, revision):
    if not REVISION.fullmatch(revision):
        raise ValueError("听审版本编号无效")
    root = (Path(batch_dir).resolve() / "revisions").resolve()
    path = root / revision
    if path.is_symlink() or not (path / "recordings.json").is_file():
        raise FileNotFoundError("听审版本不存在")
    return path


def list_revisions(batch_dir):
    root = Path(batch_dir) / "revisions"
    summaries = []
    if root.is_dir():
        for item in root.iterdir():
            if REVISION.fullmatch(item.name) and not item.is_symlink():
                receipt = item / "recordings.json"
                if receipt.is_file():
                    data = _PIPELINE.read_json(receipt)
                    summaries.append({k: data[k] for k in ("revision", "created_at", "changed_samples", "samples_count")})
    return sorted(summaries, key=lambda item: (item["created_at"], item["revision"]), reverse=True)


def known_channel(row, channel):
    value = row.get("channel", "")
    if value == "":
        return channel
    return int(value)


def check_platform_labels(report, sid, path, metadata, roster, row):
    labels = metadata.get("source_labels") or {}
    actual_speaker = identity(labels.get("人员编号"))
    actual_recorder = identity(labels.get("录制人"))
    actual_text = identity(labels.get("录制文本"))
    if actual_speaker and actual_speaker != row.get("speaker_id"):
        add(report, "speaker_mismatch", "回包人员编号与放行清单不一致", sample_id=sid, path=path)
    if actual_recorder and roster.get("recorder_name") and actual_recorder != roster["recorder_name"]:
        add(report, "recorder_mismatch", "回包录制人与放行清单不一致", sample_id=sid, path=path)
    if actual_text and actual_text != row["text"].strip():
        add(report, "text_metadata_mismatch", "回包文本与放行台词不一致", sample_id=sid, path=path, severity="warning")


def inspect_archive(package, files, rows, paths, task_ids, roster, stage, report, channel, commit):
    matches = {}
    for name, item in files.items():
        if not name.endswith(".wav"):
            continue
        sid = ""
        path = item.filename
        try:
            metadata = read_sidecar(package, files.get(name[:-4] + ".json"))
            sid = match_sample(item, metadata, rows, paths, task_ids)
            if sid in matches:
                add(report, "duplicate_take", "同一样本对应多个录次", sample_id=sid, path=path)
                continue
            matches[sid] = None
            planned = _PIPELINE.local_wav(stage, rows[sid]["audio"])
            if planned.relative_to(stage).parts[0].casefold() in {".review", ".review-audio"}:
                raise ValueError("计划 WAV 使用了听审专用目录")
            planned.parent.mkdir(parents=True, exist_ok=True)
            digest = chunk_digest(package, item, planned)
            declared = metadata.get("audio_sha256")
            if declared is not None and (
                not isinstance(declared, str) or not SHA256.fullmatch(declared.lower()) or declared.lower() != digest
            ):
                add(report, "audio_hash_mismatch", "WAV 散列与回包辅助文件不一致", sample_id=sid, path=path)
                continue
            preview = stage / ".review-audio" / (hashlib.sha256(sid.encode()).hexdigest() + ".wav")
            with wave.open(str(planned), "rb") as audio:
                selected = known_channel(rows[sid], channel if audio.getnchannels() > 1 else None)
                make_preview = commit and audio.getnchannels() > 1 and selected is not None
            if make_preview:
                preview.parent.mkdir(parents=True, exist_ok=True)
            signal = measure_wav(planned, selected, preview if make_preview else None)
            if signal["channels"] > 1 and selected is None:
                add(report, "channel_required", "多声道 WAV 需确认试听和送评通道", sample_id=sid,
                    path=path, severity="error" if commit else "warning")
            check_platform_labels(report, sid, path, metadata, roster.get(sid, {}), rows[sid])
            if signal["rms_dbfs"] is not None and signal["rms_dbfs"] < -45:
                add(report, "low_signal", "抽样电平偏低，请复听", sample_id=sid, path=path, severity="warning")
            if signal["peak_clip_ratio"] is not None and signal["peak_clip_ratio"] >= .01:
                add(report, "possible_clipping", "抽样发现较多接近满幅的值，请复听", sample_id=sid,
                    path=path, severity="warning")
            if any((signal[key] or 0) >= 1 for key in ("leading_quiet_seconds", "trailing_quiet_seconds")):
                add(report, "quiet_boundary", "抽样检测到首尾低电平超过一秒，请复听录音边界",
                    sample_id=sid, path=path, severity="warning")
            record = {"sample_id": sid, "path": path, "audio": rows[sid]["audio"], "sha256": digest, **signal}
            capture = {}
            for key in ("distance_m", "noise", "position", "environment"):
                value = metadata.get(key)
                if (type(value) is str and value) or type(value) is int or (type(value) is float and math.isfinite(value)):
                    capture[key] = value
            if capture:
                record["capture"] = capture
            if make_preview:
                record["playback"] = preview.relative_to(stage).as_posix()
                record["playback_sha256"] = audio_digest(preview)
            matches[sid] = record
        except (OSError, ValueError, EOFError, wave.Error, RuntimeError, zipfile.BadZipFile) as exc:
            add(report, "invalid_wav" if sid else "unmatched_wav", str(exc), sample_id=sid, path=path)
    return matches


def stage_import(batch_dir, archive, stage, report, *, commit, replace, channel):
    source = batch_dir / "dataset.json"
    document = _PIPELINE.read_dataset(source)
    rows = {row["sample_id"]: row for row in document["samples"]}
    paths = {row["audio"].casefold(): sid for sid, row in rows.items()}
    mapping_path = batch_dir / "recording-map.json"
    mapping = _PIPELINE.read_json(mapping_path) if mapping_path.is_file() else {}
    task_ids = mapping.get("task_ids", {})
    roster = {row["sample_id"]: row for row in mapping.get("recording_rows", [])}
    dataset_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    if mapping.get("dataset_sha256", dataset_sha) != dataset_sha:
        raise ValueError("放行 JSON 与录制任务映射的版本不一致")
    if "acceptance_profile" in mapping:
        profile = mapping["acceptance_profile"]
        if (not isinstance(profile, dict) or not isinstance(profile.get("id"), str)
                or profile["id"] not in _PIPELINE.inspection_rules.PROFILE_LABELS
                or not isinstance(profile.get("targets"), dict) or not profile["targets"]):
            raise ValueError("录制任务映射中的验收目标无效")
        release = batch_dir / "release.json"
        if release.is_file() and _PIPELINE.read_json(release).get("acceptance_profile") != profile:
            raise ValueError("录制任务映射与放行记录的验收目标不一致")
        # The source bytes and receipt still refer to the approved dataset fingerprint.
        document["config"] = _PIPELINE.inspection_rules.validation_config(document, profile)
    if len(rows) != len(document["samples"]) or len(paths) != len(rows):
        raise ValueError("放行清单存在重复的样本编号或 WAV 路径")
    if not isinstance(task_ids, dict) or any(sid not in rows for sid in task_ids.values()):
        raise ValueError("录制任务映射有无效的原样本编号")
    revisions = list_revisions(batch_dir)
    if revisions:
        previous = revision_path(batch_dir, revisions[0]["revision"])
        previous_receipt = _PIPELINE.read_json(previous / "recordings.json")
        if previous_receipt["dataset_sha256"] != dataset_sha:
            raise ValueError("已有录音版本与放行清单不符")
    else:
        previous = previous_receipt = None
    if replace and previous is None:
        raise ValueError("请先导入完整录音批次，再上传补录")
    with zipfile.ZipFile(archive) as package:
        files = archive_entries(package)
        matches = inspect_archive(package, files, rows, paths, task_ids, roster, stage, report, channel, commit)
    if not matches and not report["errors"]:
        add(report, "no_wavs", "ZIP 里没有与放行批次对应的 WAV")
    prior_rows = {item["sample_id"]: item for item in previous_receipt["samples"]} if previous_receipt else {}
    for sid, row in rows.items():
        if sid in matches:
            continue
        if replace and sid in prior_rows:
            record = prior_rows[sid]
            if commit:
                for key in ("audio", "playback"):
                    relative = record.get(key)
                    if relative:
                        dest = _PIPELINE.local_wav(stage, relative)
                        origin = _PIPELINE.local_wav(previous, relative)
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(origin, dest)
                        digest_key = "sha256" if key == "audio" else "playback_sha256"
                        if audio_digest(dest) != record[digest_key]:
                            add(report, "retained_wav_changed", "原听审版本音频指纹已改变",
                                sample_id=sid, path=relative)
            matches[sid] = record
        else:
            add(report, "missing_wav", "放行样本缺少 WAV", sample_id=sid, path=row["audio"])
    report["samples"] = [matches[sid] for sid in rows if matches.get(sid)]
    report["samples_count"] = len(report["samples"])
    digests = defaultdict(list)
    for item in report["samples"]:
        digests[item["sha256"]].append(item["sample_id"])
    for identical in digests.values():
        if len(identical) > 1:
            add(report, "identical_wav", "多个样本的 WAV 文件完全相同：" + "、".join(identical))
    pairs = defaultdict(list)
    for item in report["samples"]:
        pair = rows[item["sample_id"]].get("pair_id")
        if pair:
            pairs[pair].append(item)
    for pair, items in pairs.items():
        if len(items) != 2:
            continue
        first, second = items
        differences = [
            label for key, label in {"channels": "声道数", "sample_rate": "采样率", "sample_width_bits": "位深",
                                    "channel": "送评通道"}.items()
            if first[key] is not None and second[key] is not None and first[key] != second[key]
        ]
        labels = {"distance_m": "距离", "noise": "噪声", "position": "方位", "environment": "环境"}
        a, b = first.get("capture", {}), second.get("capture", {})
        differences.extend(labels[key] for key in a.keys() & b.keys() if a[key] != b[key])
        if differences:
            add(report, "pair_recording_profile_mismatch", f"对照 {pair} 的录制条件有差异：" + "、".join(differences),
                sample_id=first["sample_id"], path=first["path"], severity="warning")
    report["required_channel_count"] = sum(
        item["code"] == "channel_required" for k in ("warnings", "errors") for item in report[k]
    )
    report["ok"] = not report["errors"]
    if not commit or not report["ok"]:
        return
    current_rows = {item["sample_id"]: item for item in report["samples"]}
    changed = {sid for sid, item in current_rows.items()
               if any(item[k] != prior_rows.get(sid, {}).get(k) for k in ("sha256", "channel"))}
    if previous is not None and not changed:
        report.update(revision=previous.name, project_dir=str(previous), changed_samples=[])
        return
    if previous is not None and not replace:
        add(report, "revision_exists", "已有听审版本。通过补录入口提交新的录音，保留原版本")
        report["ok"] = False
        return
    groups_changed = {rows[sid].get("pair_id") for sid in changed} - {None, ""}
    redo = changed | {sid for sid, row in rows.items() if row.get("pair_id") in groups_changed}
    document["config"]["review_mode"] = "joint"
    document["config"].setdefault("show_text", True)
    for sid, row in rows.items():
        item = current_rows[sid]
        if item["channels"] > 1:
            row["channel"] = item["channel"]
    (stage / "dataset.json").write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    revision = "r-" + uuid.uuid4().hex[:16]
    receipt = {
        "revision": revision, "created_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
        "changed_samples": sorted(changed), "resubmit_samples": sorted(redo),
        "samples_count": len(current_rows), "dataset_sha256": dataset_sha, "samples": report["samples"],
    }
    (stage / "recordings.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if previous is not None and set(rows) - redo:
        ReviewStore(stage).carry_forward(ReviewStore(previous), set(rows) - redo)
    target = stage.parent / revision
    stage.rename(target)
    report.update(revision=revision, project_dir=str(target), changed_samples=sorted(changed),
                  resubmit_samples=sorted(redo))


def import_recordings(batch_dir, archive, *, commit=False, replace=False, channel=None):
    """Preflight or import an archive using the frozen dataset and approved mapping."""
    report = {"ok": False, "errors": [], "warnings": [], "samples": [],
              "samples_count": 0, "required_channel_count": 0}
    try:
        if channel is not None and (type(channel) is not int or channel < 0):
            raise ValueError("通道必须为从 0 起计的整数")
        archive = Path(archive)
        if archive.stat().st_size > MAX_ARCHIVE_BYTES:
            raise ValueError("ZIP 文件超过 1 GiB")
        batch_dir = Path(batch_dir).resolve()
        directory = batch_dir / "revisions"
        directory.mkdir(exist_ok=True)
        with (PUBLISH_LOCK if commit else nullcontext()), tempfile.TemporaryDirectory(prefix=".import-", dir=directory) as temp:
            stage_import(batch_dir, archive, Path(temp), report, commit=commit, replace=replace, channel=channel)
    except (OSError, KeyError, TypeError, ValueError, EOFError, RuntimeError, NotImplementedError, zipfile.BadZipFile) as exc:
        add(report, "invalid_archive", str(exc))
        report["ok"] = False
    return report
