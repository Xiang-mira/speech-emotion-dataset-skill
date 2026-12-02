# 采录与听审工作台

用完整仓库启动工作台。Windows 可在仓库根目录运行以下命令，macOS 与 Linux 将 `py -3` 换为 `python3`。

```sh
py -3 run.py workspace
```

打开终端显示的**管理工作台**链接。工作台将数据保存到 `work/workspace`。日常重启时使用同一存储目录，也可通过 `--storage` 指定受控目录。

## 生成后直接检查

在完整仓库根目录运行以下命令，将 `my-project` 换为存有 `dataset.json` 的项目目录。

```sh
py -3 run.py inspect --project my-project
```

这会保留原始 JSON，生成同目录的 `dataset.inspector.html`，并在本地工作台导入同一版本。打开输出中的 `workspace.url` 可直接进入该版本。链接供本机使用，首次打开须在 24 小时内且工作台仍在同一次运行。失效后可在最近记录中重新打开该版本，或重跑命令获取新链接。同一文件重复登记会置顶，保留已有抽检记录。独立 HTML 自带一份数据快照，可直接打开和检查。

如果 Skill 单独安装在项目中，在其目录内新建 `workspace.local` 文本文件，只写一行完整仓库的绝对路径。需要使用生成时的自动登记时，Skill 会在这台电脑调用该仓库的工作台。没有配置完整仓库，或本地工作台暂不可用时，可以直接打开独立 HTML。

## 服务器自动同步

浏览器可在团队检测器导入本地生成的 `dataset.json`。需要保留生成后的自动同步时，在本机完整仓库的 `run.py` 旁配置一个 `workspace.remote.json`。其中的地址和路径由部署负责人提供，SSH 别名须可通过本机已有账号和密钥登录。

```json
{
  "ssh_host": "team-workspace",
  "repository": "/home/owner/speech-emotion-dataset/app",
  "storage": "/home/owner/speech-emotion-dataset/state",
  "origin": "https://review.example.org",
  "admin_port": 8767
}
```

Skill 生成独立的 JSON 和离线检测页，再通过 SSH 将该 JSON 登记到服务器。打开 Skill 返回的链接可直接进入本批。仅负责听审的成员使用管理员分发的角色链接。私有配置仅在本机保存。

服务端使用受信任的 HTTPS 代理，将 `/review/` 转发到环回听审端口，其他请求转发到环回工作台端口。代理先核验外部 Host，再将部署配置的 Host 与原始路径传给后端。生成并保护管理员凭据文件。代理日志不记录角色链接的查询参数。

```sh
python3 run.py workspace --storage /home/owner/speech-emotion-dataset/state \
  --workspace-url https://review.example.org --review-url https://review.example.org \
  --admin-secret-file /home/owner/speech-emotion-dataset/admin-secret
```

## 录前质检

1. 导入 Skill 生成的 `dataset.json`。首页保留最近五个成功导入的版本。重复导入相同内容时置顶。重新打开当前版本可以继续抽检。
2. 查看结构错误、场景与情绪缺口、A/B 对照和待人工核对的提示。修订 JSON 后重新导入，再检查受影响的样本和对照组。
3. 完成人工抽检和录制人员对照。录制人姓名和性别按本批实际分配填写，人员编号沿用 JSON 中的 `speaker_id`。
4. 预览八列后确认通过。下载 XLSX 上传至录制平台。工作簿只有「录制清单」页，每条新录任务占一行，表头依次为「样本编号、采集类型、录制人、性别、录制文本、语气要求、表演提示、人员编号」。

放行会保存具体 JSON 版本、录制工作簿和任务编号映射。可从放行批次继续处理，即使该 JSON 已从首页最近记录中滚出。

## WAV 回包

1. 选中对应放行批次，上传录制平台回传的 WAV ZIP。先运行预检，再确认入库。历史平台回包使用 WAV 同名 JSON 中的 `source_labels["样本编号"]`。工作台同时核对已保存的任务映射及 ZIP 中可用的音频散列。
2. 核对缺件、额外文件、同号多录次、路径与音频格式异常。在多声道回包需要试听通道时，按采集记录确认从 **0** 开始的通道编号。原始 WAV 和送评路径随批次保留。
3. 补录时以上一次导入为基础创建新听审版本，显示受影响样本。相关对照一起复核。

## 两人听审

管理页为同批次显示两条角色链接。测试时可在本机打开两个独立浏览器会话。两台电脑使用时，通过团队受控的 HTTPS 网关代理听审端口。

```sh
py -3 run.py workspace --review-url https://你的内网听审地址
```

网关将 `/review/` 路径原样转发到 `127.0.0.1:8768`，保留原始 Host 与路径。管理端口 `8767` 仅供操作本机使用。具体部署时使用团队已授权的内网域名、证书和代理配置。将个人角色链接分别发送给对应听审人。

两人各自提交整轮初审后，核对分歧并完成复核。初审一致率以双方都给出有效标签、且都判音质合格的条数为分母。管理页同时显示有效样本数、初审分歧和最终有效金标数。

## 交付

完成定稿后，在管理工作台生成交付物。交付 ZIP 包含 `dataset.final.json`、与清单路径对应的原始 WAV 和音频散列记录。填入接收端评分配置后可同时导出 `manifest.jsonl`。项目另提供定稿 CSV、原判与复核审计 CSV，以及姓名与编号对照表。姓名对照表按项目权限交付。
