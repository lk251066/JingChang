"""ComfyUI 上的 pi-H3 1.5 FL2VA。复用 H3 首尾帧、音频和视频封装。"""

from __future__ import annotations

from . import h3


_MODEL = "pi-h3-1.5"
_BASE = "h3-quality"
_ADAPTER = "pi_h3_1_5_4step_dwd_adapter_int8_convrot.safetensors"


def catalog() -> list[dict]:
    base = next(row for row in h3.catalog() if row["id"] == _BASE)
    return [{
        **base,
        "id": _MODEL,
        "name": "pi-H3 1.5 · 4 步 DWD",
        "note": "支持文生视频、首帧和首尾帧，图片居中裁切。建议写清人物动作和镜头运动。"
                "含原生音频，5 秒约出 5.17 秒。默认 480p，768p 长镜头可能显存不足。",
    }]


def _base_spec(spec: dict) -> dict:
    if not isinstance(spec, dict) or spec.get("model") != _MODEL:
        raise ValueError("请选择 pi-H3 1.5 视频模型")
    return {**spec, "model": _BASE}


def validate(spec: dict) -> None:
    h3.validate(_base_spec(spec))


def graph(spec: dict, images: list[str], seed: int, prefix: str) -> dict:
    """按 Lakonik/ComfyUI-piFlow 的 pi-H3-1_5-DWD.json 展开 4 步分支。"""
    nodes = h3.graph(_base_spec(spec), images, seed, prefix)
    ids = {node["class_type"]: key for key, node in nodes.items()}

    # 直接接未叠加 Turbo 的 FL2VA。DWD 适配器包含像素输出层，须用专用加载器。
    nodes["pi_adapter"] = h3._node(
        "Load LakonLab Adapter", model=[ids["UNETLoader"], 0],
        adapter_name=_ADAPTER, adapter_strength=1.0,
    )
    nodes["pi_shift"] = h3._node(
        "MiniMaxH3SigmaShift", model=["pi_adapter", 0], shift_video=12.0, shift_audio=3.0,
    )
    # ComfyUI 0.48+ 内置 Spark。没有适配的内核或序列较短时，节点自动使用普通注意力。
    nodes["pi_attention"] = h3._node(
        "BlockSparseAttention", model=["pi_shift", 0], selection="spark-attn",
        start_percent=0.0, end_percent=1.0, dense_blocks="", min_tokens=12288,
        extra_tokens=0, sink_conditioning="exact_kv_and_rows", verbose=False,
        **{"selection.keep_percent": 20.0},
    )
    model = ["pi_attention", 0]
    nodes[ids["BasicGuider"]]["inputs"]["model"] = model
    nodes[ids["KSamplerSelect"]] = h3._node("KSamplerSelect", sampler_name="euler")
    nodes[ids["BasicScheduler"]] = h3._node(
        "pi-Flow Scheduler", model=model, steps=4, min_raw_t=0.0, max_raw_t=1.0,
        final_step_size_scale=0.5,
    )
    # DWD 从采样器的第一个输出读取末步画面。视频 VAE 仍负责首尾帧编码。
    nodes[ids["VAEDecode"]] = h3._node("DWD Decode", samples=[ids["SamplerCustomAdvanced"], 0])
    return nodes
