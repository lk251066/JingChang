"""Offline mixes. All input pictures and isolated test frequencies are synthetic."""

from array import array
import math
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from server import archive, logbook, media, mixing, store as s


def ff(*args):
    return subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *map(str, args)],
                          stdout=subprocess.PIPE, timeout=30, check=True,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout


def samples(path):
    return array("f", ff("-i", path, "-map", "0:a:0", "-ar", "48000", "-ac", "1", "-f", "f32le", "-"))


def tone(pcm, hz, start, duration=0.06):
    """Amplitude of a single frequency in a short decoded time window."""
    window = pcm[round(start * 48000):round((start + duration) * 48000)]
    step = math.tau * hz / 48000
    return 2 * math.hypot(*(sum(v * fn(i * step) for i, v in enumerate(window))
                            for fn in (math.cos, math.sin))) / len(window)


class MixingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        original = root / "original.mp4"
        ff("-f", "lavfi", "-i", "testsrc2=size=160x96:rate=24:duration=2",
           "-f", "lavfi", "-i", "sine=frequency=300:duration=2:sample_rate=48000",
           "-c:v", "libx264", "-c:a", "aac", original)
        cls.video_bytes = original.read_bytes()
        cls.audio = {}
        for ext, hz in (("wav", 800), ("mp3", 1200), ("m4a", 1600), ("flac", 2000)):
            file = root / ("test." + ext)
            filters = ["-af", r"volume=0:enable=lt(t\,0.35)"] if ext == "wav" else []
            ff("-f", "lavfi", "-i", f"sine=frequency={hz}:duration=1.6:sample_rate=48000", *filters, file)
            cls.audio[ext] = file.read_bytes()

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(s, BASE=root, DATA=root, DB=root / "t.sqlite",
                                         CACHE=root / "cache", SOURCE=root / "projects"))
        offline = self.enterContext(patch.object(httpx.HTTPTransport, "handle_request", side_effect=AssertionError("offline")))
        self.addCleanup(offline.assert_not_called)
        s.init()
        logbook.init()
        self.pid = s.uid()
        with s.db() as db:
            db.execute("insert into projects values(?,?,?)", (self.pid, "音轨测试", 1))
        self.folder = root / "projects" / self.pid
        self.folder.mkdir(parents=True)
        self.original = self.folder / "original.mp4"
        self.original.write_bytes(self.video_bytes)
        self.video = s.add_file(self.pid, self.original, "测试图", "成片")["id"]
        app = FastAPI()
        app.include_router(mixing.router)
        app.add_exception_handler(ValueError, lambda _, exc: JSONResponse({"detail": str(exc)}, 400))
        self.client = self.enterContext(TestClient(app, headers={"X-Operator": "codex"}))
        self.path = f"/api/p/{self.pid}/mix"

    def upload(self, ext, content=None, expected=200):
        result = self.client.post(self.path + "/sources",
                                  files={"file": ("测试." + ext, self.audio[ext] if content is None else content)})
        self.assertEqual(result.status_code, expected, result.text)
        return result.json()

    def post(self, body, suffix="", expected=200):
        result = self.client.post(self.path + suffix, json=body)
        self.assertEqual(result.status_code, expected, result.text)
        return result.json()

    def test_four_formats_actual_mix_trim_overlap_levels_fades_and_video_copy(self):
        self.assertEqual(self.client.get(self.path).json(), {"rev": 0, "value": None})
        audio = {ext: self.upload(ext) for ext in self.audio}
        sources = self.client.get(self.path + "/sources").json()["sources"]
        self.assertEqual(len(sources), 4)
        for source in sources:
            self.assertEqual(set(source), {"id", "name", "duration", "url"})
            self.assertEqual(source["url"], "/media/" + source["id"])
            self.assertAlmostEqual(source["duration"], 1.6, delta=0.08)
        tracks = [
            dict(id="voice", asset=audio["wav"]["id"], label="旁白", start=0.4, end=1.4, offset=0.2,
                 gain_db=-6, fade_in=0.2, fade_out=0.2),
            dict(id="effect", asset=audio["mp3"]["id"], label="音效", start=0, end=1.2, offset=0.5),
            dict(id="muted", asset=audio["m4a"]["id"], start=0, end=1.5, muted=True),
            dict(id="tail", asset=audio["wav"]["id"], start=0.4, end=1.4, offset=1.4, fade_out=0.2),
            dict(id="short", asset=audio["flac"]["id"], start=0.1, end=0.3, offset=0.6),
        ]
        body = dict(video=self.video, original_db=-12, tracks=tracks)
        self.assertEqual(self.post(dict(rev=0, value=body)), {"rev": 1})
        asset = self.post(dict(rev=1, name="混音一"), "/render")
        dest = Path(s.asset(asset["id"], self.pid)["path"])
        self.assertEqual(asset["kind"], "video")
        self.assertNotIn("path", asset)
        self.assertAlmostEqual(asset["duration"], 2, places=3)
        self.assertEqual(self.original.read_bytes(), self.video_bytes)
        self.assertNotEqual(dest, self.original)
        def video_hash(path):
            return ff("-i", path, "-map", "0:V:0", "-c", "copy", "-f", "streamhash", "-hash", "sha256", "-")
        self.assertEqual(video_hash(self.original), video_hash(dest))
        pcm = samples(dest)
        self.assertAlmostEqual(len(pcm) / 48000, 2, delta=0.025)
        level = tone(pcm, 800, 0.7)
        self.assertGreater(level, 0.03)
        self.assertLess(tone(pcm, 800, 0.1), level / 15)
        self.assertLess(tone(pcm, 800, 0.21), level * 0.4)
        self.assertLess(tone(pcm, 800, 1.13), level * 0.4)
        self.assertLess(tone(pcm, 800, 1.25), level / 15)
        self.assertAlmostEqual(tone(pcm, 800, 1.55) / level, 2, delta=0.15)
        self.assertLess(tone(pcm, 800, 1.93), level * 0.7)
        self.assertAlmostEqual(tone(pcm, 300, 0.7) / level, 0.5, delta=0.12)
        self.assertGreater(tone(pcm, 1200, 0.7), level)
        self.assertGreater(tone(pcm, 2000, 0.7), level)
        self.assertLess(tone(pcm, 1600, 0.7), level / 10)
        event = logbook.list_events(self.pid)[0]
        self.assertEqual((event["actor"], event["outputs"]), ("Codex", [asset["id"]]))
        self.assertEqual(event["inputs"], [self.video] + [row["id"] for row in audio.values()])

    def test_silent_sources_original_mute_and_webm_fallback(self):
        self.post(dict(rev=0, value=dict(video=self.video, muted=True)))
        result = self.post(dict(rev=1, name="静音"), "/render")
        self.assertLess(max(map(abs, samples(s.asset(result["id"])["path"]))), 0.0001)
        webm = self.folder / "test.webm"
        ff("-f", "lavfi", "-i", "color=c=red:s=96x64:r=24:d=1", "-c:v", "libvpx", webm)
        video = s.add_file(self.pid, webm, "无声", "成片")["id"]
        source = self.upload("m4a")
        track = dict(id="sound", asset=source["id"], start=0.1, end=0.5, offset=0.2)
        self.post(dict(rev=1, value=dict(video=video, tracks=[track])))
        result = self.post(dict(rev=2, name="有声"), "/render")
        pcm = samples(s.asset(result["id"])["path"])
        self.assertAlmostEqual(result["duration"], 1, places=2)
        self.assertGreater(tone(pcm, 1600, 0.32), 0.06)
        self.assertLess(tone(pcm, 1600, 0.8), 0.003)
        self.assertIn("H.264", logbook.list_events(self.pid)[0]["note"])

    def test_revision_project_boundaries_and_archive_relink(self):
        audio = self.upload("flac")
        track = dict(id="v1", asset=audio["id"], label="对白", start=0, end=1, gain_db=5, fade_out=0.2)
        body = {"video": self.video, "tracks": [track]}
        saved = self.post(dict(rev=0, value=body))
        self.assertEqual(saved, self.post(dict(rev=1, value=body)))
        self.post(dict(rev=0, value=body), expected=409)
        self.post(dict(rev=2, name="不能生成"), "/render", 409)
        copy = archive.restore(archive.create(self.pid))
        self.path = "/api/p/" + copy["id"] + "/mix"
        doc = self.client.get(self.path).json()
        other, = self.client.get(self.path + "/sources").json()["sources"]
        self.assertNotEqual(other["id"], audio["id"])
        self.assertEqual(doc["rev"], 1)
        self.assertNotEqual(doc["value"]["video"], self.video)
        clip, = doc["value"]["tracks"]
        self.assertEqual((clip["asset"], clip["label"], clip["gain_db"]), (other["id"], "对白", 5))
        self.assertEqual(Path(s.asset(other["id"], copy["id"])["path"]).read_bytes(), self.audio["flac"])
        self.post(dict(rev=1, value=dict(body, video=doc["value"]["video"])), expected=400)
        self.post(dict(rev=1, value=body), expected=400)
        result = self.post(dict(rev=1, name="重新混音"), "/render")
        self.assertTrue(media._probe(Path(s.asset(result["id"], copy["id"])["path"])).audio)

    def test_rejects_playlists_bad_inputs_and_cleans_failed_export(self):
        self.upload("m3u8", b"#EXTM3U", 400)
        self.upload("mp3", b"#EXTM3U\n#EXTINF:10,x\nhttps://invalid.invalid/media.mp3\n", 400)
        self.upload("wav", b"ffconcat version 1.0\nfile 'not-for-import.wav'\n", 400)
        self.upload("m4a", self.video_bytes, 400)
        self.upload("flac", self.audio["mp3"], 400)
        with patch.object(mixing, "MAX_SOURCE_BYTES", 32):
            self.upload("wav", expected=400)
        self.assertFalse(list((self.folder / "audio").iterdir()))
        audio = self.upload("wav")
        track = dict(id="x", asset=audio["id"], start=0, end=1)
        for patch_data, status in ((dict(start=1), 400), (dict(offset=2), 400), (dict(end=5), 400),
                                   (dict(gain_db=13), 422), (dict(fade_in=0.8, fade_out=0.3), 400),
                                   (dict(asset=self.video), 400), (dict(asset="../secret"), 422)):
            self.post(dict(rev=0, value=dict(video=self.video, tracks=[dict(track, **patch_data)])), expected=status)
        self.post(dict(rev=0, value=dict(video=self.video, tracks=[track, track])), expected=422)
        self.post(dict(rev=0, value=dict(video=self.video, tracks=[track])))
        with patch.object(mixing, "_bounce", side_effect=ValueError("模拟失败")):
            self.post(dict(rev=1, name="故障"), "/render", 400)
        self.assertFalse(list((self.folder / "exports").iterdir()))
        self.assertEqual(logbook.list_events(self.pid)[0]["status"], "失败")
        self.assertEqual(self.original.read_bytes(), self.video_bytes)
