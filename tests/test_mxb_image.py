"""使用内存 HTTP 传输和临时图片，禁止联网。"""

import base64
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from PIL import Image

from server.providers import mxb_image as provider


RID = "abcd0123" * 4
TASK = "imgtask_01"
REQUEST = f"/v1/images/requests/{RID}"
KEY = "offline-fixture"
ACCEPTED = {"receipt_status": "accepted", "task_id": TASK, "poll_url": "https://invalid.example"}
DONE = {"request_id": RID, "task_id": TASK, "status": "completed"}


def spec(**kwargs):
    return dict({"model": "mxb-gpt-image-2", "resolution": "2K", "ratio": "16:9",
                 "duration": 0, "prompt": "青色瓷杯", "inputs": []}, **kwargs)


def sample(fmt="PNG", color="blue"):
    buffer = BytesIO()
    Image.new("RGB", (19, 12), color).save(buffer, fmt)
    return buffer.getvalue()


class MxbImageTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.replies = []
        self.requests = []
        transport = httpx.MockTransport(self.respond)
        initialize = httpx.Client.__init__

        def offline(client, *args, **kwargs):
            kwargs.update(transport=transport, trust_env=False)
            initialize(client, *args, **kwargs)

        self.enterContext(patch.object(httpx.Client, "__init__", offline))

    def job(self, **kwargs):
        workdir = self.folder / f"job-{len(self.requests)}"
        workdir.mkdir()
        return spec(_workdir=str(workdir), **kwargs)

    def respond(self, request):
        self.requests.append(request)
        self.assertTrue(self.replies, "出现未预期的请求")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, dict):
            return httpx.Response(200, json=reply)
        return reply

    def test_catalog_and_constraints_are_offline(self):
        models = {m["id"]: m for m in provider.catalog()}
        self.assertEqual(len(models), 7)
        for model in models.values():
            self.assertEqual((model["kind"], model["provider"]), ("image", "mxb_image"))
            provider.validate(spec(model=model["id"], ratio=model["default_ratio"],
                                   resolution=model["default_resolution"], inputs=["ref"] * model["max_inputs"]))
            with self.assertRaises(ValueError):
                provider.validate(spec(model=model["id"], ratio=model["default_ratio"],
                                       inputs=["ref"] * (model["max_inputs"] + 1)))
        self.assertEqual(models["mxb-gpt-image-2"]["prices"], {})
        seedream = models["mxb-seedream-5.5"]
        self.assertEqual((seedream["max_inputs"], len(seedream["ratios"])), (10, 17))
        self.assertEqual(seedream["prices"]["1.5K"], 0.06)
        self.assertEqual(models["mxb-gpt-image-2.6-flare"]["max_inputs"], 14)
        for fields in ({"model": "mxb-seedream-5.0"}, {"model": "mxb-kolors-4.0", "ratio": "4:3"},
                       {"model": "mxb-seedream-5.5", "resolution": "4K"},
                       {"prompt": " "}, {"duration": 2}, {"inputs": ["missing"]}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                provider.submit(KEY, spec(**fields), [], RID)
        self.assertEqual(self.requests, [])

    def test_permission_check_sends_no_prompt_or_image(self):
        self.replies = [{"data": [{"id": "gpt-image-2"}]}, {"data": []},
                        httpx.Response(307, headers={"location": "https://invalid.example"})]
        self.assertEqual(provider.prepare(KEY, spec(), [], RID), {})
        for _ in range(2):
            with self.assertRaises(ValueError):
                provider.prepare(KEY, spec(), [], RID)
        self.assertEqual(len(self.requests), 3)
        for req in self.requests:
            self.assertEqual((req.method, str(req.url), req.content),
                             ("GET", "https://api.manxiaobai.online/v1/images/models", b""))

    def test_text_generation_parameter_variants(self):
        for model, ratio, params in (
            ("gpt-image-2", "16:9", {"aspect_ratio": "16:9", "resolution": "2K"}),
            ("gpt-image-2.5-flare", "9:16", {"aspect_ratio": "9:16", "resolution": "2K"}),
            ("gpt-image-2.6-sunburst", "1:3", {"size": "1:3", "resolution": "2K"}),
            ("seedream-5.5", "10:1", {"size": "10:1", "resolution": "2K"}),
            ("kolors-4.0", "auto", {"size": "auto", "resolution": "2k"}),
        ):
            with self.subTest(model=model):
                self.replies.append(httpx.Response(202, json=ACCEPTED))
                receipt = provider.submit(KEY, self.job(model="mxb-" + model, ratio=ratio), [], RID)
                self.assertEqual((receipt["status"], receipt["task_id"]), ("queued", TASK))
                req = self.requests[-1]
                self.assertEqual((req.method, req.url.path), ("POST", REQUEST))
                self.assertEqual(req.headers["Authorization"], "Bearer " + KEY)
                self.assertEqual(json.loads(req.content), {"model": model, "prompt": "青色瓷杯", "n": 1, **params})
                self.assertNotIn(KEY, json.dumps(receipt))
                self.assertNotIn("poll_url", receipt)

    def test_local_references_preserve_order_and_detect_content(self):
        first = self.folder / "private-name.png"
        second = self.folder / "private-name.jpg"
        first.write_bytes(sample("JPEG"))
        second.write_bytes(sample("PNG", "red"))
        self.replies = [ACCEPTED]
        provider.submit(KEY, self.job(model="mxb-seedream-5.5", resolution="1.5K",
                                      inputs=["one", "two"]), [first, second], RID)
        request, = self.requests
        self.assertTrue(request.headers["content-type"].startswith("multipart/form-data; boundary="))
        self.assertEqual(request.content.count(b'name="image[]"'), 2)
        self.assertLess(request.content.index(first.read_bytes()), request.content.index(second.read_bytes()))
        self.assertIn(b"image/jpeg", request.content)
        self.assertIn(b"image/png", request.content)
        self.assertIn(b"1.5K", request.content)
        self.assertNotIn(b"private-name", request.content)
        self.assertNotIn(b"quality", request.content)

    def test_unreadable_reference_cannot_become_text_only(self):
        file = self.folder / "broken.png"
        file.write_bytes(b"<html>bad</html>")
        with self.assertRaisesRegex(ValueError, "参考图"):
            provider.submit(KEY, spec(inputs=["one"]), [file], RID)
        with self.assertRaisesRegex(ValueError, "参考图"):
            provider.prepare(KEY, spec(inputs=["one"]), [file], RID)
        self.assertFalse(self.requests)

    def test_local_file_limits_apply_before_any_network_activity(self):
        file = self.folder / "sample.png"
        with Image.new("1", (6001, 6000)) as image:
            image.save(file)
        with self.assertRaisesRegex(ValueError, "3600 万"):
            provider.validate_files([file], spec(model="mxb-seedream-5.5", inputs=["one"]))
        file.write_bytes(sample())
        with file.open("ab") as stream:
            stream.truncate(50 * (1 << 20) + 1)
        with self.assertRaisesRegex(ValueError, "50 MiB"):
            provider.validate_files([file], spec(inputs=["one"]))
        with file.open("ab") as stream:
            stream.truncate(43 * (1 << 20))
        with self.assertRaisesRegex(ValueError, "128 MiB"):
            provider.validate_files([file] * 3, spec(model="mxb-gpt-image-2.6-flare", inputs=["one"] * 3))
        self.assertFalse(self.requests)

    def test_preflight_and_single_gpt_reference(self):
        file = self.folder / "sample.webp"
        file.write_bytes(sample("WEBP"))
        job = self.job(inputs=["one"])
        self.replies = [{"data": [{"id": "gpt-image-2"}]}, ACCEPTED]
        provider.validate_files([file], job)
        job["_prepared"] = provider.prepare(KEY, job, [file], RID)
        provider.submit(KEY, job, [file], RID)
        self.assertEqual([r.method for r in self.requests], ["GET", "POST"])
        self.assertEqual(self.requests[0].content, b"")
        self.assertIn(b"image/webp", self.requests[1].content)
        self.assertIn(file.read_bytes(), self.requests[1].content)

    def test_uncertain_post_is_never_replayed(self):
        self.replies = [httpx.ReadTimeout("connection interrupted"), {"receipt_status": "dispatching"},
                        ACCEPTED, {"task_id": TASK, "status": "processing", "state": "queued"},
                        {"task_id": TASK, "status": "processing", "state": "running", "poll_after_ms": 7150}]
        job = self.job()
        receipt = provider.submit(KEY, job, [], RID)
        self.assertEqual(receipt["status"], "queued")
        self.assertNotIn("task_id", receipt)
        receipt = provider.submit(KEY, job, [], RID)
        self.assertEqual(receipt["status"], "queued")
        receipt = provider.poll(KEY, receipt)
        self.assertEqual(receipt["task_id"], TASK)
        for state in ("queued", "running"):
            receipt = provider.poll(KEY, receipt)
            self.assertEqual(receipt["status"], state)
        self.assertEqual([(r.method, r.url.path) for r in self.requests],
                         [("POST", REQUEST), ("GET", REQUEST), ("GET", REQUEST),
                          ("GET", "/v1/images/tasks/" + TASK), ("GET", "/v1/images/tasks/" + TASK)])
        self.assertTrue(all(r.url.host == "api.manxiaobai.online" for r in self.requests))
        self.assertEqual(receipt["retry_after"], 8)
        with self.assertRaisesRegex(ValueError, "已有其他图片提交记录"):
            provider.submit(KEY, job, [], "0" * 32)

    def test_rejected_or_ambiguous_post(self):
        for response, expected in (
            (httpx.Response(503), "queued"),
            (httpx.Response(302, headers={"location": "https://invalid.example"}), "unknown"),
            (httpx.Response(409), "unknown"),
            ({"receipt_status": "not_submitted", "retryable": True}, "failed"),
            ({"receipt_status": "accepted", "task_id": "../outside"}, "unknown"),
            ({"receipt_status": "accepted", "task_id": KEY}, "unknown"),
            ({"request_id": "different", "task_id": TASK}, "unknown"),
            ({"receipt_status": "unknown", "task_id": TASK}, "unknown"),
            ({"receipt_status": "rejected", "reason_code": "model_access_denied", "message": KEY}, "failed"),
        ):
            self.replies.append(response)
            receipt = provider.submit(KEY, self.job(), [], RID)
            self.assertEqual(receipt["status"], expected)
            self.assertNotIn(KEY, json.dumps(receipt))
        self.assertEqual(len(self.requests), 9)
        with self.assertRaises(ValueError):
            provider.recover(KEY, spec(), "../models")
        with self.assertRaises(ValueError):
            provider.poll(KEY, {"task_id": "../../models"})

    def test_poll_checks_status_identity_and_output(self):
        for response, expected in (
            ({"status": "failed", "submission_uncertain": True}, "unknown"),
            ({"status": "failed", "error": {"message": KEY}}, "failed"),
            ({"status": "completed", "data": []}, "failed"),
            ({"status": "completed", "data": [{"url": "https://manxiaobai.top/" + KEY}]}, "failed"),
            ({"status": "completed", "task_id": "different"}, "unknown"),
            ({"status": "expired"}, "failed"),
            (httpx.Response(404), "unknown"),
        ):
            self.replies.append({"task_id": TASK, **response} if isinstance(response, dict) else response)
            receipt = provider.poll(KEY, {"request_id": RID, "task_id": TASK})
            self.assertEqual(receipt["status"], expected)
            self.assertNotIn(KEY, json.dumps(receipt))
        self.replies = [httpx.Response(429)]
        with self.assertRaises(RuntimeError):
            provider.poll(KEY, {"request_id": RID, "task_id": TASK})

    def test_receipt_lookup_errors_do_not_declare_original_post_failed(self):
        self.replies = [httpx.Response(403), httpx.Response(429), httpx.Response(503)]
        self.assertEqual(provider.recover(KEY, spec(), RID)["status"], "unknown")
        for _ in range(2):
            with self.assertRaises(RuntimeError):
                provider.recover(KEY, spec(), RID)
        self.assertTrue(all(r.method == "GET" and r.url.path == REQUEST for r in self.requests))

    def test_download_verifies_data_and_omits_authorization(self):
        png = sample("PNG")
        jpeg = sample("JPEG")
        images = [{"url": "https://manxiaobai.top/generated/picture.png"},
                  {"b64_json": base64.b64encode(png).decode()}]
        result = {"task_id": TASK, "state": "succeeded", "result": {"data": images}}
        self.replies = [result, result,
                        httpx.Response(200, content=jpeg, headers={"content-type": "image/jpeg"})]
        receipt = provider.poll(KEY, {"request_id": RID, "task_id": TASK})
        self.assertEqual(receipt["status"], "completed")
        self.assertNotIn("url", json.dumps(receipt))
        self.assertNotIn("b64_json", json.dumps(receipt))
        paths = provider.download(KEY, receipt, self.folder)
        self.assertEqual([p.read_bytes() for p in paths], [jpeg, png])
        self.assertEqual([p.suffix for p in paths], [".jpg", ".png"])
        self.assertNotIn("Authorization", self.requests[2].headers)
        self.assertEqual(len(self.requests), 3)

    def test_untrusted_urls_truncation_and_partial_results(self):
        for url in ("http://manxiaobai.top/a", "https://127.0.0.1/a", "https://manxiaobai.top.example/a",
                    "https://a@manxiaobai.top/a", "https://manxiaobai.top:444/a", "file:///temp"):
            self.replies.append({**DONE, "data": [{"url": url}]})
            with self.subTest(url=url), self.assertRaises(ValueError):
                provider.download(KEY, DONE, self.folder)
        self.assertTrue(all(r.url.path == f"/v1/images/tasks/{TASK}" for r in self.requests))
        safe = {"url": "https://api.manxiaobai.online/generated/a"}
        valid = {"b64_json": base64.b64encode(sample()).decode()}
        self.requests.clear()
        for failure in (httpx.Response(302, headers={"location": "https://invalid.example"}),
                        httpx.Response(200, content=b"<html>", headers={"content-type": "image/png"}),
                        httpx.Response(200, content=sample("JPEG")[:-20], headers={"content-type": "image/jpeg"}),
                        {"b64_json": "invalid!"}):
            if isinstance(failure, dict):
                self.replies = [{**DONE, "data": [valid, failure]}]
            else:
                self.replies = [{**DONE, "data": [valid, safe]}, failure]
            with self.assertRaises(ValueError):
                provider.download(KEY, DONE, self.folder)
            self.assertEqual(list(self.folder.iterdir()), [])
        self.assertEqual(len(self.requests), 7)


if __name__ == "__main__":
    unittest.main()
