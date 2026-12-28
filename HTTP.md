# 镜场 HTTP 接口规范

默认地址为 `http://127.0.0.1:8741`，端口由服务进程的 `JINGCHANG_PORT` 指定。初始项目 ID 为 `default`。本文用 `P` 表示 `/api/p/{pid}`，例如 `GET /api/p/default`。命令行用法和服务商适配见 [CONTRACT.md](CONTRACT.md)。

## 请求约定

- 仅供本机使用。`Host` 必须是 `127.0.0.1:端口` 或 `localhost:端口`。如果携带 `Origin`，须与请求的 HTTP 来源完全一致。拒绝跨站请求。
- 除健康检查外，所有 `/api/` 请求都要带 `X-Studio: 1`。代操作另带 `X-Operator: codex` 记录操作者。这些请求头不提供身份认证，勿向其他用户或公网开放服务。
- 除文件上传和二进制响应外使用 JSON。POST 须有 `Content-Length`，普通请求体上限 4 MiB。上传、恢复使用 `multipart/form-data` 的 `file` 字段。请求体的顶层模型拒绝未声明字段。下表 `?` 表示可省略。
- 时间戳为 Unix 秒，视频时间点和时长以秒计。`version` 是整个工作台的数据变更序号，`rev` 是单份文档的版本。素材、提示词和任务须按项目核对 ID。
- 错误返回 `{"detail":"说明"}`。常见状态码有 400 业务校验失败、403 来源或请求头不符、409 文档版本冲突、411 缺少有效长度、413 请求体过大、422 参数格式错误、500 本机处理失败。写入超时先查原记录。

## 工作台和项目

| 请求 | 请求体与结果 |
| --- | --- |
| `GET /api/health` | 返回 `{service:"jingchang",version}` |
| `GET /api/init` | 返回 `{version,projects,stages,models,connections}`。模型列出能力和默认参数，连接项仅返回状态。密钥已配置不代表服务商已验证账号 |
| `GET /api/remote` | 只探测 [ComfyUI](docs/comfyui.md)。返回 `{ready,version?,device?,vram?,models}`。每个型号的 `{ready,files,nodes}` 列出默认工作流缺少的权重和节点。服务无法探测时返回 `{"ready":false,"models":{}}` |
| `POST /api/auth` | `{service,value}`，仅 Windows 本机用户可保存 `mxb` 或 `grsai`，返回连接状态。环境变量优先。密钥由用户自行配置 |
| `POST /api/projects` | `{name}`，返回新项目 `{id,name,created}` |
| `POST /api/demo` | `{}`，本机新建示例项目并渲染三镜无声样片，返回新项目 |
| `GET P` | 返回 `{version,project,assets,events,prompts,jobs,paused}`。事件按序号倒序，任务按创建时间倒序，排除预检单 |
| `GET P/archive` | 下载项目 ZIP，包含原始素材、已保存文档、提示词和制作记录。分享前检查内容 |
| `POST /api/restore` | 上传镜场 ZIP，最大 8 GiB。恢复为独立项目并返回新项目。任务、预算、暂停状态和连接凭据不会迁移。详见[项目包](docs/archive.md) |

## 制作记录和文档

| 请求 | 请求体与结果 |
| --- | --- |
| `POST P/event` | `{stage,title,status?,note?,text?,params?,inputs?,outputs?}`，追加记录，返回 `{seq}`。参数键值均为字符串，输入和输出为本项目素材 ID 数组 |
| `POST P/prompts` | `{id?,title,text,category?}`，省略 ID 或传空字符串新建，指定已有 ID 可更新，返回保存的提示词 |
| `DELETE P/prompts/{key}` | 从当前项目提示词库移除指定 ID，返回 `{ok:true}`。制作记录中已有的文本快照仍保留 |
| `GET P/doc/{key}` | 返回 `{value,rev}`，未创建时为 `{"value":null,"rev":0}` |
| `POST P/doc/{key}` | `{value,rev}`，传入读取到的版本，返回 `{rev}`。相同内容可复用原版本。发生 409 时重新读取并合并，避免覆盖他人修改 |

阶段 `stage` 可选策划、设定、分镜、生成、审片、剪辑、交付。状态 `status` 可选计划、进行中、待确认、完成、失败、采用、弃用、待核查，默认完成。同一阶段和标题追加新记录表示进展。`GET P` 中每条事件还包含 `seq`、`project`、`actor`、`created` 和关联的 `job`。

| 文档键 | `value` |
| --- | --- |
| `board` | 包含 `graph.cards` 和 `graph.links` 两个数组的对象。卡片至少含 `id,kind,title,text,seconds,position`。保留原文档其他字段，详见[分镜画布](docs/board.md) |
| `cut` | 按顺序排列的 `{asset,start,end}` 数组。保存序列不导出视频 |
| `review-{aid}` 或 `review-{aidA}-{aidB}` | 单片或双片审片标记数组，每项至少含 `{id,time,text}`。双片 ID 按字符串升序排列。详见[审片与剪辑](docs/edit-review.md) |

## 素材和本机渲染

素材返回 `{id,name,kind,category,width,height,duration,fps,source,created,focus,url,thumb}`。`kind` 为 `image` 或 `video`。以下操作不提交模型生成，渲染请求会等待本机处理完成。

| 请求 | 请求体与结果 |
| --- | --- |
| `POST P/upload` | 上传单个文件。PNG、JPEG、WebP 上限 64 MiB，MP4、MOV、WebM、M4V 上限 1 GiB。返回导入的素材 |
| `POST P/capture` | `{asset,time,role?}`，视频截帧，返回 PNG 素材。`role` 取 `first`、`last` 或默认的 `save`。传入视频总时长可取最后一帧 |
| `POST P/concat` | `{name,clips:[{asset,start,end}]}`，按传入顺序拼接 1–32 个视频片段。入点非负、出点晚于入点且在片内，返回 MP4 素材 |
| `POST P/animatic` | `{rev}`，传入当前已保存的 `board` 版本。按卡片数组中 `shot` 的顺序渲染 1–32 镜，每镜 0.25–60 秒，累计最多 180 秒。每镜至少一张首帧或尾帧图，双图叠化。返回 1280×720、24 fps 的无声 MP4 素材 |
| `GET /media/{aid}` | 原件。追加 `?download=true` 作为附件下载 |
| `GET /thumb/{aid}`、`GET /poster/{aid}`、`GET /strip/{aid}` | JPEG 缩略图、大图、视频胶片条。胶片条仅支持视频 |

## 预算、生成与恢复

**只有确认操作会提交新的模型生成。** 预检会写本地记录，可读取服务商报价或模型清单。确认后可能向所选服务发送提示词与参考图，产生费用或消耗账号额度。上游实际扣费以服务商账单为准。

| 请求 | 请求体与结果 |
| --- | --- |
| `GET P/budget` | 返回 `{limit_cents,block_unpriced,used_cents,remaining_cents,quoted_count,unpriced_count}` |
| `POST P/budget` | `{limit_cents,block_unpriced}`，同时指定整数分上限或 `null` 和是否拦截未报价任务，返回更新后的预算 |
| `POST P/pause` | `{paused:true}` 暂停新提交，传 `false` 解除，返回 `{paused}`。已经受理的任务继续查单和收片 |
| `POST P/preview` | `{model,ratio,resolution,duration?,prompt,inputs?}`，返回 `{id,price,expires,budget_hint?,source_label?}`。生成参数以 `/api/init` 为准 |
| `GET /api/jobs/{jid}` | 返回单张预检单或任务详情。按返回的 `project` 核对项目 |
| `POST /api/jobs/{jid}/confirm` | 仅接受 `{"approved":true}`。确认一张有效的预检单并返回当前任务，同一单再次确认不会重复入队 |
| `POST /api/jobs/{jid}/recover` | `{}`，限 `status=unknown` 且 `recoverable=true`。返回 `{ok:true}` 表示已安排查询或收片，随后查询原 ID，不会重发生成 |

- `model` 是目录里的型号 ID。图片时长为 0，视频按型号填整数秒。`inputs` 最多 16 个本项目图片 ID，按型号的参考图顺序或首尾帧顺序传入。具体数量和规格还受模型限制。
- `price` 按整单人民币元计，`null` 表示账号额度或无报价。预检有效期 5 分钟，预检不占预算。确认入队后开始占用，提交前再核对项目暂停状态、预算、报价和参考图内容。
- 预算金额以整数分计，默认不限额且允许未报价任务。未报价任务单独计数，可能超出限额。自托管 ComfyUI 和本机 Codex 不占项目云端预算。详见[预算规则](docs/budget.md)。
- 任务详情包含 `id,project,provider,label,spec,status,progress,message,price,results,recoverable,created,updated`。`results` 是已入库的素材 ID 数组。ComfyUI 可另带最近 96 条 `milestones`，每条为 `{at,progress,message}`。百分比表示工作流阶段。
- 正常状态依次为 `preview → queued → checking → submitting → running → downloading → completed`，快速任务可跳过部分阶段。`failed` 表示失败，`unknown` 表示待核查。超时或重启后先查原任务，同项目中相同参数及素材的在途或待核查任务会阻止再次确认。
