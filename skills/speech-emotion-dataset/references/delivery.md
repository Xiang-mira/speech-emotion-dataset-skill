# 数据集 JSON、音频和交付

## 数据集结构

在项目根目录写入 UTF-8 的 `dataset.json`。它是一个 JSON 对象。样本、配额和项目说明放在同一文件中，可直接交给检测器。

| 顶层字段 | 内容 |
|---|---|
| `schema_version` | 当前结构版本，整数 1。 |
| `dataset_id` | 数据集的稳定编号，同批次的采录稿和定稿使用相同编号。 |
| `metadata` | 项目名称 `title` 和评测目标 `objective`，均为字符串。 |
| `config` | 标签、配额、配对规则和听审选项。 |
| `samples` | 样本数组，每个成员对应一条计划或实录 WAV。 |
| `annotations`、`annotation_source` | 由定稿命令写入。前者存放逐条人工定稿，后者记录定稿 CSV 文件名和 SHA-256。 |

### 样本字段

| 字段 | 内容 |
|---|---|
| `sample_id`、`audio` | 唯一样本编号和相对项目根目录的 WAV 路径。路径使用正斜杠，例如 `audio/S01.wav`。计划阶段填写约定文件名。 |
| `scene`、`group` | 业务场景、采录分组。两者分别计数。 |
| `speaker_id`、`text` | 匿名说话人编号和只需朗读的文字，或存量录音的实际转写。 |
| `intended_label`、`cue` | 朗读预设及表演提示。存量录音的朗读预设可用空字符串。 |
| `pair_id` | 同一组对照共享。独立样本用空字符串。对照两条位于同一场景和分组，逐字同文，录制人相同。新录对照使用不同朗读预设。配置为存量录音的对照填写各自的来源编号，朗读预设留空。 |
| `source_id`、`channel` | 存量录音的来源编号及接收端需要的语音通道。按项目填写，JSON 中通道从整数 0 起计。 |

前五行的字段均为字符串。待录样本只使用上述采录字段，人工金标由定稿命令写入顶层 `annotations`。

记录一条待录任务的最小示例如下。实际项目可按需求扩展配置。

```json
{
  "schema_version": 1,
  "dataset_id": "lighting-neutral-demo",
  "metadata": {
    "title": "灯光状态中性试采",
    "objective": "检查日常描述灯光状态时是否误报情绪"
  },
  "config": {
    "labels": ["中性"],
    "total_quota": 1,
    "scene_label_quotas": {"灯光状态": {"中性": 1}},
    "new_recording_groups": ["中性"],
    "forbid_label_words": true
  },
  "samples": [
    {
      "sample_id": "L01",
      "scene": "灯光状态",
      "group": "中性",
      "speaker_id": "SPK01",
      "text": "玄关的灯开着，走廊的灯关着。",
      "intended_label": "中性",
      "cue": "用平时报告灯光状态的语气。",
      "pair_id": "",
      "audio": "audio/L01.wav"
    }
  ]
}
```

### 配额与听审设置

- `labels` 定义有效标签。按需使用 `total_quota`、`group_quotas`、`scene_quotas` 和按组设置的 `label_quotas`。`scene_label_quotas` 为场景到标签及数量的映射，防止全局数量正确时个别场景错配。
- `pair_groups` 批量指定对照分组。`pair_combinations` 指定全批组合，`scene_pair_combinations` 按场景指定组合。两者都以两标签数组表示一组，按实际组数重复填写。组合中的先后顺序可互换。
- `new_recording_groups` 与 `existing_recording_groups` 分别标识新录和存量录音分组。存量分组需记录 `source_id`。`forbid_label_words` 与 `label_aliases` 用于识别标签泄漏。`check_cue_quotes` 控制提示词中引用片段的检查。
- `gold_quotas` 按组列出人工金标目标。启用 `require_pair_target_labels` 时，组内两条金标须覆盖原计划组合，两条金标允许互换。出现配额缺口时按实际缺口补录或替换，保留原始金标。
- 听审使用 `review_mode`（`joint` 或 `third`）、`show_text` 和 `checkpoint`。需变更已开始听审的项目时，按已有版本规则保存原数据。

旧项目仍可提供 `collection.csv` 和 `config.json`。项目有 `dataset.json` 时，程序使用该文件。使用 `--dataset` 可指定另一份 JSON，`--project` 始终确定 WAV 的相对路径基准。

## 已定稿的标签

`final.csv` 逐条提供 `sample_id,human_label,initial_disagreement,version,quality`，通过音质验收记为 `pass`。从外部接收定稿时，确认负责人或提供方、定稿版本和质量依据，并保留源表。人工金标以已确认的听审结论为准。初审分歧以布尔值保存，外部记录缺失该项时可用 `null`。

使用 `finalize` 核对实际 WAV、样本编号、标签、音质、版本和配额。成功后默认写出 `dataset.final.json`，保留原采录 JSON。定稿 JSON 中的 `annotations` 是独立数组，通过 `sample_id` 关联，`annotation_source` 保存原始定稿文件的名称和散列。原判和复核过程可通过听审端的 `audit.csv` 追溯。

## 接收端映射

导出前取接收端有效样例或文档，核对字段名、枚举大小写、可空项、编码和路径基准。配置中 `fields` 的键是目标列名，值是来源列名。下例为本工具公开定义的 JSONL 演示协议。

```json
{
  "fields": {"sample_id":"sample_id","audio":"audio","human_label":"human_label","intended_label":"intended_label","pair_id":"pair_id","speaker_id":"speaker_id"},
  "required": ["sample_id","audio","human_label"],
  "omit_empty": true,
  "audio_base": "manifest"
}
```

若接收端使用另一套标签，可加 `label_map` 指定每个中文标签的目标值。`audio_base: "manifest"` 表示音频路径相对输出清单。`omit_empty: true` 省略空的可选字段。接收端若要求最长时长或多声道必须选通道，可配置 `audio_rules`，例如 `{"max_seconds":30,"require_channel_for_multichannel":true}`，并映射 `channel`（从零开始的整数）。时长与通道设置取决于接收端。程序按完整清单检查音频、有效标签及对照关系，生成后回读 JSONL。文件、人工定稿和源清单统一按样本编号关联。缺音频、无标签或配对不完整时先修复或明确重建正式批次，再导出。

只在当前项目的 `.agents/skills/` 安装了技能时，在该项目根目录执行 `py -3 .agents/skills/speech-emotion-dataset/scripts/pipeline.py check --project my-first-eval`，将 `my-first-eval` 换成实际清单目录。该命令适用于 Windows，macOS 或 Linux 将开头的 `py -3` 换成 `python3`。

下载了完整仓库时，从仓库根目录执行下列命令，将 `PROJECT` 换为当前清单目录。

```text
python skills/speech-emotion-dataset/scripts/pipeline.py check --project PROJECT
python skills/speech-emotion-dataset/scripts/pipeline.py recording-list --project PROJECT --out PROJECT/recording-list.csv
python skills/speech-emotion-dataset/scripts/pipeline.py audio --project PROJECT
python skills/speech-emotion-dataset/scripts/pipeline.py finalize --project PROJECT --final PROJECT/final.csv
python skills/speech-emotion-dataset/scripts/pipeline.py export --project PROJECT --dataset PROJECT/dataset.final.json --profile examples/demo/profile.json --out PROJECT/manifest.jsonl
```

`recording-list` 导出 Excel 可打开的 UTF-8 BOM CSV 副本。旧项目也可继续用 `export --final PROJECT/final.csv` 指定单独的人工定稿来源。将 JSONL 和按相同相对路径组织的 WAV 一起交给接收端。第三方平台的兼容结论应来自该平台实际读入结果。使用演示读入器时在报告里标明名称。
