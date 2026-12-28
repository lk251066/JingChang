# 用自己的 ComfyUI 生成图片和视频

镜场默认访问 `http://127.0.0.1:8188`。你需要自行准备可信的 ComfyUI、节点及模型，并先启动 ComfyUI。镜场只检测服务并提交内置工作流，不会安装软件、下载权重或启动 SSH。自托管任务在镜场内记为 0 元，硬件、租用算力等费用由使用者承担。

## 先跑通一个工作流

1. 选择下表中的一种模型，按文件名放好该行及共用的权重。初次配置图片可选 `comfy-anima-turbo`，只需三个文件。视频可从 `h3-quality` 的 480p、5 秒开始。
2. 确认 ComfyUI 已启动并识别这些文件。使用默认地址时无需设置环境变量。使用其他端口时，先按下节设置，再启动镜场后端。
3. 在镜场中检测 ComfyUI，或在镜场项目根目录运行 `python director.py remote`。该命令调用镜场的 `GET /api/remote`，无需提交生成任务。
4. 查看顶层 `ready` 和所选 `models[型号].ready`。前者表示成功读取服务信息和清单，后者表示默认工作流所需的文件与节点名称均在清单中。`files` 列出缺失的文件，`nodes` 列出缺失的节点。
5. 在生成界面选择对应型号，填写提示词，按需要添加参考图。预检会再次核对当前分支的依赖。确认后才会上传图片并提交任务。

检测成功不能保证显存、算子、权重内容及节点参数兼容。镜场按 ComfyUI 返回的原始文件名匹配，额外的子目录或改名会导致找不到权重。替换模型或新增节点后，请先让 ComfyUI 刷新清单，必要时重启 ComfyUI，再检测一次。

## 更改地址或使用远端算力

只接受带明确端口的 HTTP 回环地址，主机可写 `127.0.0.1`、`localhost` 或 `[::1]`。`localhost` 固定使用 IPv4。端口范围为 1–65535，地址可带结尾的 `/`。不接受自定义路径、账号密码、查询参数、片段、任意域名或局域网地址。HTTP 与 WebSocket 直连回环端口，不读取系统代理。

非默认端口在启动镜场后端的同一终端里设置。已在运行的镜场需要重启才能读取新环境变量。

PowerShell

```powershell
$env:JINGCHANG_COMFY_URL = "http://127.0.0.1:18188"
```

Bash 或 Zsh

```sh
export JINGCHANG_COMFY_URL=http://127.0.0.1:18188
```

若使用另一台电脑，先在那台电脑上让 ComfyUI 监听其本机回环端口。使用者自行配置 SSH、核验主机身份并建立端口转发。下面的 `my-render-host` 是示例，请替换为自己的 SSH 主机别名。

```sh
ssh -N -T -o ExitOnForwardFailure=yes -L 127.0.0.1:18188:127.0.0.1:8188 my-render-host
```

在镜场所在的电脑上保持隧道运行，并按上面的示例将镜场指向本机 18188 端口。远端使用其他端口时，调整命令末尾的 8188。无需将 ComfyUI 开放到公网。查单和收片时保持指向原来提交任务的服务。

## 权重清单

只需安装所选工作流依赖的部分。表中的目录都相对于 ComfyUI 的 `models/`，也可使用 ComfyUI 已配置的等价模型目录。镜场不附带权重。请从可信发布方获取并核验文件，单独核对基础模型、量化版、LoRA、适配器和自定义节点的许可及用途限制，尤其是商用和再分发。项目的代码许可不覆盖这些资源。

### 图片

| 适用工作流 | 目录 | 文件 |
| --- | --- | --- |
| MOSS 三种共用 | `diffusion_models/` | `moss_image_sft_int8_convrot.safetensors` |
| MOSS 三种共用 | `text_encoders/` | `qwen3.5_9b_int8_convrot.safetensors` |
| MOSS 三种共用 | `vae/` | `flux2-vae.safetensors` |
| `comfy-moss-image` | — | 仅用 MOSS 共用文件 |
| `comfy-moss-turbo` | `loras/` | `moss_sft_4steps_v2.safetensors` |
| `comfy-moss-edit` | `loras/` | `moss_image_edit_lora_rank_64_bf16.safetensors` |
| Anima 两种共用 | `text_encoders/` | `qwen_3_06b_base.safetensors` |
| Anima 两种共用 | `vae/` | `qwen_image_vae.safetensors` |
| `comfy-anima` | `diffusion_models/` | `anima-aesthetic-v1.1.safetensors` |
| `comfy-anima-turbo` | `diffusion_models/` | `anima-turbo-v1.2b.safetensors` |

普通文生图支持 1MP 和 2MP。MOSS 参考编辑固定 1MP，可传 1–4 张图片，第一张是原图。自动画幅跟随原图比例。

### 视频

| 适用工作流 | 目录 | 文件 |
| --- | --- | --- |
| 四种视频共用 | `text_encoders/` | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` |
| 四种视频共用 | `vae/` | `minimax_h3_video_vae_int8_convrot.safetensors` |
| 四种视频共用 | `vae/` | `minimax_h3_audio_vae_fp32.safetensors` |
| `h3-quality`、`h3-preview`、`pi-h3-1.5` 共用 | `diffusion_models/` | `minimax_h3_fl2va_pruned_int8_convrot.safetensors` |
| `h3-preview` 额外需要 | `loras/` | `minimax_h3_fl2v_turbo_8step_v1.2_768p_pruned_avg_rank_24_bf16.safetensors` |
| `pi-h3-1.5` 额外需要 | `loras/` | `pi_h3_1_5_4step_dwd_adapter_int8_convrot.safetensors` |
| `h3-omni` 独立主模型 | `diffusion_models/` | `fasth3_omniref_qad_nvfp4_comfy.safetensors` |

- `h3-quality` 20 步、`h3-preview` 8 步、`pi-h3-1.5` 4 步。可纯文生视频，或依次放首帧和尾帧。图片会按目标画幅居中裁切。
- `h3-omni` 8 步，使用 1–4 张有序参考图。在提示词中写 `<Picture 1>`、`<Picture 2>` 指定角色或场景。该模式保留参考图画幅，不提供固定尾帧。
- 默认 480p。除快速预览外还可选实验性的 768p。横屏、竖屏、方形和 21:9 均可选。视频为带音频的 MP4，24 帧每秒。时长可选 5、6、8、10 秒，帧数向上对齐到 `17k + 5`，例如 5 秒实际为 124 帧，约 5.17 秒。

## 节点与运行环境

节点使用 ComfyUI API 的 `class_type`。以下列出各分支用到的名称，按所选工作流排查即可。

| 分支 | 节点 |
| --- | --- |
| 模型加载 | `UNETLoader`、`CLIPLoader`、`VAELoader`。使用 LoRA 时还需 `LoraLoaderModelOnly` |
| 图片采样与保存 | `KSampler`、`VAEDecode`、`SaveImage` |
| 图片文字与潜空间 | 文生图用 `CLIPTextEncode`，快速版还用 `ConditioningZeroOut`。Anima 用 `EmptyLatentImage`，MOSS 用 `EmptyFlux2LatentImage` |
| MOSS 标准与编辑 | `SkipLayerGuidanceDiTSimple`。编辑另需 `LoadImage`、`ImageScaleToTotalPixels`、`TextEncodeMOSSImageEdit`，自动画幅使用 `GetImageSize` |
| 视频采样与保存 | `RandomNoise`、`BasicGuider`、`KSamplerSelect`、`SamplerCustomAdvanced`、`VAEDecodeAudio`、`CreateVideo`、`SaveVideo` |
| H3 及 pi-H3 首尾帧分支 | `MiniMaxH3ImageToVideo`，有输入图时增加 `LoadImage`、`ImageScale` |
| 普通 H3、预览与 Omni | `BasicScheduler`、`VAEDecode` |
| 预览、Omni 与 pi-H3 | `MiniMaxH3SigmaShift` |
| Omni | `LoadImage`、`MiniMaxH3ReferenceToVideo`、`ModelAttentionBackend`、`BlockSparseAttention` |
| pi-H3 | `BlockSparseAttention`，再加 ComfyUI-piFlow 的 `Load LakonLab Adapter`、`pi-Flow Scheduler`、`DWD Decode` |

Omni 的参考图槽位按 ComfyUI 0.50 的接口构造，使用 Comfy Kitchen 注意力后端与 VSA。pi-H3 使用 Spark 注意力及 DWD 解码。安装自定义节点前请检查来源和依赖，自定义节点会在你的 ComfyUI 进程内执行。量化权重和注意力算子需要兼容的硬件、驱动及运行环境，视频保存还需可用的 H.264 编码器。节点名称齐全但提交失败时，检查节点输入参数版本、运行环境和 ComfyUI 的错误提示。

## 数据与进度

- 镜场只提交内置工作流。参考图支持 PNG、JPEG 或 WebP，单张最多 3600 万像素。上传时转为 RGB PNG，使用任务编号命名，清除原文件附带的元数据。
- 接收任务的 ComfyUI 可看到提示词、参考图和生成内容。使用隧道时这些信息会发送到另一台电脑。输入、输出分别位于 ComfyUI 的 `input/jingchang/` 和 `output/jingchang/` 下，服务也可能保存任务历史或在输出文件中嵌入工作流。请自行管理留存和分享范围。
- 每个新任务单独监听 WebSocket，采样步数取自该任务的事件。百分比按阶段显示，不能换算成剩余时间。监听断开后，镜场会轮询原任务，等待恢复，期间可能只显示最近一次进度。收片使用原任务的 PNG 或 MP4 输出，单个文件最多 1 GiB。
- 如果结果状态未确认，先检查原服务和任务历史，使用原任务继续查单。重新提交会产生新的计算任务。
