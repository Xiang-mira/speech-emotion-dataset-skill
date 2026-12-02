# 中文语音情绪评测集 Skill

**给出采录需求，一次拿到独立的 `dataset.json` 和已载入本批数据的检测入口。** 检测通过后导出录制清单，收回 WAV，再经双人听审形成金标。样本编号贯穿生成、录制、听审和交付。

[三步开始](#quick-start) · [170 条需求示例](#original-request) · [配置自动同步](#workspace-setup) · [录制与正式交付](#delivery)

<a name="platforms"></a>

## 三个平台入口

| 平台 | 从哪里进入 | 负责什么 |
| --- | --- | --- |
| **评测集检测器** | [本机检测器 `127.0.0.1:8767`](http://127.0.0.1:8767/) · [离线检测器下载](skills/speech-emotion-dataset/assets/speech_emotion_dataset_inspector.html?raw=true) | 已配置工作台时，打开 Skill 返回的**本批链接**即可开始检测。也可以运行 `py -3 run.py workspace`，使用终端打印的管理链接登录。 |
| **ASR 录制平台（团队内网）** | [总表与清单分配](https://192.168.11.182/#plans) · [采集工作台](https://192.168.11.182/#tasks) | 连接公司网络并使用有权限的账号。录制负责人导入 `录制清单.xlsx`，组织新录并下载 WAV ZIP。 |
| **双人听审平台** | 正式本机地址 `http://127.0.0.1:8768/review/<批次>/<版本>/` · [本机演示 `127.0.0.1:8765`](http://127.0.0.1:8765/) | 导入 WAV ZIP 后，从工作台复制两条**各自的听审链接**。演示先运行 `py -3 run.py demo`，再用终端打印的角色链接。 |

> 本机地址在对应服务启动后有效。正式听审按批次、版本和角色生成链接。两台电脑协作时使用团队配置的 HTTPS 入口。 [工作台与部署说明](workspace/README.md) · [听审操作说明](review/README.md)

## 实际工作流

<picture>
  <source media="(max-width: 650px)" srcset="./docs/workflow-mobile.svg">
  <img src="./docs/workflow.svg" alt="Skill 同时交付独立 JSON 和已载入本批的检测入口。录前质检通过后导出 XLSX 交给 ASR 录制平台。WAV ZIP 回包按样本编号核验，和适用的存量音频一起进入双人听审。复核分歧后交付 WAV、定稿 JSON 和审计记录，送评时按需导出 manifest.jsonl。">
</picture>

[查看流程大图](docs/workflow.svg) · [查看 Mermaid 源图](docs/workflow.mmd)

<a name="quick-start"></a>

## 三步开始

### 1. 安装 Skill

在 Codex 打开准备保存数据集的本地项目。校验和工作台需要 **Python 3.10 或更高版本**。Windows 使用 `py -3`，macOS 与 Linux 对应换成 `python3`。 [下载 Python](https://www.python.org/downloads/)

把下方一行发到该项目的 Codex 对话。安装完成后，在同一项目开一个新对话。

```text
$skill-installer 请从 https://github.com/Xiang-mira/speech-emotion-dataset-skill/tree/main/skills/speech-emotion-dataset 安装到当前项目，使用 --dest .agents/skills，并确认 .agents/skills/speech-emotion-dataset/SKILL.md 存在。
```

手动安装可从仓库首页选择 **Code → Download ZIP**，将解压后的 `skills/speech-emotion-dataset` 整个目录复制到自己的项目 `.agents/skills/`。更新旧版时先备份原目录。若已关联工作台，保留原 `workspace.local`。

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

标签定义参考 EmotionTalk 的 **Audio 模态**。本批人工金标由实际录音听审确定。按示例的原始来源要求，新录清单是 **150 条**，另有 **20 条**从存量 ASR 中确认。若中性组也改为新录，录制清单相应为 **170 条**。 [EmotionTalk 数据卡](https://huggingface.co/datasets/BAAI/Emotiontalk/blob/main/README.md) · [ModelScope 数据集](https://www.modelscope.cn/datasets/BAAI/Emotiontalk) · [ser-eval-pipeline（按团队权限访问）](https://github.com/Noetix-AI/ser-eval-pipeline)

### 3. 收下 JSON，直接打开检测

| 生成结果 | 怎么用 |
| --- | --- |
| **`dataset.json`** | 独立保存、交接或修订的原文件。包含样本编号、场景、文本、朗读预设、提示、配对与 WAV 路径。 |
| **本机工作台链接** | 已配置自动同步时，直达这批数据。可以查看版本、人工抽检、记录问题，并在放行后导出 XLSX。 |
| **`dataset.inspector.html`** | 同目录下的离线快照，双击即看本批数据。工作台暂时无法访问时也可使用。 |

有问题时按样本编号修改原 JSON，再让 Skill 更新检测结果。对照中的任意一条有改动，都需整组复核。已有旧版 JSON 时，也可在空白检测器中手动导入。 [下载空白检测器](skills/speech-emotion-dataset/assets/speech_emotion_dataset_inspector.html?raw=true)

<a name="workspace-setup"></a>

## 配置自动同步

1. 下载并解压**完整仓库**，确认根目录有 `run.py` 和 `workspace/`。
2. 在项目的 `.agents/skills/speech-emotion-dataset/` 下新建纯文本 `workspace.local`，确保没有 `.txt` 后缀。只写一行完整仓库根目录的绝对路径，例如 `C:\Projects\speech-emotion-dataset-skill`。
3. 照常向 Skill 描述需求。生成后读取同一份 JSON，自动登记版本并返回本机检测链接。

工作台首页保留最近 **5 个不同版本**。相同内容再次导入会置顶并保留抽检记录。首次打开直达链接须在生成后 24 小时内，且工作台未重启。过期或重启后可以在「最近导入」查找，也可重新运行检查命令。

已有 JSON 时，从完整仓库根目录运行以下命令。在输出中找 `workspace.url`，它对应这个版本。

```sh
py -3 run.py inspect --project "存放 dataset.json 的目录"
```

<a name="delivery"></a>

## 从录制到正式交付

1. **检测器放行。** 检查场景、情绪配额、标签词、文本重复和配对。人工确认语言自然、提示可演。填写录制人员对照后，从工作台导出正式的单页八列 `录制清单.xlsx`。存量 ASR 样本按来源登记，录制清单只包含新录任务。
2. **ASR 录制和回包。** 录制负责人上传 XLSX，按编号录制并下载 WAV ZIP。工作台接收回包，按样本编号归位，检查缺件、重号与音频异常。使用存量录音时，也要核对其实际转写、来源与音频。
3. **两人独立听审。** 分发各自的入口。两位听审人分别判断主情绪、检查音质。双方提交整轮初审后，音质均合格且情绪一致的样本自动形成金标。有分歧的样本在复核前暂留空，复核后记录定稿结论，保留双方原判和初审分歧。
4. **正式交付。** 交付包含原始 WAV、`dataset.final.json` 和音频校验记录。听审审计、定稿 CSV 与姓名编号对照可单独下载。需要送评时，按实际接收端配置附 `manifest.jsonl`。 [完整工作台流程](workspace/README.md) · [交付字段和评分格式](skills/speech-emotion-dataset/references/delivery.md)

<a name="example"></a>

## 查看 6 条生成示例

下面的短样例展示同一录制文本如何配两种朗读预设。示例 Excel 用于预览。正式录制清单由检测器工作台按通过版本导出。 [下载示例 JSON](examples/home-recording-list/dataset.json?raw=true) · [下载 Excel 预览](examples/home-recording-list/家庭语音助手采录清单.xlsx?raw=true)

<details>
<summary>展开 6 条完整样例</summary>

| 场景 | 样本编号 | 对照组 | 朗读预设 | 录制文本 | 表演提示 |
| --- | --- | --- | --- | --- | --- |
| 灯光状态 | L01 | — | 中性 | 玄关的灯开着，走廊的灯关着。 | 像在回答家里哪些灯还开着。两处地点之间自然停一下，照常说完。 |
| 灯光状态 | L02A | P01 | 开心 | 你看，门口那盏灯又亮了。 | 刚修好的灯终于能用了，招呼家人来看。“又亮了”带一点笑意，句尾放松。 |
| 灯光状态 | L02B | P01 | 惊讶 | 你看，门口那盏灯又亮了。 | 明明记得刚关过灯。说到“又”时音调稍抬，像刚发现灯亮着。 |
| 物品位置 | K01 | — | 中性 | 遥控器在茶几下面那层，靠沙发这边。 | 家里人问遥控器放在哪儿。平常音量回答，最后几个字自然带过。 |
| 物品位置 | K02A | P02 | 开心 | 那张照片还夹在这本书里。 | 想找这张老照片给家人看，翻书时找着了。把“还夹在”说得轻快些。 |
| 物品位置 | K02B | P02 | 惊讶 | 那张照片还夹在这本书里。 | 原以为照片早就收进相册了。把“这本书里”稍稍读重，像在确认眼前所见。 |

</details>

## 说明与验证

- [技能入口 SKILL.md](skills/speech-emotion-dataset/SKILL.md) · [场景、配额和文本提示词](skills/speech-emotion-dataset/references/design.md)
- [听审与分歧处理](skills/speech-emotion-dataset/references/review.md) · [回归用例](evals/cases.md) · [验收结果](evals/results.md)

听审演示使用本机的普通话语音引擎。Windows 优先使用系统中文语音，也可用带普通话语音的 eSpeak NG。缺少语音引擎时，可按 `work/demo/collection.csv` 自备 WAV，放入 `work/demo/audio/` 后重新启动。

在完整仓库根目录运行 `py -3 -m unittest discover -s tests -v` 可复验程序。评测结果以实际 WAV 和听审确认的金标为准。
