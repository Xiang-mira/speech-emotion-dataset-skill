# 语音情绪评测集 Skill

在 Codex 里描述要测的场景、情绪和数量，`$speech-emotion-dataset` 会生成独立的 **`dataset.json`**，并给出**已载入本批数据的检测入口**。你可以先检查台词、配额和 A/B 对照，再决定是否安排录制。录制完成后，工作台可继续组织双人听审并导出定稿。

[快速开始](#quick-start) · [自动同步到工作台](#workspace-setup) · [查看 6 条生成示例](#example) · [录制、听审与交付](#record-and-review)

<a name="quick-start"></a>

## 快速开始

### 1. 安装 Skill

用 Codex 打开你打算保存数据集的本地项目目录。命令行工具需要 **Python 3.10 或更高版本**，使用 Python 标准库。Windows 可运行 `py -3 --version`，macOS 或 Linux 可运行 `python3 --version`。 [下载 Python](https://www.python.org/downloads/)

把下面一行复制到该项目的 Codex 对话中发送。

```text
$skill-installer 请从 https://github.com/Xiang-mira/speech-emotion-dataset-skill/tree/main/skills/speech-emotion-dataset 安装到当前项目，使用 --dest .agents/skills，并确认 .agents/skills/speech-emotion-dataset/SKILL.md 存在。
```

安装完成后，在同一项目打开新对话。手动安装时，从仓库首页选择 **Code → Download ZIP**，解压后把整个 `skills/speech-emotion-dataset` 文件夹复制到自己项目的 `.agents/skills/` 下。更新旧版前，可先将旧目录移出 `.agents/skills/` 备份。如果旧版已关联工作台，升级后把原有的 `workspace.local` 复制到新安装目录。

### 2. 发一句采录需求

```text
$speech-emotion-dataset 在 my-first-eval 目录生成家庭语音助手的采录数据。灯光状态和物品位置各做一条中性，再各做一组同一人用同一句话表达开心和惊讶的对照。写好录制文本、表演提示和 WAV 文件名，检查配额和配对。
```

这个需求应得到 **6 条待录样本、4 段不同文本、2 组同人同句对照**。也可以把需求替换为自己的场景、标签、数量和对照条件。

### 3. 打开本次检测

| 生成结果 | 怎么用 |
| --- | --- |
| `my-first-eval/dataset.json` | 单独保存、修改或交接。包含样本编号、场景、录制文本、朗读预设、表演提示、配对和计划 WAV 路径。 |
| `my-first-eval/dataset.inspector.html` | 用浏览器打开即可查看本批数据，无需再次导入。它保存生成时的快照。修改 JSON 后，交给 Skill 复检并刷新页面文件。 |
| 本机工作台链接 | 配置工作台后返回。点开直达本批版本，首页也会更新最近导入。可继续抽检、记录意见和准备录制清单。 |

已有 JSON 也可以用空白检测器手动导入。下载 HTML 后用浏览器打开，选取或拖入 JSON。已有 WAV 时可同时选择其所在的项目文件夹，在页面试听。 [下载空白检测器](skills/speech-emotion-dataset/assets/speech_emotion_dataset_inspector.html?raw=true)

<a name="workspace-setup"></a>

## 自动同步到工作台

只做录前质检时，打开生成的 HTML 即可。需要在同一首页查看最近版本、保存抽检进度、导出录制清单或继续听审时，按以下步骤关联本机工作台。

1. **下载完整仓库。** 在 GitHub 选择 **Code → Download ZIP** 并解压，或用 Git 克隆。解压后的根目录应包含 `run.py` 和 `workspace/`。
2. **关联已安装的 Skill。** 在自己项目的 `.agents/skills/speech-emotion-dataset/` 下新建纯文本文件 `workspace.local`。文件只写一行完整仓库的**绝对目录路径**，例如 `C:\Projects\speech-emotion-dataset-skill`。确保文件没有额外的 `.txt` 后缀。
3. **照常发送需求。** Skill 生成并核验 JSON 后会自动登记该版本，返回直接打开它的本机链接。无需事先启动工作台。

**版本如何保留。** 工作台首页保留最近 **5 个不同版本**。导入同一文件内容时只会置顶，已有抽检记录随版本保留。首次打开直达链接须在 24 小时内且工作台仍在同一次运行。链接失效后，可在「最近导入」查找该版本，或重新运行检查命令获取链接。工作台暂不可用时，独立 HTML 仍可离线打开。 [工作台操作说明](workspace/README.md)

已有 JSON 可在完整仓库根目录直接运行下面的命令。把路径换成存放 `dataset.json` 的目录。macOS 和 Linux 将 `py -3` 换成 `python3`。成功同步时，终端输出中的 `workspace.url` 就是本批入口。

```sh
py -3 run.py inspect --project "路径到数据集目录"
```

<a name="example"></a>

## 生成结果示例

每个场景有一条独立中性表达和一组开心／惊讶对照。同一组由同一位录制人逐字读相同的文字，每种语气各保存一条 WAV。

| 场景 | 样本编号 | 对照组 | 朗读预设 | 录制文本 | 表演提示 |
| --- | --- | --- | --- | --- | --- |
| 灯光状态 | L01 | — | 中性 | 玄关的灯开着，走廊的灯关着。 | 像在回答家里哪些灯还开着。两处地点之间自然停一下，照常说完。 |
| 灯光状态 | L02A | P01 | 开心 | 你看，门口那盏灯又亮了。 | 刚修好的灯终于能用了，招呼家人来看。“又亮了”带一点笑意，句尾放松。 |
| 灯光状态 | L02B | P01 | 惊讶 | 你看，门口那盏灯又亮了。 | 明明记得刚关过灯。说到“又”时音调稍抬，像刚发现灯亮着。 |
| 物品位置 | K01 | — | 中性 | 遥控器在茶几下面那层，靠沙发这边。 | 家里人问遥控器放在哪儿。平常音量回答，最后几个字自然带过。 |
| 物品位置 | K02A | P02 | 开心 | 那张照片还夹在这本书里。 | 想找这张老照片给家人看，翻书时找着了。把“还夹在”说得轻快些。 |
| 物品位置 | K02B | P02 | 惊讶 | 那张照片还夹在这本书里。 | 原以为照片早就收进相册了。把“这本书里”稍稍读重，像在确认眼前所见。 |

录制时只朗读「录制文本」。例如 P01 的两条录音分别保存为 `L02A.wav` 和 `L02B.wav`。朗读预设用于指导录制，人工金标在听审后确定。示例 Excel 用于预览，平台上传文件从工作台导出。 [下载示例 JSON](examples/home-recording-list/dataset.json?raw=true) · [下载示例 Excel（预览用）](examples/home-recording-list/家庭语音助手采录清单.xlsx?raw=true) · [查看示例说明](examples/home-recording-list/README.md)

<a name="record-and-review"></a>

## 录制、听审与交付

<picture>
  <source media="(max-width: 650px)" srcset="./docs/workflow-mobile.svg">
  <img src="./docs/workflow.svg" alt="生成 JSON 后进行自动检查和人工复核，确认后导出录制清单。WAV 回包按样本编号匹配，经双人独立听审和分歧复核后定稿，再按需导出评分清单。">
</picture>

[查看流程大图](docs/workflow.svg) · [查看 Mermaid 源图](docs/workflow.mmd)

1. **录前质检。** 查看场景与情绪配额、重复文本、情绪标签词和 A/B 配对。人工确认台词是否自然、表演提示是否能执行。发现问题后按样本编号修改 JSON，更新检测页面并复检。修改了对照样本时，整组复查。
2. **导出清单并录制。** 在工作台完成抽检并填写录制人员对照，下载平台使用的单页八列 `录制清单.xlsx`。由录制负责人上传 XLSX 并按清单录制。
3. **导入回包并听审。** 把录制平台返回的 WAV ZIP 导入工作台，处理缺件、重号或音频异常。两位听审人各自提交情绪和音质判断。音质合格且标签一致的样本形成金标，分歧经复核后定稿。两份原判和初审分歧继续保留。
4. **导出定稿。** 下载含原始 WAV、`dataset.final.json` 和音频校验记录的交付 ZIP。定稿 CSV、听审审计和姓名编号对照可单独下载。需要送评时，按接收端配置同时导出 `manifest.jsonl`。 [完整工作台流程](workspace/README.md) · [字段与评分清单](skills/speech-emotion-dataset/references/delivery.md)

### 试用听审网页

在完整仓库根目录运行 `py -3 run.py demo`，也可在 Windows 双击 `Start-Demo.cmd`。macOS 或 Linux 使用 `python3 run.py demo`。演示使用本机普通话语音引擎生成六段 WAV。Windows 优先使用系统中文语音，其余环境可用带普通话语音的 eSpeak NG。无可用引擎时，按 `work/demo/collection.csv` 的文件名将自备 WAV 放进 `work/demo/audio/`，再运行命令。

终端会提供两条角色链接。在同一台电脑上，可用普通窗口和无痕窗口分别打开，完成两份独立初审。跨电脑听审需配置团队的 HTTPS 网关。已有清单和 WAV 的项目也可以直接运行 `py -3 run.py review --project "路径到项目目录"`。 [听审操作说明](review/README.md)

## 技能结构与验证

`SKILL.md` 定义何时调用技能及各阶段的产出，`references/` 存放设计和交付规则，`scripts/pipeline.py` 提供校验和导出，检测网页在 `assets/` 下。工作台和完整听审服务分别在仓库的 `workspace/` 和 `review/`。 [查看技能入口](skills/speech-emotion-dataset/SKILL.md) · [Agent Skills 规范](https://agentskills.io/specification)

- [场景、配额与文本提示词](skills/speech-emotion-dataset/references/design.md)
- [听审和分歧处理](skills/speech-emotion-dataset/references/review.md)
- [回归用例](evals/cases.md) · [验收结果](evals/results.md)

在完整仓库根目录运行 `py -3 -m unittest discover -s tests -v` 可复验程序行为。模型表现需要用实际录音及听审确认的金标来评估。
