# 镜场 · JingChang

**让 AI 操作制片工作台，让创作者随时看到每一镜是怎么做出来的。**

[下载发行版](https://github.com/lk251066/JingChang/releases/latest) · [安装](docs/install.md) · [代理操作](CONTRACT.md) · [HTTP 接口规范](HTTP.md) · [English](README_EN.md) · [MIT](LICENSE)

镜场是一个在本机运行的桌面网页应用。人可以在网页上拆剧本、改提示词、交给模型生成、逐帧对比和剪辑。外部代理可以用同一套接口工作。你可以一直停在制作现场，看新产物出现，点开原图、参数、时间批注和此前的选择，随时暂停新任务。

![日蚀灯塔示例的制作现场，右侧显示输入画面、审片时间和制作记录](docs/images/studio.jpg)

## 先看代理如何替你做片

启动工作台后，在已安装依赖和 FFmpeg 的环境运行下列命令。每次都会新建一个演示项目，打印可直接在桌面浏览器打开的本机链接。

```sh
python tools/rehearsal.py
```

演示从《接过落日》的原创导演提案开始。代理写入分镜，检查三镜可用的模型，在本机绘制六条候选，比较画面、逐镜选片并导出 12 秒无声预演。调度环节只保存计划，不提交生成任务。基础算法无需权重。已配置本地 [DINOv2](docs/vision.md) 时可加 `--engine dinov2`。

![逐镜查看拍摄理由、计时和配图](docs/images/director.jpg)

图中案例使用 DINOv2 和技术指标比较清晰、带雾的两个版本。推荐分差很小时，工作台会提示把握较低。可改选并保存，确认后再追加到剪辑。[设计调研与完整操作](docs/workflow.md)

![对照参考画面，查看候选片段、推荐分差和评分依据](docs/images/takes.jpg)

## 不用命令行也能体验

安装后打开 [本机镜场](http://127.0.0.1:8741/)，选择 **体验离线样片**。镜场会在新项目中绘制三张原创静帧，合成一条 8 秒无声短片。这个过程只需要本地媒体工具，无需账号、模型权重或生成积分。

1. 在右侧「本片详情」点击 **3 秒** 和 **5 秒**，跳到两个切点。展开参考图可看每一镜的画面来源。
2. 切到「分镜」，把第一镜从 3 秒改为 4 秒。打开「预演」，确认总时长变成 9 秒，生成动态分镜。原来的 8 秒版本会保留。
3. 打开「审片」并排比较两版。用 I、O 设循环，按 M 写下修改意见，导出 SRT 或 CSV。
4. 在「剪辑」中添加片段，导出视频或时间线。要换电脑时，在「预演」里导出项目包。导入会创建副本。

![三张相连的分镜卡，镜头面板可修改首尾帧、时长、场次与对白](docs/images/board.jpg)

## 安装

**发行包** 已构建网页，免装 Node.js。下载 [Releases](https://github.com/lk251066/JingChang/releases) 中以 `-web.zip` 结尾的附件，核对同名 SHA-256 文件后解压。在包含 `launch.py` 的目录运行下列命令。需要 Python 3.12、FFmpeg 和 ffprobe，首次安装需联网下载 Python 依赖。

Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements.txt
.\.venv\Scripts\python.exe -B -X utf8 launch.py --serve
```

Linux 或 macOS

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.txt
.venv/bin/python -B -X utf8 launch.py --serve
```

**从源码安装** 时，需先用 Node.js 22.12+ 在 `web` 中执行 `npm ci --ignore-scripts` 和 `npm run build`。也可以直接使用 Docker Compose。

```sh
git clone https://github.com/lk251066/JingChang.git
cd JingChang
docker compose up --build --detach --wait
```

打开 [http://127.0.0.1:8741](http://127.0.0.1:8741/)。原生模式用 Ctrl+C 停止，容器用 `docker compose down`。调用本机 Codex CLI 和 ComfyUI 建议原生安装。详见[工具要求、数据目录和排障](docs/install.md)。

## 把工作交给代理

镜场提供本机 CLI 和 HTTP 接口。可让你已有的编程代理读取 [AGENTS.md](AGENTS.md) 后执行。镜场本身无需常驻对话模型。以项目为单位记录动作，只有经由工作台提交或记录的步骤才出现在现场。

在另一个已激活虚拟环境的终端运行以下命令。把 `PROJECT_ID` 换成正在观看的项目编号，地址栏的 `project` 参数就是它。

```sh
python director.py projects
python director.py -p PROJECT_ID status
python director.py -p PROJECT_ID step 分镜 "检查第二镜" 进行中 --note "核对首尾画面的衔接"
python director.py -p PROJECT_ID doc board
python director.py -p PROJECT_ID budget
python director.py -p PROJECT_ID batch-plan kling-v4.5-preview-line-b1080 --save
```

最后一条命令只在本机检查分镜并保存计划。点返回的 `web_url` 可看每一镜的画面、提示词、时长、费用参考和问题。计划本身不能发单。例如，下图中第二镜原定 2 秒，短于所选线路的 3 秒下限。代理可以先把这一版留给你看，再改分镜，保存新计划。两次检查都不会调用生成服务。

![批量制片的只读计划。第二镜的时长问题在对应镜头下方显示](docs/images/batch.jpg)

网页会同步显示代理添加的步骤。「跟随最新产物」会切换到新结果，手动选中一版可以停留细看。已有分镜可用 `animatic` 本机渲染，`archive backup.zip` 流式打包，`restore backup.zip` 恢复新副本。[操作示例与费用确认规则](CONTRACT.md)

## 从剧本到交付

| 环节 | 可以做什么 |
| --- | --- |
| [AI 导演](docs/directing.md) | 本机 Ollama、外部代理结构化提案和离线规则辅助。逐镜审阅时长、意图、景别、运镜与提示词，关联素材后按版本追加 |
| [分镜](docs/board.md) | 导入 TXT、Markdown、部分 Fountain 或 SRT，预览拆镜，关联角色、场景、道具和首尾帧，撤销或导出 CSV、JSON |
| [连续性](docs/continuity.md) | 按角色、场景和道具对照各镜参考，批量绑定、替换、撤销和定位缺口。按引用关系核对，不做图像身份识别 |
| [视觉对比](docs/vision.md) | 参考图对照图片或视频采样帧。支持选区、偏离时间点、近重复检查和可选的本机 DINOv2 |
| [自动选片](docs/selection.md) | 手动分组或汇集批次，综合曝光、清晰度、运动、时长与外观。可手动改选，保留原始推荐 |
| [多模型调度](docs/routing.md) | 为一批镜头选择最多 12 个候选型号。按优先级或预算分配，可手动锁定，逐镜查看未采用的原因 |
| [提示词](docs/prompts.md) | 跨镜头复用设定，填充变量，预览正反向提示，保存版本，交换模板 |
| [模型接入](docs/providers.md) | 管理图片与视频任务、参考图和首尾帧，预检输入条件，查询原单，追踪最终素材 |
| [批量制片](docs/batches.md) | 每批最多 32 镜。先保存只读计划，按同一画布版本预检。整批确认后跟踪逐镜状态和结果，可按顺序追加到剪辑台 |
| [预算](docs/budget.md) | 限制单个项目的云端预估费用，拦截未报价任务，查看失败占用，暂停新任务 |
| 预演 | 按分镜编号检查时长和缺图。单张静帧停留、首尾两张叠化，导出 720p、24 fps 无声预演。一次支持 1–32 镜、最多 180 秒 |
| [审片与剪辑](docs/edit-review.md) | 并排和分屏同步播放、逐帧标记、批注状态、入出点、拼接导出、FCP 7 XML、CMX 3600 EDL、素材重连清单 |
| [智能审片](docs/quality.md) | 本机检查黑场、冻结、静音和潜在削波，点击定位或转为时间批注。技术检查结果需要人工复核 |
| [多轨混音](docs/mixing.md) | 在视频原声上添加最多 16 轨，独立定位、裁切、调音、淡入淡出，渲染新版本 |
| [迁移](docs/archive.md) | 校验原始文件摘要，重新映射素材关联，恢复到新项目。浏览器中的模板库另行导出 |

## 使用边界

- 面向可信的单用户电脑和桌面浏览器。默认数据在 `data/` 或容器数据卷中。服务没有多用户登录或权限隔离，请勿公开端口。发布源码不会自动发布本地项目。
- **新项目默认不限额，并允许未报价任务。** 使用付费服务前，到「任务队列 → 设置预算」中设置上限并勾选「拦截未报价任务」。任务提交需要显式确认。实际账单、账号额度与自托管算力另行核对。
- 迁移会带走已经写入画布或剪辑的结果。提案与分析报告保留在源工作台，导演方案可另存 JSON。
- AI 生成会把提示词和所选素材发送到对应服务。请先确认授权。分享项目包前检查原始媒体、元数据和文字。[安全说明](SECURITY.md)
- 画布导入剧本时采用本地规则。导演页还支持结构化代理方案和本机模型。动态分镜用于看节奏。剪辑交接文件支持视频直切，需在目标软件中重连原片。每个项目可保存一个当前混音方案。当前版本没有多人云协作或通用节点工作流执行引擎。

## 开发与许可

后端采用 Python、FastAPI、SQLite 和 FFmpeg，前端使用 React、TypeScript、Vite 和 React Flow。见[贡献指南](CONTRIBUTING.md)、[设计参考与后续方向](docs/design.md)及[第三方声明](THIRD_PARTY_NOTICES.md)。

镜场原创源码与示例采用 [MIT](LICENSE) 许可证。模型、服务和导入素材各自适用其授权条款。
