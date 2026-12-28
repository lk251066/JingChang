# 多模型调度

同一批可以给不同镜头选不同模型。先在本机比较候选，逐镜核对哪家服务会收到哪些文字和图片，再决定是否预检和确认。要让整批使用相同的规格，仍可沿用[单模型批次](batches.md)。

## 用两个镜头试一次

假设画布上有两个横屏镜头，各有一张首帧。第一镜 5 秒，第二镜 3 秒。把可灵 4.5 B 线 1080p 放在首位，把自托管 H3 快速预览 480p 放在第二位。按本例目录参考价，B 线每镜 2.80 元。项目还有足够的可用额度。

| 选择 | 第一镜 | 第二镜 | 预计占用 |
| --- | --- | --- | --- |
| 按顺序优先，不限本批金额 | B 线 | B 线 | 5.60 元 |
| 按顺序优先，本批上限 2.80 元 | H3 | B 线 | 2.80 元 |
| 少占预算 | H3 | B 线 | 2.80 元 |
| 手动锁定第二镜为 H3 | 取决于策略 | 时长不支持 | 整批停止 |

H3 快速预览支持 5、6、8、10 秒。计划会给只能用 B 线的第二镜预留费用。若第一镜也必须保持 1080p，请锁定型号或移除不符合交付标准的候选。每个候选的画幅和清晰度都由你指定。**可用候选只代表本机规格检查通过**，仍需在预检时检查模型服务、账号或工作流。

## 逐镜判断

1. 选择已保存的画布版本和 1 至 32 个镜头。每批接受 1 至 12 个同类候选，全部为图片或全部为视频，同一型号只能出现一次。选择顺序以画布镜号为准，跳过便签。
2. 每个候选都要通过该模型的本机校验，包括提示词、原始秒数、画幅、清晰度、输入角色和文件。视频保留原时长与首尾帧。只接受多图参考的视频工作流不能承接指定首尾帧的任务。图片模型按首帧、尾帧的顺序接收参考图。角色、场景和道具设定图不会自动附加。
3. 手动锁定后，只能选择被锁定的候选。若时长、图片或预算不合要求，修改镜头或解除锁定后重新规划。展开镜头可查看其他候选的未选原因。
4. 按顺序优先会先给其他镜头预留最低所需的已知费用，再按候选排列顺序选择。少占预算会在可用候选中优先选择已知云端占用较低的方案，同价按候选顺序。未报价项排在已报价和账号额度选项之后。
5. 如果整批无法满足预算，仍显示可容纳的镜头并指出哪些需要调整。任何一镜存在错误时，整批都不能预检或入队。生成参数完全相同的任务会触发重复检查。

## 核对费用和外发范围

- 云端已知报价按分累计。本批上限与[项目剩余预算](budget.md)同时生效，取较小值。目录价格用于离线规划，预检可以更新报价。确认前请查看最新金额，实际扣费以服务商账单为准。
- 自托管 ComfyUI 的算力费用自行核算。本机 Codex 仍会向相应服务发送提示词和输入图，每镜按一次账号调用核对。二者均不占云端报价额度。
- 只有项目允许且勾选「允许未报价候选项」后，云端未报价型号才能入选。未报价的实际费用不包含在已知金额上限内，**即使上限为 0 也可能产生费用**。确认整批时还需单独同意这部分费用。
- 「保存计划」仅保存只读快照。离线计划与草稿不读取生成密钥，不探测服务、不上传图片，也不占用额度。预检只检查已选型号。预检或执行失败时，系统不向备选服务重发请求。
- 整批预检有效期为 5 分钟。确认时重新检查画布版本、图片内容、型号、服务来源、报价、次数、暂停状态、重复任务和当前预算。全部通过后一次性记录整批任务与预算占用。各服务独立执行，可能部分成功。遇到超时请先查看原批次和原任务。

## 接口规范和命令行

以下 JSON 可保存为 UTF-8 文件 `route.json`。请用本项目的画布版本与镜头 ID 替换示例值，`shots: []` 表示全部镜头。需要锁定时，可将 `locks` 设为 `{"shot-a":"h3-preview"}`。

```json
{
  "rev": 3,
  "shots": ["shot-a", "shot-b"],
  "candidates": [
    {"model": "kling-v4.5-preview-line-b1080", "ratio": "16:9", "resolution": "1080p"},
    {"model": "h3-preview", "ratio": "16:9", "resolution": "480p"}
  ],
  "strategy": "priority",
  "locks": {},
  "max_cents": 280,
  "allow_unpriced": false
}
```

先在本机检查计划并保存可供核对的草稿。返回的 `web_url` 可直接打开原计划。

```shell
python director.py -p PROJECT_ID routing-plan --file route.json --save
```

确认草稿列出的候选、服务和输入范围后，可用草稿编号进行预检。也可以用原始文件和离线计划返回的 `plan_token` 预检。两种方式选其一。

```shell
python director.py -p PROJECT_ID routing-preview --from-draft DRAFT_ID
```

```shell
python director.py -p PROJECT_ID routing-preview --file route.json --plan-token PLAN_TOKEN
```

只有在创作者核对并明确批准后，才使用预检返回的批次号执行 `batch-confirm`。下例仅适用于已同意 2.80 元已知报价、没有未报价项和 Codex 调用的批次。命令行上限单位是元。混合使用时，按实际批准范围另传 `--allow-unpriced` 和 `--codex-quota 次数`。

```shell
python director.py -p PROJECT_ID batch-confirm PREVIEW_ID --max-yuan 2.80
python director.py -p PROJECT_ID batch PREVIEW_ID
```

本机 HTTP 请求带 `X-Studio: 1`，以下路径均相对于 `/api/p/{pid}`。

| 请求 | 用途 |
| --- | --- |
| `POST /routing/plan` | 使用上面的请求体，返回未保存计划。 |
| `POST /routing/draft` | 同一请求体，返回只读草稿和批次号。 |
| `POST /routing/preview` | 在原请求体增加 `plan_token`，返回待确认的预检批次。 |
| `POST /batches/{bid}/confirm` | 沿用整批确认接口，传入 `approved`、`max_cents`、`allow_unpriced`、`codex_quota`。 |
| `GET /batches/{bid}` | 查看原批次的方案、逐镜任务号、状态和结果。 |
| `GET /batches` | 查看最近 20 条记录，含单模型批次和多模型调度。 |

`strategy` 取 `priority` 或 `cost`，默认前者。`max_cents` 为整数分或 `null`，省略时仅遵循项目预算。未报价默认关闭，锁定表默认为空。计划标识用于识别镜头、候选、输入、服务来源或预算变化，不能用它直接发单。

调度记录保留原批次结构，顶层 `provider`、`model`、`ratio`、`resolution` 均为 `mixed`。实际规格和来源位于各条 `items`。每镜保留 `locked`、`reason` 和 `alternatives`，每个备选有独立的 `eligible`、`price_cents` 与 `reason`。未分配时型号为空，并在 `error` 中解释原因。金额变化时 `plan_price_cents` 保留目录估价，`price_cents` 为最新预检价。整批费用需同时检查 `total_cents`、`unpriced` 和 `codex_quota`。已确认的调度记录在 `approval` 中保留批准范围。

## 设计参考

- LiteLLM 的[候选筛选流程](https://docs.litellm.ai/docs/router/learn/selection)和[路由策略](https://docs.litellm.ai/docs/router/learn/strategies)介绍了先按能力过滤，再按优先级或成本选择的做法。镜场自行实现逐镜规划、跨镜预算预留和人工锁定，执行时只使用已确认的方案。
- ComfyUI 的 [Wan 工作流示例](https://comfyanonymous.github.io/ComfyUI_examples/wan/)展示了起始帧与普通参考图的差异。[服务端接口文档](https://docs.comfy.org/development/comfyui-server/comms_routes)分别列出模型清单、节点检查和提交队列的操作。镜场将离线规划、服务预检和实际执行分开处理。

可在项目根目录运行 `python -B -X utf8 -m unittest discover -s tests -p test_routing.py -v`。测试使用临时项目、模拟服务商和本机生成的测试图片。
