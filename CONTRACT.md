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

已保存的导演方案、视觉报告、选片报告和制片批次会返回本机网页链接 `web_url`。把它交给用户审阅，后续使用同一个项目和记录 ID。临时规划不返回链接。保存、预检和实际执行分别调用，禁止自动串联确认或在超时后重发。

- 根据用户指定的项目和素材 ID 操作。项目标题可能重复。新建、导入或恢复项目后，后续命令要明确传入返回的项目 ID。
- 使用 CLI 或本机 HTTP 接口同步变更，避免直接编辑数据目录和数据库。制作记录、提示词和导入文件可能含有私密信息。只读取任务需要的内容，不把密钥、签名链接或本地路径写进正文、批注和日志。
- 用户自行在连接设置或环境变量中配置凭据。CLI 不管理密钥。发送素材、消耗额度或提交生成前，核对用户授权的范围和目标服务。变更预算、覆盖内容或对外分享也须在授权范围内。
- CLI 用 `X-Operator: codex` 标记操作。保存批次草稿、批量预检、确认、首次技术审片、导入音频、修改混音方案和导出会在网页留下制作记录。查阅、连续性检查和未保存的计划不会写记录。如需同步判断依据，用 `step` 或 `note` 记录实际结论。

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

## 从剧本到分镜

先在当前项目保存导演方案。以下示例只用离线规则处理一份 UTF-8 剧本，目标时长 8 秒。

```sh
python director.py -p default direction-create --script script.txt --duration 8
```

需要指定创作目标、风格或导入逐镜设计时，改用 `direction-create --file direction.json`。以下 JSON 可作为导入模板。也可使用 `--file -` 从管道读取。

```json
{
  "source": "agent",
  "brief": {"script": "雾中，灯塔亮起。", "duration": 5, "style": "水彩"},
  "plan": {
    "title": "雾港",
    "summary": "通过一束暖光交代归航方向。",
    "shots": [
      {"title":"灯塔","scene":"港湾 · 清晨","seconds":5,"framing":"全景","movement":"缓慢推近","intent":"建立方位","prompt":"青灰色晨雾中，海岸灯塔亮起一束暖光。"}
    ]
  }
}
```

- `source=agent` 直接导入你写好的方案，修改后另存也用此入口。`source=rules` 只传 `brief`。若用户明确选用本机 Ollama，可用 `direction-models` 查询已安装的模型，再传 `source=ollama`、`brief` 和 `model` 并加 `--allow-ollama`。不会自动下载模型、改用其他服务或调用图片和视频生成。
- `direction-list` 列出方案，可用 `--limit` 和 `--offset` 分页。`direction DID` 读取详情。先核对时间线、提示词、对白、警告和当前 `board_rev`。保存方案不会改变分镜。
- `direction-apply DID --rev N` 按审阅时的画布版本追加镜头，空画布首次为 0。可加 `--file assignments.json`，文件只放数组，如 `[{"index":1,"first":"IMAGE_ID","references":[{"kind":"location","assetId":"PORT_ID"}]}]`。序号从 1 开始。查看返回的 `card_ids` 和 `board_rev`，可继续做连续性检查和制片计划。

## 分镜连续性和技术审片

- `continuity` 读取已保存的分镜，按镜序检查首尾帧衔接、角色、场景和道具引用。用 `issues[].shotId` 定位镜头，`unavailable` 列出不可用的图片 ID。检查依据是素材引用，画面内容仍需看图核对。详见[连续性矩阵](docs/continuity.md)。
- `quality AID` 在本机检查视频黑场、冻结、静音和削波风险。可选 `--black-seconds 0.35`、`--freeze-seconds 1.5`、`--silence-seconds 1.0`，各阈值范围为 0.1–60 秒。按 `findings` 的起止秒数回看原片，核对有意留黑和停顿。缓存命中不会重复写制作记录。详见[技术审片](docs/quality.md)。

## 视觉对比和自动选片

1. `vision-list` 查看本机可用引擎和已保存报告。`vision-analyze --file vision.json` 计算并保存一份报告。请求示例为 `{"reference":"IMAGE_ID","candidates":["AID_A","AID_B"],"engine":"baseline","samples":5,"threshold":60}`。用 `vision VID` 查看最低分时刻、低于阈值的采样点和近重复项。视觉分数用于定位待复查画面，不能判断人物身份。
2. `selection-create --file selection.json` 按镜头推荐候选并保存报告。可传 `{"batches":["BATCH_A","BATCH_B"]}` 汇集已完成批次，也可手动分组，例如 `{"groups":[{"shot":"shot-1","assets":["VIDEO_A","VIDEO_B"],"intent":"motion","seconds":5}],"engine":"baseline"}`。此时剪辑序列不变。
3. `selection-list` 列出近期报告。`selection SID` 查看推荐、候选理由、警告、当前选择和版本号。需要改选时用 `selection-choices SID --rev R --file choices.json`，其中 R 是**选片报告版本**，文件只放映射，如 `{"shot-1":"VIDEO_B"}`。
4. `selection-append SID --rev C --selection-rev R` 把审阅后的结果追加到剪辑。C 是**剪辑序列版本**，从 `doc cut` 核对。建议传入审阅时的选片报告版本 R，防止其他改选影响本次结果。默认采用已保存的选择，也可加 `--file choices.json` 一并改选。只追加视频，保留之前的片段，不自动导出。发生冲突时先重读报告和剪辑，禁止自动换版本重试。

## 多轨混音

1. `mix-upload FILE` 导入本地 WAV、MP3、M4A 或 FLAC，`mix-sources` 查看音频编号和时长。视频编号从 `assets --kind video` 获取。详见[多轨混音](docs/mixing.md)。
2. `mix` 读取 `{rev,value}`。在当前方案基础上编辑，保存时只传 `value`。以下示例将原声降低 3 dB，旁白从视频第 2 秒开始播放。请替换素材 ID 并检查时长。

```json
{
  "video": "VIDEO_ID",
  "original_db": -3,
  "tracks": [
    {"id":"voice-1","asset":"AUDIO_ID","label":"旁白","start":0,"end":3,"offset":2,"gain_db":-2,"fade_in":0.1,"fade_out":0.3}
  ]
}
```

3. `mix-set --rev N --file mix.json` 保存方案，首次版本为 0。发生冲突时重读并合并。保存成功后用返回的版本执行 `mix-render 成片名 --rev N`，省略版本则读取当前已保存方案。导出会新增视频素材并保留原片，可用 `quality` 复查。

## 单次生成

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

单次确认参数由 CLI 校验。单张任务的 HTTP 确认只接收 `{"approved":true}`，直接调用者须自行核对本次授权与费用。后端仍会检查项目预算、暂停状态和重复任务。详见[项目预算](docs/budget.md)、[自托管 ComfyUI](docs/comfyui.md)和 [OpenAI 兼容图片](docs/openai-image.md)。

## 批量制片

需要让用户在网页查看计划时用 `batch-plan MODEL --save`，将返回的 `web_url` 交给用户在本机打开。已保存的计划为只读草稿，允许保留逐镜错误，不占预算，不能直接确认生成。省略 `--save` 时只在终端查看计划。

1. `batch-plan MODEL` 从已保存的分镜生成本地计划。可指定 `--rev N`、`--ratio RATIO`、`--resolution SIZE`，并重复 `--shot CARD_ID` 选择镜头。省略镜头参数表示全部，单批限 1–32 镜。缺省画幅与分辨率来自型号目录。按 `items[].error` 修正问题，计划中的费用仅供参考。
2. `batch-preview MODEL` 支持相同的镜头和规格选项。建议明确沿用已核对的 `--rev` 和镜头范围，避免其他编辑改变本批内容。预检会核对报价、连接与预算，保存有效期 5 分钟的新批次，不提交模型生成。
3. `batches` 查看最近批次摘要，可按 `--provider`、`--status` 筛选。`batch BID` 查看指定批次的逐镜提示词、首尾帧、时长、服务来源和费用。逐镜核对后再根据本次授权决定是否确认。预检结果本身不构成授权。
4. 只有 `batch-confirm BID --max-yuan AMOUNT` 会确认整批。以下参数按本批实际费用类型组合，不能将单次确认的额度开关直接套用到批次。

| 确认参数 | 何时填写 |
| --- | --- |
| `--max-yuan AMOUNT` | 每批必填，单位元，最多两位小数。覆盖整批已知报价 `total_cents`，该字段以分计。ComfyUI 和 Codex 必须填 0，全未报价也请填 0 |
| `--allow-unpriced` | 仅当 `unpriced` 大于 0 且用户同意这些未知费用时添加。未报价金额在人民币上限之外 |
| `--codex-quota N` | 使用 Codex 时填写明确授权的次数，须与本批 `codex_quota` 完全相同。其他批次省略 |

确认时会再查原批次。整批通过校验后才会入队，分镜分别执行，结果可能部分成功。确认超时先用 `batch BID` 查询原批次，通过 `items[].job` 查看单镜原任务。仅对可恢复的原任务运行 `recover JID`。不要自动重新预检、确认或为失败镜头创建新单。详见[批量制片](docs/batches.md)。

## 多型号调度

`routing-plan --file route.json` 计算逐镜分配。加 `--save` 保存只读草稿，返回批次 ID 和网页链接。下例按候选顺序选择同类视频模型，只允许已知报价为 0 的组合。请替换为当前分镜版本和可用型号，空 `shots` 表示全选。

```json
{
  "rev": 1, "shots": [], "strategy": "priority",
  "candidates": [
    {"model":"h3-preview","ratio":"16:9","resolution":"480p"},
    {"model":"h3-quality","ratio":"16:9","resolution":"480p"}
  ],
  "locks": {}, "max_cents": 0, "allow_unpriced": false
}
```

1. 查看逐镜 `model`、`provider`、`source_label`、`reason`、`error` 和 `alternatives`。可用 `locks` 锁定镜头到指定型号，或将 `strategy` 改为 `cost` 优先降低已知云端报价占用。修改方案后重新查看计划。
2. 预检保存过的草稿用 `routing-preview --from-draft BID`。未保存计划用 `routing-preview --file route.json --plan-token TOKEN`，TOKEN 取刚核对的 `plan_token`。计划标识用于检测版本、分配和报价条件变化，不授予生成权限。预检返回新的批次 ID。
3. 用 `batch 新批次ID` 复查每镜报价和服务来源。调度请求中的 `max_cents` 按**分**计，确认参数 `--max-yuan` 按**元**计。规划允许未报价不会自动授权实扣。逐镜合计已选项，不计备选。未报价任务与 Codex 额度可能同时出现，须分别获准并填写上节的确认参数。最终只用 `batch-confirm` 明确确认一次。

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
