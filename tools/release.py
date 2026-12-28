"""Audit the Git index, optionally creating a release with a freshly built web client."""
from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
SOURCE = re.compile(
    r"(?:[A-Z_]+\.md|LICENSE|Dockerfile|compose\.yaml|\.dockerignore|\.gitattributes|\.gitignore|"
    r"requirements(?:-direct)?\.txt|(?:launch|director)\.py|\.github/workflows/ci\.yml|"
    r"\.github/(?:ISSUE_TEMPLATE/[\w-]+\.yml|PULL_REQUEST_TEMPLATE\.md)|"
    r"(?:server/(?:providers/)?|tools/|tests/)[\w-]+\.py|"
    r"web/(?:index\.html|package(?:-lock)?\.json|tsconfig\.json|public/(?:brand\.svg|eclipse\.webp)|"
    r"src/[\w-]+\.(?:tsx?|css))|docs/(?:[\w-]+\.md|images/(?:board|studio|batch|director|takes)\.jpg))"
)
STATIC = re.compile(r"web/dist/(?:brand\.svg|eclipse\.webp|index\.html|assets/[\w-]+\.(?:js|css))")
SENSITIVE = re.compile(
    rb"(?i)(?:\bsk-[a-z0-9_-]{22,}|\b(?:gh[pousr]_|github_pat_)[a-z0-9_]{24,}|"
    rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?<!\w)bearer\s+[a-z0-9._+-]{28,}|"
    rb"[a-z]:[/\\]+users[/\\]+[^/\\\s]+[/\\]|https?://[^/\s:@]+:[^/\s@]+@|"
    rb"""\b(?:api[_-]?key|access[_-]?token|client_secret)\b['"]?\s*[:=]\s*['"][a-z0-9._-]{20,})"""
)


def check(name: str, data: bytes, rule: re.Pattern) -> None:
    if not rule.fullmatch(name) or len(data) > 3 * 1024**2:
        raise SystemExit(f"Unexpected path or size: {name}")
    if name.endswith((".webp", ".jpg")):
        from PIL import Image
        with Image.open(BytesIO(data)) as image:
            if image.format not in ("JPEG", "WEBP") or image.getexif() or "xmp" in image.info:
                raise SystemExit(f"Check image metadata: {name}")
            image.verify()
    else:
        data.decode("utf-8")
        if b"\0" in data or SENSITIVE.search(data):
            raise SystemExit(f"Check file for sensitive or binary content: {name}")


def staged() -> dict[str, bytes]:
    entries = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=ROOT)
    files = {}
    hashes = {}
    for entry in entries.rstrip(b"\0").split(b"\0"):
        attrs, path = entry.split(b"\t", 1)
        mode, digest, stage = attrs.split()
        name = path.decode("utf-8")
        if mode not in (b"100644", b"100755") or stage != b"0" or not SOURCE.fullmatch(name):
            raise SystemExit(f"Unapproved index entry: {name}")
        hashes[name] = digest
    raw = subprocess.check_output(["git", "cat-file", "--batch"], cwd=ROOT,
                                  input=b"\n".join(hashes.values()) + b"\n")
    stream = BytesIO(raw)
    for name, expected in hashes.items():
        digest, kind, size = stream.readline().split()
        if digest != expected or kind != b"blob":
            raise SystemExit("Invalid Git object")
        data = stream.read(int(size))
        if stream.read(1) != b"\n":
            raise SystemExit("Incomplete Git object")
        check(name, data, SOURCE)
        files[name] = data
    if not {"LICENSE", "THIRD_PARTY_NOTICES.md", "README.md", "launch.py", "web/package.json"} <= files.keys():
        raise SystemExit("Missing license, documentation or runtime")
    return files


def package(files: dict[str, bytes], output: Path) -> None:
    # Build only from a clean clone. Never walk the repository or copy a data directory.
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT):
        raise SystemExit("Use a clean checkout")
    dist = ROOT / "web/dist"
    for path in sorted(dist.rglob("*")):
        if path.is_symlink():
            raise SystemExit("Unexpected link in web/dist")
        if path.is_file():
            name = path.relative_to(ROOT).as_posix()
            data = path.read_bytes()
            check(name, data, STATIC)
            files[name] = data
    if not {"web/dist/index.html", "web/dist/eclipse.webp", "web/dist/brand.svg"} <= files.keys():
        raise SystemExit("Run npm run build in web first")
    if not any(n.startswith("web/dist/assets/") and n.endswith(".js") for n in files):
        raise SystemExit("Missing web bundle")
    version = json.loads(files["web/package.json"])["version"]
    prefix = f"JingChang-{version}"
    output.mkdir(exist_ok=True, parents=True)
    dest = output / f"{prefix}-web.zip"
    with ZipFile(dest, "x") as archive:
        for name, data in sorted(files.items()):
            info = ZipInfo(f"{prefix}/{name}", date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(dest) as archive:
        if archive.testzip() is not None or len(archive.infolist()) != len(files):
            raise SystemExit("Invalid ZIP")
    digest = sha256(dest.read_bytes()).hexdigest()
    with dest.with_suffix(".zip.sha256").open("x", encoding="ascii", newline="\n") as out:
        out.write(f"{digest}  {dest.name}\n")
    print(f"{dest.name}  SHA256 {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", type=Path, help="New release output directory outside the checkout")
    args = parser.parse_args()
    files = staged()
    print(f"Checked {len(files)} staged files")
    if args.bundle:
        package(files, args.bundle)
