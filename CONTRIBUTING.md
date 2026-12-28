# 参与镜场

欢迎提交可复现的问题、改进建议、文档和代码。用自己有权公开的最小示例。请不要贴密钥、带签名的链接、私人提示词、数据库、任务回执或项目包。涉及敏感信息时按[安全说明](SECURITY.md)处理。

## 在本机开发

按[安装文档](docs/install.md)创建 Python 3.12 虚拟环境、安装 FFmpeg 和 Node.js 22、构建前端。在仓库根目录激活虚拟环境后运行

```sh
python -m pip check
npm --prefix web ci --ignore-scripts --no-audit --no-fund
npm --prefix web run build
python -B -X utf8 -m unittest discover -s tests
python tools/notices.py --check
python launch.py --serve
```

Windows PowerShell 可用 `npm.cmd`。前后端由同一服务提供，修改网页后重新构建并刷新。使用独立的 `JINGCHANG_DATA`，避免写入日常项目。更新依赖时同步锁文件，重新运行 `python tools/notices.py` 并审阅许可证变化。

## 浏览器验收

可选的浏览器脚本会启动临时服务并禁用账号探测，拦截生成和外部请求。它验证样片、改时长、渲染、审片、剪辑、导出、恢复、剧本导入、撤销、预算和批次直达链接。还会验证参考图绑定、技术审片、混音时间定位、音频内容与项目迁移。请用支持 H.264 的 Chrome 或 Edge。新增流程覆盖导演提案追加、视觉采样、人工改选、只读调度计划与零预算拦截。Linux CI 还会用 `tools/rehearsal.py` 在一次性容器内走完三镜剪辑。

```sh
python -m pip install playwright==1.62.0
python tools/browser_smoke.py --channel msedge
```

可换成 `--channel chrome`，或用 `--server-python` 指定另一个装有后端依赖的解释器。传入 `--screenshots` 和全新的目录可保留截图。截图和临时项目不随代码提交。

## 提交前

- 一次改动围绕一个明确目标。写清原行为、影响和验证方式。界面改动附上原创示例的桌面截图，排除私人信息。
- 对新增模型写目录、参数校验、预检、单次提交、异常恢复和离线测试。避免真实付费回归。更新[代理操作](CONTRACT.md)和[HTTP 接口规范](HTTP.md)。
- 项目文档字段变化需验证旧版读取、同步冲突和跨项目导入。涉及金额时覆盖并发审批、失败和重启。
- 暂存待提交的文件后运行 `git diff --cached --check` 和 `python tools/release.py`。新增路径如被拦截，先审查文件性质，再更新白名单。自动扫描不能替代人工审查。
- 提交者需有权以 MIT 许可贡献内容。第三方内容需注明来源和适用许可。

## 复现发行包

从干净检出执行上述安装、构建和测试，再执行 `python tools/release.py --bundle ../release-output`。输出包含已构建的网页和源码，以及独立的 SHA-256 文件。打包工具只读取 Git 索引内经检查的文件和限定格式的构建输出。
