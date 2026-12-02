# 中文语音情绪评测集 Skill

在 Codex 用一句需求生成可录制的 ``dataset.json`` 和预载检测页。样本编号贯穿录制、双人听审与评分交付。

[在线查看 170 条待录数据](https://xiang-mira.github.io/speech-emotion-dataset-skill/ser-170/) · [下载 dataset.json](https://xiang-mira.github.io/speech-emotion-dataset-skill/ser-170/dataset.json) · [完整生成提示词](examples/ser-170/prompt.md) · [试用双人听审](https://xiang-mira.github.io/speech-emotion-dataset-skill/review/)

<a name="quick-start"></a>

## 快速开始

### 1. 安装 Skill

准备 Codex 本地项目和 **Python 3.10 或更高版本**。在项目的 Codex 对话中发送下面一行，安装后在同一项目开一个新对话。

```text
$skill-installer 请从 https://github.com/Xiang-mira/speech-emotion-dataset-skill/tree/main/skills/speech-emotion-dataset 安装到当前项目，使用 --dest .agents/skills，并确认 .agents/skills/speech-emotion-dataset/SKILL.md 存在。
```

也可下载仓库 ZIP，把整个 ``skills/speech-emotion-dataset`` 目录复制到项目的 ``.agents/skills/``。 [下载 Python](https://www.python.org/downloads/)

<a name="original-request"></a>

### 2. 提交需求

```text
$speech-emotion-dataset 在 ser-170 生成 170 条中文语音情绪评测数据。
全部新录。普通组 140 条，开心、悲伤、愤怒、害怕、厌恶、惊讶、中性各 20 条。
同句对照 15 组，每组两条，覆盖六种非中性情绪的所有两两组合，每组同人、原文和标点一致。
台词用自然口语，避免直接说出情绪标签。另写表演提示、分配唯一 WAV 文件名。
逐条核验台词、近重复和标签泄漏，逐组核验两种读法。交付 dataset.json 和预载检测页，人工金标待听审。
```

完整提示词还包括场景配额、易混情绪、录前核验和送评条件。 [复制完整提示词](examples/ser-170/prompt.md)

### 3. 打开检测页

打开生成的 ``dataset.inspector.html``，先看配额和规则风险，再到「对话材料」核对台词，按需抽检。修改 ``dataset.json`` 后重新生成检测页。已配置工作台的项目也可从同步返回的批次链接进入。 [工作台说明](workspace/README.md)

<a name="public-demo"></a>

## 170 条待录数据

家庭陪伴型语音助手场景，**170 条都计划新录**。普通组七类各 20 条，其中 20 条为中性。六种非中性情绪两两组合，另外安排 15 组同人同文对照。

| 普通情绪 | 同句对照 | 不同台词 | 录前体检 |
| --- | --- | --- | --- |
| 140 条，含 20 条中性 | 15 组，共 30 条 | 155 段 | 0 项阻断，2 项句式风险待复核 |

在线检测器可筛选原文、表演提示和对照，也可定位到风险样本。这批 JSON 保留朗读预设，人工金标将在实录听审后产生。 [在线检测页](https://xiang-mira.github.io/speech-emotion-dataset-skill/ser-170/) · [仓库内的 dataset.json](examples/ser-170/dataset.json)

**双人听审演示**使用配套的合成普通话，可以试听、切换角色和体验分歧复核。练习记录保存在当前浏览器。 [打开听审演示](https://xiang-mira.github.io/speech-emotion-dataset-skill/review/)

<a name="delivery"></a>

## 采录与交付

<picture>
  <source media="(max-width: 650px)" srcset="./docs/workflow-mobile.svg">
  <img src="./docs/workflow.svg" alt="生成待录 JSON 和检测页，录前体检后导出 XLSX，录制并核对 WAV，双人听审和分歧复核后按需导出评分清单。">
</picture>

通用流程图中的存量 ASR 分支按项目采用。本仓库最新版 170 条示例全部走新录流程。

| 阶段 | 产物 |
| --- | --- |
| 生成与录前质检 | ``dataset.json``、检测页，核对后导出八列 ``录制清单.xlsx`` |
| 录制与听审 | 按编号匹配的 WAV、双人初审记录、分歧与复核结论 |
| 定稿与送评 | WAV、``dataset.final.json``，按接收端规范输出 ``manifest.jsonl`` |

<a name="platforms"></a>

## 团队入口

| 使用阶段 | 内网地址 |
| --- | --- |
| 数据质检与录制放行 | [语音情绪评测集检测器](https://192.168.11.182:8843/) |
| 导入 XLSX、录制与下载 WAV ZIP | [ASR 录制平台](https://192.168.11.182/#plans) |
| 按个人批次入口独立听审 | [双人听审平台](https://192.168.11.182:8843/review/) |

内网检测器使用工作台凭据，听审入口由批次负责人分发。 [部署与工作台说明](workspace/README.md) · [双人听审说明](review/README.md)

## 参考文档

[Skill 入口](skills/speech-emotion-dataset/SKILL.md) · [评测集设计](skills/speech-emotion-dataset/references/design.md) · [数据格式与交付](skills/speech-emotion-dataset/references/delivery.md) · [核验与回归用例](evals/results.md)
