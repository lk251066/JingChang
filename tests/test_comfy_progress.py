"""仅使用临时 SQLite、模拟 HTTP 和 WS，禁止连接真实主机或启动子进程。"""

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import uuid

import httpx

from server import jobs, logbook, store
from server.providers import _comfy_progress as progress, comfyui as provider


def event(jid, kind, **fields):
    return json.dumps({"type": kind, "data": {"prompt_id": jid, **fields}})


class Offline(unittest.TestCase):
    def setUp(self):
        for target in ("subprocess.Popen", "socket.create_connection", "httpx.HTTPTransport.handle_request"):
            guard = self.enterContext(patch(target, side_effect=AssertionError("禁止联网或启动程序")))
            self.addCleanup(guard.assert_not_called)
        self.connect = self.enterContext(patch.object(progress, "connect"))
        self.enterContext(patch.dict("os.environ", {"JINGCHANG_COMFY_URL": "http://[::1]:18188"}))
        self.ws = self.connect.return_value
        self.clock = Mock(wraps=time)
        self.clock.sleep = Mock()
        for module in (progress, jobs):
            self.enterContext(patch.object(module, "time", self.clock))


class StreamTests(Offline):
    def test_filters_foreign_invalid_binary_and_non_sampler_progress(self):
        jid = uuid.uuid4()
        stream = progress.ProgressStream("ws://invalid", str(jid), {
            "16": {"class_type": "KSampler"}, "17": {"class_type": "VAEDecode"},
            "20": {"class_type": "LoadImage"}, "4": {"class_type": "TextEncodeMOSSImageEdit"},
        }, lambda: True)
        self.ws.recv.side_effect = [
            b"preview", "bad-json", "null", '{"type":"executing","data":[]}',
            event(uuid.uuid4().hex, "execution_success"),
            event("invalid", "progress", node="16", value=1, max=8),
            event(jid.hex, "executing", node=20),
            event(jid.hex, "executing", node_id="4"),
            event(jid.hex, "progress", node=17, value=7, max=8),
            event(jid.hex, "progress", node=16, value=True, max=8),
            event(jid.hex, "progress", node=16, value=1, max=0),
            event(jid.hex, "progress", node=16, value=9, max=8),
            event(jid.hex, "progress", node=16, value=1, max=4),
            event(jid.hex, "executing", node=None),
            event(jid.hex, "execution_error", exception_message="private exception"),
        ]
        self.assertEqual(list(stream.updates(6)), [
            (12, "读取参考图"), (17, "编码提示词和参考图"), (37, "采样 1/4")])
        self.ws.close.assert_called_once()
        self.assertIsNone(self.connect.call_args.kwargs["proxy"])

    def test_disconnect_cools_down_then_reconnects_without_submitting(self):
        jid = uuid.uuid4().hex
        self.clock.monotonic.return_value = 0
        stream = progress.ProgressStream("ws://invalid", jid, {"1": {"class_type": "DWD Decode"}}, lambda: True)
        self.ws.recv.side_effect = [
            ConnectionError(), event(jid, "executing", node="1"), event(jid, "execution_interrupted")]
        self.assertEqual(list(stream.updates(6)), [])
        self.assertEqual(list(stream.updates(6)), [])
        self.connect.assert_called_once()
        self.clock.sleep.assert_called_once_with(6)
        self.clock.monotonic.return_value = 31
        self.assertEqual(list(stream.updates(6)), [(86, "解码画面")])
        self.assertEqual(self.connect.call_count, 2)
        self.assertEqual(self.ws.close.call_count, 2)
        self.ws.send.assert_not_called()


class QueueTests(Offline):
    def setUp(self):
        super().setUp()
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(store, DATA=root, DB=root / "test.sqlite",
                                         SOURCE=root / "absent", CACHE=root / "cache"))
        store.init()
        logbook.init()
        self.pid = store.all_rows("select id from projects")[0]["id"]
        self.enterContext(patch.object(jobs.auth, "key", return_value=""))
        self.enterContext(patch.object(jobs, "workers"))
        self.enterContext(patch.object(provider, "_link"))
        self.enterContext(patch.object(provider, "_alive", return_value=True))
        self.enterContext(patch.object(provider, "quote", return_value=0.0))
        self.enterContext(patch.object(provider, "_client", side_effect=lambda: httpx.Client(
            base_url="http://mock.invalid", trust_env=False, transport=httpx.MockTransport(self.http))))
        self.enterContext(patch.object(store, "add_file", side_effect=self.add_file))
        self.spec = dict(model="h3-preview", ratio="16:9", resolution="480p", duration=5,
                         prompt="水面浮起一片落叶", inputs=[])
        self.posts = []
        self.history = ["done"]
        self.snapshots = []
        self.submit_code = 200
        self.download_failed = False
        self.jid = self.enqueue()

    def enqueue(self):
        jid = jobs.preview(self.pid, self.spec)["id"]
        jobs.confirm(jid)
        return jid

    def status(self):
        return jobs.public_job(jobs._get(self.jid))

    def add_file(self, _project, path, *args, aid):
        self.assertTrue(path.is_relative_to(store.DATA) and path.is_file())
        self.snapshots.append(self.status())
        return {"id": aid}

    def http(self, request):
        path = request.url.path
        rid = str(uuid.UUID(self.jid))
        if request.method == "POST" and path == "/prompt":
            self.posts.append(json.loads(request.content))
            self.assertEqual(self.posts[-1]["prompt_id"], rid)
            self.assertEqual(self.connect.call_count, len(self.posts))
            if self.submit_code is None:
                raise httpx.ReadTimeout("missing response")
            return httpx.Response(self.submit_code, json={"prompt_id": rid})
        self.assertEqual(request.method, "GET")
        if path == "/history/" + rid:
            self.snapshots.append(self.status())
            self.phase = self.history.pop(0)
            if self.phase == "down":
                raise httpx.ConnectError("offline")
            if self.phase == "failed":
                return httpx.Response(200, json={rid: {"status": {"status_str": "error"}}})
            if self.phase != "done":
                return httpx.Response(200, json={})
            output = dict(filename=self.jid + "_00001_.mp4", subfolder="jingchang", type="output")
            return httpx.Response(200, json={rid: {"status": {"completed": True},
                                                   "outputs": {"92": {"images": [output]}}}})
        if path == "/queue":
            return httpx.Response(200, json={"queue_running": [[1, rid]] if self.phase == "running" else [],
                                             "queue_pending": [[2, rid]] if self.phase == "queued" else []})
        self.assertEqual(path, "/view")
        self.snapshots.append(self.status())
        return httpx.Response(503 if self.download_failed else 200, content=b"synthetic")

    def test_live_sampling_history_and_delivery(self):
        rid = str(uuid.UUID(self.jid))
        self.history = ["running", "done"]
        self.ws.recv.side_effect = [
            event(rid, "execution_start"), event(rid, "executing", node="127"),
            event(rid, "executing", node="131"), event(rid, "executing", node="125"),
            event(rid, "progress", node="125", value=7, max=8), TimeoutError(),
            event(rid, "progress", node="125", value=2, max=8),
            event(rid, "progress", node="125", value=7, max=8),
            event(rid, "progress", node="125", value=8, max=8),
            event(rid, "executing", node="121"), event(rid, "executing", node="122"),
            event(rid, "executing", node="130"), event(rid, "executing", node="92"),
            event(rid, "execution_success"),
        ]
        jobs.work(self.jid)
        done = self.status()
        self.assertEqual((done["status"], done["progress"]), ("completed", 100))
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.connect.call_args.args[0],
                         "ws://[::1]:18188/ws?clientId=" + self.posts[0]["client_id"])
        self.assertNotEqual(self.posts[0]["client_id"], "jingchang")
        self.ws.close.assert_called_once()
        self.assertEqual([j["progress"] for j in self.snapshots], [74, 95, 96, 99])
        steps = done["milestones"]
        for key in ("progress", "at"):
            self.assertEqual([x[key] for x in steps], sorted(x[key] for x in steps))
        self.assertTrue(all(set(m) == {"at", "progress", "message"} for m in steps))
        self.assertTrue(all(m["at"] >= done["created"] for m in steps))
        self.assertEqual([m["message"] for m in steps if "采样 " in m["message"]],
                         ["ComfyUI · 采样 7/8", "ComfyUI · 采样 8/8"])
        for label in ("解码画面", "解码音频", "合成音画", "封装视频", "收片", "已存入素材库"):
            self.assertTrue(any(label in m["message"] for m in steps))
        encoded = json.dumps(done)
        for private in ("_prepared", "_milestones", "receipt", "client_id", "prompt_id", "_00001_.mp4"):
            self.assertNotIn(private, encoded)

    def test_unique_client_per_submission_and_http_fallback(self):
        self.connect.side_effect = OSError("no ws")
        for _ in range(2):
            self.history = ["queued", "running", "race", "done"]
            jobs.work(self.jid)
            done = self.status()
            self.assertEqual(done["status"], "completed")
            self.assertFalse(any("采样" in m["message"] for m in done["milestones"]))
            self.assertTrue(any("轮询中" in m["message"] for m in done["milestones"]))
            self.assertEqual([j["progress"] for j in self.snapshots[:4]], [6, 6, 9, 9])
            if len(self.posts) == 1:
                self.jid = self.enqueue()
                self.snapshots.clear()
        self.assertEqual(len({p["client_id"] for p in self.posts}), 2)

    def test_legacy_receipt_never_opens_shared_socket_or_posts(self):
        with store.db() as db:
            db.execute("update jobs set progress=5,status='unknown',receipt=? where id=?",
                       (store.js(dict(id=str(uuid.UUID(self.jid)), status="running")), self.jid))
        self.history = ["running", "done"]
        jobs.recover(self.jid)
        jobs.work(self.jid, True)
        self.assertEqual(self.status()["status"], "completed")
        self.assertEqual([j["progress"] for j in self.snapshots[:2]], [5, 9])
        self.assertFalse(self.posts)
        self.connect.assert_not_called()

    def test_lost_poll_and_download_recovery_keeps_progress(self):
        self.history = ["down"] * 6
        self.ws.recv.side_effect = [event(self.jid, "progress", node="125", value=7, max=8), ConnectionError()]
        jobs.work(self.jid)
        lost = self.status()
        self.assertEqual((lost["status"], lost["progress"]), ("unknown", 74))
        self.ws.close.assert_called_once()
        self.history = ["done"]
        self.download_failed = True
        self.ws.recv.side_effect = [event(self.jid, "execution_success")]
        jobs.recover(self.jid)
        jobs.work(self.jid, True)
        self.assertEqual(self.status()["progress"], 96)
        self.download_failed = False
        jobs.recover(self.jid)
        jobs.work(self.jid, True)
        done = self.status()
        self.assertEqual(done["progress"], 100)
        self.assertEqual(done["milestones"][:len(lost["milestones"])], lost["milestones"])
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.connect.call_count, 2)

    def test_rejected_submit_closes_listener(self):
        self.submit_code = 422
        jobs.work(self.jid)
        self.assertEqual(self.status()["status"], "failed")
        self.ws.close.assert_called_once()
        self.ws.recv.assert_not_called()
        self.assertEqual(len(self.posts), 1)

    def test_lost_submit_response_only_queries_original_prompt_on_recovery(self):
        self.submit_code = None
        jobs.work(self.jid)
        self.assertEqual(self.status()["status"], "unknown")
        self.ws.close.assert_called_once()
        jobs.recover(self.jid)
        jobs.work(self.jid, True)
        self.assertEqual(self.status()["status"], "completed")
        self.assertEqual(len(self.posts), 1)
        self.connect.assert_called_once()

    def test_pause_during_websocket_setup_aborts_submission(self):
        def pause(*args, **kwargs):
            with store.db() as db:
                db.execute("insert into prefs values(?,?)", ("pause:" + self.pid, "1"))
            return self.ws
        self.connect.side_effect = pause
        jobs.work(self.jid)
        self.assertEqual(self.status()["status"], "failed")
        self.ws.close.assert_called_once()
        self.assertFalse(self.posts)

    def test_remote_failure_retains_last_stage_and_sanitizes_error(self):
        self.history = ["failed"]
        self.ws.recv.side_effect = [event(self.jid, "progress", node=125, value=3, max=8),
                                    event(self.jid, "execution_error", exception_message="private traceback")]
        jobs.work(self.jid)
        failed = self.status()
        self.assertEqual((failed["status"], failed["progress"]), ("failed", 44))
        self.assertNotIn("private traceback", json.dumps(failed))
        self.ws.close.assert_called_once()
