"""ComfyUI 原生图片工作流。仅构建图，传输与队列由上层负责。"""

import re


_MOSS = "comfy-moss-image"
_MOSS_TURBO = "comfy-moss-turbo"
_EDIT = "comfy-moss-edit"
_ANIMA = "comfy-anima"
_ANIMA_TURBO = "comfy-anima-turbo"

# 每档约 1 或 2 百万像素，确保画面严格符合目标比例，且能被两套 VAE 整除。
_SIZES = {
    "16:9": ((1280, 720), (1792, 1008)),
    "9:16": ((720, 1280), (1008, 1792)),
    "1:1": ((1024, 1024), (1440, 1440)),
    "4:3": ((1152, 864), (1664, 1248)),
    "3:4": ((864, 1152), (1248, 1664)),
    "3:2": ((1248, 832), (1728, 1152)),
    "2:3": ((832, 1248), (1152, 1728)),
    "4:5": ((896, 1120), (1280, 1600)),
    "5:4": ((1120, 896), (1600, 1280)),
    "21:9": ((1568, 672), (2128, 912)),
}
_RESOLUTIONS = ("1MP", "2MP")


def catalog() -> list[dict]:
    models = []
    for code, name, note in (
        (_MOSS_TURBO, "MOSS-Image SFT Turbo · 快速文生图",
         "中文封面和分镜。1MP 用 4 步，2MP 用 6 步。高分辨率建议写清主体、动作、环境和光线。"),
        (_ANIMA_TURBO, "Anima Turbo 1.2b · 快速插画",
         "8 步探索动漫人设和动作。可用 masterpiece, best quality, score_7, safe 开头，再写英文画面描述。"),
        (_MOSS, "MOSS-Image SFT · 文生图",
         "中文海报、封面与分镜。写出画面内容，用引号标明要显示的文字。"),
        (_EDIT, "MOSS-Image · 参考编辑",
         "第 1 张为原图，可再加 3 张参考图。说明各图用途及要改动的部分。自动画幅跟随原图。"),
        (_ANIMA, "Anima Aesthetic 1.1 · 插画",
         "动漫人设与动作插画，建议使用英文描述或标签。精确中文标题建议后期排版。"),
    ):
        edit = code == _EDIT
        ratios = ["auto", *_SIZES] if edit else list(_SIZES)
        resolutions = ["1MP"] if edit else list(_RESOLUTIONS)
        models.append({
            "id": code, "provider": "comfyui", "kind": "image", "name": name,
            "ratios": ratios, "resolutions": resolutions, "durations": [],
            "default_ratio": ratios[0], "default_resolution": resolutions[0],
            "min_inputs": 1 if edit else 0, "max_inputs": 4 if edit else 0,
            "allows_last": False, "prices": {size: 0.0 for size in resolutions},
            "note": note,
        })
    return models


def validate(spec: dict) -> None:
    model = next((m for m in catalog() if m["id"] == spec.get("model")), None)
    if not model:
        raise ValueError("请重新选择 ComfyUI 图片模型")
    if spec.get("ratio") not in model["ratios"] or spec.get("resolution") not in model["resolutions"]:
        raise ValueError("当前图片模型不支持该画幅或分辨率")
    if spec.get("duration", 0) != 0:
        raise ValueError("图片任务不能设置时长")
    if not isinstance(spec.get("prompt"), str) or not spec["prompt"].strip():
        raise ValueError("请填写画面描述或编辑要求")
    refs = spec.get("inputs", [])
    if not isinstance(refs, list) or any(not isinstance(x, str) or not x.strip() for x in refs):
        raise ValueError("参考图列表无效，请重新选择")
    if not model["min_inputs"] <= len(refs) <= model["max_inputs"]:
        if model["id"] == _EDIT:
            raise ValueError("参考编辑需要 1 到 4 张图片，请把原图放在第一张")
        raise ValueError("文生图不接收参考图，请切换到 MOSS 参考编辑")


def _relative_name(value: str) -> str:
    # ComfyUI 的文件名可带子目录，禁止绝对路径、上级目录及 [output] 等目录标记。
    if not isinstance(value, str) or any(
        not re.fullmatch(r"[\w. ()-]+", part) or part.endswith((" ", "."))
        for part in value.split("/")
    ):
        raise ValueError("工作流文件名无效，请重新准备素材")
    return value


def _node(kind: str, **inputs) -> dict:
    return {"class_type": kind, "inputs": inputs}


def graph(spec: dict, images: list[str], seed: int, prefix: str) -> dict:
    """返回 /prompt 接收的 API 图。images 按 spec.inputs 顺序给出上传后的相对文件名。"""
    validate(spec)
    if not isinstance(images, list) or len(images) != len(spec.get("inputs", [])):
        raise ValueError("已准备的参考图数量与任务不符")
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("图片随机种子超出范围")

    code = spec["model"]
    anima = code in (_ANIMA, _ANIMA_TURBO)
    turbo = code in (_MOSS_TURBO, _ANIMA_TURBO)
    edit = code == _EDIT
    if anima:
        unet = "anima-turbo-v1.2b.safetensors" if turbo else "anima-aesthetic-v1.1.safetensors"
    else:
        unet = "moss_image_sft_int8_convrot.safetensors"
    clip = "qwen_3_06b_base.safetensors" if anima else "qwen3.5_9b_int8_convrot.safetensors"
    vae = "qwen_image_vae.safetensors" if anima else "flux2-vae.safetensors"
    nodes = {
        "1": _node("UNETLoader", unet_name=unet, weight_dtype="default"),
        "2": _node("CLIPLoader", clip_name=clip, type="stable_diffusion" if anima else "moss_image",
                   device="default"),
        "3": _node("VAELoader", vae_name=vae),
    }
    model = "1"
    if edit or code == _MOSS_TURBO:
        lora = "moss_image_edit_lora_rank_64_bf16.safetensors" if edit else "moss_sft_4steps_v2.safetensors"
        nodes["12"] = _node("LoraLoaderModelOnly", model=[model, 0], strength_model=1.0, lora_name=lora)
        model = "12"
    if edit:
        # 原生 TextEncodeMOSSImageEdit（ComfyUI 0.43+）的 autogrow 输入是扁平键。
        # 正负条件必须共用同组参考图、VAE 和训练时的编辑格式。
        encoding = dict(clip=["2", 0], vae=["3", 0], edit_format="Moss-Image-Edit", image_strength=1.0)
        for i, filename in enumerate(images):
            load, scale = str(20 + 2 * i), str(21 + 2 * i)
            nodes[load] = _node("LoadImage", image=_relative_name(filename))
            nodes[scale] = _node("ImageScaleToTotalPixels", image=[load, 0], upscale_method="lanczos",
                                 megapixels=1.0, resolution_steps=16)
            encoding[f"images.image_{i}"] = [scale, 0]
        nodes["4"] = _node("TextEncodeMOSSImageEdit", prompt=spec["prompt"], **encoding)
        nodes["5"] = _node("TextEncodeMOSSImageEdit", **encoding,
                           prompt="nsfw, worst quality, bad anatomy, watermark, jpeg artifact")
    else:
        nodes["4"] = _node("CLIPTextEncode", clip=["2", 0], text=spec["prompt"])
        if turbo:
            # CFG 1 不使用负面提示词，直接复用正面条件的形状，省去第二次文本编码。
            nodes["5"] = _node("ConditioningZeroOut", conditioning=["4", 0])
        else:
            negative = "worst quality, low quality, artist name, blurry, jpeg artifacts, chromatic aberration" if anima else ""
            nodes["5"] = _node("CLIPTextEncode", clip=["2", 0], text=negative)

    if spec["ratio"] == "auto":
        nodes["7"] = _node("GetImageSize", image=["21", 0])
        width, height = ["7", 0], ["7", 1]
    else:
        width, height = _SIZES[spec["ratio"]][_RESOLUTIONS.index(spec["resolution"])]
    nodes["6"] = _node("EmptyLatentImage" if anima else "EmptyFlux2LatentImage",
                       width=width, height=height, batch_size=1)
    if not anima and not turbo:
        nodes["13"] = _node("SkipLayerGuidanceDiTSimple", model=[model, 0],
                            double_layers="", single_layers="22", start_percent=0.0, end_percent=1.0)
        model = "13"
    # MOSS 4 步 LoRA 在约 1MP 下训练，作者建议更大画幅增加步数以避免画面发灰。
    steps, cfg, scheduler = {
        _MOSS: (50, 3.0, "sgm_uniform"),
        _MOSS_TURBO: (4 if spec["resolution"] == "1MP" else 6, 1.0, "simple"),
        _EDIT: (30, 4.0, "normal"),
        _ANIMA: (30, 4.0, "simple"),
        _ANIMA_TURBO: (8, 1.0, "simple"),
    }[code]
    nodes["16"] = _node("KSampler", model=[model, 0], seed=seed, steps=steps,
                        cfg=cfg, sampler_name="euler", scheduler=scheduler, denoise=1.0,
                        positive=["4", 0], negative=["5", 0], latent_image=["6", 0])
    nodes["17"] = _node("VAEDecode", samples=["16", 0], vae=["3", 0])
    nodes["18"] = _node("SaveImage", images=["17", 0], filename_prefix=_relative_name(prefix))
    return nodes
