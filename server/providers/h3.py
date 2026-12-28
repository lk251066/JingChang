"""MiniMax H3 和 FastH3 Omni 工作流，仅构造 ComfyUI API 节点。"""

from __future__ import annotations

import re


_UNET = "minimax_h3_fl2va_pruned_int8_convrot.safetensors"
_OMNI = "fasth3_omniref_qad_nvfp4_comfy.safetensors"
_CLIP = "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
_VIDEO_VAE = "minimax_h3_video_vae_int8_convrot.safetensors"
_AUDIO_VAE = "minimax_h3_audio_vae_fp32.safetensors"
_TURBO = "minimax_h3_fl2v_turbo_8step_v1.2_768p_pruned_avg_rank_24_bf16.safetensors"

# 与 ComfyUI 的 0.4 MP 草稿和约 1 MP 原生画幅对齐。宽高均为 32 的倍数。
_SIZES = {
    "480p": {"16:9": (864, 480), "9:16": (480, 864), "1:1": (640, 640), "21:9": (960, 416)},
    "768p": {"16:9": (1344, 768), "9:16": (768, 1344), "1:1": (992, 992), "21:9": (1536, 672)},
}
_MODES = {
    "h3-preview": ("MiniMax H3 · 快速预览", ("480p",), 8),
    "h3-quality": ("MiniMax H3 · 高质量", ("480p", "768p"), 20),
    "h3-omni": ("FastH3 Omni · 多图参考", ("480p", "768p"), 8),
}
_DURATIONS = (5, 6, 8, 10)


def catalog() -> list[dict]:
    rows = []
    for mid, (name, resolutions, steps) in _MODES.items():
        reference = mid == "h3-omni"
        note = {
            "h3-preview": "Turbo v1.2，适合试镜。",
            "h3-quality": "适合精细动作和对白。",
            "h3-omni": "NVFP4 QAD，上传 1–4 张参考图。用 <Picture 1>、<Picture 2> 等按顺序指定角色或场景。",
        }[mid]
        if not reference:
            note += "支持文生、首帧和首尾帧，图片居中裁切。"
        if "768p" in resolutions:
            note += "768p 为实验档，可能显存不足。"
        rows.append(dict(id=mid, provider="comfyui", kind="video", name=name,
                         ratios=list(_SIZES["480p"]), resolutions=list(resolutions),
                         durations=list(_DURATIONS), min_inputs=1 if reference else 0,
                         max_inputs=4 if reference else 2, allows_last=not reference, reference_mode=reference,
                         default_ratio="16:9", default_resolution="480p", default_duration=5,
                         prices={r: 0.0 for r in resolutions},
                         note=f"{steps} 步采样，{note}含原生音频，时长向上取整（选 5 秒约生成 5.17 秒）。"))
    return rows


def validate(spec: dict) -> None:
    mid = spec.get("model")
    if not isinstance(mid, str) or mid not in _MODES:
        raise ValueError("请选择支持的 MiniMax H3 型号")
    res = spec.get("resolution")
    ratio = spec.get("ratio")
    if res not in _MODES[mid][1] or not isinstance(ratio, str) or ratio not in _SIZES[res]:
        raise ValueError("所选 H3 型号不支持该分辨率或画幅")
    if type(spec.get("duration")) is not int or spec["duration"] not in _DURATIONS:
        raise ValueError("请选择支持的 H3 视频时长")
    inputs = spec.get("inputs", [])
    reference = mid == "h3-omni"
    minimum, maximum = (1, 4) if reference else (0, 2)
    if (not isinstance(inputs, list) or not minimum <= len(inputs) <= maximum
            or any(not isinstance(i, str) or not i.strip() for i in inputs)):
        if reference:
            raise ValueError("FastH3 Omni 需要 1–4 张参考图，请按提示词中的顺序选择")
        raise ValueError("H3 最多支持两张图片，请按首帧、尾帧顺序选择")
    if not isinstance(spec.get("prompt"), str) or not spec["prompt"].strip():
        raise ValueError("请填写 H3 视频提示词")


def _node(class_type: str, **inputs) -> dict:
    return {"class_type": class_type, "inputs": inputs}


def _relative(name: str) -> bool:
    # ComfyUI 同名上传会追加 “ (1)”。仅接受输入或输出目录下的相对路径。
    return isinstance(name, str) and all(
        re.fullmatch(r"[\w. ()-]+", part) and not part.endswith((".", " ")) for part in name.split("/")
    )


def graph(spec: dict, images: list[str], seed: int, prefix: str) -> dict:
    """展开原生 H3 T2V / I2V 及 FastH3 OmniRef 模板，统一从节点 92 收片。"""
    validate(spec)
    if (not isinstance(images, list) or len(images) != len(spec.get("inputs", []))
            or not all(_relative(name) for name in images)):
        raise ValueError("H3 输入图片与所选素材不一致")
    if type(seed) is not int or not 0 <= seed < 2**64 or not _relative(prefix):
        raise ValueError("H3 随机种子或输出文件名前缀无效")

    width, height = _SIZES[spec["resolution"]][spec["ratio"]]
    frames = spec["duration"] * 24
    frames += (5 - frames) % 17
    mid = spec["model"]
    steps = _MODES[mid][2]
    reference = mid == "h3-omni"
    nodes = {
        "127": _node("UNETLoader", unet_name=_OMNI if reference else _UNET, weight_dtype="default"),
        "128": _node("CLIPLoader", clip_name=_CLIP, type="minimax", device="default"),
        "119": _node("VAELoader", vae_name=_VIDEO_VAE),
        "120": _node("VAELoader", vae_name=_AUDIO_VAE),
    }
    condition = dict(clip=["128", 0], vae=["119", 0], prompt=spec["prompt"],
                     width=width, height=height, length=frames)
    model = ["127", 0]
    if reference:
        # ComfyUI 0.50 的 Autogrow 槽位从 0 开始，提示词的 <Picture N> 从 1 开始。
        # match 保留各张参考图的画幅，不套用首尾帧的裁切。
        for i, name in enumerate(images):
            source = str(110 + i)
            nodes[source] = _node("LoadImage", image=name)
            condition[f"ref_images.ref_image_{i}"] = [source, 0]
        nodes["131"] = _node("MiniMaxH3ReferenceToVideo", audio_vae=["120", 0],
                             ref_image_size="match", **condition)
        # video_fasth3_ominiref_r2v.json 的 VSA 分支，独立蒸馏权重，无 FL2VA LoRA。
        nodes["141"] = _node("MiniMaxH3SigmaShift", model=model, shift_video=12.0, shift_audio=3.0)
        nodes["142"] = _node("ModelAttentionBackend", model=["141", 0], attention="comfy kitchen attention")
        nodes["143"] = _node("BlockSparseAttention", model=["142", 0], selection="vsa",
                             start_percent=0.0, end_percent=1.0, dense_blocks="", min_tokens=12288,
                             extra_tokens=256, sink_conditioning="exact_kv_and_rows", verbose=False,
                             **{"selection.keep_percent": 10.0})
        model = ["143", 0]
    else:
        # 原生 H3 节点会拉伸首帧、居中裁切尾帧。提前统一处理，避免人物变形。
        for i, (name, role) in enumerate(zip(images, ("first_frame", "last_frame"))):
            source, scaled = str(110 + i), str(112 + i)
            nodes[source] = _node("LoadImage", image=name)
            nodes[scaled] = _node("ImageScale", image=[source, 0], upscale_method="lanczos",
                                  width=width, height=height, crop="center")
            condition[role] = [scaled, 0]
        nodes["131"] = _node("MiniMaxH3ImageToVideo", **condition)
        if mid == "h3-preview":
            # Kijai 的 v1.2 裁剪版未标注单独的 shift，沿用 LightX2V 8 步 768p 建议值。
            nodes["134"] = _node("LoraLoaderModelOnly", model=model, lora_name=_TURBO, strength_model=1.0)
            nodes["141"] = _node("MiniMaxH3SigmaShift", model=["134", 0], shift_video=6.0, shift_audio=3.0)
            model = ["141", 0]

    nodes.update({
        "129": _node("RandomNoise", noise_seed=seed),
        "126": _node("BasicGuider", model=model, conditioning=["131", 0]),
        "123": _node("KSamplerSelect", sampler_name="euler" if steps == 8 else "res_multistep"),
        "124": _node("BasicScheduler", model=model, scheduler="simple", steps=steps, denoise=1.0),
        "125": _node("SamplerCustomAdvanced", noise=["129", 0], guider=["126", 0],
                     sampler=["123", 0], sigmas=["124", 0], latent_image=["131", 1]),
        "122": _node("VAEDecode", samples=["125", 0], vae=["119", 0]),
        "121": _node("VAEDecodeAudio", samples=["125", 0], vae=["120", 0]),
        "130": _node("CreateVideo", images=["122", 0], audio=["121", 0], fps=24.0, bit_depth=8),
        "92": _node("SaveVideo", video=["130", 0], filename_prefix=prefix, format="mp4",
                    **{"format.codec": "h264", "format.codec.encoding": "auto"}),
    })
    return nodes
