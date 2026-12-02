# 中文语音情绪评测集 Skill

**从采录需求生成评测集，经过质检、录制和双人听审后交付。** 样本编号贯穿清单、录音和金标。

[公开示例](#public-demo) · [三步开始](#quick-start) · [170 条需求示例](#original-request) · [录制与正式交付](#delivery)

<a name="public-demo"></a>

## 170 条公开示例

以下页面无需登录或连接公司内网。演示沿用原项目的 **120 条普通情绪、20 条中性、15 组同句对照（30 条）**。台词为演示重新编写，音频为合成普通话。

| 示例 | 可以体验什么 |
| --- | --- |
| [打开检测器示例](https://xiang-mira.github.io/speech-emotion-dataset-skill/inspect/) | 在「合理性概览」查看 170 条样本的覆盖和自动体检，在「对话材料」浏览台词，按需选择人工抽检的条目。 |
| [打开双人听审示例](https://xiang-mira.github.io/speech-emotion-dataset-skill/review/) | 在线播放音频、提交情绪和音质判断、切换两位听审角色。可用「模拟填写本轮剩余样本并提交」快速体验分歧复核。 |

听审练习只保存在当前浏览器，导出的标签用于演示。 [下载公开样例 JSON](https://xiang-mira.github.io/speech-emotion-dataset-skill/dataset.json)

<a name="platforms"></a>

## 团队正式入口

| 平台 | 入口 | 用途 |
| --- | --- | --- |
| **评测集检测器** | [打开检测器](https://192.168.11.182:8843/) | 导入 `dataset.json` 检查场景、情绪分布、台词和对照设计。录制清单在「录制工作台」放行。 |
| **ASR 录制平台** | [打开录制平台](https://192.168.11.182/#plans) | 导入录制清单，组织新录并下载 WAV ZIP。 |
| **双人听审平台** | [打开听审平台](https://192.168.11.182:8843/review/) | 两人凭各自的批次邀请独立听审，复核分歧后定稿。 |

三个入口均需连接公司网络。检测器使用管理员凭据登录，听审由负责人分发个人邀请。检测器和听审共用内网 HTTPS 证书，浏览器需信任该证书。 [工作台操作说明](workspace/README.md) · [听审操作说明](review/README.md)

## 实际工作流

<picture>
  <source media="(max-width: 650px)" srcset="./docs/workflow-mobile.svg">
  <img src="./docs/workflow.svg" alt="Skill 同时交付独立 JSON 和已载入本批的检测入口。录前质检通过后导出 XLSX 交给 ASR 录制平台。WAV ZIP 回包按样本编号核验，和适用的存量音频一起进入双人听审。复核分歧后交付 WAV、定稿 JSON 和审计记录，送评时按需导出 manifest.jsonl。">
</picture>

<a name="quick-start"></a>

## 三步开始

### 1. 安装 Skill

在 Codex 打开准备保存数据集的本地项目。校验和工作台需要 **Python 3.10 或更高版本**。Windows 使用 `py -3`，macOS 与 Linux 对应换成 `python3`。 [下载 Python](https://www.python.org/downloads/)

把下方一行发到该项目的 Codex 对话。安装完成后，在同一项目开一个新对话。

```text
$skill-installer 请从 https://github.com/Xiang-mira/speech-emotion-dataset-skill/tree/main/skills/speech-emotion-dataset 安装到当前项目，使用 --dest .agents/skills，并确认 .agents/skills/speech-emotion-dataset/SKILL.md 存在。
```

手动安装可在仓库首页选择 **Code → Download ZIP**，解压后将整个 `skills/speech-emotion-dataset` 目录复制到项目的 `.agents/skills/`。

<a name="original-request"></a>

### 2. 提交原始项目需求

下面是原需求的可复用版本，按已确认口径整理为 **120 条普通新录 + 20 条存量中性 + 30 条同句对照 = 170 条**。三部分独立计数。

```text
$speech-emotion-dataset 在 ser-170 目录准备 170 条中文语音情绪识别评测数据。

1. 普通情绪新录 120 条。开心、悲伤、愤怒、害怕、厌恶、惊讶各 20 条。
2. 从已有 ASR 录音筛选 20 条中性样本，保留实际转写和来源编号。如果没有提供存量 WAV、转写和来源，列明待补的 20 条，先完成 150 条新录设计，不虚构存量样本。
3. 同句对照 15 组、30 条。六种非中性情绪两两组合，每种组合 1 组。每组由同一人逐字朗读相同文本，分别演绎两种语气。两条样本编号不同，配对编号相同。

给新录样本准备自然可朗读的文本、独立的表演提示和 WAV 文件名。录制文本避免出现要识别的情绪标签词。类别参考 EmotionTalk 音频模态的句级 emotion_result。核对三部分配额、对照关系和非配对文本重复情况。

先交付待录 dataset.json 和可直接打开的检测入口，人工金标等听审后填写。正式验收要求音频完整清晰、两人独立听审、初审分歧单独记录。保留人工标签、朗读预设、姓名编号和成对关系。需要送评时按 ser-eval-pipeline 的接收规范交付 WAV 和评分清单，复用现有推理和评分流程。
```

按原始需求，新录清单为 **150 条**，另有 **20 条**从存量 ASR 中确认。若中性组改为新录，录制清单为 **170 条**。 [EmotionTalk 音频标签](https://huggingface.co/datasets/BAAI/Emotiontalk/blob/main/README.md) · [ser-eval-pipeline](https://github.com/Noetix-AI/ser-eval-pipeline)

### 3. 核验生成结果

配置服务器自动同步后，点开 Skill 返回的本批链接即可检查。也可将项目里的 **`dataset.json`** 手动导入团队检测器，或双击同目录的 `dataset.inspector.html` 离线查看。发现问题时按样本编号修订原 JSON，再复检受影响的样本和对照组。 [服务器自动同步说明](workspace/README.md)

<a name="delivery"></a>

## 从录制到正式交付

1. **放行清单。** 人工核对文本和表演提示，填写录制人员对照后导出 `录制清单.xlsx`。清单只包含新录任务，存量录音按来源登记。
2. **录制与回包。** 在 ASR 平台导入 XLSX，录制后下载 WAV ZIP。把回包交给工作台按样本编号检查缺件、重号与音频异常。
3. **双人听审。** 两人独立判断主情绪和音质。两人结论一致且音质合格时生成金标，分歧复核后定稿，并保留双方原判。
4. **正式交付。** 输出原始 WAV、`dataset.final.json` 和音频校验记录。按需下载听审审计、姓名编号对照和定稿 CSV。送评时按接收端配置附 `manifest.jsonl`。 [交付字段和评分格式](skills/speech-emotion-dataset/references/delivery.md)

## 说明与验证

[Skill 说明](skills/speech-emotion-dataset/SKILL.md) · [样本设计](skills/speech-emotion-dataset/references/design.md) · [听审与分歧处理](skills/speech-emotion-dataset/references/review.md) · [回归用例与验收](evals/results.md)
