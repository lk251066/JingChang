"""Exercise the offline production routes through ASGI, SQLite and real FFmpeg."""

from fractions import Fraction
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient
import httpx
from PIL import Image

from server import animatic, app as api, auth, jobs, store


def shot(key, seconds, **fields):
    return dict(id=key, kind="shot", title=key, text="", seconds=seconds,
                position={"x": 0, "y": 0}, **fields)


class AnimaticRoutes(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        data = self.root / "sandbox"
        self.enterContext(patch.multiple(store, BASE=self.root, DATA=data, SOURCE=data / "projects",
                                         DB=data / "tests.sqlite", CACHE=data / "cache"))
        self.enterContext(patch.object(api, "PORT", 8741))
        # TestClient dispatches directly to ASGI. Neither credentials nor provider
        # discovery are necessary for any route in this suite.
        for obj, name in ((httpx.HTTPTransport, "handle_request"),
                          (httpx.AsyncHTTPTransport, "handle_async_request"),
                          (auth, "key"), (auth, "env_key"), (jobs.codex_local, "available"),
                          (jobs.comfyui, "info"), (jobs.workers, "submit")):
            guard = self.enterContext(patch.object(obj, name, side_effect=AssertionError(name)))
            self.addCleanup(guard.assert_not_called)
        self.client = self.enterContext(TestClient(api.app, base_url="http://localhost:8741",
                                                    headers={"X-Studio": "1"}))
        self.project = self.create_project()

    def post(self, path, body=None, status=200, **kwargs):
        res = self.client.post(path, json=body, **kwargs)
        self.assertEqual(res.status_code, status, res.text)
        return res.json()

    def get(self, path):
        res = self.client.get(path)
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def create_project(self):
        return "/api/p/" + self.post("/api/projects", {"name": "测试分镜"})["id"]

    def image(self, color, project=None):
        buf = BytesIO()
        Image.new("RGB", (160, 90), color).save(buf, format="PNG")
        return self.post((project or self.project) + "/upload",
                         files={"file": (color + ".png", buf.getvalue(), "image/png")})["id"]

    def save_board(self, cards):
        path = self.project + "/doc/board"
        value = {"graph": {"cards": cards, "links": []}}
        return self.post(path, {"rev": self.get(path)["rev"], "value": value})["rev"]

    def run_media(self, *args):
        return subprocess.run(args, check=True, cwd=self.root, timeout=45, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout

    def check_movie(self, asset, frames):
        res = self.client.get(asset["url"])
        self.assertEqual(res.status_code, 200)
        path = self.root / "result.mp4"
        path.write_bytes(res.content)
        raw = self.run_media("ffprobe", "-v", "error", "-count_frames", "-show_entries",
                             "stream=codec_type,codec_name,nb_read_frames,r_frame_rate,width,height,duration",
                             "-of", "json", str(path))
        stream, = json.loads(raw)["streams"]  # No extra audio stream in a timing proof.
        self.assertEqual((stream["codec_type"], stream["codec_name"]), ("video", "h264"))
        self.assertEqual((stream["width"], stream["height"]), (1280, 720))
        self.assertEqual(Fraction(stream["r_frame_rate"]), 24)
        self.assertEqual(int(stream["nb_read_frames"]), frames)
        self.assertAlmostEqual(float(stream["duration"]), frames / 24, delta=0.001)
        self.assertAlmostEqual(asset["duration"], frames / 24, delta=0.001)
        return path

    def test_offline_demo_and_archive_restore_remap_all_documents(self):
        demo = self.post("/api/demo", {})
        path = "/api/p/" + demo["id"]
        state = self.get(path)
        board = self.get(path + "/doc/board")
        cards = board["value"]["graph"]["cards"]
        self.assertEqual(board["rev"], 1)
        self.assertEqual([card["seconds"] for card in cards], [3, 2, 3])
        pictures = {a["id"] for a in state["assets"] if a["kind"] == "image"}
        self.assertEqual({card["first"] for card in cards}, pictures)
        self.assertEqual(len(pictures), 3)
        movie, = [a for a in state["assets"] if a["kind"] == "video"]
        original = self.check_movie(movie, 192).read_bytes()
        self.assertFalse(state["jobs"])
        self.assertTrue(state["prompts"])
        self.assertEqual(state["events"][0]["outputs"], [movie["id"]])

        clip = {"asset": movie["id"], "start": 1, "end": 3}
        note = {"asset": movie["id"], "id": "m1", "time": 2, "text": "核对切点",
                "shot": "S1", "status": "resolved"}
        self.post(path + "/doc/cut", {"rev": 0, "value": [clip]})
        self.post(path + "/doc/review-" + movie["id"], {"rev": 0, "value": [note]})
        self.post(path + "/budget", {"limit_cents": 120, "block_unpriced": True})
        bundle = self.client.get(path + "/archive")
        self.assertEqual(bundle.status_code, 200)
        self.assertEqual(bundle.headers["content-type"], "application/zip")
        self.assertIn("attachment", bundle.headers["content-disposition"])
        self.assertFalse(list(store.DATA.glob("*.zip")))
        with ZipFile(BytesIO(bundle.content)) as archive:
            raw = archive.read("manifest.json")
            self.assertNotIn(self.root.name.encode(), raw)
            self.assertNotIn(movie["id"].encode(), raw)
            self.assertEqual(len(json.loads(raw)["assets"]), 4)

        restored = self.post("/api/restore", files={"file": ("demo.zip", bundle.content, "application/zip")})
        self.assertNotEqual(restored["id"], demo["id"])
        copy = "/api/p/" + restored["id"]
        result = self.get(copy)
        new_movie, = [a for a in result["assets"] if a["kind"] == "video"]
        self.assertNotEqual(new_movie["id"], movie["id"])
        self.assertEqual(self.client.get(new_movie["url"]).content, original)
        self.assertEqual(self.get(copy + "/doc/cut")["value"], [dict(clip, asset=new_movie["id"])])
        self.assertEqual(self.get(copy + "/doc/review-" + new_movie["id"])["value"],
                         [dict(note, asset=new_movie["id"])])
        new_cards = self.get(copy + "/doc/board")["value"]["graph"]["cards"]
        new_images = {a["id"] for a in result["assets"] if a["kind"] == "image"}
        self.assertTrue(new_images.isdisjoint(pictures))
        self.assertEqual({card["first"] for card in new_cards}, new_images)
        self.assertEqual(self.get(path + "/doc/board"), board)
        self.assertIsNone(self.get(copy + "/budget")["limit_cents"])
        self.assertEqual(self.get(path + "/budget")["limit_cents"], 120)
        self.assertFalse(result["jobs"])

    def test_dual_frame_dissolve_order_and_fractional_timing_under_zero_budget(self):
        red, blue = self.image("red"), self.image("blue")
        self.post(self.project + "/budget", {"limit_cents": 0, "block_unpriced": True})
        rev = self.save_board([shot("blend", 0.31, first=red, last=blue),
                               dict(shot("memo", 10), kind="note"),
                               shot("tail", 0.31, last=blue), shot("hold", 0.31, first=red, last=red)])
        movie = self.post(self.project + "/animatic", {"rev": rev}, headers={"X-Operator": "codex"})
        # At 24 fps, cumulative rounding gives 7, 8, 7 frames rather than 7, 7, 7.
        path = self.check_movie(movie, 22)
        pixels = self.run_media("ffmpeg", "-v", "error", "-i", str(path), "-vf", "crop=2:2,format=rgb24",
                                "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1")
        self.assertEqual(len(pixels), 22 * 12)
        colors = [pixels[offset:offset+3] for offset in range(0, len(pixels), 12)]
        for i in (0, 15, 21):
            self.assertGreater(colors[i][0], 220)
            self.assertLess(colors[i][2], 30)
        for i in (6, 7, 14):
            self.assertGreater(colors[i][2], 220)
            self.assertLess(colors[i][0], 30)
        self.assertTrue(70 < colors[3][0] < 180 and 70 < colors[3][2] < 180)
        state = self.get(self.project)
        event, start = state["events"][:2]
        self.assertEqual((event["stage"], event["actor"], event["status"]), ("剪辑", "Codex", "完成"))
        self.assertEqual(start["status"], "进行中")
        self.assertEqual(event["inputs"], [red, blue, blue, red])
        self.assertEqual(event["outputs"], [movie["id"]])
        self.assertFalse(state["jobs"])
        self.assertEqual(self.get(self.project + "/budget")["used_cents"], 0)
        rev = self.save_board([shot("video", 1, first=movie["id"])])
        self.assertIn("截取", self.post(self.project + "/animatic", {"rev": rev}, 400)["detail"])

    def test_invalid_plans_and_stale_revisions_do_not_start_rendering(self):
        path = self.project + "/animatic"
        self.post(path, {"rev": 0}, 422)
        self.post(path, {"rev": 1}, 400)
        local = self.image("red")
        foreign = self.image("blue", self.create_project())
        earlier = self.save_board([shot("a", 1, first=local)])
        self.save_board([shot("a", 2, first=local)])
        self.assertIn("版本", self.post(path, {"rev": earlier}, 400)["detail"])
        cases = [
            ([shot("missing", 1)], "首帧或尾帧"),
            ([shot("unknown", 1, first="missing")], "找不到"),
            ([shot("other", 1, last=foreign)], "不属于"),
            ([shot("invalid", 0.24, first=local)], "时长"),
            ([shot("invalid", True, first=local)], "时长"),
            ([shot(str(i), 1, first=local) for i in range(33)], "32"),
            ([shot(str(i), 46, first=local) for i in range(4)], "180"),
        ]
        for cards, detail in cases:
            with self.subTest(detail=detail):
                rev = self.save_board(cards)
                before = self.get(self.project)
                self.assertIn(detail, self.post(path, {"rev": rev}, 400)["detail"])
                self.assertEqual(self.get(self.project), before)
        self.assertFalse(list(store.DATA.rglob("*.mp4")))

    def test_failed_render_cleans_partial_output_and_releases_project(self):
        rev = self.save_board([shot("one", 0.25, first=self.image("teal"))])
        path = self.project + "/animatic"

        def fail(_pid, _steps, dest):
            self.assertTrue(dest.resolve().is_relative_to(self.root))
            dest.write_bytes(b"partial")
            raise OSError("simulated codec failure")

        with patch.object(animatic, "_video", side_effect=fail):
            self.post(path, {"rev": rev}, 400)
        self.assertFalse(list(store.DATA.rglob("*.mp4")))
        state = self.get(self.project)
        self.assertEqual(state["events"][0]["status"], "失败")
        self.assertEqual(len(state["assets"]), 1)
        self.check_movie(self.post(path, {"rev": rev}), 6)

    def test_bad_archives_and_missing_headers_do_not_create_a_project(self):
        before = store.all_rows("select id from projects order by id")
        for body in (b"", b"not a zip"):
            self.post("/api/restore", files={"file": ("bad.zip", body, "application/zip")}, status=400)
        self.post("/api/demo", {}, status=403, headers={"X-Studio": ""})
        self.assertEqual(store.all_rows("select id from projects order by id"), before)
        self.assertFalse(list(store.DATA.rglob("*.zip")))

    def test_budget_validation_is_strict_and_project_scoped(self):
        path = self.project + "/budget"
        other = self.create_project() + "/budget"
        default = self.get(path)
        self.assertIsNone(default["limit_cents"])
        setting = {"limit_cents": 125, "block_unpriced": True}
        for body in (dict(setting, limit_cents=-1), dict(setting, limit_cents=10**10 + 1),
                     dict(setting, limit_cents=True), dict(setting, limit_cents=1.5),
                     dict(setting, block_unpriced="true"), dict(setting, extra=True)):
            with self.subTest(body=body):
                self.post(path, body, 422)
        self.assertEqual(self.get(path), default)
        snapshot = self.post(path, setting)
        self.assertEqual(snapshot, dict(default, **setting, remaining_cents=125))
        self.assertEqual(self.get(path), snapshot)
        self.assertEqual(self.get(other), default)
        self.assertEqual(self.post(path, {"limit_cents": None, "block_unpriced": False}), default)
