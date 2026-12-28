"""只检验离线 ComfyUI 工作流，测试不访问显卡、远端或模型文件。"""

import itertools
import json
import unittest

from server.providers import h3, pi_h3


def spec(**changes):
    return dict(dict(model="h3-preview", ratio="16:9", resolution="480p", duration=5,
                     prompt="镜头缓缓推近。\n(S1) <d>[Chinese] 雨停了。</d>", inputs=[]), **changes)


class H3Tests(unittest.TestCase):
    def test_catalog(self):
        models = h3.catalog()
        self.assertEqual([m["id"] for m in models], ["h3-preview", "h3-quality", "h3-omni"])
        for m in models:
            self.assertEqual((m["provider"], m["kind"]), ("comfyui", "video"))
            reference = m["id"] == "h3-omni"
            self.assertEqual(m["reference_mode"], reference)
            self.assertEqual((m["min_inputs"], m["max_inputs"], m["allows_last"]),
                             (1, 4, False) if reference else (0, 2, True))
            self.assertEqual((m["default_resolution"], m["default_duration"]), ("480p", 5))
            self.assertEqual(m["prices"], {r: 0.0 for r in m["resolutions"]})
            self.assertIn("21:9", m["ratios"])
        self.assertEqual(models[0]["resolutions"], ["480p"])
        self.assertIn("768p", models[1]["resolutions"])
        self.assertIn("实验", models[1]["note"])
        models[0]["ratios"].clear()
        self.assertIn("16:9", h3.catalog()[0]["ratios"])

    def test_all_advertised_combinations_and_keyframes(self):
        for m in h3.catalog() + pi_h3.catalog():
            options = itertools.product(m["ratios"], m["resolutions"], m["durations"],
                                        range(m["min_inputs"], m["max_inputs"] + 1))
            for ratio, resolution, seconds, count in options:
                with self.subTest(model=m["id"], ratio=ratio, res=resolution, seconds=seconds, n=count):
                    data = spec(model=m["id"], ratio=ratio, resolution=resolution, duration=seconds,
                                inputs=[f"asset_{i}" for i in range(count)])
                    images = ["work/首帧 (1).png", "work/end.png", "work/c.png", "work/d.png"][:count]
                    flow = pi_h3 if m["id"] == "pi-h3-1.5" else h3
                    graph = flow.graph(data, images, 42, "video/task-1")
                    self.assertEqual(graph, json.loads(json.dumps(graph)))
                    h = graph["131"]["inputs"]
                    self.assertEqual(h["prompt"], data["prompt"])
                    self.assertEqual(h["length"] % 17, 5)
                    self.assertIn(h["length"] - seconds * 24, range(17))
                    w, height = h["width"], h["height"]
                    self.assertEqual((w % 32, height % 32), (0, 0))
                    self.assertLessEqual(w * height, 1344 * 768)
                    x, y = map(int, ratio.split(":"))
                    self.assertAlmostEqual(w / height / (x / y), 1.0, delta=.025)
                    self.assertEqual(sum(n["class_type"] == "LoadImage" for n in graph.values()), count)
                    if m["reference_mode"]:
                        self.assertEqual(graph["131"]["class_type"], "MiniMaxH3ReferenceToVideo")
                        self.assertFalse({"first_frame", "last_frame"} & h.keys())
                        self.assertEqual(h["ref_image_size"], "match")
                        self.assertEqual(h["audio_vae"], ["120", 0])
                        for i, name in enumerate(images):
                            self.assertEqual(graph[h[f"ref_images.ref_image_{i}"][0]]["inputs"], dict(image=name))
                        continue
                    self.assertEqual(graph["131"]["class_type"], "MiniMaxH3ImageToVideo")
                    for i, role in enumerate(("first_frame", "last_frame")):
                        self.assertEqual(role in h, i < count)
                        if i < count:
                            scale = graph[h[role][0]]["inputs"]
                            self.assertEqual((scale["width"], scale["height"], scale["crop"]), (w, height, "center"))
                            self.assertEqual(graph[scale["image"][0]]["inputs"]["image"], images[i])

    def test_sampler_and_av_path(self):
        modes = [("h3-preview", 8, "141"), ("h3-quality", 20, "127"), ("h3-omni", 8, "143")]
        for mode, steps, model in modes:
            images = ["scene.png"] if mode == "h3-omni" else []
            graph = h3.graph(spec(model=mode, inputs=images), images, 0, "video/task1")
            args = {k: node["inputs"] for k, node in graph.items()}
            self.assertEqual(args["131"]["length"], 124)
            self.assertEqual(args["128"]["type"], "minimax")
            expected_model = "fasth3_omniref_qad_nvfp4_comfy" if mode == "h3-omni" else "fl2va_pruned_int8_convrot"
            self.assertIn(expected_model, args["127"]["unet_name"])
            self.assertEqual(args["129"]["noise_seed"], 0)
            self.assertEqual(args["124"]["steps"], steps)
            self.assertEqual(args["123"]["sampler_name"], "euler" if steps == 8 else "res_multistep")
            self.assertEqual(args["124"]["scheduler"], "simple")
            self.assertEqual(args["124"]["model"], [model, 0])
            self.assertEqual(args["126"]["model"], [model, 0])
            self.assertEqual(args["126"]["conditioning"], ["131", 0])
            self.assertEqual(args["125"]["latent_image"], ["131", 1])
            self.assertEqual("134" in graph, mode == "h3-preview")
            if mode == "h3-preview":
                self.assertIn("turbo_8step_v1.2_768p_pruned_avg_rank_24", args["134"]["lora_name"])
                self.assertEqual(args["134"]["model"], ["127", 0])
                self.assertEqual(args["141"], dict(model=["134", 0], shift_video=6, shift_audio=3))
            if mode == "h3-omni":
                self.assertEqual(args["141"], dict(model=["127", 0], shift_video=12, shift_audio=3))
                self.assertEqual(args["142"]["model"], ["141", 0])
                self.assertEqual(args["143"]["model"], ["142", 0])
                self.assertEqual(args["143"]["selection"], "vsa")
                self.assertEqual(args["143"]["selection.keep_percent"], 10)
                self.assertEqual(args["143"]["sink_conditioning"], "exact_kv_and_rows")
            for decoder, vae, kind in [("121", "120", "audio"), ("122", "119", "video")]:
                self.assertEqual(args[decoder], dict(samples=["125", 0], vae=[vae, 0]))
                self.assertIn(kind, args[vae]["vae_name"])
            self.assertEqual(args["130"], dict(images=["122", 0], audio=["121", 0], fps=24, bit_depth=8))
            self.assertEqual(args["92"]["video"], ["130", 0])
            self.assertEqual(args["92"]["filename_prefix"], "video/task1")
            self.assertEqual((args["92"]["format"], args["92"]["format.codec"]), ("mp4", "h264"))

    def test_pi_h3_uses_dwd_and_keeps_audio(self):
        graph = pi_h3.graph(spec(model="pi-h3-1.5"), [], 0, "video/task1")
        args = {k: node["inputs"] for k, node in graph.items()}
        self.assertEqual(graph["pi_adapter"]["class_type"], "Load LakonLab Adapter")
        self.assertEqual(args["pi_adapter"]["model"], ["127", 0])
        self.assertEqual(args["pi_shift"]["model"], ["pi_adapter", 0])
        self.assertEqual(args["pi_attention"]["selection"], "spark-attn")
        self.assertEqual(graph["124"]["class_type"], "pi-Flow Scheduler")
        self.assertEqual(args["124"]["steps"], 4)
        self.assertEqual(args["124"]["model"], args["126"]["model"])
        self.assertEqual(args["126"]["model"], ["pi_attention", 0])
        self.assertEqual(graph["122"]["class_type"], "DWD Decode")
        self.assertEqual(args["122"], {"samples": ["125", 0]})
        self.assertEqual(args["121"], {"samples": ["125", 0], "vae": ["120", 0]})
        self.assertEqual(args["130"]["audio"], ["121", 0])
        self.assertEqual(args["130"]["images"], ["122", 0])
        self.assertNotIn("LoraLoaderModelOnly", {node["class_type"] for node in graph.values()})

    def test_invalid_spec(self):
        for change in (dict(model="other"), dict(model=[]), dict(ratio=["16:9"]), dict(resolution="768p"),
                       dict(duration=5.0), dict(duration=True), dict(duration=16), dict(prompt=" \t"),
                       dict(inputs=["", "b"]), dict(inputs=None), dict(inputs=["a", "b", "c"]),
                       dict(model="h3-omni", inputs=[]), dict(model="h3-omni", inputs=["bad"] * 5),
                       dict(model="h3-omni", inputs=["first", " "])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                h3.validate(spec(**change))

    def test_bad_uploaded_names_prefix_or_seed(self):
        for images, seed, prefix in [([], 1, "ok"), (["a", "b"], 1, "ok"), (["../a.png"], 1, "ok"),
                                     (["/outside.png"], 1, "ok"), (["a.png"], 1, "out/../x"),
                                     (["a.png"], -1, "ok"), (["a.png"], 2**64, "ok")]:
            with self.subTest(images=images, seed=seed, prefix=prefix), self.assertRaises(ValueError):
                h3.graph(spec(inputs=["asset"]), images, seed, prefix)
