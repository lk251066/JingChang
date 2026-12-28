# 镜场代操作与开发接口规范

[安装和启动](docs/install.md)镜场后，在项目根目录运行 `python director.py`。命令只连接本机工作台，默认地址为 `http://127.0.0.1:8741`，默认项目为 `default`。使用其他端口时，启动服务和运行命令的进程要设置相同的 `JINGCHANG_PORT`。完整路由、请求体和返回字段见 [HTTP 接口规范](HTTP.md)。

## 先定位项目

```sh
python director.py projects
python director.py -p default status
python director.py -p default assets --kind video
python director.py -p default events --after 0 --limit 10
python director.py -p default budget
```

`-p 项目ID` 放在子命令前。运行 `python director.py -h` 或 `python director.py 子命令 -h` 查看参数。成功时标准输出为 JSON，失败时错误 JSON 写入标准错误并返回非零退出码。正文可用 `--text`、`--file 文件名` 或 `--file -` 输入 UTF-8 文本。

- 根据用户指定的项目和素材 ID 操作。项目标题可能重复。新建、导入或恢复项目后，后续命令要明确传入返回的项目 ID。
- 使用 CLI 或本机 HTTP 接口同步变更，避免直接编辑数据目录和数据库。制作记录、提示词和导入文件可能含有私密信息。只读取任务需要的内容，不把密钥、签名链接或本地路径写进正文、批注和日志。
- 用户自行在连接设置或环境变量中配置凭据。CLI 不管理密钥。发送素材、消耗额度或提交生成前，核对用户授权的范围和目标服务。变更预算、覆盖内容或对外分享也须在授权范围内。

## 命令速查

下表省略 `python director.py -p 项目ID`。大写英文为需要替换的参数。

| 用途 | 命令与效果 |
| --- | --- |
| 查看工作台 | `projects`、`models [MODEL]`、`remote`。后者只探测已运行的 ComfyUI |
| 查看项目 | `status`、`assets [AID]`、`events [SEQ]`、`prompts [ID]`、`jobs`、`job JID`。列表默认给摘要，指定编号可看详情 |
| 费用核对 | `budget` 只读项目预算，`costs` 按任务状态汇总估价、未报价数和 Codex 额度次数。调整预算用网页或 `POST P/budget` |
| 创建项目 | `new-project NAME` 新建空项目。`demo` 另建离线示例，含三张静帧、已保存分镜和八秒无声样片 |
| 备份与恢复 | `archive DEST.zip` 分块导出当前项目，不覆盖已有文件。`restore SOURCE.zip` 上传[项目包](docs/archive.md)并创建独立副本，后续使用返回的新项目 ID。恢复中断时先用 `projects` 核对 |
| 制作记录 | `step 阶段 标题 状态 --note 说明 --param 名称=值` 可附正文、多个 `-i AID` 输入和 `-o AID` 输出。相同阶段与标题追加状态记录。`note 阶段 标题 --text 批注` 记录说明，`select 阶段 标题 AID` 标记采用 |
| 提示词 | `save-prompt TITLE --file prompt.txt` 新建，附 `--id ID` 更新，`--category 分类` 指定类别 |
| 同步文档 | `doc board`、`doc cut`、`doc review AID [BID]` 读取版本。用 `doc-set board --rev N --file board.json` 等命令保存。文件只含 `value` 的内容，首次版本为 0。冲突时重读后合并 |
| 本机素材 | `upload FILE` 导入单个文件。`capture AID SECONDS --role last` 截帧，角色可选 `first`、`last`、`save`。`export AID FILE` 另存原件，目标需含扩展名，不覆盖已有文件 |
| 本机渲染 | `animatic` 读取当前已保存的分镜版本并生成静帧预演。`concat NAME --clip AID START END` 按顺序拼接视频，可重复传 `--clip`，单位为秒。两者均写入新素材，使用本机 FFmpeg |
| 队列 | `pause` 暂停新提交，`resume` 恢复允许提交。已受理任务仍会查单和收片。两条命令都不会重新发单 |

## 生成前后

1. 用 `models MODEL` 核对型号、服务商、画幅、清晰度、时长和参考图限制。用 `budget` 看项目预算和未报价策略。自托管工作流还可先运行 `remote`。
2. 用 `preview MODEL --file prompt.txt` 预检。可改用 `--text` 或 `--prompt-id ID`，按需追加 `--ratio`、`--resolution`、`--duration` 和有序的 `-i AID`。未指定的参数采用型号默认值。预检会记录参数和提示词，可查询报价或模型清单，不提交生成。
3. 用 `job JID` 核对完整的 32 位工作台任务 ID、项目、服务商、参数、输入、费用及有效期。仅在授权覆盖本次调用时，于预检后 5 分钟内用 `confirm JID` 加下表中的一项参数。过期或报价变化需重新预检。
4. 用 `job JID` 查看进度，完成后从 `results` 取素材 ID 并检查原件。连接中断先查原 ID。只有 `unknown` 且 `recoverable=true` 才能用 `recover JID` 查询或下载原结果。无法恢复时核对服务商记录，避免重复提交。

| 调用类型 | 确认参数 | 费用边界 |
| --- | --- | --- |
| 云端有报价 | `--max-yuan AMOUNT` | 核对单次预估人民币金额上限。实际扣款以服务商账单为准 |
| 云端未报价，含 OpenAI 兼容图片 | `--allow-unpriced` | 费用未知，可超出金额预算。项目禁止未报价任务时无法确认 |
| 本机 Codex 生图 | `--codex-quota` | 使用当前登录账号额度，可能向账号对应的服务发送提示词和素材 |
| 自托管 ComfyUI | `--max-yuan 0` | 镜场记为 0 元，算力成本另计。使用隧道时内容会发送到隧道另一端 |

单次确认参数由 CLI 校验。HTTP 确认只接收 `{"approved":true}`，直接调用者须自行核对本次授权与费用。后端仍会检查项目预算、暂停状态和重复任务。详见[项目预算](docs/budget.md)、[自托管 ComfyUI](docs/comfyui.md)和 [OpenAI 兼容图片](docs/openai-image.md)。

## 扩展服务商

适配器位于 `server/providers/`，在 `server/jobs.py` 的 `providers` 注册。现有 ID 为 `mxb_video`、`mxb_image`、`grsai`、`openai_image`、`codex_local`、`comfyui`。接入新服务时同步检查凭据来源、预算策略、CLI 确认逻辑和前端连接状态。

| Python 接口 | 约定 |
| --- | --- |
| `catalog()` | 离线返回可序列化的型号列表。每项含全局唯一的 `id`、`provider`、`kind`、`name`、`ratios`、`resolutions`、`durations`、`min_inputs`、`max_inputs`、`allows_last`、`prices`、`note`。按需声明 `default_ratio`、`default_resolution`、`default_duration`、`reference_mode` |
| `validate(spec)` | 校验参数组合，失败抛出简明的中文 `ValueError`。输入为 `model,ratio,resolution,duration,prompt,inputs`，客户端禁止传内部字段。可额外实现 `validate_files` 检查文件 |
| `quote(key,spec)` | 可选。返回整单人民币元或 `None`。无该函数时按 `prices[resolution]` 取价，缺失表示无报价。预检及提交前均可调用，禁止借报价上传提示词、参考图或触发生成 |
| `prepare(key,spec,files,request_id)` | 可选。确认后准备素材，可执行必要上传，返回私有 `_prepared`，不得触发生成。文件为按输入顺序排列的本地图片路径 |
| `submit(key,spec,files,request_id)` | 每单只提交一次，返回私有回执。`request_id` 为工作台生成的 32 位十六进制编号。未确认受理时保留原单信息，禁止自动重发 |
| `poll(key,receipt)`、可选 `recover(key,spec,request_id)` | 仅查询原单，返回更新后的回执。状态取 `queued`、`running`、`completed`、`failed`、`unknown`。可附 `progress`、`message`、`retry_after` |
| `download(key,receipt,folder)` | 仅取回原结果，写入本任务指定目录并返回本地文件路径列表。服务端校验路径和媒体后入库 |

回执和内部字段会落盘，不保存密钥。公开消息须去除凭据、路径、签名链接和原始异常。限制出站地址与下载来源，禁止向其他来源转发认证信息。前端共享类型在 `web/src/types.ts`，数据与草稿按项目隔离。自动测试使用临时数据目录、模拟接口和本机测试素材，禁止调用真实生成服务。
