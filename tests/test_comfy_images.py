"""离线验证 ComfyUI 的图片目录、原生节点参数、参考图链和输出。"""

import json
import unittest

from server.providers import comfy_images as provider


MOSS, EDIT, ANIMA = "comfy-moss-image", "comfy-moss-edit", "comfy-anima"
MOSS_TURBO, ANIMA_TURBO = "comfy-moss-turbo", "comfy-anima-turbo"
PROMPT = '雨夜的石桥，持剑人回望，左侧标题“归剑”\n水墨背景。'


def spec(model=MOSS, **options):
    task = dict(model=model, ratio="16:9", resolution="1MP", duration=0,
                inputs=["ref"] if model == EDIT else [], prompt=PROMPT)
    task.update(options)
    return task


class ImageGraphTests(unittest.TestCase):
    def test_catalog_all_options_produce_closed_single_output_graphs(self):
        catalog = provider.catalog()
        self.assertEqual({m["id"] for m in catalog}, {MOSS, EDIT, ANIMA, MOSS_TURBO, ANIMA_TURBO})
        for model in catalog:
            self.assertEqual((model["provider"], model["kind"]), ("comfyui", "image"))
            self.assertIn(model["default_ratio"], model["ratios"])
            self.assertIn(model["default_resolution"], model["resolutions"])
            for size in model["resolutions"]:
                self.assertEqual(model["prices"][size], 0)
                for ratio in model["ratios"]:
                    task = spec(model["id"], ratio=ratio, resolution=size)
                    with self.subTest(model=model["id"], size=size, ratio=ratio):
                        names = ["jc/input.png"] * model["min_inputs"]
                        nodes = provider.graph(task, names, 0, "jc/task")
                        self.assertEqual(json.loads(json.dumps(nodes)), nodes)
                        self.assertEqual([k for k, n in nodes.items() if n["class_type"] == "SaveImage"], ["18"])
                        self.assertEqual(nodes["18"]["inputs"], {"images": ["17", 0], "filename_prefix": "jc/task"})
                        self.assertEqual(nodes["17"]["inputs"], {"samples": ["16", 0], "vae": ["3", 0]})
                        seen = set()

                        def visit(key, stack):
                            self.assertNotIn(key, stack)
                            if key not in seen:
                                for value in nodes[key]["inputs"].values():
                                    if isinstance(value, list):
                                        visit(value[0], stack | {key})
                                seen.add(key)

                        visit("18", set())
                        self.assertEqual(seen, set(nodes))
                        if ratio != "auto":
                            latent = nodes["6"]["inputs"]
                            w, h = latent["width"], latent["height"]
                            x, y = map(int, ratio.split(":"))
                            self.assertEqual((w % 16, h % 16, w * y), (0, 0, h * x))
                            self.assertAlmostEqual(w * h / 1e6, int(size[0]), delta=0.21)
                            self.assertEqual(latent["batch_size"], 1)

    def test_text_models_use_their_own_encoder_vae_and_sampler(self):
        moss = provider.graph(spec(), [], 42, "moss")
        anima = provider.graph(spec(ANIMA), [], 42, "anima")
        for nodes, unet, clip, clip_type, vae, latent, model, steps, cfg, scheduler in (
            (moss, "moss_image_sft_int8_convrot", "qwen3.5_9b_int8_convrot", "moss_image",
             "flux2-vae", "EmptyFlux2LatentImage", "13", 50, 3, "sgm_uniform"),
            (anima, "anima-aesthetic-v1.1", "qwen_3_06b_base", "stable_diffusion",
             "qwen_image_vae", "EmptyLatentImage", "1", 30, 4, "simple"),
        ):
            self.assertEqual(nodes["1"]["inputs"]["unet_name"], unet + ".safetensors")
            self.assertEqual(nodes["2"]["inputs"]["clip_name"], clip + ".safetensors")
            self.assertEqual(nodes["2"]["inputs"]["type"], clip_type)
            self.assertEqual(nodes["3"]["inputs"]["vae_name"], vae + ".safetensors")
            self.assertEqual(nodes["4"]["inputs"]["text"], PROMPT)
            self.assertEqual(nodes["6"]["class_type"], latent)
            self.assertEqual(nodes["16"]["inputs"], dict(
                model=[model, 0], positive=["4", 0], negative=["5", 0], latent_image=["6", 0],
                seed=42, steps=steps, cfg=cfg, sampler_name="euler", scheduler=scheduler, denoise=1,
            ))
        self.assertEqual(moss["13"]["inputs"]["single_layers"], "22")
        self.assertNotIn("13", anima)

    def test_turbo_uses_distilled_weights_without_negative_prompt_or_skip_layer(self):
        for model, size, steps in (
            (MOSS_TURBO, "1MP", 4), (MOSS_TURBO, "2MP", 6),
            (ANIMA_TURBO, "1MP", 8), (ANIMA_TURBO, "2MP", 8),
        ):
            with self.subTest(model=model, size=size):
                nodes = provider.graph(spec(model, resolution=size), [], 42, "jc/turbo")
                sampler = nodes["16"]["inputs"]
                self.assertEqual((sampler["steps"], sampler["cfg"]), (steps, 1))
                self.assertEqual((sampler["sampler_name"], sampler["scheduler"]), ("euler", "simple"))
                self.assertEqual(nodes["4"]["inputs"]["text"], PROMPT)
                self.assertEqual(nodes["5"], {"class_type": "ConditioningZeroOut",
                                              "inputs": {"conditioning": ["4", 0]}})
                self.assertNotIn("13", nodes)
                if model == MOSS_TURBO:
                    self.assertEqual(nodes["1"]["inputs"]["unet_name"], "moss_image_sft_int8_convrot.safetensors")
                    self.assertEqual(sampler["model"], ["12", 0])
                    self.assertEqual(nodes["12"]["inputs"], dict(
                        model=["1", 0], lora_name="moss_sft_4steps_v2.safetensors", strength_model=1,
                    ))
                else:
                    self.assertEqual(nodes["1"]["inputs"]["unet_name"], "anima-turbo-v1.2b.safetensors")
                    self.assertEqual(sampler["model"], ["1", 0])
                    self.assertNotIn("12", nodes)

    def test_edit_preserves_image_order_for_both_conditioning_branches(self):
        files = ["jc/首帧.png", "jc/face.png", "jc/outfit.png", "jc/sword.png"]
        task = spec(EDIT, ratio="auto", inputs=["a", "b", "c", "d"], _workdir="private-folder")
        nodes = provider.graph(task, files, 7, "jc/task-1")
        self.assertNotIn("private-folder", json.dumps(nodes))
        self.assertEqual(nodes["16"]["inputs"]["model"], ["13", 0])
        self.assertEqual(nodes["13"]["inputs"]["model"], ["12", 0])
        self.assertEqual(nodes["12"]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(nodes["12"]["inputs"], dict(
            model=["1", 0], lora_name="moss_image_edit_lora_rank_64_bf16.safetensors", strength_model=1,
        ))
        self.assertEqual(nodes["16"]["inputs"]["cfg"], 4)
        self.assertEqual(nodes["16"]["inputs"]["scheduler"], "normal")
        self.assertEqual(nodes["4"]["inputs"]["prompt"], PROMPT)
        self.assertNotEqual(nodes["5"]["inputs"]["prompt"], PROMPT)
        for key in ("4", "5"):
            self.assertEqual(nodes[key]["class_type"], "TextEncodeMOSSImageEdit")
            encoding = nodes[key]["inputs"]
            self.assertEqual(encoding["edit_format"], "Moss-Image-Edit")
            self.assertEqual(encoding["vae"], ["3", 0])
            for i, filename in enumerate(files):
                scale = nodes[encoding[f"images.image_{i}"][0]]
                self.assertEqual(scale["class_type"], "ImageScaleToTotalPixels")
                self.assertEqual(scale["inputs"]["resolution_steps"], 16)
                upload = nodes[scale["inputs"]["image"][0]]
                self.assertEqual(upload, {"class_type": "LoadImage", "inputs": {"image": filename}})
        self.assertEqual(nodes["7"]["inputs"]["image"], nodes["4"]["inputs"]["images.image_0"])
        self.assertEqual(nodes["6"]["inputs"], dict(width=["7", 0], height=["7", 1], batch_size=1))

    def test_validation_rejects_unsupported_settings_and_mismatched_inputs(self):
        for task in (
            spec("unknown"), spec(prompt="  "), spec(prompt=4), spec(duration=1), spec(inputs="id"),
            spec(ratio="auto"), spec(resolution="4K"), spec(inputs=["ref"]), spec(ANIMA, inputs=["ref"]),
            spec(MOSS_TURBO, inputs=["ref"]), spec(ANIMA_TURBO, inputs=["ref"]),
            spec(EDIT, inputs=[]), spec(EDIT, inputs=[""]), spec(EDIT, inputs=["a"] * 5), spec(EDIT, resolution="2MP"),
        ):
            with self.subTest(task=task), self.assertRaises(ValueError):
                provider.validate(task)
        with self.assertRaises(ValueError):
            provider.graph(spec(EDIT), [], 0, "valid")
        for seed in (-1, 2**64, False, 1.5):
            with self.subTest(seed=seed), self.assertRaises(ValueError):
                provider.graph(spec(), [], seed, "valid")

    def test_rejects_path_escape_and_comfy_folder_annotations(self):
        for bad in ("", "/outside", "../a", r"\outside", r"..\x", "a [output]", "https://example.org/x"):
            with self.subTest(filename=bad), self.assertRaises(ValueError):
                provider.graph(spec(EDIT), [bad], 42, "valid")
            with self.subTest(prefix=bad), self.assertRaises(ValueError):
                provider.graph(spec(), [], 42, bad)
