"""Exercise the installed codecs against temporary, synthetic local assets."""

from array import array
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from PIL import Image

from server import media


def ffmpeg(*args):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-nostdin", *args], timeout=20)


def streams(path):
    raw = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries",
        "stream=codec_name,channels,duration,width,height", "-of", "json", path,
    ], timeout=10)
    return json.loads(raw)["streams"]


class MediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.sound = cls.root / "横屏片段 100%.mp4"
        cls.silent = cls.root / "portrait.mp4"
        # Red for half a second, then green. Audio runs out before the video.
        ffmpeg("-f", "lavfi", "-i", "color=red:s=320x180:r=24:d=1,"
               "drawbox=color=lime:t=fill:enable='gte(t,0.5)'",
               "-f", "lavfi", "-i", "sine=frequency=440:d=0.75",
               "-c:v", "libx264", "-c:a", "aac", cls.sound)
        ffmpeg("-f", "lavfi", "-i", "color=blue:s=180x320:r=30:d=1",
               "-c:v", "libx264", cls.silent)

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_image_orientation_and_thumbnail(self):
        src = self.folder / "旋转.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (640, 320), "orange").save(src, exif=exif)
        self.assertEqual(media.inspect_file(src), {
            "kind": "image", "width": 320, "height": 640, "duration": 0, "fps": 0,
        })
        dest = self.folder / "cache" / "thumb.jpg"
        media.thumbnail(src, dest, width=160)
        with Image.open(dest) as thumb:
            self.assertEqual((thumb.format, thumb.size), ("JPEG", (160, 320)))
        original = src.read_bytes()
        with self.assertRaises(ValueError):
            media.thumbnail(src, src)
        self.assertEqual(src.read_bytes(), original)

    def test_inspect_and_capture_including_end_of_video(self):
        self.assertEqual(media.inspect_file(self.sound), {
            "kind": "video", "width": 320, "height": 180, "duration": 1, "fps": 24,
        })
        dest = self.folder / "frame.png"
        for time, channel in [(0, 0), (0.499, 0), (0.5, 1), (1.0, 1)]:
            with self.subTest(time=time):
                media.capture(self.sound, dest, time)
                with Image.open(dest) as frame:
                    self.assertEqual((frame.format, frame.size), ("PNG", (320, 180)))
                    self.assertGreater(frame.getpixel((160, 90))[channel], 220)
        dest = self.folder / "thumb.jpg"
        media.thumbnail(self.sound, dest, time=0.75, width=160)
        with Image.open(dest) as thumb:
            self.assertEqual((thumb.format, thumb.size), ("JPEG", (160, 90)))
            self.assertGreater(thumb.getpixel((80, 45))[1], 220)

    def test_previews_use_display_aspect_ratio_for_non_square_pixels(self):
        src = self.folder / "anamorphic.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=blue:s=320x180:r=24:d=1,setsar=3/4",
               "-c:v", "libx264", src)
        dest = self.folder / "sample.jpg"
        media.thumbnail(src, dest, width=160)
        with Image.open(dest) as thumb:
            self.assertEqual(thumb.size, (160, 120))
        media.strip(src, dest, count=3)
        with Image.open(dest) as strip:
            self.assertEqual(strip.size, (3 * 240, 180))

    def test_rotated_video(self):
        src = self.folder / "rotated.mov"
        ffmpeg("-display_rotation", "90", "-i", self.sound, "-c", "copy", src)
        info = media.inspect_file(src)
        self.assertEqual((info["width"], info["height"]), (180, 320))
        dest = self.folder / "rotated.png"
        media.capture(src, dest, 0)
        with Image.open(dest) as frame:
            self.assertEqual(frame.size, (180, 320))

    def test_strip_order_and_short_clip(self):
        dest = self.folder / "strip.jpg"
        media.strip(self.sound, dest)
        with Image.open(dest) as strip:
            self.assertEqual((strip.format, strip.width), ("JPEG", 12 * 240))
            self.assertAlmostEqual(strip.height, 135, delta=1)
            for i in range(12):
                rgb = strip.getpixel((120 + i * 240, strip.height // 2))
                self.assertGreater(rgb[0 if i < 6 else 1], 220)
        tiny = self.folder / "one.mp4"
        ffmpeg("-i", self.silent, "-frames:v", "1", tiny)
        media.strip(tiny, dest, count=5)
        with Image.open(dest) as strip:
            self.assertEqual(strip.width, 5 * 240)
            for i in range(5):
                self.assertGreater(strip.getpixel((120 + i * 240, strip.height // 2))[2], 220)

    def test_concat_reordered_audio_silent_and_different_aspects(self):
        dest = self.folder / "成片.mp4"
        media.concat([(self.sound, 0.5, 1), (self.silent, 0.2, 0.7), (self.sound, 0, 0.5)], dest)
        video, audio = streams(dest)
        self.assertEqual((video["codec_name"], video["width"], video["height"]), ("h264", 320, 180))
        self.assertEqual((audio["codec_name"], audio["channels"]), ("aac", 2))
        for stream in (video, audio):
            self.assertAlmostEqual(float(stream["duration"]), 1.5, delta=0.005)

        # Check the decoded pictures and audio, not just stream headers.
        dest_frame = self.folder / "sample.png"
        for t, channel in [(0.25, 1), (0.75, 2), (1.25, 0)]:
            media.capture(dest, dest_frame, t)
            with Image.open(dest_frame) as frame:
                self.assertGreater(frame.getpixel((160, 90))[channel], 220)
                if channel == 2:
                    self.assertLess(max(frame.getpixel((10, 90))), 15)
        pcm = array("h", ffmpeg("-i", dest, "-map", "0:a", "-ac", "1",
                               "-ar", "48000", "-f", "s16le", "-"))
        for time, expected_sound in [(0.1, True), (0.4, False), (0.7, False), (1.2, True)]:
            start = round(48000 * time)
            peak = max(map(abs, pcm[start:start + 2400]))
            self.assertEqual(peak > 500, expected_sound, f"audio at {time}")

    def test_silent_export(self):
        dest = self.folder / "silent.mp4"
        media.concat([(self.silent, 0.1, 0.6)], dest)
        (video,) = streams(dest)
        self.assertAlmostEqual(float(video["duration"]), 0.5, delta=0.005)

    def test_single_frame_cuts_including_after_the_audio_ends(self):
        dest = self.folder / "single-frames.mp4"
        for source, rate in [(self.silent, 30), (self.sound, 24)]:
            media.concat([(source, 0.875, 0.875 + 1 / rate)] * 4, dest)
            for stream in streams(dest):
                self.assertAlmostEqual(float(stream["duration"]), 4 / rate, delta=0.001)

    def test_maximum_timeline_fractional_rate(self):
        source = self.folder / "fractional.mp4"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=160x96:r=30000/1001:d=1",
               "-f", "lavfi", "-i", "sine=d=1", "-c:v", "libx264", source)
        dest = self.folder / "timeline.mp4"
        media.concat([(source, 0.17, 0.31)] * 32, dest)
        video, audio = streams(dest)
        self.assertAlmostEqual(float(video["duration"]), 32 * 0.14, delta=0.017)
        self.assertAlmostEqual(float(video["duration"]), float(audio["duration"]), delta=0.001)
        self.assertAlmostEqual(media.inspect_file(dest)["fps"], 30000 / 1001)

    def test_reject_disguised_playlists_and_preserve_previous_output(self):
        dest = self.folder / "already.jpg"
        dest.write_bytes(b"previous")
        src = self.folder / "invalid.mp4"
        (self.folder / "clip.mp4").write_bytes(self.silent.read_bytes())
        for payload in ["ffconcat version 1.0\nfile 'clip.mp4'\n",
                        "#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nclip.mp4\n#EXT-X-ENDLIST\n"]:
            src.write_text(payload, encoding="ascii")
            with self.assertRaises(ValueError):
                media.inspect_file(src)
            with self.assertRaises(ValueError):
                media.thumbnail(src, dest)
            self.assertEqual(dest.read_bytes(), b"previous")

    def test_invalid_input_ranges(self):
        dest = self.folder / "out.mp4"
        for clips in [[], [(self.sound, 0, 1)] * 33, [(self.sound, -1, 1)], [(self.sound, 0.2, 0.2)],
                      [(self.sound, 0.5, float("nan"))], [(self.sound, 0.1, 2)]]:
            with self.assertRaises(ValueError):
                media.concat(clips, dest)
        with self.assertRaises(ValueError):
            media.capture(self.silent, dest, float("inf"))
        with self.assertRaises(ValueError):
            media.strip(self.silent, dest, count=0)
        self.assertFalse(dest.exists())
