# AI 导演与逐镜审阅

导演把剧本、创作目标、视觉基调和目标时长组织成可修改的逐镜提案。先看每一镜为什么拍、怎么拍、拍多久，确认后再追加到分镜画布。保存提案和追加分镜都不会提交图片或视频生成任务。

## 从提案到分镜

1. 打开「AI 导演」，填写剧本和总秒数。建议写清观众最后应该明白什么，并标明希望保持的光线、颜色和人物特征。
2. 选择提案来源。初次使用可以先用「离线规则」体验审阅和配图流程。
3. 沿时间线逐镜查看景别、运镜、镜头意图、画面提示词和对白。遇到密集对白时按计划秒数试读一遍。检查上镜结束时的人物朝向、道具位置，能否接到下镜的开头。
4. 需要修改时选择「修订提案并另存」。新稿记录为代理方案或人工修订，原稿保留在「提案历史」。相同项目中来源、模型、创作要求和逐镜内容均相同的提案会复用已有记录。
5. 可给各镜指定项目内图片作为首帧、尾帧、角色、场景或道具参考。点击「追加到分镜」核对镜数、时长和配图，再点「确认追加」。这一步会追加整份提案，包括尚未标记已审的镜头。

追加时的配图会保留在导演提案中，供代理和创作者回看。之后编辑画布不会改写这些配图。

新增镜头位于原画布下方，按时间顺序相连，保留原镜头、原连线和原素材。画布的镜头正文包含景别、运镜、提示词和意图，场次及对白单列。尾帧可以单独保存在画布中，发送给具体生成模型前仍需核对首尾帧要求。

| 来源 | 用法和数据范围 |
| --- | --- |
| 离线规则 `rules` | 在本机按场次、标点和对白拆解剧本，用动作及细节词匹配基础机位，按内容密度分配整秒。不调用大语言模型。结果是起草辅助，不能据此认定情节、视线和空间关系已经正确。 |
| 代理方案 `agent` | 点「复制代理任务」取得创作要求及返回格式。创作者可以交给 Codex 或其他代理编写，也可手写 JSON。点「导入代理方案」，粘贴或选择文件后审阅。镜场不会自行将剧本发送到代理。 |
| 本机模型 `ollama` | 手动点「读取本机模型」，选择已经安装的文本模型，点「生成提案」后才发送本次创作要求。模型不可用、输出结构有误或秒数不符时会明确报错，保留原有草稿。 |

节奏提示使用简化检查。每秒超过约五个汉字或英文词、单镜超过十二秒、连续三镜同景别，以及四镜以上全片等长时，页面会提醒复核。它们不影响保存，也不改变分镜内容。

## 使用本机 Ollama

镜场只向运行后端的这台机器的 `127.0.0.1:11434` 发起 Ollama 请求。运行在容器内时，该地址指向容器自身。请求不使用环境代理、登录凭证或重定向。镜场不会安装模型、启动服务或更改 Ollama 的设置。

请求前会检查本机模型列表，过滤云模型名称和远端标记，再读取模型详情，核验本机格式及文本生成能力。对话请求只包含本次创作要求、导演指令和结构约束，不附带素材、历史草稿或账户信息。接口返回后再次校验结构和总时长。

请只使用自己信任的本机服务。Ollama 的[云模型说明](https://docs.ollama.com/cloud)指出，本机 API 也能代理云端推理。需要进一步限制服务本身时，可以按[本机配置说明](https://docs.ollama.com/faq)在 Ollama 服务端设置 `OLLAMA_NO_CLOUD=1`。镜场无法替代运行环境的出站网络控制。

## 代理接入示例

下面是完整的外部提案请求。将它保存为 UTF-8 文件 `direction.json`。网页也接受只含 `brief` 和 `plan` 的导出文件，或只含 `title`、`summary`、`shots` 的方案对象。导入纯方案对象时使用页面左侧的创作要求。

```json
{
  "source": "agent",
  "brief": {
    "script": "雾漫过港口。灯塔亮起。",
    "goal": "让观众从迷失转为安心。",
    "style": "蓝灰水彩，灯光暖黄。",
    "duration": 8
  },
  "plan": {
    "title": "归航",
    "summary": "先让观众在雾里找岸线，再用一束暖光揭示方向。",
    "shots": [
      {
        "title": "岸线消失",
        "scene": "黄昏的港口",
        "seconds": 5,
        "framing": "远景",
        "movement": "沿船舷缓慢右移",
        "intent": "让观众和船上的人一起寻找岸线。",
        "prompt": "蓝灰水彩，船舷占左下角，雾从左向右抹去码头，右侧只剩模糊的塔影。",
        "dialogue": ""
      },
      {
        "title": "灯亮了",
        "scene": "同一港口的灯塔",
        "seconds": 3,
        "framing": "近景",
        "movement": "固定机位",
        "intent": "接住上镜右侧塔影，让光束成为唯一的运动。",
        "prompt": "右侧塔窗亮起暖黄灯光，光束从右向左扫过蓝灰雾面，照出一道归港的水路。",
        "dialogue": "看到了。"
      }
    ]
  }
}
```

下列命令使用项目编号 `PROJECT_ID` 和返回的提案编号 `DRAFT_ID`。最后一条仅在明确同意追加后执行，示例中的 `0` 表示画布尚未保存过，实际使用审阅时读到的 `board_rev`。

```sh
python director.py projects
python director.py -p PROJECT_ID direction-create --file direction.json
python director.py -p PROJECT_ID direction-list
python director.py -p PROJECT_ID direction DRAFT_ID
python director.py -p PROJECT_ID direction-apply DRAFT_ID --rev 0
```

使用规则辅助时可直接执行 `python director.py -p PROJECT_ID direction-create --script story.txt --duration 8`。使用本机模型时，先显式执行 `direction-models`，然后将示例请求的 `source` 改为 `ollama`，去掉 `plan`，增加 `model` 并填入清单中的完整模型名。CLI 还需要为本次 `direction-create` 加上 `--allow-ollama`。

## HTTP 接口规范

前缀为 `/api/p/{pid}/directing`。本机请求需带 `X-Studio: 1`，代理操作可带 `X-Operator: codex`。正文采用 JSON。

| 路径 | 用途 |
| --- | --- |
| GET 根路径 | 返回当前画布版本 `board_rev`、总数 `total` 和按新到旧排列的 `plans` 摘要。支持 `limit` 1–100，默认 20，`offset` 默认 0。 |
| POST 根路径 | 请求包含 `source`、`brief`。仅 `agent` 需要 `plan`，仅 `ollama` 需要 `model`。返回完整提案。 |
| GET `/models` | 显式向本机 Ollama 查询模型，返回 `{models: string[]}`。 |
| GET `/{id}` | 返回完整提案和读取时的最新画布版本。 |
| POST `/{id}/apply` | 提交审阅时的 `board_rev` 和可选配图 `assignments`。返回 `id`、`board_rev`、`added`、`card_ids`、`already_applied`。 |

摘要包含 `id`、`created`（Unix 秒）、`source`、`model`、`title`、`count`、`duration`、`applied_rev`。完整提案另含 `brief`、`plan`、`board_rev`、`warnings` 和 `timeline`。时间线的 `index` 从 1 起，`start` 与 `end` 均为秒。未追加时 `applied_rev` 为 `null`，追加后保留首次写入的画布版本。

剧本最多 12000 字，目标和基调可省略，各最多 1000 字。标题、景别和运镜各最多 120 字，方案概述 2000 字，场次 240 字，意图 600 字，提示词 3000 字，可选对白 1000 字。支持 1–32 镜，每镜 1–60 整秒，合计必须等于目标时长 1–180 整秒。

配图示例中的素材编号请替换为当前项目的真实图片编号。一个镜号最多提交一次，每镜最多 24 条参考图。可选用途为 `character`、`location`、`prop`。CLI 的 `direction-apply --file` 只读取下面的 `assignments` 数组，画布版本由 `--rev` 提供。

```json
{
  "board_rev": 0,
  "assignments": [
    {
      "index": 1,
      "first": "first_frame_id",
      "last": "last_frame_id",
      "references": [{"kind": "location", "assetId": "harbor_image_id"}]
    },
    {"index": 2, "first": "last_frame_id"}
  ]
}
```

画布发生修改时接口返回 409。请重新读取画布核对差异后再决定是否追加。重复确认同一份已追加的草稿会返回 `already_applied: true`、`added: 0`，不会再次写入，也不会改配图。

## 迁移与实现参考

项目包携带已经追加的画布、图片关联及脱敏制作记录。独立提案历史留在原项目。需要迁移完整创作要求或尚未采用的草稿时，请在提案页导出 JSON，到目标项目用「代理方案」导入。JSON 含剧本和提示词原文，请在分享前检查。尚未确认的配图和审阅勾选保存在当前浏览器会话中。

实现参考了 [Clapboard](https://github.com/ratneshjha/Clapboard) 在镜头旁解释摄影选择的做法，以及[小马导演](https://github.com/crawfordxx/xiaoma-director) 把对白密度和镜头节奏纳入审阅的做法。镜场使用独立编写的规则、提示词和数据结构。模型输出采用 [Ollama 的结构化输出接口](https://docs.ollama.com/capabilities/structured-outputs)，将同一份 JSON Schema 用于模型约束和返回值校验。
