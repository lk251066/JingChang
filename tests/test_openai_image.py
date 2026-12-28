"""所有配置、凭据、HTTP 回应及图片均为离线测试数据。"""

import base64
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from PIL import Image

from server.providers import openai_image as adapter


KEY = "test-only-credential"
JOB = "a" * 32
BASE = "JINGCHANG_OPENAI_BASE_URL"
PIN = "JINGCHANG_OPENAI_ALLOWED_ORIGIN"
CDN = "JINGCHANG_OPENAI_DOWNLOAD_ORIGINS"
MODEL = "JINGCHANG_OPENAI_MODEL"
LINK = "https://cdn.example.org/image?id=one&sig=temporary"


def picture(fmt="PNG"):
    data = BytesIO()
    Image.new("RGB", (16, 16), "red").save(data, fmt)
    return data.getvalue()


def inline():
    return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(picture()).decode()}]})


def by_url(url=LINK):
    return httpx.Response(200, json={"data": [{"url": url}]}, headers={"Set-Cookie": "session=private"})


class OpenAIImageTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dst = self.folder / "results"
        self.config = {}
        self.enterContext(patch.object(adapter, "getenv", side_effect=self.config.get))
        self.spec = dict(model="openai-image", prompt="远方的灯塔", ratio="16:9", resolution="1K",
                         inputs=[], duration=0, _workdir=str(self.folder))
        self.calls = []
        self.responses = []
        real = httpx.Client

        def respond(request):
            self.calls.append(request)
            result = self.responses.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        def offline(**kwargs):
            self.assertFalse(kwargs["trust_env"])
            self.assertFalse(kwargs["follow_redirects"])
            return real(transport=httpx.MockTransport(respond), **kwargs)

        self.enterContext(patch.object(adapter.httpx, "Client", side_effect=offline))

    def prepared(self, files=()):
        spec = {**self.spec, "inputs": [str(i) for i in range(len(files))]}
        self.assertIsNone(adapter.quote(KEY, spec))
        spec["_prepared"] = adapter.prepare(KEY, spec, files, JOB)
        return spec

    def submit(self, response, files=()):
        self.responses.append(response)
        return adapter.submit(KEY, self.prepared(files), files, JOB)

    def test_offline_preview_and_catalog(self):
        model, = adapter.catalog()
        self.assertEqual((model["id"], model["provider"]), ("openai-image", "openai_image"))
        self.assertEqual(model["prices"], {})
        self.assertEqual(model["max_inputs"], 16)
        self.assertEqual(model["source_label"], "OpenAI 官方")
        for ratio in model["ratios"]:
            adapter.validate(dict(self.spec, ratio=ratio))
        self.config.update({BASE: "https://images.example.org/v1", PIN: "https://images.example.org", MODEL: "org/model"})
        spec = self.prepared()
        info = json.dumps([spec, adapter.catalog()])
        for secret in (KEY, "images.example.org", "org/model"):
            self.assertNotIn(secret, info)
        self.assertEqual(adapter.catalog()[0]["source_label"], "自定义 HTTPS 接口")
        self.assertFalse(self.calls)

    def test_rejects_invalid_parameters_and_broken_inputs(self):
        for param in (dict(model="other"), dict(resolution="4K"), dict(ratio="3:1"), dict(duration=1),
                      dict(prompt=" "), dict(prompt="文" * 32001), dict(inputs=[""]), dict(inputs=["a"] * 17)):
            with self.assertRaises(ValueError):
                adapter.quote(KEY, dict(self.spec, **param))
        for key in ("", "\n", "key with spaces"):
            with self.assertRaises(ValueError):
                adapter.quote(key, self.spec.copy())
        path = self.folder / "bad.png"
        for raw in (b"<html>", picture()[:32], picture("GIF")):
            path.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.prepared([path])
        self.assertFalse(self.calls)

    def test_confirmation_required_and_bound_to_config(self):
        with self.assertRaises(ValueError):
            adapter.prepare(KEY, self.spec, [], JOB)
        spec = self.prepared()
        for payload, key, jid in [(spec, KEY, "b" * 32), (spec, "new-account", JOB),
                                  (dict(spec, prompt="changed"), KEY, JOB), (dict(spec, _prepared={}), KEY, JOB)]:
            with self.assertRaises(ValueError):
                adapter.submit(key, payload, [], jid)
        for name, value in ((BASE, "http://127.0.0.1:9999/v1"), (MODEL, "changed"), (CDN, "https://cdn.example.org")):
            self.config.clear()
            self.config[name] = value
            with self.assertRaises(ValueError):
                adapter.quote(KEY, spec)
            with self.assertRaises(ValueError):
                adapter.submit(KEY, spec, [], JOB)
        self.assertFalse(self.calls)

    def test_no_url_confusion_or_unpinned_service(self):
        host = "https://images.example.org"
        for url, pin in [
            ("", ""), (host + "/v1", ""), (host + ":8443/v1", host), (host + ".other.org/v1", host),
            (host + "/v1?secret=value", host), (host + "/../v1", host), (host + "/v1#x", host),
            ("http://images.example.org/v1", "http://images.example.org"),
            ("https://api.openai.com@images.example.org/v1", host),
            ("https://api.openai.com\\@images.example.org/v1", host),
            ("http://127.0.0.1.evil.example.org/v1", ""), ("http://localhost:99999/v1", ""),
            ("https://api.openai.com/v1", host), ("http://169.254.169.254/v1", ""),
        ]:
            self.config.update({BASE: url, PIN: pin})
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.prepared()
            self.assertEqual(adapter.catalog()[0]["source_label"], "请检查接口配置")
        self.assertFalse(self.calls)

    def test_generate_once_and_reuse_file(self):
        receipt = self.submit(inline())
        self.assertEqual(receipt["status"], "completed")
        self.assertNotIn("b64", json.dumps(receipt))
        for _ in range(2):
            path, = adapter.download(KEY, receipt, self.dst)
            self.assertEqual(path.parent, self.dst)
            self.assertEqual(path.read_bytes(), picture())
        req, = self.calls
        self.assertEqual(str(req.url), "https://api.openai.com/v1/images/generations")
        self.assertEqual(req.headers["Authorization"], "Bearer " + KEY)
        self.assertEqual(json.loads(req.content), {"model": "gpt-image-2.6-flare", "prompt": self.spec["prompt"],
                                                   "size": "1536x864", "n": 1})

    def test_edit_one_file_via_loopback(self):
        self.config.update({BASE: "http://localhost:9090/v1/", MODEL: "org/local"})
        a = self.folder / "private-name.png"
        a.write_bytes(picture())
        self.assertEqual(adapter.catalog()[0]["source_label"], "本机回环接口")
        self.submit(inline(), [a])
        req, = self.calls
        self.assertEqual(str(req.url), "http://127.0.0.1:9090/v1/images/edits")
        self.assertIn(b'name="image"; filename="image-01.png"', req.content)
        self.assertIn(b"org/local", req.content)
        self.assertNotIn(b"private-name", req.content)

    def test_multiple_images_in_order_to_pinned_service(self):
        origin = "https://images.example.org:8443"
        self.config.update({BASE: origin + "/api/v1", PIN: origin, MODEL: "org/model:1"})
        a, b = self.folder / "a", self.folder / "b"
        a.write_bytes(picture("JPEG"))
        b.write_bytes(picture())
        self.submit(inline(), [a, b])
        req, = self.calls
        self.assertEqual(str(req.url), origin + "/api/v1/images/edits")
        self.assertEqual(req.content.count(b'name="image[]"'), 2)
        self.assertIn(b"image/jpeg", req.content)
        self.assertLess(req.content.index(a.read_bytes()), req.content.index(b.read_bytes()))

    def test_untrusted_download_or_key_echo_never_requested(self):
        self.config[CDN] = "https://cdn.example.org"
        for url in ("http://127.0.0.1/file", "file:///tmp/file", "//other.example.org/file", "https://cdn.example.org.other.org/file",
                    "https://cdn.example.org:8443/file", "https://cdn.example.org@other.org/file",
                    "https://cdn.example.org/x?token=" + KEY.replace("-", "%2D"), "https://cdn.example.org/#x"):
            with self.subTest(url=url):
                self.assertEqual(self.submit(by_url(url))["status"], "unknown")
        self.assertTrue(all(req.method == "POST" for req in self.calls))
        self.assertFalse((self.folder / ".openai-download").exists())

    def test_local_image_path_never_inherits_bearer_or_cookie(self):
        self.config[BASE] = "http://[::1]:8080/api/v1"
        receipt = self.submit(by_url("/outputs/result.webp"))
        self.responses.append(httpx.Response(200, content=picture("WEBP")))
        path, = adapter.download(KEY, receipt, self.dst)
        self.assertEqual(path.suffix, ".webp")
        post, get = self.calls
        self.assertEqual(str(get.url), "http://[::1]:8080/outputs/result.webp")
        self.assertIn("authorization", post.headers)
        self.assertNotIn("authorization", get.headers)
        self.assertNotIn("cookie", get.headers)

    def test_retry_download_without_forwarding_credentials_or_reposting(self):
        self.config[CDN] = "https://cdn.example.org"
        receipt = self.submit(by_url())
        self.assertEqual(receipt["status"], "completed")
        self.assertNotIn("temporary", json.dumps(receipt))
        self.responses.extend([
            httpx.Response(302, headers={"Location": "https://other.example.org/x"}),
            httpx.Response(200, content=b"not a picture"),
            httpx.Response(200, headers={"Content-Length": str(40 * 1024**2)}),
            httpx.Response(200, content=picture("JPEG")),
        ])
        for _ in range(3):
            with self.assertRaises(ValueError):
                adapter.download(KEY, receipt, self.dst)
        dest, = adapter.download(KEY, receipt, self.dst)
        self.assertEqual(dest.suffix, ".jpg")
        self.assertFalse((self.folder / ".openai-download").exists())
        self.assertEqual([req.method for req in self.calls], ["POST", "GET", "GET", "GET", "GET"])
        for req in self.calls[1:]:
            self.assertEqual(str(req.url), LINK)
            self.assertNotIn("authorization", req.headers)
            self.assertNotIn("cookie", req.headers)

    def test_check_download_policy_again_before_network(self):
        self.config[CDN] = "https://cdn.example.org"
        receipt = self.submit(by_url())
        self.config.clear()
        with self.assertRaises(ValueError):
            adapter.download(KEY, receipt, self.dst)
        self.assertEqual(len(self.calls), 1)

    def test_post_errors_redact_and_do_not_retry(self):
        for response, status in [
            (httpx.Response(401, text=KEY), "failed"), (httpx.Response(429, text=KEY), "failed"),
            (httpx.Response(307, headers={"Location": LINK}), "unknown"),
            (httpx.Response(500, text=KEY), "unknown"), (httpx.ReadTimeout(KEY), "unknown"),
            (httpx.Response(200, json={"data": [{"b64_json": "broken!"}]}), "unknown"),
            (httpx.Response(200, json={"data": []}), "unknown"),
            (httpx.Response(200, headers={"Content-Length": str(50 * 1024**2)}), "unknown"),
        ]:
            self.calls.clear()
            receipt = self.submit(response)
            self.assertEqual(receipt["status"], status)
            self.assertNotIn(KEY, json.dumps(receipt))
            self.assertNotIn(LINK, json.dumps(receipt))
            self.assertEqual(len(self.calls), 1)
