"""Generate redistribution notices from the installed, locked browser packages."""
from collections import defaultdict
from pathlib import Path
import argparse
import json

ROOT = Path(__file__).resolve().parents[1]
HEADER = """# Third-party notices

JingChang source code is distributed under the MIT license in LICENSE.
These separate licenses and notices apply to the packages used by the web client.
The list includes production dependency entries in the npm lockfile, including type declarations.
Run `python tools/notices.py` after a clean `npm ci` in `web` to update it.

Server dependencies, FFmpeg, optional CLIs, custom nodes and model weights are not bundled
in the desktop web release archive. Their separate terms apply when you install them.
The Docker build installs server packages and FFmpeg from upstream distributions.
External services and generated content are subject to their respective terms.
"""


def render():
    web = ROOT / "web"
    lock = json.loads((web / "package-lock.json").read_text(encoding="utf-8"))
    groups = defaultdict(list)
    for name, package in sorted(lock["packages"].items()):
        if not name or package.get("dev"):
            continue
        folder = web / name
        manifest = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        if manifest["version"] != package["version"]:
            raise ValueError(f"Dependency tree out of date at {name}")
        files = sorted(f for f in folder.iterdir() if f.stem.lower() in ("license", "notice", "copying"))
        if not files:
            raise ValueError(f"Missing license for {name}")
        notice = "\n\n".join(f.read_text(encoding="utf-8-sig").strip() for f in files)
        notice = "\n".join(line.rstrip() for line in notice.splitlines())
        groups[notice].append(f"- {manifest['name']} {manifest['version']} ({package['license']})")
    sections = [HEADER]
    for notice, packages in groups.items():
        sections.append("\n".join(packages) + "\n\n```text\n" + notice + "\n```\n")
    return "\n".join(sections)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    path = ROOT / "THIRD_PARTY_NOTICES.md"
    data = render()
    if args.check:
        if path.read_text(encoding="utf-8") != data:
            raise SystemExit("Run python tools/notices.py after updating dependencies")
    else:
        path.write_text(data, encoding="utf-8", newline="\n")
