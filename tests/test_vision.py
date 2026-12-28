"""Offline appearance checks on generated images and actual encoded video."""

from collections import OrderedDict
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
from PIL import Image, ImageDraw, ImageFilter

from server import app as api, auth, jobs, logbook, store, vision


def stripes(vertical=True):
    image = Image.new("RGB", (160, 160), (28, 33, 37))
    draw = ImageDraw.Draw(image)
    for i in range(0, 160, 20):
        box = (i, 0, i+9, 159) if vertical else (0, i, 159, i+9)
        draw.rectangle(box, fill=(235, 187, 61))
    return image


class VisionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        data = self.root / "sandbox"
        self.enterContext(patch.multiple(store, BASE=self.root, DATA=data, SOURCE=data / "projects",
                                         CACHE=data / "cache", DB=data / "test.sqlite"))
        self.enterContext(patch.multiple(vision, _CACHE=OrderedDict()))
        self.enterContext(patch.dict(os.environ, {vision.MODEL_ENV: "", "JINGCHANG_DINOV2_SHA256": vision.MODEL_SHA}))
        for obj, method in ((httpx.HTTPTransport, "handle_request"), (httpx.AsyncHTTPTransport, "handle_async_request"),
                            (auth, "key"), (auth, "env_key"), (jobs.codex_local, "available"),
                            (jobs.comfyui, "info"), (jobs.workers, "submit")):
            guard = self.enterContext(patch.object(obj, method, side_effect=AssertionError("offline")))
            self.addCleanup(guard.assert_not_called)
        self.enterContext(patch.object(api, "PORT", 8741))
        self.client = self.enterContext(TestClient(api.app, base_url="http://localhost:8741",
                                                   headers={"X-Studio": "1", "X-Operator": "codex"}))
        self.addCleanup(vision._probe.cache_clear)
        self.pid = store.one("select id from projects")["id"]
        with store.db() as db:
            db.execute("insert into projects values('other','隔离项目',1)")
        self.folder = store.SOURCE / self.pid
        self.folder.mkdir(parents=True)
        self.url = f"/api/p/{self.pid}/vision"
        self.ref = self.image(stripes())

    def image(self, im, ext="png"):
        path = self.folder / (store.uid() + "." + ext)
        im.save(path, quality=96)
        return store.add_file(self.pid, path, "本地测试图", "测试")["id"]

    def video(self, colors, frames=8, filters=()):
        path = self.folder / (store.uid() + ".mp4")
        data = b"".join(Image.new("RGB", (128, 96), c).tobytes() * frames for c in colors)
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "rawvideo", "-s", "128x96",
                        "-pix_fmt", "rgb24", "-r", "8", "-i", "pipe:0", *filters, "-c:v", "libx264", "-crf", "10",
                        "-threads", "2", "-pix_fmt", "yuv420p", str(path)], input=data, timeout=20, check=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return store.add_file(self.pid, path, "合成检查片", "测试")["id"]

    def post(self, candidates, *, reference=None, status=200, **options):
        body = dict(reference=self.ref if reference is None else reference, candidates=candidates, **options)
        response = self.client.post(self.url, json=body)
        self.assertEqual(response.status_code, status, response.text)
        self.assertNotIn(self.root.name, response.text)
        return response.json()

    def test_spatial_structure_texture_and_same_palette(self):
        clone = self.image(stripes(), "jpg")
        rotated = self.image(stripes(False))
        blurred = self.image(stripes().filter(ImageFilter.GaussianBlur(5)))
        report = self.post([self.ref, clone, rotated, blurred])
        self.assertEqual(report["engine"], "baseline")
        same, jpeg, other, blur = report["items"]
        self.assertEqual(same["score"], 100)
        self.assertGreater(jpeg["score"], 90)
        self.assertLess(other["score"], 60)
        self.assertLess(other["frames"][0]["parts"]["edges"], 10)
        self.assertLess(other["frames"][0]["parts"]["structure"], 15)
        self.assertLess(blur["frames"][0]["sharpness"], same["frames"][0]["sharpness"])
        self.assertEqual([(p["a"], p["b"]) for p in report["duplicates"]], [(self.ref, clone)])
        self.assertEqual(other["drift"], [0.])
        self.assertEqual(same["motion"], 0.)
        self.assertNotIn("neural", same["frames"][0]["parts"])

    def test_reference_and_candidate_regions_are_independent(self):
        scene = Image.new("RGB", (320, 160), "blue")
        scene.paste(stripes(), (160, 0))
        candidate = self.image(scene)
        full = self.post([candidate])["items"][0]
        focused = self.post([candidate], roi=[.5, 0, .5, 1], reference_roi=[0, 0, 1, 1])
        self.assertLess(full["score"], 80)
        self.assertEqual(focused["items"][0]["score"], 100)
        self.assertEqual(focused["duplicates"][0]["score"], 100)
        self.assertEqual(self.post([candidate], roi=[.5, 0, .5, 1])["reference_roi"], [.5, 0, .5, 1])

    def test_video_real_multiframe_motion_drift_and_reuse_in_selection(self):
        ref = self.image(Image.new("RGB", (128, 96), "red"))
        video = self.video(["red", "blue", "red"])
        steady = self.video(["red", "red", "red"])
        with patch.object(vision, "_video", wraps=vision._video) as decode:
            result = self.post([video, steady], reference=ref, samples=6)
            a, b = result["items"]
            self.assertEqual(a["duration"], 3)
            self.assertEqual(len(a["frames"]), 6)
            self.assertEqual(a["drift"], [1.125, 1.75])
            self.assertIn(a["worstAt"], a["drift"])
            self.assertLess(a["minimum"], 35)
            self.assertGreater(a["motion"], 0)
            self.assertEqual(b["motion"], 0)
            self.assertEqual(b["drift"], [])
            self.assertEqual([(p["a"], p["b"]) for p in result["duplicates"]], [(ref, steady)])
            selection = vision.analyze(self.pid, None, [video], samples=6)
            self.assertEqual(selection["items"][0]["motion"], a["motion"])
            self.assertIsNone(selection["items"][0]["score"])
            self.assertEqual(selection["items"][0]["frames"][0]["parts"], {})
            self.assertEqual(decode.call_count, 12)
        self.assertFalse(list(store.CACHE.iterdir()))
        self.assertEqual(len(logbook.list_events(self.pid)), 1)

    def test_project_scoped_report_history_and_audit(self):
        self.assertEqual(self.client.get(self.url).json()["reports"], [])
        rev = logbook.revision()
        result = self.post([self.ref])
        self.assertGreater(logbook.revision(), rev)
        self.assertEqual(result["actor"], "Codex")
        self.assertEqual(self.client.get(self.url+"/"+result["id"]).json(), result)
        entry = self.client.get(self.url).json()["reports"][0]
        self.assertEqual((entry["id"], entry["count"], entry["actor"]), (result["id"], 1, "Codex"))
        self.assertEqual(self.client.get("/api/p/other/vision").json()["reports"], [])
        self.assertEqual(self.client.get("/api/p/other/vision/"+result["id"]).status_code, 404)
        event, = logbook.list_events(self.pid)
        self.assertEqual(event["params"]["视觉报告"], result["id"])
        self.assertEqual(event["inputs"], [self.ref])
        self.assertNotIn(self.root.name, str(event))
        self.assertNotIn("vector", str(result))
        with patch.object(logbook, "emit", side_effect=ValueError("事务回退")):
            self.post([self.ref], status=400)
        self.assertEqual(len(self.client.get(self.url).json()["reports"]), 1)

    def test_variable_frame_rate_uses_presentation_time_and_caps_short_video(self):
        red = self.image(Image.new("RGB", (128, 96), "red"))
        vfr = self.video(["red", "blue"], frames=2,
                         filters=("-vf", r"setpts=if(lt(N\,2)\,N\,N+6)", "-fps_mode", "vfr"))
        item = self.post([vfr], reference=red, samples=12)["items"][0]
        self.assertEqual([f["time"] for f in item["frames"]], [0., .125, 1., 1.125])
        self.assertEqual(item["drift"], [1., 1.125])

    def test_bounds_project_check_even_on_cache_hit_and_modified_files(self):
        aid = self.image(stripes())
        path = Path(store.asset(aid)["path"])
        with patch.object(vision, "_features", wraps=vision._features) as features:
            self.assertEqual(self.post([aid])["items"][0]["score"], 100)
            self.post([aid], threshold=95)
            self.assertEqual(features.call_count, 2)
            stripes(False).save(path)
            self.assertLess(self.post([aid])["items"][0]["score"], 60)
            self.assertEqual(features.call_count, 3)
            with store.db() as db:
                db.execute("update assets set project='other' where id=?", (aid,))
            self.post([aid], status=400)
            outside = self.root / "outside.png"
            stripes().save(outside)
            with store.db() as db:
                db.execute("update assets set project=?,path=? where id=?", (self.pid, str(outside), aid))
            self.post([aid], status=400)
            self.assertEqual(features.call_count, 3)
        self.assertEqual(len(logbook.list_events(self.pid)), 3)

    def test_no_remote_path_or_model_payload_and_explicit_model_failure(self):
        for options in ({"roi": [.9, 0, .2, 1]}, {"reference_roi": [0, 0, .04, .5]},
                        {"threshold": -1}, {"samples": True}, {"samples": 13},
                        {"model": "test.onnx"}, {"engine": "remote"}):
            self.post([self.ref], status=422, **options)
        self.post([], status=422)
        self.post([self.ref, self.ref], status=422)
        self.post(["https://invalid.example/image"], status=400)
        self.post([self.ref], engine="dinov2", status=400)
        self.assertEqual(self.client.get(self.url).json()["engines"], ["baseline"])
        for path in ("relative.onnx", "https://invalid.example/model.onnx", "//host/share/model.onnx"):
            with patch.dict(os.environ, {vision.MODEL_ENV: path}):
                with patch.object(vision, "_load_model") as loader:
                    self.post([self.ref], status=400)
                    loader.assert_not_called()
        fake = self.root / "invalid.onnx"
        fake.write_bytes(b"not trusted")
        with patch.dict(os.environ, {vision.MODEL_ENV: str(fake)}):
            self.assertIn("SHA256", self.post([self.ref], status=400)["detail"])
            self.assertIn("SHA256", self.client.get(self.url).json()["modelError"])
            self.assertEqual(self.post([self.ref], engine="baseline")["engine"], "baseline")

    def test_neural_score_combination_without_real_weights(self):
        other = self.image(stripes())
        fake = SimpleNamespace(digest="mock", embed=None)
        with patch.object(vision, "_model", return_value=fake):
            with patch.object(fake, "embed", side_effect=[(1., 0.), (0., 1.)]) as embed:
                item = self.post([other], engine="dinov2")["items"][0]
                self.assertEqual(item["score"], 40.)
                self.assertEqual(item["frames"][0]["parts"]["neural"], 0.)
                self.post([other], engine="dinov2")
                self.assertEqual(embed.call_count, 2)
        self.assertEqual(self.post([other], engine="baseline")["items"][0]["score"], 100.)
        with self.assertRaises(ValueError):
            vision._unit([float("nan")])

    def test_bounded_work_refusal_and_decode_failure(self):
        clip = self.video(["blue"])
        self.post([self.ref], reference=clip, status=400)
        with store.db() as db:
            ids = [store.uid() for _ in range(7)]
            db.executemany("insert into assets(id,project,path,kind) select ?,project,path,kind from assets where id=?",
                           [(aid, clip) for aid in ids])
        with patch.object(vision, "_video") as decode:
            self.post(ids, samples=12, status=400)
            decode.assert_not_called()
        with vision._BUSY:
            self.post([self.ref], status=429)
        with patch.object(vision, "TIMEOUT", -1):
            self.post([self.ref], status=400)
        Path(store.asset(clip)["path"]).write_bytes(b"invalid media file")
        self.post([clip], status=400)
        self.assertEqual(logbook.list_events(self.pid), [])
