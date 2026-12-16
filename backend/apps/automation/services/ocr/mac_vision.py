"""macOS Vision 框架本地 OCR 引擎（PyObjC 桥接）。

完全本地、零成本、离线，作为文书识别管线的本地 OCR 档（优先于 RapidOCR，
后者保留为跨平台兜底）。仅 darwin 可用；``pyobjc-framework-Vision`` 以
``sys_platform == 'darwin'`` 平台标记安装，Linux/CI 自动跳过。

实测基准（2026-09-28，扫描件财产清单）：accurate 档 6/9 关键点、~1.2s/页，
显著优于 RapidOCR（3/9）。

注意：``VNRecognizeTextRequest`` 的 ``recognitionLevel`` 是 **0=accurate、
1=fast**（反直觉）。fast 档不支持中文，设反会输出整篇乱码——必须用 accurate。
"""

from __future__ import annotations

import io
import logging
import platform
from typing import Any

logger = logging.getLogger(__name__)

# Vision 框架常量（0=accurate，1=fast，见模块 docstring）
_RECOGNITION_LEVEL_ACCURATE = 0
_RECOGNITION_LANGUAGES = ["zh-Hans", "en-US"]

# 千分比 bbox 量纲（0–1000，左上原点），与 layout_backend 的坐标契约一致
_BBOX_SCALE = 1000

# 预热全进程只跑一次；由调用方按需触发，不在 import 时执行
_WARMED = False


def is_mac_vision_available() -> bool:
    """当前环境能否使用 macOS Vision OCR（平台 + 依赖双重检测）。"""
    if platform.system() != "Darwin":
        return False
    try:
        importlib_import("Vision")
        importlib_import("Foundation")
        return True
    except Exception:
        return False


def importlib_import(module_name: str) -> Any:
    """动态导入 PyObjC 模块（无类型存根，importlib 规避 mypy 缺 stub 报错）。"""
    import importlib

    return importlib.import_module(module_name)


def _clamp_milli(value: int) -> int:
    return max(0, min(_BBOX_SCALE, value))


def _vision_rect_to_bbox(rect: Any) -> list[int]:
    """Vision 归一化 boundingBox（左下原点）→ 左上原点千分比 [x0, y0, x1, y1]。"""
    origin, size = rect.origin, rect.size
    x, y, w, h = origin.x, origin.y, size.width, size.height
    return [
        _clamp_milli(round(x * _BBOX_SCALE)),
        _clamp_milli(round((1.0 - (y + h)) * _BBOX_SCALE)),
        _clamp_milli(round((x + w) * _BBOX_SCALE)),
        _clamp_milli(round((1.0 - y) * _BBOX_SCALE)),
    ]


class MacVisionOCREngine:
    """macOS Vision OCR（zh-Hans + en-US，accurate 档）。

    接口对齐 ``OCRService.recognize``：输入图片路径，返回识别文本（行以换行拼接）。
    """

    @staticmethod
    def _build_request(Vision: Any) -> Any:
        """构造 accurate 档文本识别请求（recognitionLevel/language 锚点不可改）。"""
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(_RECOGNITION_LEVEL_ACCURATE)
        request.setUsesLanguageCorrection_(True)
        request.setRecognitionLanguages_(_RECOGNITION_LANGUAGES)
        return request

    @staticmethod
    def _handler_from_bytes(image_bytes: bytes) -> tuple[Any, Any]:
        """纯内存构造 VNImageRequestHandler（NSData 直传，不落临时文件）。"""
        Vision = importlib_import("Vision")
        Foundation = importlib_import("Foundation")
        nsdata = Foundation.NSData.dataWithBytes_length_(image_bytes, len(image_bytes))
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(nsdata, None)
        return handler, Vision

    def _perform_ocr(self, handler: Any, Vision: Any) -> list[Any]:
        """执行文本识别请求，返回 observation 列表（Vision 原顺序）。"""
        request = self._build_request(Vision)
        ok, error = handler.performRequests_error_([request], None)
        if not ok:
            raise RuntimeError(f"macOS Vision OCR 执行失败: {error}")
        return list(request.results() or [])

    def _recognize_lines(self, handler: Any, Vision: Any) -> list[str]:
        lines: list[str] = []
        for observation in self._perform_ocr(handler, Vision):
            candidates = observation.topCandidates_(1)
            if candidates:
                lines.append(str(candidates[0].string()))
        return lines

    def recognize(self, image_path: str) -> str:  # pragma: no cover -- darwin 专用
        Vision = importlib_import("Vision")
        Foundation = importlib_import("Foundation")

        url = Foundation.NSURL.fileURLWithPath_(str(image_path))
        handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)

        lines = self._recognize_lines(handler, Vision)
        text = "\n".join(lines)
        logger.info("macOS Vision OCR 完成: %s, %d 行", image_path, len(lines))
        return text

    def recognize_bytes(self, image_bytes: bytes) -> str:
        """图片字节转写（纯内存：NSData → VNImageRequestHandler，无临时文件）。"""
        handler, Vision = self._handler_from_bytes(image_bytes)
        return "\n".join(self._recognize_lines(handler, Vision))

    def recognize_bytes_with_layout(self, image_bytes: bytes) -> list[dict[str, Any]]:
        """识别图片字节并返回带千分比 bbox 的文本块（左上原点 0–1000，Vision 原顺序）。

        每项形如 ``{"bbox": [x0, y0, x1, y1], "text": str, "confidence": float}``；
        无候选文本或 bbox 退化（x1<=x0 或 y1<=y0）的 observation 跳过。
        """
        handler, Vision = self._handler_from_bytes(image_bytes)
        blocks: list[dict[str, Any]] = []
        for observation in self._perform_ocr(handler, Vision):
            candidates = observation.topCandidates_(1)
            if not candidates:
                continue
            bbox = _vision_rect_to_bbox(observation.boundingBox())
            if bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
                continue
            candidate = candidates[0]
            blocks.append(
                {
                    "bbox": bbox,
                    "text": str(candidate.string()),
                    "confidence": float(candidate.confidence()),
                }
            )
        return blocks

    def warmup(self) -> None:
        """预热 Vision 文本识别（accurate 中文模型首次加载），任何失败都不抛。

        由调用方在懒加载引擎后按需调用；只在 Darwin 且 pyobjc 可用时执行，
        用内存生成的 16x16 白图走完整请求，不发真实业务图片、不落临时文件。
        """
        global _WARMED
        if _WARMED:
            return
        try:
            if not is_mac_vision_available():
                return
            from PIL import Image

            buffer = io.BytesIO()
            Image.new("RGB", (16, 16), "white").save(buffer, format="PNG")
            self.recognize_bytes(buffer.getvalue())
            _WARMED = True
        except (ImportError, RuntimeError, OSError, ValueError, AttributeError) as e:
            logger.debug("macOS Vision 预热失败: %s", e)
