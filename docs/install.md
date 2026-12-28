# 安装与本机验收

只用项目管理、素材、审片和剪辑时，可以直接用 Docker Compose。要调用本机已登录的 Codex CLI 或本机 ComfyUI，选原生安装。两种方式都从项目根目录操作，首次安装需要联网拉取软件包。启动和以下验收步骤不需要供应商密钥，不会提交生成任务。

## Docker Compose

使用带 BuildKit 的 Docker 和支持 `--wait` 的 Compose v2。Windows 请选择 Linux 容器模式。

```sh
docker compose up --build --detach --wait
docker compose ps
```

打开 [镜场](http://127.0.0.1:8741/)。[健康检查](http://127.0.0.1:8741/api/health) 应返回包含 `"service":"jingchang"` 的 JSON。停止并保留项目用 `docker compose down`。数据保存在 Compose 管理的 `jingchang-data` 卷中，挂载到 `/var/lib/jingchang`。删除卷会删除项目。查看应用日志用 `docker compose exec jingchang tail -n 50 /var/lib/jingchang/service.log`。

镜像内使用 UID 10001，根文件系统只读，另有数据卷和临时目录可写。Compose 只将端口发布到宿主机的 `127.0.0.1:8741`。只有镜像中的 `JINGCHANG_CONTAINER=1` 和 `--serve --container` 同时生效，服务才会监听容器内所有 IPv4 接口。本机启动请保留默认回环地址。

构建白名单排除了本地数据、凭据、模型、依赖目录和已构建页面。Compose 不传入宿主机密钥，也不挂载用户主目录。容器的 `127.0.0.1` 指向容器自身。宿主机的 ComfyUI、Codex 登录状态及 Windows 加密凭据都不会自动出现在容器里。

## 原生安装

使用 [CPython 3.12](https://www.python.org/downloads/)、[Node.js 22 LTS](https://nodejs.org/dist/latest-v22.x/) 和 [FFmpeg](https://ffmpeg.org/download.html)。前端构建要求 Node.js 22.12 或更新的 22.x，CI 用 22.24.0。运行已经构建好的页面只需要 Python 环境和媒体工具。

FFmpeg 建议 6.1 及以上，确保同一套 `ffmpeg` 和 `ffprobe` 都在 PATH 中。视频导出用 `libx264` 和 `aac`，媒体测试还需要 `lavfi` 和 `-display_rotation`。测试会用本机编码器生成临时短片，覆盖旋转、帧提取、横竖屏拼接和无声片段。

### Windows PowerShell

安装 Python 时启用 Python Launcher。可用 `winget install --id Gyan.FFmpeg.Essentials --exact` 安装 FFmpeg，或从 [Windows 构建页](https://www.gyan.dev/ffmpeg/builds/) 取得 Essentials 并把其 `bin` 加入 PATH。重新打开终端，在仓库根目录运行以下命令。直接使用虚拟环境的解释器，无需改动 PowerShell 执行策略。

```powershell
py -3.12 --version
node --version
ffmpeg -version
ffprobe -version
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
npm.cmd --prefix web ci --ignore-scripts --no-audit --no-fund
npm.cmd --prefix web run build
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests
.\.venv\Scripts\python.exe -B -X utf8 launch.py --serve
```

### Linux

以下以 Ubuntu 24.04 为例。先准备好上面指定的 Node.js 22.x 和 npm。其他发行版请使用对应的包管理器安装 Python 3.12、venv 和 FFmpeg。

```sh
sudo apt-get update
sudo apt-get install -y --no-install-recommends python3.12 python3.12-venv ffmpeg
node --version
ffmpeg -version
ffprobe -version
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.txt
.venv/bin/python -m pip check
npm --prefix web ci --ignore-scripts --no-audit --no-fund
npm --prefix web run build
.venv/bin/python -B -X utf8 -m unittest discover -s tests
.venv/bin/python -B -X utf8 launch.py --serve
```

### 启动与排查

- `--serve` 在当前终端运行服务。打开 [镜场](http://127.0.0.1:8741/)，可新建测试项目、导入本地图片，刷新页面确认项目仍在。按 Ctrl+C 停止。省略 `--serve` 可在后台启动并打开浏览器。只想后台启动可用 `--headless`。
- 默认数据目录为仓库内的 `data/`，服务日志在其中的 `service.log`。首次运行前可用环境变量 `JINGCHANG_DATA` 指定可写的独立绝对路径。项目文件和数据库应一同备份。不要让两个进程同时使用同一份数据。
- 原生安装端口被占用时，先停止原实例或在启动前修改 `JINGCHANG_PORT`，再用对应端口打开页面。运行原生版与 Compose 版时避免端口冲突。
- 遇到 `web/dist/index.html` 缺失或页面仍是旧版本，重新执行前端安装和构建两条命令。启动入口是 Python 服务提供的页面。
- 遇到旋转或导出测试失败，先核对 `ffmpeg -version`、`ffprobe -version` 和 `ffmpeg -hide_banner -encoders`。Windows 可用 `Get-Command ffmpeg,ffprobe -All` 检查 PATH 中是否有多套工具。需要连接本机推理服务时再参考 [ComfyUI 配置](comfyui.md)。

## 复现和更新依赖

[CI](../.github/workflows/ci.yml) 在 Windows 和 Ubuntu 上使用 Python 3.12、Node.js 22，构建前端并执行离线测试，另在 Linux 检查容器健康状态和首页。CI 不注入供应商密钥，Python 测试进程只允许连接本机回环地址。测试不会验证外部模型的实际效果或账单。

`web/package-lock.json` 用于 `npm ci`。`requirements.txt` 锁定 Python 包及传递依赖版本，并校验安装文件的 SHA-256。镜像固定 Node.js 和 Python 基础镜像摘要，FFmpeg 随 Ubuntu 或 Debian 官方 apt 源获取安全更新，因此不同构建的媒体工具补丁版本可能不同。Windows CI 使用固定版本并校验 SHA-256。

仅更新依赖时才需要 [uv](https://docs.astral.sh/uv/)。修改 `requirements-direct.txt` 后，在根目录运行下列命令并审查差异。随后用新虚拟环境重复安装和验收。若只升级某个传递依赖，可给该命令追加 `--upgrade-package 包名`。

```sh
uv pip compile --universal --generate-hashes --only-binary :all: --emit-build-options --python-version 3.12 -o requirements.txt requirements-direct.txt
```
