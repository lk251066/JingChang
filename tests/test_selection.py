"""Exercise the public take-selection routes with generated media and an isolated store."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from server import app as api, auth, jobs, logbook, media, selection, store, vision


class SelectionTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(store, BASE=root, DATA=root, SOURCE=root / "projects",
                                         CACHE=root / "cache", DB=root / "isolated.sqlite"))
        self.enterContext(patch.object(api, "PORT", 8741))
        self.enterContext(patch.object(vision, "_CACHE", OrderedDict()))
        self.enterContext(patch.dict(os.environ, {vision.MODEL_ENV: ""}))
        for obj, method in ((httpx.HTTPTransport, "handle_request"),
                            (httpx.AsyncHTTPTransport, "handle_async_request"),
                            (auth, "key"), (auth, "env_key"), (jobs.codex_local, "available"),
                            (jobs.comfyui, "info"), (jobs.workers, "submit")):
            guard = self.enterContext(patch.object(obj, method, side_effect=AssertionError("offline")))
            self.addCleanup(guard.assert_not_called)
        self.client = self.enterContext(TestClient(api.app, base_url="http://localhost:8741",
                                                  headers={"X-Studio": "1", "X-Operator": "codex"}))
        self.pid = store.one("select id from projects")["id"]
        self.base = f"/api/p/{self.pid}/selections"
        self.cut = f"/api/p/{self.pid}/doc/cut"
        self.folder = store.SOURCE / self.pid
        self.folder.mkdir(parents=True)

    def video(self, source="testsrc2=size=160x96:rate=24:d=2"):
        path = self.folder / (store.uid() + ".mp4")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", source,
                        "-c:v", "libx264", "-crf", "0", "-threads", "2", "-pix_fmt", "yuv420p", str(path)],
                       check=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return store.add_file(self.pid, path, "离线测试", "片段")["id"]

    def image(self, color="navy"):
        path = self.folder / (store.uid() + ".png")
        img = Image.new("RGB", (160, 96), color)
        draw = ImageDraw.Draw(img)
        for x in range(5, 140, 18):
            draw.rectangle((x, x // 3, x + 10, 70), fill="orange")
        img.save(path)
        return store.add_file(self.pid, path, "离线参考", "图片")["id"]

    def batch(self, shots, status="completed"):
        bid = store.uid()
        with store.db() as db:
            items = []
            for number, shot, results in shots:
                job = store.uid()
                db.execute("""insert into jobs(id,project,status,message,results,progress)
                              values(?,?,?,'',?,100)""", (job, self.pid, status, store.js(results)))
                items.append(dict(job=job, shot=shot, title="批次" + shot, number=number,
                                  duration=1, prompt="不应进入选片报告", results=[]))
            snapshot = dict(id=bid, status="confirmed", items=items)
            db.execute("insert into batches values(?,?,1,2,?,'[]')", (bid, self.pid, store.js(snapshot)))
        return bid

    def post(self, body, url="", status=200):
        response = self.client.post(self.base + url, json=body)
        self.assertEqual(response.status_code, status, response.text)
        self.assertNotIn(store.DATA.name, response.text)
        self.assertNotIn("不应进入选片报告", response.text)
        return response.json()

    def test_real_detection_motion_still_and_duration_ignore_stale_catalog(self):
        motion = self.video()
        still = self.video("testsrc2=size=160x96:rate=24:d=2,trim=end_frame=1,tpad=stop=47:stop_mode=clone")
        black = self.video("color=c=black:s=160x96:r=24:d=2")
        with store.db() as db:
            db.execute("update assets set duration=1000")
        groups = [dict(shot=intent, assets=[black, motion, still], seconds=1.5, intent=intent)
                  for intent in ("motion", "still")]
        report = self.post(dict(groups=groups, engine="baseline"))
        moving, frozen = report["groups"]
        self.assertEqual(report["choices"], {"motion": motion, "still": still})
        self.assertEqual([moving["recommended"], frozen["recommended"]], [motion, still])
        self.assertEqual(report["actor"], "Codex")
        for group in (moving, frozen):
            first, _, last = group["candidates"]
            self.assertEqual(last["asset"], black)
            self.assertAlmostEqual(last["signals"]["black_seconds"], 2, delta=.05)
            self.assertFalse(last["signals"]["audio"])
            self.assertTrue(last["warnings"])
            self.assertEqual(first["duration"], 2)
            self.assertEqual(first["metrics"]["duration"], 75)
            self.assertIsNone(first["metrics"]["similarity"])
            self.assertGreater(first["metrics"]["exposure"], last["metrics"]["exposure"])
            self.assertGreater(first["metrics"]["sharpness"], last["metrics"]["sharpness"])
            self.assertTrue(first["reasons"])
        self.assertGreater(moving["candidates"][0]["metrics"]["motion"], frozen["candidates"][0]["metrics"]["motion"])
        self.assertAlmostEqual(frozen["candidates"][0]["signals"]["freeze_seconds"], 2, delta=.05)
        self.assertEqual(self.client.get(self.cut).json(), {"value": None, "rev": 0})
        self.assertEqual(self.client.get(self.base).json(), {"selections": [report]})
        self.assertEqual(len(logbook.list_events(self.pid)), 1)

    def test_reference_and_human_review_persist_without_replacing_recommendation(self):
        reference, same, other = self.image(), self.image(), self.image("skyblue")
        body = dict(groups=[dict(shot="一", reference=reference, assets=[other, same]),
                            dict(shot="二", assets=[same])], engine="baseline")
        report = self.post(body)
        path = "/" + report["id"]
        self.assertEqual(report["groups"][0]["recommended"], same)
        self.assertEqual(report["groups"][0]["candidates"][0]["metrics"]["similarity"], 100)
        self.assertEqual(report["groups"][0]["candidates"][0]["signals"]["minimum_similarity"], 100)
        self.assertEqual(report["groups"][1]["confidence"], "low")
        self.post(dict(rev=1, choices={"二": other}), path + "/choices", 400)
        self.post(dict(rev=1, choices={"不存在": other}), path + "/choices", 400)
        saved = self.post(dict(rev=1, choices={"一": other}), path + "/choices")
        self.assertEqual(saved["rev"], 2)
        self.assertEqual(saved["choices"], {"一": other, "二": same})
        self.assertEqual(saved["groups"][0]["recommended"], same)
        self.post(dict(rev=1, choices={"一": same}), path + "/choices", 409)
        self.post(dict(rev=0), path + "/append", 400)
        selection.init()
        self.assertEqual(self.client.get(self.base + path).json(), saved)
        self.assertEqual(self.client.get(self.cut).json()["rev"], 0)
        self.assertEqual(len(logbook.list_events(self.pid)), 2)

    def test_batch_merge_manual_order_optimistic_append_and_replay(self):
        a, b, photo = self.video(), self.video("color=c=black:s=160x96:r=24:d=2"), self.image()
        left = self.batch([(2, "B", [b]), (1, "A", [a])])
        right = self.batch([(2, "B", [a, b])])
        groups = [dict(shot="C", assets=[photo]), dict(shot="B", assets=[b], seconds=3, title="自选")]
        report = self.post(dict(batches=[left, right], groups=groups, engine="baseline"))
        path = "/" + report["id"]
        self.assertEqual([g["shot"] for g in report["groups"]], ["C", "B", "A"])
        self.assertEqual(report["groups"][1]["title"], "自选")
        self.assertEqual(report["groups"][1]["recommended"], a)
        self.assertEqual(len(report["groups"][1]["candidates"]), 2)
        original = dict(asset=a, start=.25, end=.75)
        self.assertEqual(self.client.post(self.cut, json=dict(rev=0, value=[original])).json(), {"rev": 1})
        self.post(dict(rev=report["cut_rev"]), path + "/append", 409)
        self.post(dict(rev=1, choices={"B": b}), path + "/choices")
        self.post(dict(rev=1, selection_rev=1), path + "/append", 409)
        self.post(dict(rev=1, choices={"B": a}), path + "/append", 409)
        self.assertEqual(self.client.get(self.cut).json()["value"], [original])

        def apply(_):
            return self.post(dict(rev=1, selection_rev=2), path + "/append")

        with ThreadPoolExecutor(max_workers=2) as pool:
            receipts = list(pool.map(apply, (1, 2)))
        self.assertEqual(sorted(r["replayed"] for r in receipts), [False, True])
        receipt = dict(rev=2, added=2, choices={"C": photo, "B": b, "A": a})
        self.assertEqual(self.client.get(self.base + path).json()["applied"], receipt)
        self.assertEqual(apply(3), dict(receipt, replayed=True))
        self.post(dict(rev=2, choices={"B": a}), path + "/append", 409)
        self.post(dict(rev=3, choices={"B": a}), path + "/choices", 409)
        self.assertEqual(self.client.get(self.cut).json(),
                         {"rev": 2, "value": [original, dict(asset=b, start=0, end=2),
                                             dict(asset=a, start=0, end=1)]})
        linked = [e for e in logbook.list_events(self.pid) if e["params"].get("选片报告") == report["id"]]
        self.assertEqual([e["stage"] for e in linked], ["剪辑", "审片", "审片"])

    def test_reject_stale_source_full_cut_and_failed_commit(self):
        aid = self.video()
        report = self.post(dict(groups=[dict(shot="A", assets=[aid])], engine="baseline"))
        path = "/" + report["id"]
        with patch.object(logbook, "emit", side_effect=ValueError("模拟事务失败")):
            self.post(dict(rev=0), path + "/append", 400)
        self.assertIsNone(self.client.get(self.base + path).json()["applied"])
        self.assertEqual(self.client.get(self.cut).json()["rev"], 0)
        full = [dict(asset=aid, start=0, end=1)] * 32
        self.client.post(self.cut, json=dict(value=full, rev=0)).raise_for_status()
        self.post(dict(rev=1), path + "/append", 400)
        self.assertEqual(self.client.get(self.cut).json()["value"], full)
        self.client.post(self.cut, json=dict(value=[], rev=1)).raise_for_status()
        Path(store.asset(aid)["path"]).write_bytes(b"changed test fixture")
        self.post(dict(rev=2), path + "/append", 409)
        self.assertEqual(self.client.get(self.cut).json(), {"rev": 2, "value": []})

    def test_batch_only_order_ties_busy_timeout_and_history_window(self):
        first, second = self.image(), self.image()
        batch = self.batch([(2, "B", [first]), (1, "A", [second, first])])
        body = dict(batches=[batch], engine="baseline")
        with patch.object(selection, "_BUSY", {self.pid}):
            self.post(body, status=429)
        with patch.object(selection, "_TIME_BUDGET", 0):
            self.post(body, status=400)
        self.assertEqual(self.client.get(self.base).json(), {"selections": []})
        self.assertFalse(logbook.list_events(self.pid))
        report = self.post(body)
        a, b = report["groups"]
        self.assertEqual([a["shot"], b["shot"]], ["A", "B"])
        self.assertEqual((a["recommended"], a["gap"], a["confidence"]), (second, 0, "low"))
        # The most recent twenty reports are a window, not a deletion policy.
        with store.db() as db:
            for i in range(20):
                db.execute("insert into selections values(?,?,?,?,?)",
                           (str(i), self.pid, report["created"] + 1 + i, store.js(dict(id=str(i))), "{}"))
        recent = self.client.get(self.base).json()["selections"]
        self.assertEqual([x["id"] for x in recent], [str(i) for i in reversed(range(20))])
        self.assertEqual(self.client.get(self.base + "/" + report["id"]).json(), report)

    def test_input_and_project_boundaries(self):
        pic, video = self.image(), self.video()
        incomplete = self.batch([(1, "A", [video])], status="running")
        with store.db() as db:
            db.execute("insert into projects values('other','隔离项目',1)")
        self.post(dict(batches=[incomplete]), status=400)
        self.post({}, status=400)
        self.post(dict(groups=[dict(shot="A", assets=[pic, video])]), status=400)
        self.post(dict(groups=[dict(shot="A", assets=[pic], reference=video)]), status=400)
        self.post(dict(groups=[dict(shot="A", assets=[pic], seconds=True)]), status=422)
        self.post(dict(groups=[dict(shot="A", assets=[pic], seconds=181)]), status=422)
        self.post(dict(groups=[dict(shot="A", assets=[pic], intent="other")]), status=422)
        self.post(dict(groups=[dict(shot="A", assets=[pic])] * 2), status=400)
        self.post(dict(groups=[dict(shot="A", assets=[str(i) for i in range(13)])]), status=422)
        with patch.object(media, "_probe") as probe:
            probe.return_value.duration = 181
            self.post(dict(groups=[dict(shot="A", assets=[video])]), status=400)
            probe.return_value.duration = 160
            self.post(dict(groups=[dict(shot=str(i), assets=[video]) for i in range(4)]), status=400)
        self.assertEqual(self.client.get(self.base).json()["selections"], [])
        payload = dict(groups=[dict(shot="A", assets=[pic])], engine="baseline")
        report = self.post(payload)
        self.base = "/api/p/other/selections"
        path = "/" + report["id"]
        self.post(payload, status=400)
        self.post(dict(batches=[incomplete]), status=400)
        self.post(dict(rev=0), path + "/append", 400)
        self.post(dict(rev=1, choices={"A": pic}), path + "/choices", 400)
        self.assertEqual(self.client.get(self.base + path).status_code, 400)
        self.assertEqual(self.client.get(self.base).json(), {"selections": []})
        self.assertFalse(logbook.list_events("other"))


if __name__ == "__main__":
    unittest.main()
