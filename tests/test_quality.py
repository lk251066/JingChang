"""Local ASGI quality checks using generated video, test tones and silence."""

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
from PIL import Image

from server import app as api, auth, jobs, logbook, media, quality, store


class QualityTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(store, BASE=root, DATA=root, SOURCE=root / "projects",
                                         CACHE=root / "cache", DB=root / "test.sqlite"))
        self.enterContext(patch.multiple(quality, _BUSY=set(), _CACHE=OrderedDict()))
        for obj, method in ((httpx.HTTPTransport, "handle_request"),
                            (httpx.AsyncHTTPTransport, "handle_async_request"),
                            (auth, "key"), (auth, "env_key"), (jobs.codex_local, "available"),
                            (jobs.comfyui, "info"), (jobs.workers, "submit")):
            guard = self.enterContext(patch.object(obj, method, side_effect=AssertionError("offline")))
            self.addCleanup(guard.assert_not_called)
        self.enterContext(patch.object(api, "PORT", 8741))
        self.client = self.enterContext(TestClient(api.app, base_url="http://localhost:8741", headers={"X-Studio": "1"}))
        self.pid = store.one("select id from projects")["id"]
        self.folder = store.SOURCE / self.pid
        self.folder.mkdir(parents=True)

    def video(self, video, audio=None):
        path = self.folder / (store.uid() + ".mov")
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", video]
        if audio:
            cmd += ["-f", "lavfi", "-i", audio, "-c:a", "pcm_s16le"]
        cmd += ["-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", "-r", "24", str(path)]
        subprocess.run(cmd, check=True, cwd=self.folder, timeout=30,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return store.add_file(self.pid, path, "合成测试片", "测试")["id"]

    def post(self, aid, *, pid=None, code=200, **kwargs):
        response = self.client.post(f"/api/p/{pid or self.pid}/quality", json={"asset": aid, **kwargs})
        self.assertEqual(response.status_code, code, response.text)
        self.assertNotIn(store.DATA.name, response.text)
        return response.json()

    def assert_spans(self, result, kind, expected):
        items = [f for f in result["findings"] if f["kind"] == kind]
        self.assertEqual(len(items), len(expected), items)
        for item, (a, b) in zip(items, expected):
            self.assertAlmostEqual(item["start"], a, delta=0.002)
            self.assertAlmostEqual(item["end"], b, delta=0.002)
        self.assertEqual(result["summary"][kind]["count"], len(items))
        self.assertAlmostEqual(result["summary"][kind]["seconds"], sum(b-a for a, b in expected), delta=0.003)

    def test_four_detectors_with_real_media_and_changed_thresholds(self):
        video = ("testsrc2=size=128x96:rate=24:d=1[a];color=c=black:s=128x96:r=24:d=0.5[b];"
                 "color=c=red:s=128x96:r=24:d=1[c];testsrc2=size=128x96:rate=24:d=0.5[d];"
                 "[a][b][c][d]concat=n=4:v=1:a=0")
        audio = (r"aevalsrc=if(lt(t\,0.5)\,0.25*sin(2*PI*400*t)\,"
                 r"if(lt(t\,1.5)\,0\,if(lt(t\,2)\,1.1*sin(2*PI*400*t)\,0))):s=48000:d=3")
        aid = self.video(video, audio)
        result = self.post(aid, freeze_seconds=0.75)
        self.assertEqual((result["asset"], result["duration"], result["fps"]), (aid, 3, 24))
        self.assertTrue(result["audio"])
        self.assertFalse(result["cached"])
        self.assertFalse(result["truncated"])
        self.assertEqual(result["total"], 5)
        self.assertAlmostEqual(result["peak_dbfs"], 0, delta=0.01)
        self.assert_spans(result, "black", [(1, 1.5)])
        self.assert_spans(result, "freeze", [(1.5, 2.5)])
        self.assert_spans(result, "silence", [(0.5, 1.5), (2, 3)])
        self.assert_spans(result, "clipping", [(1.5, 2)])
        adjusted = self.post(aid, black_seconds=0.6, freeze_seconds=1.1, silence_seconds=1.1)
        self.assertFalse(adjusted["cached"])
        self.assertEqual(adjusted["total"], 1)
        self.assert_spans(adjusted, "clipping", [(1.5, 2)])
        self.assertFalse(list(store.CACHE.iterdir()))

    def test_no_audio_is_not_silent_audio_and_open_intervals_close_at_eof(self):
        aid = self.video("color=c=black:s=160x90:r=24:d=1.5")
        result = self.post(aid)
        self.assertFalse(result["audio"])
        self.assertIsNone(result["peak_dbfs"])
        self.assert_spans(result, "black", [(0, 1.5)])
        self.assert_spans(result, "freeze", [(0, 1.5)])
        self.assert_spans(result, "silence", [])
        self.assertIn("无音轨", logbook.list_events(self.pid)[0]["note"])
        short = self.video("testsrc2=size=160x90:rate=24:d=2", "anullsrc=r=48000:cl=stereo:d=1.23")
        silent = self.post(short)
        self.assertTrue(silent["audio"])
        self.assertIsNone(silent["peak_dbfs"])
        self.assert_spans(silent, "silence", [(0, 1.23)])
        self.assert_spans(silent, "clipping", [])

    def test_cache_invalidates_on_file_change_and_cannot_bypass_project_guard(self):
        aid = self.video("testsrc2=size=160x90:rate=24:d=1", "sine=f=440:r=44100:d=1")
        original = Path(store.asset(aid)["path"])
        content = original.read_bytes()
        report = self.post(aid)
        self.assertEqual(report["findings"], [])
        self.assertLess(report["peak_dbfs"], -10)
        with store.db() as db:
            db.execute("insert into projects values('other','另一个项目',1)")
        with patch.object(quality, "_scan", wraps=quality._scan) as scan:
            self.assertEqual(self.post(aid, black_seconds=0.35), dict(report, cached=True))
            self.post(aid, pid="other", code=400)
            scan.assert_not_called()
            self.assertEqual(len(logbook.list_events(self.pid)), 1)
            stat = original.stat()
            os.utime(original, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
            self.assertFalse(self.post(aid)["cached"])
            scan.assert_called_once()
        self.assertEqual(original.read_bytes(), content)
        self.assertFalse(store.all_rows("select * from docs"))
        self.assertFalse(store.all_rows("select * from jobs"))

    def test_validation_rejects_images_unknown_options_and_out_of_range_thresholds(self):
        path = self.folder / "image.png"
        Image.new("RGB", (32, 32), "gray").save(path)
        aid = store.add_file(self.pid, path, "静帧", "测试")["id"]
        self.post(aid, code=400)
        self.post("absent", code=400)
        for params in ({"black_seconds": 0.09}, {"freeze_seconds": 61}, {"silence_seconds": -1},
                       {"silence_seconds": "1"}, {"black_seconds": True}, {"extra": "ignored"}):
            with self.subTest(params=params):
                self.post(aid, code=422, **params)
        self.assertFalse(logbook.list_events(self.pid))

    def test_timeout_limits_and_duplicate_work_do_not_poison_cache(self):
        aid = self.video("color=c=white:s=128x96:r=24:d=0.5")
        info = media._probe(Path(store.asset(aid)["path"]))
        with patch.object(media, "_probe", return_value=replace(info, duration=1201)):
            self.assertIn("20 分钟", self.post(aid, code=400)["detail"])
        with patch.object(media, "_probe", return_value=info), patch.object(
                subprocess, "run", side_effect=subprocess.TimeoutExpired("private-command", 180)):
            message = self.post(aid, code=400)["detail"]
            self.assertIn("超时", message)
            self.assertNotIn("private-command", message)
        self.assertFalse(quality._BUSY)
        self.assertFalse(quality._CACHE)
        self.assertFalse(list(store.CACHE.iterdir()))
        with patch.object(quality, "_BUSY", {1, 2}):
            self.post(aid, code=429)
        entered, resume = Event(), Event()
        scan = quality._scan

        def wait_then_scan(path, options):
            entered.set()
            self.assertTrue(resume.wait(10))
            return scan(path, options)

        with patch.object(quality, "_scan", side_effect=wait_then_scan) as guarded, ThreadPoolExecutor(1) as pool:
            task = pool.submit(self.post, aid)
            try:
                self.assertTrue(entered.wait(10))
                self.post(aid, code=409)
            finally:
                resume.set()
            self.assertFalse(task.result(timeout=30)["cached"])
            guarded.assert_called_once()
        self.assertTrue(self.post(aid)["cached"])

    def test_active_right_channel_is_not_silent_and_last_peak_window_is_short(self):
        audio = r"aevalsrc=0|if(lt(t\,1.2)\,0.25*sin(2*PI*400*t)\,1.1*sin(2*PI*400*t)):s=48000:d=1.26"
        aid = self.video("testsrc2=size=160x90:rate=24:d=1.5", audio)
        report = self.post(aid)
        self.assert_spans(report, "silence", [])
        self.assert_spans(report, "clipping", [(1.2, 1.26)])

    def test_result_limit_preserves_counts_and_full_duration(self):
        meta = self.folder / "video.txt"
        with meta.open("w", encoding="ascii") as file:
            for i in range(501):
                file.write(f"frame:{2*i} pts_time:{i}\nlavfi.black_start={i}\n")
                file.write(f"frame:{2*i+1} pts_time:{i+.5}\nlavfi.black_end={i+.5}\n")
        report = quality._collect(self.folder, 501, False, quality.QualityRequest(asset="video"))
        self.assertTrue(report["truncated"])
        self.assertEqual((report["total"], len(report["findings"])), (501, 500))
        self.assertEqual(report["summary"]["black"], {"count": 501, "seconds": 250.5})
