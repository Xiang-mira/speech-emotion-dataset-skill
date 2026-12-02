"""Deterministic evidence for reviewing draft speech, in addition to structural checks."""

from collections import defaultdict
import re
import unicodedata


TRADITIONAL = str.maketrans(
    "開憤驚訝厭惡傷氣懼興樂悅歡擔憂慮",
    "开愤惊讶厌恶伤气惧兴乐悦欢担忧虑",
)
CLAUSE_BREAKS = re.compile(r"[。！？!?，,、；;：:]")
INCIDENTAL_CONTEXT = {
    "开心": ("开心果",),
    "中性": ("中性笔", "中性色", "中性洗涤剂", "中性清洁剂"),
    "生气": ("生气勃勃",),
}
SCRIPT_FIELD = re.compile(
    r"(?:^|[\r\n])[\s*#>]*"
    r"(?:录制文本|台词|语气要求|表演提示|情绪标签|角色设定|参考读法|音频文件名)\s*[:：]"
    r"|</?(?:speak|break|prosody|emphasis)\b[^>]*>"
    r"|\{\{[^{}\r\n]+\}\}|\$\{[^{}\r\n]+\}",
    re.IGNORECASE,
)
STAGE_NOTE = re.compile(
    r"[（(\[【〔]([^）)\]】〕\r\n]{1,24})[）)\]】〕]",
)
STAGE_ACTION = re.compile(
    r"停顿|降调|提音|压低|低声|小声|提高音量|重读|拖长|叹气|吸气|放慢|语速|笑着|带哭腔"
    r"|摊手|摆手|挥手|摇头|点头|皱眉|撇嘴|捂脸|翻白眼|咳嗽|哽咽|清嗓|沉默|停一下|顿一下|冷笑|苦笑|大笑|哭泣|哭着"
)
ASSISTANT_PHRASES = ("作为一个语言模型", "作为一名人工智能", "作为AI助手", "根据您的需求",
                     "很高兴为您服务", "很荣幸为您", "感谢您的提问", "尊敬的用户")
FORMAL_MARKERS = ("首先", "其次", "综上所述", "与此同时", "敬请", "特此", "请务必",
                  "在此说明", "具体如下", "以下内容", "为确保", "以便更好地",
                  "依据", "对其", "后续操作", "相关事项", "予以", "进行处置", "按规定流程", "操作规范", "依照规定")
GENERIC_CUES = ("自然朗读", "自然表达", "正常朗读", "按相应语气朗读", "按照要求朗读",
                "有感情地朗读", "带感情朗读", "有感情地读", "带感情地读", "用对应情绪朗读",
                "有感情地说", "注意语气", "注意感情", "自然一点", "语调自然", "语速自然",
                "按预设情绪读", "按情绪朗读")
EMOTION_HINTS = {
    "开心": ("高兴", "快乐"), "悲伤": ("伤心", "难过"), "愤怒": ("气愤",),
    "害怕": ("恐惧",), "厌恶": ("嫌恶", "反感"), "惊讶": ("吃惊", "诧异"),
}
EXPLICIT_FEELING = re.compile(
    r"我(?:现在|刚才|当时)?(?:真的|真|特别|实在|最|很|太|好|有点|有些|挺|非常)"
    r"(?:讨厌|厌烦|[怕慌烦气](?=[。！？!?，,、；;：:\s]|$))"
    r"|[气吓烦急乐愁]死我了|我[气吓烦急乐愁]死了"
)


def normalized(value):
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold().translate(TRADITIONAL)
                   if char.isalnum())


def folded_positions(text):
    parts, offsets = [], []
    for index, original in enumerate(text):
        part = normalized(original)
        parts.append(part)
        offsets.extend([index] * len(part))
    return "".join(parts), offsets


def evidence(text, start, end, field="text"):
    return {"field": field, "start": start, "end": end, "text": text[start:end]}


def latin_neighbor(text, index):
    char = normalized(text[index]) if 0 <= index < len(text) else ""
    return bool(char and char.isascii())


def label_findings(text, forbidden):
    compact, offsets = folded_positions(text)
    matches = defaultdict(list)
    for word in forbidden:
        key = normalized(word)
        if not key:
            continue
        for found in re.finditer(re.escape(key), compact):
            start, end = found.span()
            original_start, original_end = offsets[start], offsets[end - 1] + 1
            if key.isascii() and (latin_neighbor(text, original_start - 1) or latin_neighbor(text, original_end)):
                continue
            span = text[original_start:original_end]
            incidental = any(compact.startswith(form, start)
                             and not CLAUSE_BREAKS.search(text[original_start:offsets[start + len(form) - 1] + 1])
                             for form in INCIDENTAL_CONTEXT.get(key, ()))
            if incidental or CLAUSE_BREAKS.search(span):
                matches["context"].append(evidence(text, original_start, original_end))
            elif normalized(span) == key:
                matches["direct"].append(evidence(text, original_start, original_end))
    return {key: list({(row["start"], row["end"]): row for row in values}.values())
            for key, values in matches.items()}


def text_findings(rows, config):
    """Report visible evidence. Style and performance suitability are human decisions."""
    findings = {}
    pairs = defaultdict(list)
    blocked = config.get("forbid_label_words", True) is True
    forbidden = []
    for name in ("labels", "label_aliases"):
        values = config.get(name, [])
        if isinstance(values, list):
            forbidden.extend(item for item in values if isinstance(item, str) and item)
    configured = {normalized(word) for word in forbidden}
    if "愤怒" in configured:
        forbidden.append("生气")
        configured.add("生气")
    hints = [word for label, words in EMOTION_HINTS.items() if label in configured
             for word in words if normalized(word) not in configured]
    generic_cues = {normalized(term) for term in GENERIC_CUES}

    def add(code, detail, row, spans=(), severity="warning"):
        sid = row.get("sample_id", "")
        span_key = tuple((part["field"], part["start"], part["end"], part["text"]) for part in spans)
        key = (code, row.get("pair_id") or sid, span_key)
        item = findings.setdefault(key, {"code": code, "detail": detail, "severity": severity,
                                         "sample_ids": [], "evidence": list(spans)})
        if sid not in item["sample_ids"]:
            item["sample_ids"].append(sid)

    for row in rows:
        text, cue = row.get("text", ""), row.get("cue", "")
        if row.get("pair_id"):
            pairs[row["pair_id"]].append(row)
        keywords = label_findings(text, forbidden)
        if keywords.get("direct"):
            add("label_in_text", "台词出现标签或已登记别名，含插入空格、符号或常见繁体写法。",
                row, keywords["direct"], "error" if blocked else "warning")
        if keywords.get("context"):
            add("label_boundary_review", "字面与标签重合，请核对是否为固定词或跨句巧合。",
                row, keywords["context"])
        implicit = label_findings(text, hints).get("direct", [])
        implicit += [evidence(text, *match.span()) for match in EXPLICIT_FEELING.finditer(text)]
        if implicit:
            add("emotion_word_review", "台词包含可能直接暗示情绪的词或情绪自述，请核对是否影响语气辨别。",
                row, implicit)
        markup = [evidence(text, *match.span()) for match in SCRIPT_FIELD.finditer(text)]
        if markup:
            add("script_markup", "录制文本疑似混入提示词字段、语音控制标记或变量占位符。",
                row, markup, "error")
        stage = [evidence(text, *match.span()) for match in STAGE_NOTE.finditer(text)
                 if STAGE_ACTION.search(match[1])]
        if stage:
            add("stage_instruction_in_text", "括注疑似表演动作，请核对是否应挪到表演提示。", row, stage)
        compact_text, offsets = folded_positions(text)
        assistant = [term for term in ASSISTANT_PHRASES if normalized(term) in compact_text]
        formal = [term for term in FORMAL_MARKERS if normalized(term) in compact_text]
        if assistant or len(formal) >= 2:
            spans = []
            for term in (*assistant, *formal):
                word = normalized(term)
                index = compact_text.index(word)
                spans.append(evidence(text, offsets[index], offsets[index + len(word) - 1] + 1))
            add("written_register", "命中助手套话或多处书面用语，请按所属场景判断是否像自然口语。",
                row, spans)
        cue_key = normalized(cue)
        if len(cue_key) >= 8 and cue_key in compact_text:
            index = compact_text.index(cue_key)
            add("cue_inside_text", "表演提示的文字也出现在台词中，请核对是否混入朗读内容。",
                row, [evidence(text, offsets[index], offsets[index + len(cue_key) - 1] + 1)])
        if cue_key and (cue_key.removeprefix("请") in generic_cues or cue_key == normalized(row.get("intended_label", ""))):
            add("generic_cue", "提示仅重复标签或笼统要求，请核对是否给出了具体可执行的读法。",
                row, [evidence(cue, 0, len(cue), "cue")])

    for pair in pairs.values():
        if len(pair) != 2:
            continue
        left, right = pair
        cue = left.get("cue", "")
        if normalized(cue) and normalized(cue) == normalized(right.get("cue", "")):
            for row in pair:
                add("pair_same_cue", "两种语气使用相同提示，请人工确认同一句话的两种演法。",
                    row, [evidence(row["cue"], 0, len(row["cue"]), "cue")])
    return list(findings.values())
