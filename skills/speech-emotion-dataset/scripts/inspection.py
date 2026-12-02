"""Rules and metrics shared by the CLI and managed dataset inspector."""

from collections import Counter, defaultdict
from hashlib import sha256
from itertools import combinations
import json


RULE_VERSION = "2.1"
EMOTIONS = ("开心", "悲伤", "愤怒", "害怕", "厌恶", "惊讶")
LABELS = ("中性", *EMOTIONS)
PROFILE_LABELS = {
    "ser170-merged": "170 条 · 中性并入普通情绪",
    "ser170-new": "170 条 · 中性新录",
    "ser170-stock": "170 条 · 存量 ASR 中性",
    "ser170-demo": "170 条 · 公开合成演示",
    "custom": "自定义验收目标",
}
TARGET_FIELDS = (
    "labels", "total_quota", "group_quotas", "label_quotas", "scene_quotas", "scene_label_quotas",
    "pair_groups", "pair_combinations", "scene_pair_combinations", "new_recording_groups",
    "existing_recording_groups", "gold_quotas", "require_pair_target_labels", "forbid_label_words",
    "label_aliases", "check_cue_quotes",
)


def declared_targets(config):
    return {name: config[name] for name in TARGET_FIELDS if name in config}


def profile_choices():
    return [{"id": key, "label": label} for key, label in PROFILE_LABELS.items()]


def group_binding(dataset, aliases):
    config = dataset["config"]
    targets = config.get("group_quotas")
    names = set(targets) if isinstance(targets, dict) else set()
    names.update(row["group"] for row in dataset["samples"])
    found = [name for name in aliases if name in names]
    if len(found) > 1:
        raise ValueError("请统一采集分组名称：" + "、".join(found))
    return found[0] if found else aliases[0]


def builtin_targets(dataset, profile_id):
    stock = profile_id == "ser170-stock"
    merged = profile_id == "ser170-merged"
    ordinary = group_binding(dataset, ("普通情绪", "普通情绪录音", "普通情绪新录", "普通"))
    paired = group_binding(dataset, ("同句对照", "同句不同情绪", "同句对照录音"))
    config = dataset["config"]
    targets = {name: config[name] for name in (
        "scene_quotas", "scene_label_quotas", "scene_pair_combinations", "label_aliases"
    ) if name in config}
    group_quotas = {ordinary: 140 if merged else 120, paired: 30}
    label_quotas = {ordinary: dict.fromkeys(LABELS if merged else EMOTIONS, 20), paired: dict.fromkeys(EMOTIONS, 5)}
    new_groups, existing_groups = [ordinary, paired], []
    if merged:
        gold_quotas = {ordinary: label_quotas[ordinary]}
    else:
        neutral = group_binding(dataset, (
            ("存量 ASR 中性", "存量ASR中性", "存量ASR", "中性", "中性录音", "中性示例") if stock
            else ("中性", "中性录音", "中性示例", "中性情绪")
        ))
        group_quotas[neutral] = 20
        gold_quotas = {neutral: {"中性": 20}}
        if stock:
            existing_groups.append(neutral)
        else:
            new_groups.append(neutral)
            label_quotas[neutral] = {"中性": 20}
    targets.update(
        labels=list(LABELS), total_quota=170,
        group_quotas=group_quotas, label_quotas=label_quotas,
        gold_quotas=gold_quotas, require_pair_target_labels=True,
        pair_groups=[paired], pair_combinations=[list(pair) for pair in combinations(EMOTIONS, 2)],
        new_recording_groups=new_groups, existing_recording_groups=existing_groups,
        forbid_label_words=True,
    )
    return targets


def count_map(value):
    return isinstance(value, dict) and all(
        isinstance(key, str) and key.strip() and type(count) is int and count >= 0
        for key, count in value.items()
    )


def confirm_profile(dataset, request):
    profile_id = request.get("profile_id")
    if not isinstance(profile_id, str) or profile_id not in PROFILE_LABELS:
        raise ValueError("请选择已知的验收目标")
    if profile_id != "custom":
        targets = builtin_targets(dataset, profile_id)
    else:
        supplied = request.get("targets", {})
        if not isinstance(supplied, dict) or not set(supplied) <= set(TARGET_FIELDS):
            raise ValueError("自定义验收目标包含无法识别的配置")
        targets = {**declared_targets(dataset["config"]), **supplied}
        total, groups = targets.get("total_quota"), targets.get("group_quotas")
        labels = targets.get("labels")
        if (type(total) is not int or total < 1 or not groups or not count_map(groups)
                or sum(groups.values()) != total or not isinstance(labels, list)
                or not labels or any(not isinstance(label, str) or not label.strip() for label in labels)
                or len(set(labels)) != len(labels)):
            raise ValueError("自定义验收需填写有效标签、总样本数和各分组目标，分组目标之和须等于总数")
        for field in ("new_recording_groups", "existing_recording_groups", "pair_groups"):
            if field in targets and (
                    not isinstance(targets[field], list)
                    or any(not isinstance(name, str) or name not in groups for name in targets[field])):
                raise ValueError(f"{field} 须使用已填写目标的分组")
        existing = set(targets.get("existing_recording_groups", []))
        new = set(targets.get("new_recording_groups", set(groups) - existing))
        if new & existing or new | existing != set(groups):
            raise ValueError("新录与存量分组须互不重叠，并覆盖全部验收分组")
        targets["new_recording_groups"] = sorted(new)
        targets["existing_recording_groups"] = sorted(existing)
        label_targets = targets.get("label_quotas", {})
        if not isinstance(label_targets, dict) or not set(label_targets) <= set(groups):
            raise ValueError("分组情绪配额须使用已填写目标的分组")
        for group in sorted(new):
            by_label = label_targets.get(group)
            if not count_map(by_label) or not set(by_label) <= set(labels) or sum(by_label.values()) != groups[group]:
                raise ValueError(f"请补齐「{group}」各情绪目标，合计须等于分组目标")
    return {"id": profile_id, "label": PROFILE_LABELS[profile_id], "version": RULE_VERSION, "targets": targets}


def validation_config(dataset, profile):
    config = dataset["config"]
    if profile is None:
        return config
    return {**{k: v for k, v in config.items() if k not in TARGET_FIELDS}, **profile["targets"]}


def collect_risks(rows, normalize_text, report):
    def warn(code, detail, related, scope=None):
        report["warnings"].append({"code": code, "detail": detail,
                                   "sample_ids": list(dict.fromkeys(row["sample_id"] for row in related)),
                                   **({"scope": scope} if scope is not None else {})})

    prior = defaultdict(list)
    by_prefix, by_label = defaultdict(list), defaultdict(list)
    independent_by_group = defaultdict(list)
    scene_sizes = Counter(row["scene"] for row in rows)
    speakers = {row["speaker_id"] for row in rows if row["speaker_id"]}
    for row in rows:
        normalized = normalize_text(row["text"])
        if len(normalized) >= 8:
            grams = frozenset(normalized[n:n + 2] for n in range(len(normalized) - 1))
            candidates = {other["sample_id"]: (other, key, other_grams)
                          for gram in sorted(grams) for other, key, other_grams in prior[gram]}
            similar = []
            for other, key, other_grams in candidates.values():
                if key == normalized or (row["pair_id"] and row["pair_id"] == other["pair_id"]):
                    continue
                overlap = len(grams & other_grams)
                if 5 * overlap >= 4 * (len(grams) + len(other_grams) - overlap):
                    similar.append(other)
            if similar:
                warn("near_duplicate", "组外中文二元字组相似度达到 80%，请检查是否重复考查。",
                     [row, *similar], row["sample_id"])
            for gram in grams:
                prior[gram].append((row, normalized, grams))
            by_prefix[(row["scene"], normalized[:4])].append(row)
        if row["intended_label"]:
            by_label[row["intended_label"]].append(row)
            if not row["pair_id"]:
                independent_by_group[row["group"]].append(row)

    for (scene, prefix), members in by_prefix.items():
        if len(members) >= 4 and len(members) * 4 >= scene_sizes[scene]:
            warn("template_concentration",
                 f"「{scene}」有 {len(members)}/{scene_sizes[scene]} 条以「{prefix}」开头。",
                 members, f"{scene}:{prefix}")
    if len(speakers) > 1:
        for label, members in by_label.items():
            counted = Counter(row["speaker_id"] for row in members if row["speaker_id"])
            if len(members) < 5 or not counted:
                continue
            speaker, count = counted.most_common(1)[0]
            if count * 5 >= len(members) * 4:
                warn("speaker_concentration", f"「{label}」有 {count}/{len(members)} 条分配给同一说话人。",
                     [row for row in members if row["speaker_id"] == speaker], label)
    if len(scene_sizes) > 1:
        for label, members in by_label.items():
            if len(members) < 5:
                continue
            scene, count = Counter(row["scene"] for row in members).most_common(1)[0]
            if scene and count * 5 >= len(members) * 4:
                warn("scene_concentration", f"「{label}」有 {count}/{len(members)} 条集中于「{scene}」。",
                     [row for row in members if row["scene"] == scene], label)
    if len(rows) >= 20:
        if len(scene_sizes) == 1 and all(scene_sizes):
            warn("single_scene_design", f"{len(rows)} 条样本都属于同一场景。请确认该范围是否符合本轮目标。",
                 rows, "dataset")
        if len(speakers) == 1 and all(row["speaker_id"] for row in rows):
            warn("single_speaker_design", f"{len(rows)} 条样本只规划给一位说话人。请确认是否需要覆盖其他声音。",
                 rows, "dataset")
    for group, members in independent_by_group.items():
        if len(members) < 30:
            continue
        label_counts = Counter(row["intended_label"] for row in members)
        questions = defaultdict(list)
        for row in members:
            if "？" in row["text"] or "?" in row["text"]:
                questions[row["intended_label"]].append(row)
        all_questions = sum(map(len, questions.values()))
        for label, hits in questions.items():
            count = label_counts[label]
            rest = len(members) - count
            rest_hits = all_questions - len(hits)
            if count >= 10 and rest >= 20 and 4 * len(hits) >= 3 * count and 20 * rest_hits <= 7 * rest:
                warn("question_pattern_concentration",
                     f"「{group}」中「{label}」有 {len(hits)}/{count} 条含问号，其他标签为 {rest_hits}/{rest} 条。"
                     "请复核句式是否会提示标签，并考虑补充自然的非问句表达。",
                     hits, f"{group}:{label}")


def finding_category(code):
    if code.startswith("pair") or code in {"missing_pair_id", "unexpected_pair_id", "scene_pair_combinations"}:
        return "pair"
    if code in {"quota_mismatch", "profile_labels", "profile_source", "target_unconfirmed", "undeclared_group"}:
        return "quota"
    if code in {"label_in_text", "unexpected_text_duplicate", "near_duplicate", "empty_text",
                "possible_lexical_cue", "template_concentration", "label_boundary_review", "emotion_word_review",
                "script_markup", "written_register", "stage_instruction_in_text", "direct_emotion_expression"}:
        return "text"
    if code in {"missing_cue", "cue_word_missing", "speaker_concentration", "scene_concentration",
                "revision_needs_review", "cue_inside_text", "generic_cue", "question_pattern_concentration",
                "single_scene_design", "single_speaker_design"}:
        return "cue"
    return "structure"


def refresh_findings(report):
    findings = {}
    for severity, bucket in (("error", "errors"), ("warning", "warnings"), ("info", "information")):
        for item in report.get(bucket, ()):
            code = item["code"]
            ids = sorted(set(item["sample_ids"]))
            discriminator = item.get("scope", item["detail"])
            raw = json.dumps([code, severity, discriminator, ids, item.get("evidence")],
                             ensure_ascii=False, sort_keys=True).encode("utf-8")
            key = f"{code}-{sha256(raw).hexdigest()[:16]}"
            findings[key] = {**item, "id": key, "severity": severity,
                             "category": item.get("category", finding_category(code))}
    report["findings"] = list(findings.values())
    report["ok"] = not report["errors"]
    return report


def metrics_for(document, pairs, report, config, normalize_text):
    rows = document["samples"]
    pair_errors = {"invalid_id", "duplicate_id", "shared_audio_path", "invalid_audio_path", "invalid_preset",
                   "empty_text", "pair_size_or_id", "pair_speaker_id", "pair_text", "pair_group",
                   "pair_scene", "pair_preset", "missing_pair_id", "unexpected_pair_id"}
    invalid = {sample for issue in report["errors"] if issue["code"] in pair_errors
               for sample in issue["sample_ids"]}
    valid_pairs = {key for key, members in pairs.items() if len(members) == 2
                   and not any(row["sample_id"] in invalid for row in members)}
    intended = lambda pair: tuple(sorted(row["intended_label"] for row in pair))
    observed = Counter(intended(pair) for pair in pairs.values() if len(pair) == 2)
    valid = Counter(intended(pairs[key]) for key in valid_pairs)
    configured = config.get("pair_combinations")
    targets = Counter(tuple(sorted(pair)) for pair in configured if isinstance(pair, list)
                      and len(pair) == 2 and all(isinstance(label, str) for label in pair)) \
        if isinstance(configured, list) else None
    combinations_found = set(observed) | (set(targets) if targets is not None else set())
    unique_texts = {normalized for row in rows if (normalized := normalize_text(row["text"]))}
    return {
        "records": len(rows), "unique_texts": len(unique_texts), "pairs": len(pairs),
        "valid_pairs": len(valid_pairs), "valid_pair_ids": sorted(valid_pairs),
        "scenes": len({row["scene"] for row in rows if row["scene"].strip()}),
        "speakers": len({row["speaker_id"] for row in rows if row["speaker_id"].strip()}),
        "labels": len(config["labels"]) if isinstance(config.get("labels"), list) else 0,
        "new_recording": sum(row["group"] not in config.get("existing_recording_groups", ())
                             for row in rows) if isinstance(config.get("existing_recording_groups", []), list) else None,
        "pair_combinations": [{"labels": list(key), "target": targets[key] if targets is not None else None,
                               "actual": observed[key], "valid": valid[key]} for key in sorted(combinations_found)],
    }
