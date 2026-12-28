"""仅使用模拟 HTTP 和临时目录，不读取本机凭证。"""

import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from PIL import Image

from server.providers import grsai


KEY = "mock-only-credential"
API = "https://grsai.dakka.com.cn/v1/api"
TASK = "6-f671fc51-d5d7-4eff-a1c7-26e612fe08ab"
URL = "https://file1.aitohumanize.com/file/sample.png"
RUNNING = {"status": "running", "id": TASK}


def spec(**changes):
    return {
        "model": "nano-banana-pro", "ratio": "16:9", "resolution": "2K",
        "duration": 0, "prompt": "清晨的城市", "inputs": [], **changes,
    }


def image_bytes(fmt, color):
    buffer = io.BytesIO()
    Image.new("RGB", (24, 16), color).save(buffer, format=fmt)
    return buffer.getvalue()


class GrsaiTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.responses = []
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        real_client = httpx.Client

        def transport(request):
            self.calls.append(request)
            response = self.responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        def offline_client(**kwargs):
            self.assertFalse(kwargs["trust_env"])
            self.assertFalse(kwargs["follow_redirects"])
            return real_client(transport=httpx.MockTransport(transport), **kwargs)

        self.enterContext(patch.object(grsai.httpx, "Client", side_effect=offline_client))

    def submit(self, request=None, files=None):
        return grsai.submit(KEY, request or spec(), files or [], "a" * 32)

    def test_offline_catalog_and_all_sizes(self):
        models = {model["id"]: model for model in grsai.catalog()}
        self.assertTrue({"nano-banana-pro", "nano-banana-2", "nano-banana-3", "gpt-image-2", "gpt-image-2-vip"} <= models.keys())
        self.assertFalse(self.calls)
        for name, entry in models.items():
            self.assertEqual(entry["provider"], "grsai")
            self.assertEqual(entry["kind"], "image")
            self.assertEqual(set(entry["resolutions"]), set(entry["prices"]))
            self.assertIn(entry["default_resolution"], entry["resolutions"])
            self.assertIn(entry["default_ratio"], entry["ratios"])
            self.assertIn("9:16", entry["ratios"])
            self.assertIn("16:9", entry["ratios"])
            for size in entry["resolutions"]:
                for ratio in entry["ratios"]:
                    with self.subTest(name=name, size=size, ratio=ratio):
                        self.responses.append(httpx.Response(200, json=RUNNING))
                        receipt = self.submit(spec(model=name, ratio=ratio, resolution=size))
                        self.assertEqual(receipt["status"], "running")
                        request = self.calls[-1]
                        self.assertEqual((request.method, str(request.url)), ("POST", API + "/generate"))
                        self.assertEqual(request.headers["Authorization"], "Bearer " + KEY)
                        body = json.loads(request.content)
                        self.assertEqual(body["model"], name)
                        self.assertEqual(body["replyType"], "async")
                        self.assertEqual(body["images"], [])
                        if name.startswith("nano-"):
                            self.assertEqual(body["imageSize"], size)
                            self.assertEqual(body["aspectRatio"], ratio)
                            self.assertNotIn("quality", body)
                        elif entry["resolutions"] == ["1K"]:
                            self.assertEqual(body["aspectRatio"], ratio)
                            self.assertEqual(body["quality"], "auto")
                            self.assertNotIn("imageSize", body)
                        else:
                            width, height = map(int, body["aspectRatio"].split("x"))
                            a, b = map(int, ratio.split(":"))
                            self.assertAlmostEqual(width / height, a / b, delta=0.01)
                            self.assertEqual((width % 16, height % 16), (0, 0))
                            self.assertTrue(655360 <= width * height <= 8294400)
                            self.assertIn(body["quality"], ("high", "max"))
                            if ratio == "9:16":
                                self.assertEqual(body["aspectRatio"], {
                                    "1K": "720x1280", "2K": "1152x2048", "4K": "2160x3840",
                                }[size])

    def test_refs_are_in_order_and_not_uploaded_separately(self):
        a, b = self.folder / "a.jpg", self.folder / "b.png"
        a.write_bytes(image_bytes("JPEG", "blue"))
        b.write_bytes(image_bytes("PNG", "red"))
        self.responses.append(httpx.Response(200, json={**RUNNING, "debug": KEY}))
        receipt = self.submit(spec(inputs=["b", "a"]), [b, a])
        self.assertEqual(len(self.calls), 1)
        body = json.loads(self.calls[0].content)
        self.assertEqual(body["images"], [
            "data:image/png;base64," + base64.b64encode(b.read_bytes()).decode(),
            "data:image/jpeg;base64," + base64.b64encode(a.read_bytes()).decode(),
        ])
        self.assertNotIn(KEY, json.dumps(receipt))
        self.assertNotIn("base64", json.dumps(receipt))

    def test_reject_before_post(self):
        for bad in (
            spec(model="unknown"), spec(ratio="8:1"), spec(model="gpt-image-2"),
            spec(prompt=" "), spec(duration=2), spec(inputs=["a"] * 15),
            spec(inputs=["missing"]), spec(resolution="8K"),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.submit(bad)
        broken = self.folder / "invalid.png"
        broken.write_bytes(b"invalid")
        with self.assertRaisesRegex(ValueError, "参考图"):
            self.submit(spec(inputs=["a"]), [broken])
        with self.assertRaisesRegex(ValueError, "密钥"):
            grsai.submit("fake\nheader", spec(), [], "a" * 32)
        self.assertFalse(self.calls)

    def test_preview_and_prepare_are_offline(self):
        path = self.folder / "ref.dat"
        path.write_bytes(image_bytes("WEBP", "red"))
        self.assertEqual(grsai.validate_files([path]), ["image/webp"])
        self.assertEqual(grsai.prepare(KEY, spec(inputs=["a"]), [path], "a" * 32), {})
        with patch.object(grsai, "_MB", 1), self.assertRaisesRegex(ValueError, "64 MB"):
            grsai.validate_files([path, path])
        path.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "参考图"):
            grsai.prepare(KEY, spec(inputs=["a"]), [path], "a" * 32)
        self.assertFalse(self.calls)

    def test_valid_remote_id_survives_a_partial_response(self):
        self.responses.extend([
            httpx.Response(200, json={"id": TASK}),
            httpx.Response(200, json={**RUNNING, "progress": 12}),
        ])
        receipt = self.submit()
        self.assertEqual(receipt["id"], TASK)
        self.assertEqual(receipt["status"], "queued")
        self.assertEqual(grsai.poll(KEY, receipt)["progress"], 12)
        self.assertEqual([r.method for r in self.calls], ["POST", "GET"])

    def test_poll_and_save_all_files_without_credentials(self):
        urls = [URL, "https://file4.aitohumanize.com/file/sample2.jpg?token=abc"]
        images = [image_bytes("PNG", "red"), image_bytes("JPEG", "blue")]
        self.responses.extend([
            httpx.Response(200, json={**RUNNING, "progress": 42}),
            httpx.Response(200, json={
                "status": "succeeded", "id": TASK, "results": [{"url": url} for url in urls],
            }),
            *(httpx.Response(200, content=img) for img in images),
        ])
        live = grsai.poll(KEY, RUNNING)
        self.assertEqual((live["status"], live["progress"]), ("running", 42))
        final = grsai.poll(KEY, live)
        self.assertEqual((final["status"], final["progress"]), ("completed", 100))
        files = grsai.download(KEY, final, self.folder)
        self.assertEqual([path.read_bytes() for path in files], images)
        self.assertEqual([path.suffix for path in files], [".png", ".jpg"])
        self.assertEqual(len(self.calls), 4)
        for request in self.calls[:2]:
            self.assertEqual((request.method, str(request.url)), ("GET", API + "/result?id=" + TASK))
            self.assertEqual(request.headers["Authorization"], "Bearer " + KEY)
        for request in self.calls[2:]:
            self.assertNotIn("Authorization", request.headers)
            self.assertNotIn("cookie", request.headers)

    def test_submit_uncertain_never_repeats_the_post(self):
        for response in (
            httpx.ReadTimeout(KEY), httpx.Response(302, headers={"Location": "https://example.org"}),
            httpx.Response(504), httpx.Response(200, content=b"<html>"), httpx.Response(200, json={}),
        ):
            with self.subTest(response=response):
                self.responses.append(response)
                before = len(self.calls)
                receipt = self.submit()
                self.assertEqual(receipt["status"], "unknown")
                self.assertNotIn(KEY, str(receipt))
                self.assertEqual(len(self.calls), before + 1)

    def test_safe_error_messages(self):
        for code, status, error, match in (
            (401, "failed", "", "密钥"), (400, "failed", "insufficient balance", "积分"),
            (400, "violation", "", "审核"), (200, "failed", "generate failed", "失败"),
            (429, "failed", "", "频繁"),
        ):
            with self.subTest(code=code, status=status):
                data = {"status": status, "error": error + KEY + URL, "private": KEY}
                self.responses.append(httpx.Response(code, json=data))
                receipt = self.submit()
                self.assertEqual(receipt["status"], "failed")
                self.assertIn(match, receipt["message"])
                self.assertNotIn(KEY, str(receipt))
                self.assertNotIn(URL, str(receipt))

    def test_interrupted_poll_does_not_discard_receipt(self):
        for response in (
            httpx.ReadTimeout(KEY), httpx.Response(429), httpx.Response(503),
            httpx.Response(200, json={**RUNNING, "id": "different"}),
            httpx.Response(200, json={"status": "succeeded", "id": TASK, "results": []}),
        ):
            self.responses.append(response)
            receipt = dict(RUNNING)
            with self.assertRaises(ValueError) as raised:
                grsai.poll(KEY, receipt)
            self.assertNotIn(KEY, str(raised.exception))
            self.assertEqual(receipt, RUNNING)
        self.assertTrue(all(call.method == "GET" for call in self.calls))

    def test_bad_url_does_not_contact_any_host(self):
        for url in (
            "http://file1.aitohumanize.com/file/x.png", "https://localhost/x.png",
            "https://file1.aitohumanize.com.bad.example/file/x.png",
            "https://file1.aitohumanize.com@localhost/file/x.png",
            "https://file1.aitohumanize.com:8443/file/x.png",
            "https://file1.aitohumanize.com/file/../secret", URL + "?token=" + KEY,
        ):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "受信"):
                grsai.download(KEY, {"urls": [URL, url]}, self.folder)
        self.assertFalse(self.calls)

    def test_no_redirect_no_partial_files(self):
        for bad in (
            httpx.Response(302, headers={"Location": "https://localhost/x"}),
            httpx.Response(200, content=b"not an image"), httpx.ReadTimeout(KEY),
        ):
            self.responses.extend([httpx.Response(200, content=image_bytes("PNG", "red")), bad])
            with self.assertRaises(ValueError) as raised:
                grsai.download(KEY, {"urls": [URL, URL]}, self.folder)
            self.assertNotIn(KEY, str(raised.exception))
            self.assertFalse(list(self.folder.iterdir()))
        self.assertEqual(len(self.calls), 6)
