"""只用本地合成素材与 MockTransport，绝不请求实际服务。"""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from PIL import Image

from server.providers import mxb_video as video


REQUEST = "abcd" * 8
KEY = "fake-test-token"
TASK = "task_video_123"
B = "kling-v4.5-preview-line-b1080"
T = "kling-v4.5-preview-line-t"
BASE = "kling-v4.5-preview"
SEED = "seedance-2.6-flash-line-p"
API = "https://api.manxiaobai.online"
URL = API + "/v1/video-inputs/" + "c" * 64
MP4 = b"\x00\x00\x00\x20ftypisom" + bytes(600000)


def reply(data, code=200, **headers):
    return httpx.Response(code, json=data, headers=headers)


class VideoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.spec = dict(model=B, ratio="21:9", resolution="1080p", duration=45, prompt="山间的雾散开。",
                         inputs=["first"], _workdir=str(self.folder))
        self.text = dict(self.spec, model=T, ratio="4:3", duration=15, resolution="480p", inputs=[])
        self.receipt = dict(model=B, task_id=TASK, request_id=REQUEST, status="completed")
        self.calls = []
        self.responses = []

        def handle(request):
            self.calls.append(request)
            self.assertTrue(self.responses, f"意外请求 {request.method} {request.url.path}")
            response = self.responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        def client():
            return httpx.Client(transport=httpx.MockTransport(handle), follow_redirects=False)

        mock = patch.object(video, "_client", client)
        mock.start()
        self.addCleanup(mock.stop)

    def frame(self, name="first.png", size=(84, 36)):
        file = self.folder / name
        Image.new("RGB", size, (10, 20, 30)).save(file)
        return file

    def test_offline_catalog_and_bounds(self):
        catalog = video.catalog()
        self.assertEqual([m["id"] for m in catalog], [B, T, BASE, SEED])
        self.assertEqual(catalog[0]["default_duration"], 45)
        self.assertEqual(catalog[0]["default_resolution"], "1080p")
        self.assertEqual(catalog[0]["durations"], list(range(3, 46)))
        self.assertEqual(catalog[1]["durations"], list(range(4, 30)))
        self.assertFalse(catalog[2]["allows_last"])
        self.assertEqual(catalog[3]["prices"], {})
        for m in catalog:
            self.assertEqual((m["provider"], m["kind"]), ("mxb_video", "video"))
            for n in range(m["min_inputs"], m["max_inputs"] + 1):
                video.validate(dict(self.spec, model=m["id"], duration=m["default_duration"],
                                    resolution=m["default_resolution"], ratio=m["default_ratio"], inputs=["id"] * n))
        catalog[0]["ratios"].clear()
        self.assertIn("21:9", video.catalog()[0]["ratios"])
        for spec in [dict(self.spec, inputs=[]), dict(self.spec, inputs=["", "last"]),
                     dict(self.spec, duration=46), dict(self.spec, duration=3.0), dict(self.spec, resolution="720p"),
                     dict(self.text, duration=3), dict(self.text, ratio="21:9"), dict(self.text, duration=30),
                     dict(self.text, model=BASE, duration=16, ratio="16:9", inputs=["1", "2"])]:
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                video.validate(spec)
        self.assertFalse(self.calls)

    def test_quote_only_public_get_with_group_and_billing_guards(self):
        for model, resolution, seconds, expected in [(B, "480p", 3, 1.30), (B, "1080p", 45, 2.80),
                                                     (T, "480p", 29, 2), (BASE, "480p", 16, 0.10),
                                                     (SEED, "720p", 5, 0.40), (SEED, "1080p", 30, 10.20)]:
            spec = dict(self.spec, model=model, ratio="16:9", duration=seconds, resolution=resolution)
            group = "即梦官渠速刷分组" if model == SEED else "视频分组"
            item = dict(model_name=model, enable_groups=[group], billing_mode="tiered_expr",
                        billing_expr=video._BILLING[model])
            result = dict(success=True, group_ratio={group: 1}, usable_group={group: ""}, data=[item])
            self.responses.append(reply(result))
            self.assertEqual(video.quote(KEY, spec), expected)
        self.responses.extend([reply(dict(result, group_ratio={group: 2})),
                               reply(dict(result, data=[dict(item, billing_expr='tier("request", 99)')])),
                               reply(dict(result, data=[dict(item, group_model_prices={group: 12})])),
                               reply({"success": False}, 500)])
        for _ in range(4):
            with self.assertRaises(ValueError):
                video.quote(KEY, spec)
        for call in self.calls:
            self.assertEqual((call.method, str(call.url)), ("GET", API + "/api/pricing"))
            self.assertNotIn("Authorization", call.headers)
            self.assertEqual(call.content, b"")

    def test_prepare_resume_upload_submit_and_poll(self):
        first, last = self.frame(), self.frame("last.jpg")
        spec = dict(self.spec, inputs=["a", "b"])
        self.responses.extend([
            reply({"data": [{"id": B}]}),
            reply({"id": "upload_a", "offset": 8, "chunk_bytes": 16}),
            reply({"offset": 24}), reply({"url": URL}),
            reply({"url": URL + "b"}),
            reply({"request_id": REQUEST, "state": "dispatching"}, 202, **{"Retry-After": "11"}),
            reply({"state": "unconfirmed", "remote_id": TASK, "next_action": "check_task"}),
            reply({"id": TASK, "model": B, "status": "in_progress", "progress": 0}),
            reply({"id": TASK, "status": "completed", "official_video_url": "https://example.invalid/private"}),
        ])
        spec["_prepared"] = video.prepare(KEY, spec, [first, last], REQUEST)
        self.assertEqual([call.method for call in self.calls], ["GET", "POST", "PUT", "PUT", "POST"])
        self.assertEqual(self.calls[0].url.path, "/v1/models")
        self.assertEqual(json.loads(self.calls[1].content), dict(mime="image/png", bytes=first.stat().st_size,
                                                               sha256=hashlib.sha256(first.read_bytes()).hexdigest()))
        self.assertEqual(self.calls[2].content, first.read_bytes()[8:24])
        self.assertEqual(self.calls[3].url.path, "/v1/video-uploads/upload_a/24")
        self.assertEqual(self.calls[3].headers["Content-Type"], "application/octet-stream")
        self.assertEqual(json.loads(self.calls[4].content)["mime"], "image/jpeg")
        receipt = video.submit(KEY, spec, [first, last], REQUEST)
        self.assertEqual((receipt["status"], receipt["retry_after"]), ("queued", 11))
        self.assertEqual(self.calls[5].url.path, "/v1/videos/requests/" + REQUEST)
        self.assertEqual(json.loads(self.calls[5].content), {
            "prompt": spec["prompt"], "model": B, "duration": 45, "resolution": "1080p", "aspect_ratio": "21:9",
            "media": [{"role": "first_frame", "url": URL}, {"role": "last_frame", "url": URL + "b"}],
        })
        receipt = video.poll(KEY, receipt)
        self.assertEqual(receipt["task_id"], TASK)
        receipt = video.poll(KEY, receipt)
        self.assertEqual((receipt["status"], receipt["progress"]), ("running", 0))
        receipt = video.poll(KEY, receipt)
        self.assertEqual((receipt["status"], receipt["progress"]), ("completed", 100))
        self.assertNotIn("https", json.dumps(receipt))
        self.assertNotIn(KEY, json.dumps(receipt))
        self.assertTrue(all(req.headers["Authorization"] == "Bearer " + KEY for req in self.calls))
        self.assertFalse(self.responses)

    def test_preflight_rejects_bad_frame_permission_and_stalled_upload(self):
        vertical = self.frame(size=(32, 64))
        with self.assertRaisesRegex(ValueError, "方向"):
            video.prepare(KEY, self.spec, [vertical], REQUEST)
        self.assertFalse(self.calls)
        first = self.frame()
        self.responses.extend([reply({"data": []}), reply({"data": [{"id": B}]}),
                               reply({"id": "up", "offset": 0, "chunk_bytes": 8}), reply({"offset": 0})])
        with self.assertRaisesRegex(ValueError, "权限"):
            video.prepare(KEY, self.spec, [first], REQUEST)
        with self.assertRaisesRegex(ValueError, "进度"):
            video.prepare(KEY, self.spec, [first], REQUEST)
        self.assertFalse(any("/videos/requests" in req.url.path for req in self.calls))

    def test_changed_frame_and_redirect_are_blocked_before_upload(self):
        first = self.frame()
        self.responses.extend([reply({"data": [{"id": B}]}),
                               httpx.Response(302, headers={"Location": "https://openpix.cc/models"})])
        with self.assertRaisesRegex(ValueError, "变化"):
            video.prepare(KEY, dict(self.spec, _hashes=["a" * 64]), [first], REQUEST)
        with self.assertRaisesRegex(ValueError, "权限"):
            video.prepare(KEY, self.spec, [first], REQUEST)
        self.assertEqual([str(call.url) for call in self.calls], [API + "/v1/models"] * 2)

    def test_all_supported_frame_counts_send_only_documented_fields(self):
        first, last = self.frame(), self.frame("last.webp")
        case = 0
        for m in video.catalog():
            for count in range(m["min_inputs"], m["max_inputs"] + 1):
                with self.subTest(model=m["id"], frames=count):
                    case += 1
                    rid = f"{case:032x}"
                    workdir = self.folder / rid
                    workdir.mkdir()
                    files = [first, last][:count]
                    spec = dict(self.spec, model=m["id"], ratio="16:9", resolution=m["default_resolution"],
                                duration=m["default_duration"], inputs=["a", "b"][:count], _workdir=str(workdir),
                                _hashes=[hashlib.sha256(f.read_bytes()).hexdigest() for f in files])
                    self.responses.append(reply({"data": [{"id": m["id"]}]}))
                    self.responses.extend(reply({"url": URL}) for _ in files)
                    self.responses.append(reply({"state": "accepted", "remote_id": TASK}))
                    spec["_prepared"] = video.prepare(KEY, spec, files, rid)
                    self.assertEqual(video.submit(KEY, spec, files, rid)["task_id"], TASK)
                    payload = json.loads(self.calls[-1].content)
                    expected_fields = {"model", "duration", "resolution", "prompt"}
                    if not count or m["id"] == B:
                        expected_fields.add("aspect_ratio")
                    if count:
                        expected_fields.add("media")
                    self.assertEqual(set(payload), expected_fields)
                    self.assertEqual([x["role"] for x in payload.get("media", [])],
                                     ["first_frame", "last_frame"][:count])
                    self.assertEqual(self.calls[-1].url.path, "/v1/videos/requests/" + rid)

    def test_text_only_timeout_and_repeated_submit_recover_with_get(self):
        self.responses.extend([httpx.ReadTimeout("private"), reply({"state": "accepted", "task_id": TASK}),
                               reply({"state": "unknown"})])
        first = video.submit(KEY, self.text, [], REQUEST)
        self.assertEqual(first["status"], "queued")
        self.assertEqual(json.loads(self.calls[0].content), dict(prompt=self.text["prompt"], model=T, duration=15,
                                                               resolution="480p", aspect_ratio="4:3"))
        resumed = video.submit(KEY, self.text, [], REQUEST)
        self.assertEqual(resumed["task_id"], TASK)
        self.assertEqual(video.recover(KEY, self.text, REQUEST)["status"], "unknown")
        self.assertEqual([call.method for call in self.calls], ["POST", "GET", "GET"])
        self.assertEqual(len({call.url for call in self.calls}), 1)
        with self.assertRaises(ValueError):
            video.submit(KEY, self.text, [], "f" * 32)

    def test_frame_mode_follows_first_frame_and_rejects_wrong_upload(self):
        spec = dict(self.text, inputs=["frame"])
        first = self.frame()
        for media in ([], [{"role": "last_frame", "url": URL}], [{"role": "first_frame", "url": "https://example.invalid"}]):
            spec["_prepared"] = dict(request_id=REQUEST, media=media)
            with self.assertRaises(ValueError):
                video.submit(KEY, spec, [first], REQUEST)
        self.assertFalse(self.calls)
        spec["_prepared"] = dict(request_id=REQUEST, media=[{"role": "first_frame", "url": URL}])
        self.responses.append(reply({"state": "unconfirmed", "error": {"data": {"task_id": TASK}}}, 409))
        result = video.submit(KEY, spec, [first], REQUEST)
        self.assertEqual(result["task_id"], TASK)
        self.assertNotIn("aspect_ratio", json.loads(self.calls[0].content))

    def test_rejected_or_uncertain_order_and_task_mismatch(self):
        self.responses.extend([
            reply({"state": "rejected", "billing_status": "refunded", "remote_id": TASK, "message": KEY}),
            reply({"state": "unconfirmed", "next_action": "check_receipt"}),
            reply({"state": "unconfirmed", "message": KEY}),
            reply({"request_id": "other", "remote_id": TASK}),
            reply({"id": "other", "status": "completed"}), reply({"id": TASK, "model": T, "status": "completed"}),
            reply({}, 429, **{"Retry-After": "43"}),
            reply({"id": TASK, "status": "failed", "error": {"message": KEY}}),
        ])
        failed = video.recover(KEY, self.spec, REQUEST)
        self.assertEqual(failed["status"], "failed")
        self.assertIn("退款", failed["message"])
        self.assertNotIn(KEY, str(failed))
        for expected in ("queued", "unknown", "unknown"):
            self.assertEqual(video.recover(KEY, self.spec, REQUEST)["status"], expected)
        for _ in range(2):
            self.assertEqual(video.poll(KEY, self.receipt)["status"], "unknown")
        self.assertEqual(video.poll(KEY, self.receipt)["retry_after"], 43)
        failed = video.poll(KEY, self.receipt)
        self.assertEqual(failed["status"], "failed")
        self.assertNotIn(KEY, str(failed))
        self.assertNotIn("已退款", str(failed))
        self.assertTrue(all(call.method == "GET" for call in self.calls))

    def test_streaming_download_interrupt_resume_redirect_without_credentials(self):
        self.responses.append(httpx.Response(200, headers={"Content-Length": str(len(MP4))}, content=MP4[:300000]))
        with self.assertRaisesRegex(ValueError, "中断"):
            video.download(KEY, self.receipt, self.folder)
        self.assertFalse(list(self.folder.glob("*.mp4")))
        self.responses.extend([
            httpx.Response(302, headers={"Location": "https://openpix.cc/object", "Set-Cookie": "session=secret"}),
            httpx.Response(206, headers={"Content-Range": f"bytes 300000-{len(MP4)-1}/{len(MP4)}"},
                           content=MP4[300000:]),
        ])
        path, = video.download(KEY, self.receipt, self.folder)
        self.assertEqual(path.read_bytes(), MP4)
        self.assertFalse(list(self.folder.glob("*.part")))
        self.assertEqual(self.calls[0].url.path, "/v1/videos/" + TASK + "/content")
        self.assertEqual(self.calls[0].headers["Authorization"], "Bearer " + KEY)
        for req in self.calls[1:]:
            self.assertEqual(req.headers["Range"], "bytes=300000-")
        self.assertNotIn("Authorization", self.calls[-1].headers)
        self.assertNotIn("Cookie", self.calls[-1].headers)

    def test_download_200_resets_stale_range_and_416_retries_from_start(self):
        self.responses.extend([httpx.Response(206, headers={"Content-Range": f"bytes 0-19999/{len(MP4)}"},
                                              content=MP4[:20000]),
                               httpx.Response(200, content=MP4)])
        path, = video.download(KEY, self.receipt, self.folder)
        self.assertEqual(path.read_bytes(), MP4)
        self.assertEqual(self.calls[1].headers["Range"], "bytes=20000-")
        (self.folder / f"mxb-{TASK}.mp4.part").write_bytes(MP4[:15000])
        self.responses.extend([httpx.Response(416), httpx.Response(200, content=MP4)])
        path, = video.download(KEY, self.receipt, self.folder)
        self.assertNotIn("Range", self.calls[-1].headers)
        self.assertEqual(path.read_bytes(), MP4)

    def test_download_rejects_bad_content_and_unsafe_paths(self):
        for response in (httpx.Response(302, headers={"Location": "https://127.0.0.1/private"}),
                         httpx.Response(302, headers={"Location": "http://openpix.cc/video"}),
                         httpx.Response(206, headers={"Content-Range": "bytes 20-29/50"}, content=b"x" * 10),
                         httpx.Response(200, headers={"Content-Type": "text/html"}, content=MP4),
                         httpx.Response(200, headers={"Content-Length": str(513 * 1024**2)}, content=b"x"),
                         httpx.Response(200, content=b"bad!" * 5000)):
            self.responses.append(response)
            with self.assertRaises(ValueError):
                video.download(KEY, self.receipt, self.folder)
        with self.assertRaises(ValueError):
            video.download(KEY, dict(self.receipt, task_id="../tasks"), self.folder)
        with self.assertRaises(ValueError):
            video.recover(KEY, self.spec, "../injection")
        self.assertFalse(list(self.folder.glob("*.mp4")))
