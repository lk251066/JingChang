# JingChang

A local production desk for AI-assisted filmmaking. Work in a desktop browser or let an agent operate the same projects through the CLI. Follow new media as it arrives, inspect the reference frames, compare cuts and take over when needed. The interface is currently in Chinese.

[中文](README.md) · [Releases](https://github.com/lk251066/JingChang/releases) · [Agent guide](CONTRACT.md) · [HTTP API](HTTP.md) · [MIT](LICENSE)

![An offline short with its source frames, time-linked comments and production log](docs/images/studio.jpg)

## Start a local instance

Download the `-web.zip` release asset for the prebuilt web client. You need Python 3.12, FFmpeg with libx264 and AAC, and ffprobe on PATH. In the extracted directory run

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.txt
.venv/bin/python -B -X utf8 launch.py --serve
```

On Windows use `py -3.12` and `.venv\Scripts\python.exe`. For a source checkout, first build the frontend with Node 22.12+ by running `npm ci --ignore-scripts` and `npm run build` in `web`. Alternatively run `docker compose up --build --detach --wait` at the repository root. Native installation is recommended for local Codex and ComfyUI integration.

Open [127.0.0.1:8741](http://127.0.0.1:8741/). Choose **体验离线样片** to create an independent eight-second sample from three procedurally drawn stills. Change the first shot to four seconds in 分镜, then use 预演 → 生成动态分镜 to render a nine-second edit. Compare both in 审片. The demo uses no provider credits.

## Run a complete local rehearsal

From an activated environment with FFmpeg and the server running, run `python tools/rehearsal.py`. Open the printed links to follow a three-shot proposal, a read-only model allocation, six locally animated clips, visual comparisons, take selection and a twelve-second silent cut. No generation requests are sent. Each run creates a new project.

[Direction](docs/directing.md) accepts agent JSON, explicit local Ollama calls or a rule-based draft. [Routing](docs/routing.md) checks model constraints and allocates a budget across shots before approval. [Visual comparison](docs/vision.md) supports cropped areas and an optional local DINOv2 encoder. [Take selection](docs/selection.md) explains rankings and keeps manual choices separate from the original recommendations. The demo below uses DINOv2. The default demo runs without weights. Independent reports stay on the source workstation.

![Side-by-side shot reference and scored takes](docs/images/takes.jpg)

## Follow the agent

Run `python director.py -p PROJECT_ID batch-plan kling-v4.5-preview-line-b1080 --save` against the sample and open the returned `web_url`. The local plan flags the two-second shot because the selected route requires three seconds. An agent can save a corrected plan for comparison. These snapshots cannot submit a job.

![Read-only batch showing shot durations, estimates and a local duration check](docs/images/batch.jpg)

## Workflow

- Import scripts, plan timing and link character, prop and location references. Reuse prompt templates across shots.
- Inspect the job log, budget and original outputs. Run `python director.py projects` and `python director.py -p PROJECT_ID status` in an activated environment.
- Generate with optional [providers](docs/providers.md) or use local media. Script parsing and animatics work offline.
- Audit character, location and prop references across shots. Save a read-only [batch plan](docs/batches.md) with `python director.py -p PROJECT_ID batch-plan kling-v4.5-preview-line-b1080 --save`. A plan cannot submit jobs. Batch preflight and approval are separate steps.
- Flag black frames, freezes, silence and potential clipping locally. Mix up to 16 additional audio tracks with independent trims, gain and fades.
- Review synchronized versions frame by frame, export SRT or CSV notes, make simple cuts and hand off video-only edits via FCP 7 XML or CMX 3600 EDL. Relink media in your editor.
- Export and restore project ZIP files. The original media and embedded metadata are included. Review the contents before sharing.

This is a single-user application for a trusted machine. Keep the service on loopback. There is no user authentication. Cloud budgets are uncapped by default and unquoted jobs are allowed. Set a project cap and block unpriced work in 任务队列 → 设置预算 before using paid services. Generation requires explicit confirmation. External vendors may bill separately. Never publish local projects, credentials or logs.

See [Contributing](CONTRIBUTING.md), [Security](SECURITY.md) and [dependency notices](THIRD_PARTY_NOTICES.md). Third-party models, providers and user assets retain their own terms.
