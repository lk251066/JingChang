# 镜场 · JingChang

**让 AI 操作制片工作台，让创作者随时看到每一镜是怎么做出来的。**

[下载发行版](https://github.com/lk251066/JingChang/releases/latest) · [安装](docs/install.md) · [代理操作](CONTRACT.md) · [HTTP 接口规范](HTTP.md) · [English](README_EN.md) · [MIT](LICENSE)

镜场是一个在本机运行的桌面网页应用。人可以在网页上拆剧本、改提示词、交给模型生成、逐帧对比和剪辑。外部代理可以用同一套接口工作。你可以一直停在制作现场，看新产物出现，点开原图、参数、时间批注和此前的选择，随时暂停新任务。

![日蚀灯塔示例的制作现场，右侧显示输入画面、审片时间和制作记录](docs/images/studio.jpg)

## 先看一个完整项目

安装后打开 [本机镜场](http://127.0.0.1:8741/)，选择 **体验离线样片**。镜场会在新项目中绘制三张原创静帧，合成一条 8 秒无声短片。这个过程只需要本地媒体工具，无需账号、模型权重或生成积分。

1. 在右侧「本片详情」点击 **3 秒** 和 **5 秒**，跳到两个切点。展开参考图可看每一镜的画面来源。
2. 切到「分镜」，把第一镜从 3 秒改为 4 秒。打开「制片」，确认总时长变成 9 秒，生成动态分镜。原来的 8 秒版本会保留。
3. 打开「审片」并排比较两版。用 I、O 设循环，按 M 写下修改意见，导出 SRT 或 CSV。
4. 在「剪辑」中添加片段，导出视频或时间线。要换电脑时，在「制片」里导出项目包。导入会创建副本。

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
```

网页会同步显示代理添加的步骤。「跟随最新产物」会切换到新结果，手动选中一版可以停留细看。已有分镜可用 `animatic` 本机渲染，`archive backup.zip` 流式打包，`restore backup.zip` 恢复新副本。[操作示例与费用确认规则](CONTRACT.md)

## 从剧本到交付

| 环节 | 可以做什么 |
| --- | --- |
| [分镜](docs/board.md) | 导入 TXT、Markdown、部分 Fountain 或 SRT，预览拆镜，关联角色、场景、道具和首尾帧，撤销或导出 CSV、JSON |
| [提示词](docs/prompts.md) | 跨镜头复用设定，填充变量，预览正反向提示，保存版本，交换模板 |
| [模型接入](docs/providers.md) | 管理图片与视频任务、参考图和首尾帧，预检输入条件，查询原单，追踪最终素材 |
| [预算](docs/budget.md) | 限制单个项目的云端预估费用，拦截未报价任务，查看失败占用，暂停新任务 |
| 制片 | 按分镜编号检查时长和缺图。单张静帧停留、首尾两张叠化，导出 720p、24 fps 无声预演。一次支持 1–32 镜、最多 180 秒 |
| [审片与剪辑](docs/edit-review.md) | 并排和分屏同步播放、逐帧标记、批注状态、入出点、拼接导出、FCP 7 XML、CMX 3600 EDL、素材重连清单 |
| [迁移](docs/archive.md) | 校验原始文件摘要，重新映射素材关联，恢复到新项目。浏览器中的模板库另行导出 |

## 使用边界

- 面向可信的单用户电脑和桌面浏览器。默认数据在 `data/` 或容器数据卷中。服务没有多用户登录或权限隔离，请勿公开端口。发布源码不会自动发布本地项目。
- **新项目默认不限额，并允许未报价任务。** 使用付费服务前，到「任务队列 → 设置预算」中设置上限并勾选「拦截未报价任务」。任务提交需要显式确认。实际账单、账号额度与自托管算力另行核对。
- AI 生成会把提示词和所选素材发送到对应服务。请先确认授权。分享项目包前检查原始媒体、元数据和文字。[安全说明](SECURITY.md)
- 剧本拆镜采用本地规则。动态分镜用于看节奏。剪辑交接文件支持视频直切，需在目标软件中重连原片。当前版本没有多人云协作、通用工作流执行引擎或完整多轨音频后期。

## 开发与许可

后端采用 Python、FastAPI、SQLite 和 FFmpeg，前端使用 React、TypeScript、Vite 和 React Flow。见[贡献指南](CONTRIBUTING.md)、[设计参考与后续方向](docs/design.md)及[第三方声明](THIRD_PARTY_NOTICES.md)。

镜场原创源码与示例采用 [MIT](LICENSE) 许可证。模型、服务和导入素材各自适用其授权条款。
