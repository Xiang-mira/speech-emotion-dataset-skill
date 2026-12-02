---
name: speech-emotion-dataset
description: 当用户要设计或检查语音情绪识别评测集 JSON、分配采录配额、编写录制文本和语气对照、组织已有录音的双人听审，或将人工定稿导出为评分清单时使用。
---

# 语音情绪评测集

判断使用者现在有什么，交付该阶段的实物。用稳定的样本编号贯穿采录、听审和导出。刚排定的录制任务、已收到的 WAV 和具有有效金标的样本应分别计数。

| 现有输入 | 执行动作 | 本次交付 |
|---|---|---|
| 业务需求，可附场景、候选句或旧表 | 读取[设计与提示词](references/design.md)和[JSON 字段与交付](references/delivery.md)。设计覆盖与配额，写出全部文本和表演提示，逐条核验。 | 可单独下载的 `dataset.json`、直接打开本次数据的检查入口和核验结果。只请求某一部分时取相应结果。 |
| 已有评测集 JSON | 运行脚本的 `check`，用[离线检测器](assets/speech_emotion_dataset_inspector.html)定位覆盖、配对与文本问题。 | 按样本编号给出问题和人工抽检结果。 |
| 录音及对应编号或清单 | 读取[听审与复核](references/review.md)。核对编号、可读性、来源及缺件，按配置建立两份独立听审任务。 | 可试听的任务、缺件记录、原始意见。人工听审完成后交付定稿与审计记录。 |
| 已定稿的人工标签、对应音频及接收规范 | 读取[JSON 字段与交付](references/delivery.md)。核对来源、版本和实录，使用 `finalize` 生成定稿 JSON。需要送评时再按接收端映射导出。 | `dataset.final.json`。送评时交付评分 JSONL、WAV 和回读核验结果。 |

1. 从需求推出能确定的内容。无总量时可提出有依据的试采配额，并明确假设。有硬性要求冲突时列出算式，继续完成与两种口径都兼容的工作。
2. 先生成采录 JSON，再导入实录。新录样本独立保存朗读预设与表演提示。存量录音沿用实际转写，登记来源。同句对照共享场景、文本和说话人，两条音频各有唯一编号。
3. 将待录 JSON 写入用户的项目目录，运行 `python <本技能目录>/scripts/pipeline.py inspect --project <项目目录>`。Windows 可将 `python` 换为 `py -3`。命令会核验 JSON、生成直接载入本次数据的 `dataset.inspector.html`，并在已配置的本机或服务器工作台登记该版本。回复时单独链接 JSON。若命令返回 `workspace.url`，同时提供该入口，否则提供已载入数据的 HTML，说明本次同步状态。修订后用同一命令更新检查入口，整组复查有改动的对照。仅交付 JSON 时用 `check`。录前质检通过后再从工作台导出八列「录制清单」XLSX。
4. 人工金标来自实际听审或可追溯的外部定稿记录。保留初审分歧、后续修订理由及版本。待录 JSON 省略 `annotations`，定稿后再按样本编号写入。报告录制、听审和可评分的实际数量及缺件。

核验和导出脚本需要 Python 3.10 或更高版本，仅依赖标准库。检测器可直接在本地浏览器打开。

下载完整仓库后，运行 `python run.py workspace` 打开管理入口。完整仓库和独立安装的 Skill 如何共用最近记录见工作台说明。用 `python run.py demo` 体验已有听审演示。[采录与听审工作台](https://github.com/Xiang-mira/speech-emotion-dataset-skill/blob/main/workspace/README.md)
