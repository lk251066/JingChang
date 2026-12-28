# OpenAI 兼容图片

在生成工坊选择「图片生成 → OpenAI 兼容图片」。这个可选服务使用启动镜场时提供的环境变量，可以连接 OpenAI 官方、本机服务或你明确授权的 HTTPS 接口。没有配置密钥时，不会发送生成请求。

## 在启动前配置

| 服务端环境变量 | 用途 |
| --- | --- |
| `JINGCHANG_OPENAI_API_KEY` | 必填。使用目标服务专用的 Bearer 密钥。镜场不会读取通用的 `OPENAI_API_KEY`，也不从网页保存这一项。 |
| `JINGCHANG_OPENAI_BASE_URL` | 默认 `https://api.openai.com/v1`。使用以 `/v1` 结尾的基础地址，可带路径前缀。 |
| `JINGCHANG_OPENAI_MODEL` | 默认 `gpt-image-2.6-flare`。自托管时填服务实际提供的图片模型标识。 |
| `JINGCHANG_OPENAI_ALLOWED_ORIGIN` | 第三方 HTTPS 服务必填。仅填写协议、域名和非默认端口，必须与基础地址精确匹配。 |
| `JINGCHANG_OPENAI_DOWNLOAD_ORIGINS` | 可选。额外可信的 HTTPS 图片下载来源，用英文逗号分隔，不支持通配符。默认仅接受接口同源的结果链接。 |

例如，在已安装依赖并构建网页的项目根目录，使用新开的 PowerShell 会话连接本机兼容服务。按实际情况替换端口和模型标识。运行命令时输入专用密钥，不要把密钥写入项目文件、命令行参数或提示词。

```powershell
$env:JINGCHANG_OPENAI_BASE_URL = 'http://127.0.0.1:9080/v1'
$env:JINGCHANG_OPENAI_MODEL = 'local-image'
$credential = Read-Host '图片服务专用密钥' -AsSecureString
$env:JINGCHANG_OPENAI_API_KEY = [System.Net.NetworkCredential]::new('', $credential).Password
python launch.py
```

示例中的密钥只通过进程环境传入。启动后可关闭该 PowerShell 窗口。更新配置时需要先停止原来的镜场服务，再从新的环境启动。重复打开网页会复用原进程。

使用 OpenAI 官方服务时，在新会话中只设置专用密钥即可。使用第三方 HTTPS 服务时，基础地址如 `https://images.example.org/api/v1`，对应的授权来源是 `https://images.example.org`。这些示例域名仅用于说明格式。不要给第三方接口配置官方密钥。若还需从独立的存储服务下载图片，先核实该服务归属，再把确切来源写入下载列表。

本机地址支持 `127.0.0.1`、`[::1]` 和 `localhost`，其中 `localhost` 固定解析为 `127.0.0.1`。本机端口也可能指向隧道，请核对它连接的实际服务。容器内的回环地址指向容器自身。接口不接受带用户名、密码、查询参数或片段的基础地址。发送请求和下载图片都不读取系统代理环境变量，也不跟随重定向。

## 核对并生成

1. 写提示词，最多 32,000 个字符。不选图时按 [生成图片接口](https://developers.openai.com/api/reference/resources/images/methods/generate) 调用 `POST /v1/images/generations`。有图时按 [编辑图片接口](https://developers.openai.com/api/reference/resources/images/methods/edit) 调用 `POST /v1/images/edits`，按图号描述每张图的作用。单张使用 `image` 字段，多张按顺序重复 `image[]`。
2. 点击「核对参数与费用」。镜场仅在本机检查输入、配置与预算。连接设置中的「已配置」只说明检测到密钥，预检无法验证账户余额、服务可用性或目标模型的实际能力。
3. 确认服务来源、输入图和费用提示。**费用未知，可能扣费**。项目启用拦截未报价任务时，此接口也会被拦截。允许调用时，未报价费用不会从项目报价上限中扣减。
4. 在五分钟内点击「接受未知费用并生成一次」才会提交。每次只请求一张，服务会收到提示词及所选图片的原始文件内容，包括文件中可能存在的元数据。原文件名会被替换为顺序编号。预检后切换账户、接口或模型需要再次预检。

镜场最多接收 16 张静态 PNG、JPEG 或 WebP 输入图，单张不超过 4000 万像素和 32 MiB，合计不超过 64 MiB。画幅支持方图 1024×1024、横竖 3:2 和 2:3 的 1536×1024 或 1024×1536，以及横竖 16:9 和 9:16 的 1536×864 或 864×1536。兼容服务可能只支持其中一部分，以其接口说明为准。

## 收图与失败处理

适用于同步返回一张 `data[0].b64_json` 或 `data[0].url` 的服务。链接可以是已授权来源的完整地址，也可以是当前接口下以单个 `/` 开头的路径。结果须为上述静态图片格式，单张限制相同。独立下载请求不携带生成密钥或 Cookie。签名链接仅在本机任务目录暂存，收图成功后移除。请保护本地数据目录，不要公开未完成任务的文件。

下载出错时，可从任务队列重取已有结果。链接失效或服务要求额外鉴权时，先向服务方核查原单。若请求超时、返回重定向或无法确认生成结果，镜场不会自动重发。该同步接口没有可供后续查询的任务编号，请先查服务记录与账单，避免重复支付。
