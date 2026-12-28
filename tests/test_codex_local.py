"""Offline tests. All CLI launches are mocked, including login checks."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Barrier
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from PIL import Image
from server.providers import codex_local as codex


def events(thread: str) -> bytes:
    return (json.dumps({"type": "thread.started", "thread_id": thread}) +
            '\n{"type":"turn.completed"}\n').encode()


def picture(path: Path, color="blue"):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 12), color).save(path)
    return path


class CodexLocalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work = self.root / "任务 & test"
        self.work.mkdir()
        self.home = self.root / "codex"
        self.generated = self.home / "generated_images"
        self.thread = str(uuid4())
        self.spec = dict(model="codex-image", prompt="一片海", ratio="auto",
                         resolution="auto", duration=0, inputs=[], _workdir=str(self.work))
        self.enterContext(patch.dict(os.environ, {
            "CODEX_HOME": str(self.home), "OPENAI_API_KEY": "test-api-key",
            "CODEX_API_KEY": "test-api-key", "OTHER_PROVIDER_TOKEN": "test-api-key",
        }))
        self.executable = self.enterContext(patch.object(codex, "_executable", return_value="codex.exe"))
        self.launch = self.enterContext(patch.object(subprocess, "Popen"))
        self.proc = self.launch.return_value.__enter__.return_value
        self.proc.wait.return_value = 0

    def submit(self, files=()):
        return codex.submit("do-not-send-me", self.spec, list(files), uuid4().hex)

    def fake(self, callback):
        def launch(cmd, **kwargs):
            self.assertIs(kwargs["shell"], False)
            self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
            self.assertNotIn("test-api-key", kwargs["env"].values())
            self.assertNotIn("do-not-send-me", repr(cmd))
            kwargs["stdout"].write(callback(cmd, kwargs["cwd"], kwargs["stdin"].read()))
            return self.launch.return_value
        self.launch.side_effect = launch

    def test_offline_catalog_and_preflight(self):
        model, = codex.catalog()
        self.assertEqual(model["provider"], "codex_local")
        self.assertEqual(model["prices"], {})
        self.assertEqual(model["resolutions"], ["auto"])
        self.executable.assert_not_called()
        for key, bad in (("prompt", "   "), ("model", "cmd"), ("ratio", "&"),
                         ("resolution", "8K"), ("inputs", ["x"] * 6), ("duration", 5)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                codex.validate(dict(self.spec, **{key: bad}))
        self.spec["inputs"] = ["missing"]
        with self.assertRaises(ValueError):
            self.submit()
        self.launch.assert_not_called()

    def test_availability_is_boolean_only(self):
        self.executable.return_value = None
        self.assertIs(codex.available(), False)
        self.launch.assert_not_called()
        self.executable.return_value = "codex.exe"
        self.assertIs(codex.available(), True)
        self.assertEqual(self.launch.call_args.args[0][-2:], ["login", "status"])
        for io in ("stdin", "stdout", "stderr"):
            self.assertEqual(self.launch.call_args.kwargs[io], subprocess.DEVNULL)
        self.proc.wait.return_value = 1
        self.assertIs(codex.available(), False)
        self.launch.side_effect = PermissionError("test-secret")
        self.assertIs(codex.available(), False)

    def test_prompt_only_is_stdin_and_single_submission(self):
        self.spec["prompt"] = '画面中有 "$plugin" @secret.txt\n& command --flag | exit'

        def run(cmd, cwd, payload):
            self.assertEqual(cwd.parent, self.work)
            self.assertNotIn("--image", cmd)
            self.assertEqual(cmd[cmd.index("--sandbox") + 1], "read-only")
            self.assertIn("--ignore-user-config", cmd)
            self.assertIn("--ephemeral", cmd)
            self.assertIn("--json", cmd)
            disabled = {cmd[i+1] for i, arg in enumerate(cmd) if arg == "--disable"}
            self.assertTrue({"shell_tool", "unified_exec", "apps", "plugins", "hooks", "view_image"} <= disabled)
            self.assertNotIn("secret.txt", repr(cmd))
            self.assertNotIn(b"@secret", payload)
            self.assertNotIn(b"$plugin", payload)
            self.assertNotIn(b"do-not-send-me", payload)
            directive, content = payload.decode().splitlines()
            self.assertEqual(directive, "$imagegen")
            self.assertEqual(json.loads(content), {"description": self.spec["prompt"]})
            picture(self.generated / self.thread / "file-test.png")
            return events(self.thread)

        self.fake(run)
        receipt = self.submit()
        self.assertEqual(receipt["status"], "completed")
        self.assertEqual(codex.poll("", receipt), receipt)
        self.assertNotIn("secret", repr(receipt))
        paths = codex.download("", receipt, self.work)
        original = self.generated / self.thread / "file-test.png"
        self.assertEqual(paths[0].read_bytes(), original.read_bytes())
        original.unlink()
        self.assertEqual(paths, codex.download("", receipt, self.work))
        self.launch.assert_called_once()

    def test_ordered_references_renamed_and_removed(self):
        refs = [picture(self.root / "a & b.jpg", "red"), picture(self.root / "--flag.png")]
        self.spec.update(inputs=["a", "b"], ratio="9:16")

        def run(cmd, cwd, payload):
            names = [cmd[i+1] for i, arg in enumerate(cmd) if arg == "--image"]
            self.assertEqual(names, ["ref-1.jpg", "ref-2.png"])
            self.assertEqual([(cwd / name).read_bytes() for name in names], [p.read_bytes() for p in refs])
            self.assertEqual(json.loads(payload.splitlines()[1])["aspect_ratio"], "9:16")
            picture(self.generated / self.thread / "file-test.png")
            return events(self.thread)

        self.fake(run)
        self.assertEqual(self.submit(refs)["status"], "completed")
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertTrue(all(p.exists() for p in refs))

    def test_bad_reference_never_starts_cli(self):
        source = self.root / "not-image.png"
        source.write_bytes(b"invalid")
        self.spec.update(inputs=["invalid"])
        with self.assertRaisesRegex(ValueError, "参考图"):
            self.submit([source])
        self.launch.assert_not_called()
        self.assertEqual(list(self.work.iterdir()), [])

    def test_shared_home_two_jobs_keep_their_own_images(self):
        barrier = Barrier(2)
        threads = {color: str(uuid4()) for color in ("blue", "red")}

        def run(cmd, cwd, payload):
            color = json.loads(payload.splitlines()[1])["description"]
            barrier.wait(timeout=5)
            picture(self.generated / threads[color] / "file.png", color)
            barrier.wait(timeout=5)
            return events(threads[color])

        self.fake(run)

        def job(color):
            work = self.root / color
            work.mkdir()
            spec = dict(self.spec, prompt=color, _workdir=str(work))
            result = codex.submit("", spec, [], uuid4().hex)
            path, = codex.download("", result, work)
            return path.read_bytes()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(job, threads))
        self.assertEqual(results, [(self.generated / tid / "file.png").read_bytes() for tid in threads.values()])
        self.assertNotEqual(*results)

    def test_wrong_stale_or_ambiguous_session_has_no_fallback(self):
        picture(self.generated / self.thread / "old.png")
        for raw in (events(self.thread), events("../escape"), events(str(uuid4())) * 2,
                    b'{"type":"item.completed","text":"test-secret"}\n', b"not JSON"):
            def run(*_):
                picture(self.generated / str(uuid4()) / "unrelated.png")
                return raw
            self.fake(run)
            receipt = self.submit()
            self.assertEqual(receipt["status"], "unknown")
            self.assertNotIn("test-secret", repr(receipt))
            with self.assertRaises(ValueError):
                codex.download("", receipt, self.work)

    def test_reject_corrupt_multiple_old_and_hardlinked_png(self):
        for mode in ("corrupt", "multiple", "old", "hardlink"):
            def run(*_):
                thread = str(uuid4())
                path = picture(self.generated / thread / "file.png")
                if mode == "corrupt":
                    path.write_bytes(b"broken")
                if mode == "multiple":
                    picture(path.with_name("other.png"))
                if mode == "old":
                    os.utime(path, (100, 100))
                if mode == "hardlink":
                    path.with_name("other.bin").hardlink_to(path)
                return events(thread)
            self.fake(run)
            with self.subTest(mode=mode):
                self.assertEqual(self.submit()["status"], "unknown")

    def test_never_overwrite_or_import_changed_file(self):
        path = self.generated / self.thread / "file-test.png"

        def run(*_):
            picture(path)
            return events(self.thread)

        self.fake(run)
        receipt = self.submit()
        dest = self.work / f"codex-{self.thread}.png"
        dest.write_bytes(b"keep")
        with self.assertRaisesRegex(ValueError, "覆盖"):
            codex.download("", receipt, self.work)
        self.assertEqual(dest.read_bytes(), b"keep")
        picture(path, "red")
        with self.assertRaisesRegex(ValueError, "变化"):
            codex.download("", receipt, self.work / "new")
        with self.assertRaisesRegex(ValueError, "编号"):
            codex.download("", dict(receipt, thread="../escape"), self.work)

    def test_errors_sanitized_and_no_retry(self):
        self.fake(lambda *_: b"test-secret")
        self.proc.wait.return_value = 12
        result = self.submit()
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("test-secret", repr(result))
        self.launch.assert_called_once()
        self.launch.side_effect = OSError("test-secret")
        with self.assertRaises(ValueError) as error:
            self.submit()
        self.assertNotIn("test-secret", str(error.exception))

    def test_timeout_kills_only_owned_process_tree_and_does_not_retry(self):
        proc = MagicMock()
        self.launch.return_value.__enter__.return_value = proc
        proc.pid = 12345
        proc.poll.return_value = None
        proc.wait.side_effect = [subprocess.TimeoutExpired("test-secret", 600), 0]
        with patch.object(subprocess, "run") as kill, patch.object(os, "killpg", create=True) as killpg:
            result = self.submit()
            if os.name == "nt":
                self.assertEqual(kill.call_args.args[0][1:], ["/PID", "12345", "/T", "/F"])
            else:
                self.assertEqual(killpg.call_args.args[0], 12345)
        self.assertEqual(result["status"], "unknown")
        self.assertNotIn("test-secret", repr(result))
        proc.kill.assert_called_once()
        self.launch.assert_called_once()
        self.assertEqual(list(self.work.iterdir()), [])

    def test_timeout_prefers_immediate_windows_job_termination(self):
        stop_job = MagicMock(return_value=True)
        self.proc.wait.side_effect = [subprocess.TimeoutExpired("mock", 600), 1]
        with patch.object(codex, "_windows_job", return_value=nullcontext(stop_job)), \
                patch.object(codex, "_kill_tree") as fallback:
            result = self.submit()
        stop_job.assert_called_once()
        fallback.assert_not_called()
        self.assertEqual(result["status"], "unknown")
        self.launch.assert_called_once()
