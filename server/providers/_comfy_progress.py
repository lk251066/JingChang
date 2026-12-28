"""ComfyUI 的只读事件通道。一个工作线程持有一条连接，结果仍以原单 HTTP 回执为准。"""

import json
import time
import uuid

try:
    from websockets.sync.client import connect
except ImportError:  # 只装了基本服务依赖的旧环境仍可轮询
    connect = None


# 百分比表示已经观察到的工作流阶段，不根据用时猜进度。多个加载节点可能交错执行。
_STAGES = {
    "LoadImage": (12, "读取参考图"),
    "ImageScale": (12, "适配参考图尺寸"),
    "ImageScaleToTotalPixels": (12, "适配参考图尺寸"),
    "UNETLoader": (12, "加载生成模型"),
    "CLIPLoader": (12, "加载提示词编码器"),
    "VAELoader": (12, "加载编解码器"),
    "LoraLoaderModelOnly": (12, "加载模型适配器"),
    "Load LakonLab Adapter": (12, "加载模型适配器"),
    "CLIPTextEncode": (17, "编码提示词"),
    "TextEncodeMOSSImageEdit": (17, "编码提示词和参考图"),
    "MiniMaxH3ReferenceToVideo": (17, "编码提示词和参考图"),
    "MiniMaxH3ImageToVideo": (17, "编码分镜提示词"),
    "KSampler": (22, "准备采样"),
    "SamplerCustomAdvanced": (22, "准备采样"),
    "VAEDecode": (86, "解码画面"),
    "DWD Decode": (86, "解码画面"),
    "VAEDecodeAudio": (86, "解码音频"),
    "CreateVideo": (91, "合成音画"),
    "SaveVideo": (93, "封装视频"),
    "SaveImage": (93, "保存图片"),
}
_END = {"execution_success", "execution_error", "execution_interrupted"}


class ProgressStream:
    def __init__(self, url, prompt_id, graph, available):
        self._url = url
        self._prompt = uuid.UUID(prompt_id)
        self._types = {node: item["class_type"] for node, item in graph.items()}
        self._available = available
        self._socket = None
        self._retry = 0
        self._ended = False

    @property
    def polling_only(self):
        return self._socket is None and not self._ended

    def open(self):
        if self._ended or self._socket is not None or connect is None or time.monotonic() < self._retry:
            return
        try:
            if self._available():
                self._socket = connect(self._url, proxy=None, open_timeout=3, close_timeout=1,
                                       ping_interval=24, ping_timeout=65, max_size=4 * 1024 * 1024)
        except Exception:
            # 连接失败绝不能改变提交结果、触发再次提交或妨碍 HTTP 查单。
            self._retry = time.monotonic() + 30

    def close(self):
        ws, self._socket = self._socket, None
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def _read(self, raw):
        if not isinstance(raw, str):  # 忽略二进制预览和所有非本单事件
            return None
        try:
            item = json.loads(raw)
            data = item["data"]
            if uuid.UUID(data["prompt_id"]) != self._prompt:
                return None
            kind = item["type"]
            if not isinstance(kind, str):
                return None
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
            return None
        if kind in _END:
            self._ended = True
            if kind == "execution_success":
                return 95, "生成完成，核对文件"
            return None
        if kind == "execution_start":
            return 9, "工作流已开始"
        node = data.get("node", data.get("node_id"))
        if type(node) not in (int, str):
            return None
        op = self._types.get(str(node))
        if kind == "executing":
            return _STAGES.get(op)
        if kind == "progress" and op in ("SamplerCustomAdvanced", "KSampler"):
            value, total = data.get("value"), data.get("max")
            if type(value) is int and type(total) is int and 0 <= value <= total and 0 < total <= 10000:
                return 22 + 60 * value // total, f"采样 {value}/{total}"
        return None

    def updates(self, seconds):
        """利用两次 HTTP 轮询之间的时间收事件。即使消息持续不断也按时查原单。"""
        deadline = time.monotonic() + seconds
        self.open()
        if self._socket is None:
            time.sleep(max(0, deadline - time.monotonic()))
            return
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                raw = self._socket.recv(timeout=remaining)
            except TimeoutError:
                return
            except Exception:
                self.close()
                self._retry = time.monotonic() + 30
                return
            stage = self._read(raw)
            if stage:
                yield stage
            if self._ended:
                self.close()
                return
