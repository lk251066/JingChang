"""本机 ComfyUI 传输与探测。所有请求使用 MockTransport，不访问实际服务。"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

import httpx
from PIL import Image

from server.providers import comfyui
from server.providers import _comfy_progress as progress


class LocalComfyTests(unittest.TestCase):
    def setUp(self):
        for target in ("subprocess.Popen", "socket.create_connection", "httpx.HTTPTransport.handle_request",
                       "socket.getaddrinfo"):
            guard = self.enterContext(patch(target, side_effect=AssertionError("禁止联网或启动程序")))
            self.addCleanup(guard.assert_not_called)
        self.ws = self.enterContext(patch.object(progress, "connect"))
        self.enterContext(patch.dict(os.environ, {"ALL_PROXY": "http://proxy.invalid:8080"}))
        os.environ.pop("JINGCHANG_COMFY_URL", None)
        self.responses = {
            "/system_stats": {"system": {"comfyui_version": "test"}, "devices": []},
            "/object_info": {},
            "/models/diffusion_models": [], "/models/text_encoders": [],
            "/models/vae": [], "/models/loras": [],
        }
        self.jid = uuid.uuid4().hex
        self.spec = dict(model="h3-quality", prompt="晴天", inputs=[], duration=5, ratio="16:9", resolution="480p")
        self.requests = []
        original = httpx.Client

        def client(**kwargs):
            self.assertIs(kwargs["trust_env"], False)
            self.assertIs(kwargs["follow_redirects"], False)
            return original(transport=httpx.MockTransport(self.handle), **kwargs)

        self.client = self.enterContext(patch.object(httpx, "Client", side_effect=client))

    def handle(self, request):
        self.requests.append(request)
        result = self.responses[request.url.path]
        return result if isinstance(result, httpx.Response) else httpx.Response(200, json=result)

    def add_requirements(self, spec):
        graph = comfyui._flow(spec["model"]).graph(spec, spec["inputs"], 1, "test")
        for folder, item in comfyui._required(graph):
            self.responses["/models/" + folder].append(item)
        for node in graph.values():
            self.responses["/object_info"][node["class_type"]] = {}

    def test_read_only_probe_no_models_and_no_device(self):
        status = comfyui.info(start=True)
        self.assertTrue(status["ready"])
        self.assertEqual((status["device"], status["vram"], status["version"]), ("", 0, "test"))
        self.assertEqual(set(status["models"]), {m["id"] for m in comfyui.catalog()})
        self.assertTrue(all(not m["ready"] for m in status["models"].values()))
        self.assertEqual({r.url.path for r in self.requests}, set(self.responses))
        for r in self.requests:
            self.assertEqual(r.method, "GET")
            self.assertEqual((r.url.host, r.url.port), ("127.0.0.1", 8188))
        self.ws.assert_not_called()

    def test_all_workflows_available_with_matching_files_and_nodes(self):
        self.responses["/system_stats"]["devices"] = [{"name": "test renderer", "vram_total": 123}]
        for model in comfyui.catalog():
            self.add_requirements(dict(model=model["id"], prompt="晴天", ratio=model["default_ratio"],
                                       resolution=model["default_resolution"], duration=model.get("default_duration", 0),
                                       inputs=["ref.png"] * model["max_inputs"]))
        status = comfyui.info()
        self.assertEqual((status["device"], status["vram"]), ("test renderer", 123))
        self.assertTrue(all(m == dict(ready=True, files=[], nodes=[]) for m in status["models"].values()))
        self.responses["/models/loras"].clear()
        models = comfyui.info()["models"]
        self.assertTrue(models["h3-quality"]["ready"] and models["h3-omni"]["ready"])
        self.assertFalse(models["h3-preview"]["ready"])
        self.assertEqual(models["pi-h3-1.5"]["files"], ["pi_h3_1_5_4step_dwd_adapter_int8_convrot.safetensors"])

    def test_quote_checks_actual_branch_without_uploading_or_submitting(self):
        self.add_requirements(self.spec)
        self.assertEqual(comfyui.quote("", self.spec), 0.0)
        with self.assertRaisesRegex(ValueError, "ImageScale"):
            comfyui.quote("", {**self.spec, "inputs": ["frame.png"]})
        self.assertTrue(all(r.method == "GET" for r in self.requests))

    def test_only_literal_loopback_can_be_used_for_http_and_ws(self):
        for raw, address in (("http://localhost:8188/", "127.0.0.1:8188"),
                             ("http://127.0.0.1:18188", "127.0.0.1:18188"),
                             ("http://[::1]:65535", "[::1]:65535")):
            with self.subTest(url=raw), patch.dict(os.environ, {"JINGCHANG_COMFY_URL": raw}):
                p = comfyui.prepare("", self.spec, [], self.jid)
                stream = comfyui.observe({**self.spec, "_prepared": p}, self.jid)
                self.assertEqual(str(self.requests[-1].url), "http://" + address + "/system_stats")
                self.assertEqual(self.ws.call_args.args[0], "ws://" + address + "/ws?clientId=" + p["client_id"])
                self.assertIsNone(self.ws.call_args.kwargs["proxy"])
                stream.close()

    def test_rejects_ambiguous_urls_before_creating_a_client(self):
        p = dict(job=self.jid, client_id="jingchang-" + self.jid, images=[], seed=1)
        for raw in ("", "http://localhost", "https://127.0.0.1:8188", "http://127.1:8188",
                    "http://0.0.0.0:8188", "http://[::]:8188", "http://example.org:8188",
                    # Both synthetic user-info shapes must be rejected.
                    "http://" + "127.0.0.1:8188@outside.invalid",
                    "http://" + "user:secret@localhost:8188",
                    "http://127.0.0.1:8188/path", "http://localhost:8188?x", "http://localhost:8188#x",
                    "http://localhost:0", "http://localhost:65536", "http://localhost:8188\n"):
            with self.subTest(url=raw), patch.dict(os.environ, {"JINGCHANG_COMFY_URL": raw}):
                with self.assertRaisesRegex(ValueError, "JINGCHANG_COMFY_URL") as exc:
                    comfyui.info()
                self.assertNotIn("secret", str(exc.exception))
                with self.assertRaises(ValueError):
                    comfyui.observe({**self.spec, "_prepared": p}, self.jid)
        self.client.assert_not_called()
        self.ws.assert_not_called()

    def test_wrong_service_or_redirect_cannot_receive_a_prompt(self):
        p = dict(job=self.jid, client_id="jingchang-" + self.jid, images=[], seed=1)
        for response in ({"system": {}}, [], httpx.Response(200, text="<html>"),
                         httpx.Response(302, headers={"Location": "http://outside.invalid"})):
            self.responses["/system_stats"] = response
            with self.assertRaises(ValueError):
                comfyui.submit("", {**self.spec, "_prepared": p}, [], self.jid)
        self.assertEqual(len(self.requests), 4)
        self.assertTrue(all(r.url.path == "/system_stats" and r.method == "GET" for r in self.requests))

    def test_duplicate_filename_and_exif_are_handled_without_sending_source_name(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        file = root / "private-name.png"
        exif = Image.Exif()
        exif[270] = "private-description"
        Image.new("RGB", (3, 3)).save(file, exif=exif, icc_profile=b"private-icc")
        spec = dict(model="comfy-moss-edit", prompt="修改颜色", inputs=["ref"], ratio="auto", resolution="1MP")
        stem = f"jc_{uuid.UUID(self.jid)}_0"
        self.responses["/upload/image"] = dict(name=stem + " (1).png", subfolder="jingchang")
        p = comfyui.prepare("", spec, [file], self.jid)
        body = self.requests[-1].content
        self.assertNotIn(b"private-", body)
        self.assertIn((stem + ".png").encode(), body)
        self.assertIn(b"\x89PNG", body)
        graph = comfyui._graph({**spec, "_prepared": p}, self.jid)
        self.assertEqual(graph["20"]["inputs"]["image"], "jingchang/" + stem + " (1).png")
        self.responses["/upload/image"] = dict(name=stem + ".png", subfolder="elsewhere")
        with self.assertRaisesRegex(ValueError, "回执不匹配"):
            comfyui.prepare("", spec, [file], self.jid)

    def test_output_must_belong_to_current_job_and_folder(self):
        rid = str(uuid.UUID(self.jid))
        valid = self.jid + "_00001_.mp4"
        outputs = [dict(filename=valid, type="output", subfolder="elsewhere"),
                   dict(filename=uuid.uuid4().hex + "_00001_.mp4", type="output", subfolder="jingchang")]
        self.responses["/history/" + rid] = {
            rid: {"status": {"completed": True}, "outputs": {"92": {"videos": outputs}}}}
        self.assertEqual(comfyui.recover("", self.spec, self.jid)["status"], "unknown")
        outputs.append(dict(filename=valid, type="output", subfolder="jingchang"))
        self.assertEqual(comfyui.recover("", self.spec, self.jid)["filename"], valid)
        with self.assertRaisesRegex(ValueError, "文件名不匹配"):
            comfyui.download("", {"id": rid, "filename": "../" + valid}, None)
        self.assertFalse(any(r.url.path == "/view" for r in self.requests))
