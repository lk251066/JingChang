"""从 ASGI 入口验收项目与生成队列。只使用隔离的 SQLite、合成素材和模拟供应商。"""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tempfile
from threading import Barrier
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from server import app as api, auth, jobs, store
from server.providers import mxb_video


BASE = "http://localhost:8741"
KEY = "sk-unit-test-token"
SIGNED = "https://media.invalid/private-signature"
TASK = "task_private_101"


class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 只生成一次本地测试样片，下载、入库、缩略图和截帧走正式媒体处理路径。
        root = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        clip = root / "test.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=duration=1:size=320x180:rate=24", "-c:v", "libx264", str(clip)],
                       check=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        cls.video = clip.read_bytes()
        buf = BytesIO()
        Image.new("RGB", (320, 180), "teal").save(buf, format="PNG")
        cls.image = buf.getvalue()

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        data = self.root / "sandbox"
        self.enterContext(patch.multiple(store, BASE=self.root, DATA=data, DB=data / "workflow.sqlite",
                                         SOURCE=self.root / "synthetic" / "none", CACHE=data / "cache"))
        self.enterContext(patch.object(api, "PORT", 8741))
        self.enterContext(patch.object(auth, "key", return_value=KEY))
        self.enterContext(patch.object(auth, "env_key", return_value=""))
        self.save_key = self.enterContext(patch.object(auth, "save"))
        self.enterContext(patch.object(jobs.codex_local, "available", return_value=False))
        # TestClient 通过 ASGI 传输，不使用 HTTPTransport。若意外进入真实 HTTP 路径，立即失败。
        self.network = self.enterContext(patch.object(httpx.HTTPTransport, "handle_request",
                                                      side_effect=AssertionError("禁止外部 HTTP 请求")))
        self.addCleanup(self.network.assert_not_called)
        self.provider = SimpleNamespace(
            catalog=mxb_video.catalog, validate=mxb_video.validate,
            quote=Mock(return_value=2.80),
            prepare=Mock(return_value={"media": [{"role": "first_frame", "url": SIGNED}]}),
            submit=Mock(return_value={"task_id": TASK, "status": "queued"}),
            poll=Mock(return_value={"task_id": TASK, "status": "completed", "progress": 100}),
            recover=Mock(return_value={"task_id": TASK, "status": "completed"}),
            download=Mock(side_effect=self.write_video),
        )
        self.enterContext(patch.object(jobs, "providers", {"mxb_video": self.provider}))
        # 保留实际 jobs.work 逻辑，只控制何时从本地队列取出任务以及轮询时钟。
        self.pending = []
        self.enterContext(patch.object(jobs, "workers", SimpleNamespace(submit=lambda *a: self.pending.append(a))))
        self.clock = Mock(wraps=time)
        self.clock.sleep = Mock()
        self.enterContext(patch.object(jobs, "time", self.clock))
        self.client = self.enterContext(TestClient(api.app, base_url=BASE, headers={"X-Studio": "1"}))
        self.pid = self.post("/api/projects", {"name": "验收项目"})["id"]
        self.project = "/api/p/" + self.pid
        response = self.client.post(self.project + "/upload", files={"file": ("首帧.png", self.image, "image/png")})
        self.assertEqual(response.status_code, 200, response.text)
        self.frame = response.json()
        self.spec = dict(model="kling-v4.5-preview-line-b1080", prompt="薄雾掠过青山。", inputs=[self.frame["id"]],
                         ratio="16:9", resolution="1080p", duration=45)

    def write_video(self, key, receipt, folder):
        self.assertEqual(key, KEY)
        self.assertEqual(receipt["task_id"], TASK)
        self.assertTrue(folder.resolve().is_relative_to(self.root))
        file = folder / "result.mp4"
        file.write_bytes(self.video)
        return [file]

    def post(self, path, body=None, status=200, **kwargs):
        response = self.client.post(path, json=body, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def get(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def preview(self):
        item = self.post(self.project + "/preview", self.spec)
        self.assertEqual(item["price"], 2.80)
        self.assertGreater(item["expires"], time.time())
        return "/api/jobs/" + item["id"]

    def confirm(self, job, status=200):
        return self.post(job + "/confirm", {"approved": True}, status)

    def run_job(self, job):
        self.assertEqual(len(self.pending), 1)
        worker, *args = self.pending.pop()
        worker(*args)
        return self.get(job)

    def assert_private(self, body):
        raw = json.dumps(body, ensure_ascii=False)
        for token in (KEY, TASK, SIGNED, "private-signature", self.root.name, "_prepared", "_workdir", "_hashes",
                      '"receipt"', '"path"', '"api_key"', '"authorization"'):
            self.assertFalse(token in raw, "接口暴露了私有字段、临时地址或本机原路径")

    def test_preflight_manual_approval_and_delivery(self):
        self.post(self.project + "/preview", dict(self.spec, inputs=[]), 400)
        self.post(self.project + "/preview", dict(self.spec, _prepared={}), 422)
        self.provider.quote.assert_not_called()
        job = self.preview()
        self.assertEqual(self.get(job)["status"], "preview")
        self.assertEqual(self.get(self.project)["jobs"], [])
        self.post(job + "/confirm", {}, 422)
        for value in (False, 1, "true", None):
            self.post(job + "/confirm", {"approved": value}, 422)
        self.assertFalse(self.pending)
        self.provider.prepare.assert_not_called()
        self.provider.submit.assert_not_called()
        self.assertEqual(self.confirm(job)["status"], "queued")
        self.confirm(job)
        completed = self.run_job(job)
        self.assertEqual((completed["status"], completed["progress"]), ("completed", 100))
        self.assertEqual(self.confirm(job)["status"], "completed")
        self.assertFalse(self.pending)
        self.assertEqual(self.provider.quote.call_count, 2)
        self.provider.submit.assert_called_once()
        key, spec, files, rid = self.provider.submit.call_args.args
        self.assertEqual((key, spec["_prepared"], rid), (KEY, self.provider.prepare.return_value, completed["id"]))
        self.assertEqual([file.read_bytes() for file in files], [self.image])
        self.provider.poll.assert_called_once()
        self.provider.download.assert_called_once()
        self.provider.recover.assert_not_called()
        state = self.get(self.project)
        self.assertEqual(state["jobs"], [completed])
        asset, = [a for a in state["assets"] if a["id"] in completed["results"]]
        self.assertEqual((asset["kind"], asset["width"], asset["height"]), ("video", 320, 180))
        self.assertEqual(self.client.get(asset["url"]).content, self.video)
        self.assertEqual(self.client.get(asset["thumb"]).headers["Content-Type"], "image/jpeg")
        events = [e for e in state["events"] if e["job"] == rid]
        self.assertEqual(events[0]["outputs"], [asset["id"]])
        self.assertEqual(events[0]["inputs"], self.spec["inputs"])
        self.assertTrue(all(e["text"] == self.spec["prompt"] for e in events))
        self.assertEqual(events[-1]["status"], "待确认")
        self.assert_private(state)
        self.assert_private(completed)

    def test_duplicate_preview_cannot_submit_while_first_is_prepared(self):
        first, second = self.preview(), self.preview()
        self.confirm(first)
        self.confirm(second, 400)
        snapshots = []

        def on_submit(*_):
            snapshots.append(self.get(first))
            snapshots.append(self.client.post(second + "/confirm", json={"approved": True}).status_code)
            return {"task_id": TASK, "status": "completed"}

        self.provider.submit.side_effect = on_submit
        result = self.run_job(first)
        self.assertEqual(snapshots[0]["status"], "submitting")
        self.assert_private(snapshots[0])
        self.assertEqual(snapshots[1], 400)
        self.assertEqual(result["status"], "completed")
        self.assertFalse(self.pending)
        self.provider.submit.assert_called_once()

    def test_concurrent_confirm_enqueues_the_same_order_only_once(self):
        job = self.preview()
        ready = Barrier(2, timeout=10)

        def confirm():
            ready.wait()
            return self.confirm(job)

        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = [pool.submit(confirm) for _ in range(2)]
            self.assertEqual([c.result()["status"] for c in calls], ["queued", "queued"])
        self.assertEqual(self.run_job(job)["status"], "completed")
        self.provider.submit.assert_called_once()

    def test_quote_expiry_and_changed_price_stop_before_upload(self):
        old = self.preview()
        with store.db() as c:
            c.execute("update jobs set created=created-301 where id=?", (old.split("/")[-1],))
        self.confirm(old, 400)
        job = self.preview()
        self.confirm(job)
        self.provider.quote.return_value = 2.90
        failed = self.run_job(job)
        self.assertEqual(failed["status"], "failed")
        self.assertIn("报价", failed["message"])
        self.provider.prepare.assert_not_called()
        self.provider.submit.assert_not_called()

    def test_replaced_original_needs_new_confirmation(self):
        job = self.preview()
        self.confirm(job)
        file = Path(store.asset(self.frame["id"], self.pid)["path"])
        self.assertTrue(file.is_relative_to(self.root))
        Image.new("RGB", (320, 180), "orange").save(file)
        failed = self.run_job(job)
        self.assertEqual(failed["status"], "failed")
        self.assertIn("变更", failed["message"])
        self.provider.prepare.assert_not_called()
        self.provider.submit.assert_not_called()

    def test_pausing_before_confirm_or_in_queue_blocks_generation(self):
        job = self.preview()
        self.post(self.project + "/pause", {"paused": True})
        self.assertTrue(self.get(self.project)["paused"])
        self.confirm(job, 400)
        self.assertFalse(self.pending)
        self.post(self.project + "/pause", {"paused": False})
        self.confirm(job)
        self.post(self.project + "/pause", {"paused": True})
        self.assertEqual(self.run_job(job)["status"], "failed")
        self.provider.prepare.assert_not_called()
        self.provider.submit.assert_not_called()

    def test_pause_while_preparing_blocks_paid_submit(self):
        job = self.preview()
        self.confirm(job)

        def pause(*_):
            self.post(self.project + "/pause", {"paused": True})
            return {"upload": SIGNED}

        self.provider.prepare.side_effect = pause
        self.assertEqual(self.run_job(job)["status"], "failed")
        self.provider.submit.assert_not_called()
        self.assert_private(self.get(self.project))

    def test_submit_timeout_recovers_by_request_id_even_when_paused(self):
        self.provider.submit.side_effect = TimeoutError("lost response")
        job = self.preview()
        self.confirm(job)
        unknown = self.run_job(job)
        self.assertEqual(unknown["status"], "unknown")
        self.assertTrue(unknown["recoverable"])
        self.confirm(job)
        self.assertFalse(self.pending)
        self.post(self.project + "/pause", {"paused": True})
        self.post(job + "/recover")
        self.post(job + "/recover", status=400)
        self.assertEqual(self.run_job(job)["status"], "completed")
        self.provider.recover.assert_called_once()
        self.assertEqual(self.provider.recover.call_args.args[-1], unknown["id"])
        self.provider.submit.assert_called_once()
        self.provider.prepare.assert_called_once()
        self.provider.download.assert_called_once()

    def test_poll_deadline_preserves_receipt_without_resubmitting(self):
        job = self.preview()
        self.confirm(job)
        self.provider.poll.return_value = {"task_id": TASK, "status": "running", "progress": 32}
        self.clock.monotonic.side_effect = [0, 1, 10801]
        unknown = self.run_job(job)
        self.assertEqual((unknown["status"], unknown["progress"]), ("unknown", 32))
        self.assertTrue(unknown["recoverable"])
        self.provider.download.assert_not_called()
        self.clock.monotonic.side_effect = None
        self.provider.poll.return_value = {"task_id": TASK, "status": "completed"}
        self.post(job + "/recover")
        self.assertEqual(self.run_job(job)["status"], "completed")
        self.assertEqual(self.provider.poll.call_args.args[1]["task_id"], TASK)
        self.provider.recover.assert_not_called()
        self.provider.submit.assert_called_once()

    def test_repeated_poll_errors_back_off_and_keep_the_existing_task(self):
        job = self.preview()
        self.confirm(job)
        self.provider.submit.return_value = {"status": "queued", "task_id": TASK, "retry_after": 21}
        self.provider.poll.side_effect = TimeoutError("temporary failure")
        unknown = self.run_job(job)
        self.assertEqual(unknown["status"], "unknown")
        waits = [c.args[0] for c in self.clock.sleep.call_args_list]
        self.assertGreater(len(waits), 1)
        self.assertGreaterEqual(min(waits), 21)
        self.assertGreater(waits[-1], waits[0])
        self.provider.poll.side_effect = None
        self.post(job + "/recover")
        self.assertEqual(self.run_job(job)["status"], "completed")
        self.assertTrue(all(call.args[1]["task_id"] == TASK for call in self.provider.poll.call_args_list))
        self.provider.recover.assert_not_called()
        self.provider.submit.assert_called_once()

    def test_download_retry_uses_completed_receipt_only(self):
        self.provider.download.side_effect = ValueError(f"下载中断 {SIGNED} Bearer {KEY}")
        job = self.preview()
        self.confirm(job)
        unknown = self.run_job(job)
        self.assertEqual(unknown["status"], "unknown")
        self.assertTrue(unknown["recoverable"])
        self.assert_private(unknown)
        self.assert_private(self.get(self.project))
        self.provider.download.side_effect = self.write_video
        self.post(job + "/recover")
        self.assertEqual(self.run_job(job)["status"], "completed")
        self.assertEqual(self.provider.download.call_count, 2)
        self.provider.submit.assert_called_once()
        self.provider.poll.assert_called_once()
        self.provider.recover.assert_not_called()

    def test_restart_separates_unsent_and_unconfirmed_jobs(self):
        unsent = self.preview()
        self.confirm(unsent)
        self.pending.clear()
        self.spec["prompt"] = "另一条任务"
        sent = self.preview()
        self.confirm(sent)
        self.pending.clear()
        with store.db() as db:
            db.execute("update jobs set status='submitting' where id=?", (sent.split("/")[-1],))
        jobs.startup()
        self.assertEqual(self.get(unsent)["status"], "failed")
        self.assertEqual(self.get(sent)["status"], "unknown")
        self.assertFalse(self.pending)
        self.post(sent + "/recover")
        self.assertEqual(self.run_job(sent)["status"], "completed")
        self.provider.submit.assert_not_called()
        self.provider.recover.assert_called_once()

    def test_api_gate_connection_and_private_fields(self):
        for headers in ({"X-Studio": ""}, {"Origin": "https://example.invalid"}, {"Sec-Fetch-Site": "cross-site"}):
            self.assertEqual(self.client.get("/api/init", headers=headers).status_code, 403)
        response = self.post("/api/auth", {"service": "mxb", "value": KEY})
        self.save_key.assert_called_once_with("mxb", KEY)
        self.assertTrue(response["mxb"]["ready"])
        self.assert_private(response)
        self.assert_private(self.get("/api/init"))
        self.assert_private(self.frame)
        self.assert_private(self.get(self.project))
        self.assertEqual(self.client.get(self.frame["url"]).content, self.image)

    def test_provider_errors_hide_local_paths_and_private_values(self):
        file = store.asset(self.frame["id"], self.pid)["path"]
        self.provider.prepare.side_effect = ValueError(f"素材错误 {file} {SIGNED} Bearer {KEY}")
        job = self.preview()
        self.confirm(job)
        failed = self.run_job(job)
        self.assertEqual(failed["status"], "failed")
        self.assert_private(failed)
        self.assert_private(self.get(self.project))
        for path in (rf"D:\test path\{self.root.name}\first.png", f"/tmp/test path/{self.root.name}/first.png"):
            self.provider.quote.side_effect = ValueError(f"检查失败 {path}，请重试")
            self.assert_private(self.post(self.project + "/preview", self.spec, 400))

    def test_review_frame_reuse_and_project_isolation(self):
        job = self.preview()
        self.confirm(job)
        asset, = self.run_job(job)["results"]
        frame = self.post(self.project + "/capture", {"asset": asset, "time": 0.5, "role": "last"})
        self.assertEqual((frame["kind"], frame["category"]), ("image", "尾帧"))
        self.post(self.project + "/preview", dict(self.spec, inputs=[self.frame["id"], frame["id"]]))
        other = self.post("/api/projects", {"name": "另一项目"})["id"]
        self.post(f"/api/p/{other}/preview", self.spec, 400)
        self.post(f"/api/p/{other}/capture", {"asset": asset, "time": 0}, 400)
        self.assertEqual(self.get(f"/api/p/{other}")["assets"], [])
        self.provider.submit.assert_called_once()

    def test_director_prompt_board_revision_and_manual_edits(self):
        before = self.get("/api/health")["version"]
        codex = {"X-Operator": "codex"}
        prompt = self.post(self.project + "/prompts", {"title": "试镜", "text": self.spec["prompt"]}, headers=codex)
        path = self.project + "/doc/board"
        card = dict(id="shot1", kind="shot", title="薄雾", text=prompt["text"], seconds=5, position={"x": 0, "y": 0})
        board = {"graph": {"cards": [card], "links": []}}
        self.assertEqual(self.post(path, {"value": board, "rev": 0}, headers=codex)["rev"], 1)
        card["text"] = "雾散日出"
        self.assertEqual(self.post(path, {"value": board, "rev": 1})["rev"], 2)
        stale = {"graph": {"cards": [], "links": []}}
        self.post(path, {"value": stale, "rev": 1}, 409)
        self.assertEqual(self.get(path), {"value": board, "rev": 2})
        state = self.get(self.project)
        self.assertGreater(state["version"], before)
        events = [e for e in state["events"] if e["stage"] == "分镜"]
        self.assertEqual([e["actor"] for e in events], ["手动", "Codex"])
        self.assertIn(prompt["text"], events[1]["text"])
        self.assertIn(card["text"], events[0]["text"])
        self.assert_private(state)
