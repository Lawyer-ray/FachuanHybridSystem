"""Business logic services."""

from __future__ import annotations

"""
OCR 服务 - 统一路由层

根据 SystemConfig 中的 OCR_PROVIDER 配置，自动路由到：
- auto: macOS 优先 Apple Vision，其他平台 RapidOCR（默认）
- local: 本地 RapidOCR 引擎
- paddleocr_api: 百度 PaddleOCR API 云端引擎
- mac_vision: macOS Vision 本地引擎（仅 Darwin，不可用或失败自动回落 local）

本地 RapidOCR 的模型档位由 ``FACHUAN_OCR_TIER`` 选择（默认 PP-OCRv5 server，见 ``resolve_ocr_tier``）。
"""

import io
import logging
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from apps.core.llm.egress_policy import local_layout_only_enabled
from apps.core.protocols.ocr_types import OCRRawResult, OCRTextResult

# Vision 千分比 bbox 量纲（0–1000，左上原点）
_VISION_BBOX_SCALE = 1000

logger = logging.getLogger(__name__)

# 全局 OCR 引擎实例缓存(按模型档位名分桶,避免 fast/accurate 串用同一引擎)
_ocr_engine_cache: dict[str, Any] = {}

#: 低置信度过滤阈值默认值（``FACHUAN_OCR_MIN_SCORE`` 可覆盖，见 ``_resolve_min_score``）。
DEFAULT_MIN_SCORE = 0.50

#: 本地 OCR 档位 env：决定 RapidOCR 用哪套模型（缓存档案键也带这个标识）。
_OCR_TIER_ENV = "FACHUAN_OCR_TIER"

#: PP-OCRv5 SERVER —— 默认档，精度最高、最慢（实测 rec 占 81–90% 墙钟）。
OCR_TIER_V5_SERVER = "v5_server"
#: PP-OCRv5 mobile —— 速度与 v6 small 同量级，精度未抽测。
OCR_TIER_V5_MOBILE = "v5_mobile"
#: RapidOCR 3.10.1 自带默认档 PP-OCRv6 small —— 同线程比 v5 server 快 25–36×，精度未抽测。
OCR_TIER_V6_SMALL = "v6_small"

DEFAULT_OCR_TIER = OCR_TIER_V5_SERVER


@dataclass(frozen=True)
class OcrTierSpec:
    """一个本地 OCR 档位：决定 RapidOCR 构造参数、引擎缓存桶与页缓存档案标识。

    ``ocr_version``/``model_type`` 成对给出；两者为 None 时不给 RapidOCR 传 Det/Rec
    params，直接用其自带默认模型（3.10.1 是 PP-OCRv6 small）—— ``v6_small`` 档的
    构造参数因此逐字节等于「只设线程数」。
    """

    name: str
    #: 是否 PP-OCRv5 阵营（沿用 ``use_v5`` bool 口径：True = v5，False = v6 small）。
    use_v5: bool
    #: 日志里给人看的档位名（对外报「初始化哪一档」时只用这个字段）。
    label: str
    ocr_version: str | None = None
    model_type: str | None = None


_OCR_TIER_SPECS: dict[str, OcrTierSpec] = {
    OCR_TIER_V5_SERVER: OcrTierSpec(
        name=OCR_TIER_V5_SERVER,
        use_v5=True,
        label="PP-OCRv5 server",
        ocr_version="PP-OCRv5",
        model_type="server",
    ),
    OCR_TIER_V5_MOBILE: OcrTierSpec(
        name=OCR_TIER_V5_MOBILE,
        use_v5=True,
        label="PP-OCRv5 mobile",
        ocr_version="PP-OCRv5",
        model_type="mobile",
    ),
    OCR_TIER_V6_SMALL: OcrTierSpec(
        name=OCR_TIER_V6_SMALL,
        use_v5=False,
        label="PP-OCRv6 small",
    ),
}

#: Det 阈值/参数的 env 覆盖表：env 名 → RapidOCR params 键。
#: 未设的键一律不传（RapidOCR 用自带默认值），保证默认行为逐字节不变。
_DET_PARAM_ENV: tuple[tuple[str, str], ...] = (
    ("FACHUAN_OCR_BOX_THRESH", "Det.box_thresh"),
    ("FACHUAN_OCR_UNCLIP_RATIO", "Det.unclip_ratio"),
    ("FACHUAN_OCR_THRESH", "Det.thresh"),
)

#: 预热标志：进程内只真正预热一次（见 ``warmup_ocr_engine``）。
_warmup_done = False
_warmup_lock = threading.Lock()

#: provider 解析锁：并发首访时只读一次 SystemConfig（见 ``OCRService.provider``）。
_provider_resolve_lock = threading.Lock()


def _config_generation() -> int:
    """跨进程配置代次（缓存不可用时返回 0 = 只靠实例级失效）。"""
    try:
        from apps.core.llm.key_health import config_generation

        return config_generation()
    except (ImportError, AttributeError, OSError):  # pragma: no cover
        return 0


def invalidate_ocr_provider_cache() -> None:
    """递增跨进程配置代次（后台保存 OCR_PROVIDER 后调用）。

    常驻进程的 ``OCRService`` 实例按代次比对，代次变了下一次访问自动重读 SystemConfig，
    不需要重启 gunicorn/qcluster/uvicorn。缓存不可用时退化为进程内已实例的旧值
    （短期进程通常单次识别即销毁实例，影响有限）。
    """
    try:
        from apps.core.llm.key_health import bump_config_generation

        bump_config_generation()
    except (ImportError, AttributeError, OSError):  # pragma: no cover
        logger.debug("递增配置代次失败", exc_info=True)


#: 本地引擎推理串行锁。全进程共用一个 RapidOCR 实例（``get_ocr_engine`` 单例），
#: 而 pdf_splitting / image_rotation / 图片分类都用线程池并发喂页。onnxruntime 的会话
#: 不保证多线程同时 ``__call__`` 安全（偶发输出错乱 / 崩），代价只是把推理串起来——
#: 本机本来就是 CPU 密集型，串行的墙钟损失远小于一个偶发错字的代价。
#: 确认过自家模型并发安全时可用 ``FACHUAN_OCR_SERIALIZE=0`` 关掉。
_local_infer_lock = threading.Lock()

#: 引擎构建锁。**不是可选的性能优化，是正确性问题**：
#: `pdf_splitting.parallel_ocr` 用线程池逐页识别，多个线程同时首次调用
#: `get_ocr_engine()` 时都会看到「缓存未命中」，于是各自 `RapidOCR(...)` 一次——
#: 实测 6 个 worker 建了 6 个 ONNX 会话，光模型加载就吃掉 22s（占整份取字 25.5s 的
#: 86%），而且这几个会话随后争抢 CPU，比单会话还慢。
#: 加上双检锁后：引擎只建一次，其余线程直接复用。
_ocr_engine_lock = threading.Lock()


def resolve_ocr_tier(tier: str | bool | None = None) -> OcrTierSpec:
    """解析本地 OCR 档位（``FACHUAN_OCR_TIER``，未设 = ``v5_server`` 现行默认）。

    ``tier`` 传档位名或旧的 ``use_v5`` bool 口径（True = v5 server，False = v6 small）
    时按传入值解析、不读 env；传 None（默认）才读 ``FACHUAN_OCR_TIER``。未知取值只
    warning 并回退默认档：手滑的 env 不该让识别路径换档或抛错。
    """
    if isinstance(tier, bool):
        return _OCR_TIER_SPECS[OCR_TIER_V5_SERVER if tier else OCR_TIER_V6_SMALL]
    raw = (tier if tier is not None else (os.environ.get(_OCR_TIER_ENV, "") or "")).strip().lower()
    if not raw:
        return _OCR_TIER_SPECS[DEFAULT_OCR_TIER]
    spec = _OCR_TIER_SPECS.get(raw)
    if spec is None:
        logger.warning(
            "%s=%r 不是支持的 OCR 档位（%s），按默认档 %s 处理",
            _OCR_TIER_ENV,
            raw,
            "/".join(_OCR_TIER_SPECS),
            DEFAULT_OCR_TIER,
        )
        return _OCR_TIER_SPECS[DEFAULT_OCR_TIER]
    return spec


def get_ocr_engine(tier: str | bool | None = None) -> Any:  # 内部实现，外部请通过 ServiceLocator.get_ocr_service() 获取
    """
    获取本地 OCR 引擎实例(单例模式，按档位分桶)

    注意：此函数为 OCRService 内部实现细节，外部模块不应直接调用。
    请通过 ServiceLocator.get_ocr_service() 获取 IOcrService 实例。

    Args:
        tier: 档位名（``FACHUAN_OCR_TIER`` 取值）或旧 ``use_v5`` bool 口径；
            None（默认）跟随 ``FACHUAN_OCR_TIER``，未设即 PP-OCRv5 server

    Returns:
        RapidOCR 实例
    """
    global _ocr_engine_cache

    # 第三方 OCR 库日志较多（模型路径/加载细节），统一压到 WARNING 并关闭传播
    for logger_name in ("RapidOCR", "rapidocr", "onnxruntime"):
        third_party_logger = logging.getLogger(logger_name)
        third_party_logger.setLevel(logging.WARNING)
        third_party_logger.propagate = False

    spec = resolve_ocr_tier(tier)
    cached = _ocr_engine_cache.get(spec.name)
    if cached is not None:
        return cached

    with _ocr_engine_lock:
        # 双检：等锁期间可能已被别的线程建好，直接复用
        cached = _ocr_engine_cache.get(spec.name)
        if cached is not None:
            return cached
        _ocr_engine_cache[spec.name] = _build_ocr_engine(spec)
        return _ocr_engine_cache[spec.name]


def _ocr_serialize_enabled() -> bool:
    """本地引擎推理是否串行化（``FACHUAN_OCR_SERIALIZE``，默认 1 开，``0`` 关）。"""
    raw = (os.environ.get("FACHUAN_OCR_SERIALIZE", "1") or "").strip()
    return raw != "0"


def _resolve_ocr_threads() -> int:
    """单个 RapidOCR 会话的 intra-op 线程数（默认 min(4, cpu)，可用 FACHUAN_OCR_THREADS 覆盖）。

    不设时 onnxruntime 默认按全机核数开线程（本机 40 核 = 每个会话 40 线程）；
    pdf_splitting 的线程池再乘以 worker 数会严重过订阅（40×N 线程抢 40 核）。
    """
    raw = (os.environ.get("FACHUAN_OCR_THREADS", "") or "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            logger.warning("FACHUAN_OCR_THREADS=%r 非整数，按默认值处理", raw)
    return max(1, min(4, os.cpu_count() or 1))


def _resolve_min_score() -> float:
    """低置信度过滤阈值（``FACHUAN_OCR_MIN_SCORE``，默认 0.50）。

    置信度分布随模型阵营/扫描质量漂移，写死在代码里就变成「换模型先改源码」。
    解析失败回退默认值并 warning：一个手滑的 env 不该把自己整页文字滤没。
    """
    raw = (os.environ.get("FACHUAN_OCR_MIN_SCORE", "") or "").strip()
    if not raw:
        return DEFAULT_MIN_SCORE
    try:
        return float(raw)
    except ValueError:
        logger.warning("FACHUAN_OCR_MIN_SCORE=%r 非数值，回退默认值 %.2f", raw, DEFAULT_MIN_SCORE)
        return DEFAULT_MIN_SCORE


def _ocr_det_param_overrides() -> dict[str, float]:
    """Det 阈值/参数的 env 覆盖；未设（或非数值）的键不返回 → 不传给 RapidOCR。"""
    overrides: dict[str, float] = {}
    for env_name, param_key in _DET_PARAM_ENV:
        raw = (os.environ.get(env_name, "") or "").strip()
        if not raw:
            continue
        try:
            overrides[param_key] = float(raw)
        except ValueError:
            logger.warning("%s=%r 非数值，忽略该项（沿用 RapidOCR 默认值）", env_name, raw)
    return overrides


def _warmup_image() -> Any:
    """预热用极小图（32x32 白图）：只为把 ONNX 会话与首次推理路径走通，不关心识别内容。"""
    return Image.new("RGB", (32, 32), "white")


def warmup_ocr_engine(tier: str | bool | None = None) -> bool:
    """预热本地 OCR 引擎，把模型加载/首次推理的代价从第一个真实请求里挪到启动期。

    按当前解析出的 provider 分流：``mac_vision`` 调 ``MacVisionOCREngine().warmup()``，
    不加载 RapidOCR ONNX；``local`` 才预热 RapidOCR。进程内只真正预热一次（双检 +
    模块标志 ``_warmup_done``）：预热本身在主线程里跑一次推理，重复预热只是白付一次
    启动延迟。

    失败按具体异常吞掉并记日志：预热只是加速，引擎缺失/加载报错要由后续真实
    识别路径去暴露，不能让预热把服务启动打挂。

    Args:
        tier: 预热哪一档模型（与 ``get_ocr_engine`` 同口径，默认跟随 ``FACHUAN_OCR_TIER``）

    Returns:
        True = 本次真的跑了一次预热；False = 已预热过（或预热失败）。
    """
    global _warmup_done
    if _warmup_done:
        return False
    with _warmup_lock:
        if _warmup_done:
            return False
        # 先置位再预热：失败也不重试。把「模型加载失败」的代价摊到每次调用上，
        # 比根本不预热还慢。
        _warmup_done = True
        try:
            provider = _warmup_provider()
            if provider is None:
                # provider 判不出来（DB/缓存未就绪）：不盲预热点错引擎，跳过。
                logger.debug("本地 OCR 预热跳过：无法判定 provider")
                return False
            if provider == "mac_vision":
                from apps.automation.services.ocr.mac_vision import MacVisionOCREngine

                MacVisionOCREngine().warmup()
                return True
            engine = get_ocr_engine(tier)
            image = _warmup_image()
            if _ocr_serialize_enabled():
                with _local_infer_lock:
                    engine(image)
            else:
                engine(image)
        except (ImportError, OSError, RuntimeError, ValueError, TypeError, AttributeError) as e:
            logger.warning("本地 OCR 引擎预热失败（不影响后续识别）: %s", e)
            return False
    return True


def _warmup_provider() -> str | None:
    """预热时解析当前 OCR provider；配置读不到时按平台自动档（Mac→mac_vision，其余 local）。"""
    try:
        return OCRService().provider
    except (ImportError, AttributeError, OSError, RuntimeError, ValueError):
        from apps.automation.services.ocr.mac_vision import is_mac_vision_available

        logger.debug("预热解析 OCR provider 失败，按平台自动档处理", exc_info=True)
        return "mac_vision" if is_mac_vision_available() else "local"


def _build_ocr_engine(spec: OcrTierSpec) -> Any:
    """真正构造引擎（调用方必须持有 `_ocr_engine_lock`）。"""
    from rapidocr import ModelType, OCRVersion, RapidOCR

    threads = _resolve_ocr_threads()
    engine_params: dict[str, Any] = {
        "EngineConfig.onnxruntime.intra_op_num_threads": threads,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        # env 没设时返回空字典 → params 逐字节不变
        **_ocr_det_param_overrides(),
    }
    logger.info("初始化 RapidOCR 引擎 (%s, intra_op=%d)", spec.label, threads)
    if spec.ocr_version and spec.model_type:
        ocr_version = OCRVersion(spec.ocr_version)
        model_type = ModelType(spec.model_type)
        return RapidOCR(
            params={
                **engine_params,
                "Det.ocr_version": ocr_version,
                "Det.model_type": model_type,
                "Rec.ocr_version": ocr_version,
                "Rec.model_type": model_type,
            }
        )
    # 档位没指定模型 → 不传 Det/Rec params，沿用 RapidOCR 自带默认档（PP-OCRv6 small）
    return RapidOCR(params=engine_params)


def _platform_aware_local_provider() -> str:
    """平台感知的本地 provider：macOS Vision 可用走 ``mac_vision``，否则 ``local``。

    ``auto`` 解析与保密模式（``PDF_SPLIT_LAYOUT_LOCAL_ONLY=1``）回落共用的唯一判据。
    """
    from apps.automation.services.ocr.mac_vision import is_mac_vision_available

    return "mac_vision" if is_mac_vision_available() else "local"


def _get_ocr_provider() -> str:  # pragma: no cover
    """从 SystemConfig 获取 OCR 提供者（未配置/空值默认 auto）"""
    from apps.core.services.system_config_service import SystemConfigService

    raw = str(SystemConfigService().get_value("OCR_PROVIDER", "auto") or "").strip().lower()
    return raw or "auto"


def _decode_image_size(image_bytes: bytes) -> tuple[int, int]:
    """PIL 解码图片宽高；失败按 1000×1000 兜底（与 Vision 千分比框同量纲）。

    R2-12：改用 ``open_image_checked``（40M 像素上限），与其余图片路径统一口径。
    """
    from apps.core.utils.image_guard import open_image_checked

    try:
        with open_image_checked(image_bytes, context="ocr-vision-size") as img:
            width, height = img.size
    except (OSError, ValueError, TypeError, Image.DecompressionBombError):
        return _VISION_BBOX_SCALE, _VISION_BBOX_SCALE
    if width <= 0 or height <= 0:
        return _VISION_BBOX_SCALE, _VISION_BBOX_SCALE
    return width, height


def _vision_blocks_to_raw_result(blocks: list[dict[str, Any]], image_bytes: bytes) -> OCRRawResult:
    """Vision 千分比 bbox 文本块 → RapidOCR 形状的四点像素框结果。"""
    width, height = _decode_image_size(image_bytes)
    txts: list[str] = []
    scores: list[float] = []
    boxes: list[list[list[float]]] = []
    for block in blocks:
        x0, y0, x1, y1 = (float(value) for value in block["bbox"])
        left = x0 * width / _VISION_BBOX_SCALE
        top = y0 * height / _VISION_BBOX_SCALE
        right = x1 * width / _VISION_BBOX_SCALE
        bottom = y1 * height / _VISION_BBOX_SCALE
        txts.append(str(block["text"]))
        scores.append(float(block["confidence"]))
        boxes.append([[left, top], [right, top], [right, bottom], [left, bottom]])
    return OCRRawResult(txts=txts, scores=scores, boxes=boxes)


class OCRService:
    """OCR 服务类 - 统一路由层

    ``tier`` 是本地引擎的模型档位（见 ``resolve_ocr_tier``）；``use_v5`` 只是它的
    bool 投影（True = v5 阵营，False = v6 small），保留旧口径给显式传 ``use_v5`` 的调用方。
    """

    def __init__(self, use_v5: bool | None = None, provider: str | None = None) -> None:
        """
        初始化 OCR 服务

        Args:
            use_v5: 显式档位口径（True = PP-OCRv5 server，False = PP-OCRv6 small），
                None（默认）跟随 ``FACHUAN_OCR_TIER``，仅本地模式生效
            provider: OCR 引擎选择，None 时从 SystemConfig 读取
        """
        self.tier = resolve_ocr_tier(use_v5)
        self.use_v5 = self.tier.use_v5
        self._provider = provider
        self._resolved_provider: tuple[str, int] | None = None
        self._ocr: Any | None = None
        self._paddleocr_engine: Any | None = None

    @property
    def provider(self) -> str:
        """获取当前 OCR 提供者（显式传入优先；否则按 SystemConfig 代次缓存解析）。

        ``_provider`` 只保存**显式传入**的值；未传入时取 ``_get_ocr_provider()`` 并按
        跨进程代次缓存原始取值（同一代次内不重复查库/Redis，并发首访只解析一次）。
        后台保存 ``OCR_PROVIDER`` 会把代次 +1，常驻的 gunicorn/qcluster/uvicorn 进程
        下一次识别就用上新值，无需重启。

        ``auto``/空值按本机实际能力解析为 ``mac_vision`` 或 ``local``（每次现判，不缓存
        平台结论——同一进程内 Vision 可用性是稳定的，但这样测试/降级行为可预期）。
        """
        if self._provider:
            raw = self._provider
        else:
            generation = _config_generation()
            cached = getattr(self, "_resolved_provider", None)
            if cached is not None and cached[1] == generation:
                raw = cached[0]
            else:
                with _provider_resolve_lock:
                    cached = getattr(self, "_resolved_provider", None)
                    if cached is not None and cached[1] == generation:
                        raw = cached[0]
                    else:
                        raw = _get_ocr_provider()
                        self._resolved_provider = (raw, generation)
        normalized = str(raw or "").strip().lower()
        if normalized in ("", "auto"):
            return _platform_aware_local_provider()
        if normalized == "paddleocr_api" and local_layout_only_enabled():
            # 保密开关（V2-new-6 / 029-be-automation-1）：进程级「一个字都不许出本机」
            # 必须在统一路由层生效，否则所有经 ServiceLocator.get_ocr_service() 的
            # 调用方（监督卡检测、快递邮单、聊天记录抽帧……）都会把影像发往云端。
            logger.warning("PDF_SPLIT_LAYOUT_LOCAL_ONLY=1：保密模式禁止云端 OCR，paddleocr_api 强制回落本机引擎")
            return _platform_aware_local_provider()
        return normalized

    @property
    def ocr(self) -> Any:
        """懒加载本地 OCR 引擎（按本实例档位取，不重新读 env）"""
        if self._ocr is None:
            self._ocr = get_ocr_engine(self.tier.name)
        return self._ocr

    def _run_local_engine(self, image: Any) -> Any:
        """调本地 RapidOCR 引擎（必要时串行，见 ``_ocr_serialize_enabled``）。

        只包本地引擎的实际推理（``engine(image)``）：云端 provider（paddleocr_api）与
        mac_vision 走各自的分支，不等这把锁——它们的并发是网络 / 系统框等待，
        串行化只会白白变慢。
        """
        engine = self.ocr
        if not _ocr_serialize_enabled():
            return engine(image)
        with _local_infer_lock:
            return engine(image)

    @property
    def paddleocr_engine(self) -> Any:
        """懒加载 PaddleOCR API 引擎"""
        if self._paddleocr_engine is None:
            from apps.automation.services.ocr.paddleocr_api_service import PaddleOCRApiEngine

            self._paddleocr_engine = PaddleOCRApiEngine()
        return self._paddleocr_engine

    def recognize(self, image_path: str) -> str:  # pragma: no cover
        """
        识别图片中的文字

        Args:
            image_path: 图片路径

        Returns:
            识别出的文字内容
        """
        provider = self.provider
        if provider == "paddleocr_api":
            return self._recognize_via_paddleocr_path(image_path)
        if provider == "mac_vision":
            mac_text = self._recognize_via_mac_vision_path(image_path)
            if mac_text is not None:
                return mac_text

        result = self._run_local_engine(image_path)
        if result and result.txts:
            return "\n".join(result.txts)
        return ""

    def recognize_with_boxes(
        self, image_path: str
    ) -> tuple[list[list[Any]] | None, list[float] | None]:  # pragma: no cover
        """
        识别图片中的文字,返回带位置信息的结果

        Args:
            image_path: 图片路径

        Returns:
            (结果列表, 置信度列表)
            结果列表格式: [[box, text, score], ...]
        """
        provider = self.provider
        if provider == "paddleocr_api":
            logger.warning("PaddleOCR API 模式不支持带位置信息的识别，降级到本地 RapidOCR")
            # 降级到本地引擎
            result = self._run_local_engine(image_path)
        elif provider == "mac_vision":
            # mac_vision 返回 RapidOCR 形状的四点像素框（见 _vision_blocks_to_raw_result），
            # 与本方法契约一致；不可用/失败时回落本地 RapidOCR。
            vision_result = self._recognize_raw_via_mac_vision_path(image_path)
            result = vision_result if vision_result is not None else self._run_local_engine(image_path)
        else:
            result = self._run_local_engine(image_path)

        if result and result.boxes is not None:
            boxes_with_text: list[Any] = []
            for _i, (box, txt, score) in enumerate(zip(result.boxes, result.txts, result.scores, strict=False)):
                boxes_with_text.append([box, txt, score])
            return boxes_with_text, list(result.scores)
        return None, None

    def recognize_raw(self, image_bytes: bytes) -> Any:  # pragma: no cover
        """
        调用底层 OCR 引擎，返回原始结果对象

        用于需要访问 boxes/scores 等原始数据的场景（如方向检测、重命名 OCR）。

        Args:
            image_bytes: 图片字节数据

        Returns:
            RapidOCR 原始结果对象，包含 .txts, .boxes, .scores 等属性
        """
        if self.provider == "mac_vision":
            vision_result = self._recognize_raw_via_mac_vision(image_bytes)
            if vision_result is not None:
                return vision_result
        return self._run_local_engine(image_bytes)

    def recognize_bytes(self, image_bytes: bytes) -> str:  # pragma: no cover
        """
        识别图片字节数据中的文字

        Args:
            image_bytes: 图片字节数据

        Returns:
            识别出的文字内容
        """
        provider = self.provider
        if provider == "paddleocr_api":
            return self._recognize_via_paddleocr_bytes(image_bytes)
        if provider == "mac_vision":
            mac_text = self._recognize_via_mac_vision_bytes(image_bytes)
            if mac_text is not None:
                return mac_text

        result = self._run_local_engine(image_bytes)
        if result and result.txts:
            return "\n".join(result.txts)
        return ""

    def recognize_bytes_local(self, image_bytes: bytes) -> str:
        """**只用本地引擎**识图，一次云端调用都不发（平台感知：Vision 优先，RapidOCR 兜底）。

        专供「云端版面调用刚刚失败过」的调用方（``ocr_handler._recognize_page``）：那里
        已经付过一次云端代价（超时最坏 600s），再调 ``recognize_bytes`` 会**为同一页
        第二次打云端**，等于把失效时的墙钟翻倍。走本方法只付一次云端代价就落到本地。

        与 ``recognize_bytes`` 的区别只在「不碰 paddleocr_api」：provider 是云端时，
        这里仍按本机能力用 Vision / RapidOCR；provider 是 mac_vision 时同样走 Vision；
        只有显式 ``provider=local`` 才严格只用 RapidOCR（用户主动钉死本地 RapidOCR）。

        Args:
            image_bytes: 图片字节数据

        Returns:
            识别出的文字内容（本地无结果时为空串）
        """
        if self.provider == "local":
            # 显式钉死 local 的调用方（如 doc_verify 的本地分支）：严格只用 RapidOCR，
            # 不偷偷换 Vision——否则用户以为改的是 RapidOCR 档却拿到另一引擎的结果。
            result = self._run_local_engine(image_bytes)
            if result and result.txts:
                return "\n".join(result.txts)
            return ""
        mac_text = self._recognize_via_mac_vision_bytes(image_bytes)
        if mac_text is not None:
            return mac_text
        result = self._run_local_engine(image_bytes)
        if result and result.txts:
            return "\n".join(result.txts)
        return ""

    def _mac_vision_engine_or_none(self) -> Any | None:
        """返回可用的 MacVisionOCREngine；非 Darwin 或缺 pyobjc 时返回 None。

        首次创建时调用 ``warmup()``（幂等：模块级 ``_WARMED`` 保证全进程只真正预热一次）。
        导入留在方法体内：pyobjc 只在 Darwin 安装，Linux/CI 不能在 import 期碰 Vision。
        """
        from apps.automation.services.ocr.mac_vision import MacVisionOCREngine, is_mac_vision_available

        if not is_mac_vision_available():
            return None
        engine = MacVisionOCREngine()
        engine.warmup()
        return engine

    def _recognize_via_mac_vision_path(self, image_path: str) -> str | None:
        """macOS Vision 识别图片文件；不可用或失败返回 None（调用方回落本地 RapidOCR）。"""
        try:
            engine = self._mac_vision_engine_or_none()
            if engine is None:
                return None
            return str(engine.recognize(image_path))
        except (RuntimeError, OSError, ValueError, ImportError, AttributeError) as e:
            logger.warning("macOS Vision OCR 失败，降级到本地 RapidOCR: %s", e)
            return None

    def _recognize_via_mac_vision_bytes(self, image_bytes: bytes) -> str | None:
        """macOS Vision 识别图片字节；不可用或失败返回 None（调用方回落本地 RapidOCR）。"""
        try:
            engine = self._mac_vision_engine_or_none()
            if engine is None:
                return None
            return str(engine.recognize_bytes(image_bytes))
        except (RuntimeError, OSError, ValueError, ImportError, AttributeError) as e:
            logger.warning("macOS Vision OCR 失败，降级到本地 RapidOCR: %s", e)
            return None

    def _recognize_raw_via_mac_vision(self, image_bytes: bytes) -> OCRRawResult | None:
        """macOS Vision 识别字节并转成 RapidOCR 形状结果；不可用或失败返回 None。"""
        try:
            engine = self._mac_vision_engine_or_none()
            if engine is None:
                return None
            blocks = engine.recognize_bytes_with_layout(image_bytes)
        except (RuntimeError, OSError, ValueError, ImportError, AttributeError) as e:
            logger.warning("macOS Vision OCR 失败，降级到本地 RapidOCR: %s", e)
            return None
        return _vision_blocks_to_raw_result(blocks, image_bytes)

    def _recognize_raw_via_mac_vision_path(self, image_path: str) -> OCRRawResult | None:
        """macOS Vision 识别图片文件并转成 RapidOCR 形状结果；不可用或失败返回 None。"""
        try:
            engine = self._mac_vision_engine_or_none()
            if engine is None:
                return None
            image_bytes = Path(image_path).read_bytes()
            blocks = engine.recognize_bytes_with_layout(image_bytes)
        except (RuntimeError, OSError, ValueError, ImportError, AttributeError) as e:
            logger.warning("macOS Vision OCR 失败，降级到本地 RapidOCR: %s", e)
            return None
        return _vision_blocks_to_raw_result(blocks, image_bytes)

    def _recognize_layout_via_mac_vision(self, image_bytes: bytes) -> Any | None:
        """macOS Vision 版面结果 → ``PaddleOCRApiResult`` 形状（1000×1000 千分比帧）。

        供 ``pdf_splitting.ocr_handler.vl_page_layout`` 消费：``layout_results`` 与
        PaddleOCR-VL 的 ``layoutParsingResults[].prunedResult`` 结构一致。
        """
        try:
            engine = self._mac_vision_engine_or_none()
            if engine is None:
                return None
            blocks = engine.recognize_bytes_with_layout(image_bytes)
        except (RuntimeError, OSError, ValueError, ImportError, AttributeError) as e:
            logger.warning("macOS Vision 版面解析失败: %s", e)
            return None

        from apps.automation.services.ocr.paddleocr_response_parser import PaddleOCRApiResult

        raw_texts = [str(block["text"]) for block in blocks]
        parsing_res_list = [
            {
                "block_label": "text",
                "block_content": str(block["text"]),
                "block_bbox": list(block["bbox"]),
            }
            for block in blocks
        ]
        return PaddleOCRApiResult(
            text="\n".join(raw_texts),
            raw_texts=raw_texts,
            model="mac_vision",
            layout_results=[
                {
                    "prunedResult": {
                        "width": _VISION_BBOX_SCALE,
                        "height": _VISION_BBOX_SCALE,
                        "parsing_res_list": parsing_res_list,
                    }
                }
            ],
        )

    def _recognize_via_paddleocr_path(self, image_path: str) -> str:  # pragma: no cover
        """通过 PaddleOCR API 识别图片文件"""
        try:
            file_bytes = Path(image_path).read_bytes()
            is_pdf = image_path.lower().endswith(".pdf")
            api_result = self.paddleocr_engine.recognize_bytes(file_bytes, is_pdf=is_pdf)
            return str(api_result.text)
        # S43-02（2026-11-23 二轮审计）：原实现只捕获 (OSError, ValueError)，而
        # PaddleOCRApiEngine 的所有失败出口都是 RuntimeError（未配置/Key 全冷却/
        # 轮询 4xx/超时/Job failed），于是云端一挂就直接抛给调用方，本地 RapidOCR
        # 兜底永不触发。现在把 RuntimeError 也纳入降级条件。
        except (OSError, ValueError, RuntimeError) as e:
            logger.warning("PaddleOCR API 调用失败，降级到本地 RapidOCR: %s", e)
            # 降级到本地
            result = self._run_local_engine(image_path)
            if result and result.txts:
                return "\n".join(result.txts)
            return ""

    def _recognize_via_paddleocr_bytes(self, image_bytes: bytes) -> str:  # pragma: no cover
        """通过 PaddleOCR API 识别图片字节数据"""
        try:
            api_result = self.paddleocr_engine.recognize_bytes(image_bytes, is_pdf=False)
            return str(api_result.text)
        # S43-02：同上——引擎失败形态是 RuntimeError，不纳入降级条件等于没有兜底。
        except (OSError, ValueError, RuntimeError) as e:
            logger.warning("PaddleOCR API 调用失败，降级到本地 RapidOCR: %s", e)
            # 降级到本地
            result = self._run_local_engine(image_bytes)
            if result and result.txts:
                return "\n".join(result.txts)
            return ""

    def recognize_layout(self, image_bytes: bytes) -> Any | None:
        """返回**完整**的版面解析结果（含印章/照片），不做文字拼接。

        为什么需要单独一个方法：``recognize_bytes`` 只返回拼好的纯文本，版面容器的
        副产品（``PaddleOCRApiResult.images``）在那一层就被丢掉了。而卷宗里印章的位置
        与图样本身是证据（“这枚章盖在哪、是什么章”），不能在提取文字时连坐丢掉。

        ``paddleocr_api`` 走云端版面解析时才有 images；``mac_vision`` 只产出文字块的
        ``layout_results``（images 为空）；本地 RapidOCR 是逐行文本识别，没有版面概念，
        所以此路径返回 None——调用方据此走“无图”分支，而不是拿到一个带空 images 的假结果。

        Args:
            image_bytes: 图片字节数据

        Returns:
            ``PaddleOCRApiResult``（含 ``text`` / ``raw_texts`` / ``images``）；
            mac_vision 返回带 ``layout_results`` 的同形状结果；
            非云端/非 mac_vision provider 或调用失败时返回 None。
        """
        provider = self.provider
        if provider == "mac_vision":
            return self._recognize_layout_via_mac_vision(image_bytes)
        if provider != "paddleocr_api":
            return None
        # 捕获口径与 ``_recognize_via_paddleocr_bytes`` 对齐：``PaddleOCRApiEngine`` 的
        # 全部失败出口（未配置 / Key 全冷却 / 轮询 4xx / Job 失败 / 超时）都是
        # ``RuntimeError``。漏掉它就等于漏掉兜底：``ocr_handler._recognize_page`` 直接
        # 调本方法且不自身捕获，异常会穿到 ``_ocr_pages_worker`` 的 except 分支，那页就被
        # 标成 ``ocr_failed``、**跳过本地 RapidOCR 兜底**（617-p12 整页丢字的帮凶）。
        try:
            return self.paddleocr_engine.recognize_bytes(image_bytes, is_pdf=False)
        except (OSError, ValueError, RuntimeError) as e:
            # 不在这层降级：调用方要的是版面结果，降级到纯文本会让它误以为拿到了版面。
            # 返回 None 让调用方自行走「无版面」分支（那里才有纯文本兜底）。
            logger.warning("PaddleOCR 版面解析失败: %s", e)
            return None

    def _to_list(self, x: Any) -> list[Any]:
        """将 OCR 结果转换为列表"""
        if x is None:
            return []
        try:
            tolist = getattr(x, "tolist", None)
            if callable(tolist):
                result: list[Any] = tolist()
                return result
        except Exception:
            logger.exception("ocr_service._to_list: ndarray.tolist() 转换失败")
        try:
            return list(x)
        except Exception:
            logger.exception("ocr_service._to_list: 序列化为 list 失败")
            return [x]

    def _get_position_key(self, box: Any) -> tuple[Any, ...]:
        """
        获取文本框的位置排序键

        按 y 坐标分行(每 12 像素一行),再按 x 坐标排序(每 8 像素一列)
        """
        if not box:
            return (0.0, 0.0)
        ys: list[Any] = []
        xs: list[Any] = []
        # box 是 4 个 [x, y] 顶点列表，取所有顶点的最小 y / 最小 x 作为排序键
        for point in self._to_list(box):
            coords = self._to_list(point)
            if len(coords) < 2:
                continue
            xs.append(float(coords[0]))
            ys.append(float(coords[1]))
        y = min(ys) if ys else 0
        x = min(xs) if xs else 0
        return (int(y) // 12, int(x) // 8)

    def _is_timestamp_text(self, text: str) -> bool:
        """
        判断是否为时间戳文本

        过滤以下格式:
        - HH:MM(如 12:30)
        - YYYY-MM-DD 或 YYYY/MM/DD
        - MM月DD日
        """
        if re.match(r"^\d{1,2}:\d{2}$", text):
            return True
        if re.match(r"^\d{1,4}[-/]\d{1,2}[-/]\d{1,2}$", text):
            return True
        if re.match(r"^\d{1,2}月\d{1,2}日$", text):
            return True
        return False

    def extract_text(self, image_bytes: bytes) -> OCRTextResult:  # pragma: no cover
        """
        提取图片中的文字(带清洗和排序)

        从 chat_records 版本移植,包含:
        - 按位置排序(先按 y 坐标分行,再按 x 坐标排序)
        - 过滤低置信度结果(< ``FACHUAN_OCR_MIN_SCORE``，默认 0.50)
        - 过滤时间戳文本(如 HH:MM、日期格式)

        Args:
            image_bytes: 图片字节数据

        Returns:
            OCRTextResult: 包含合并文本和原始文本列表
        """
        if not image_bytes:
            return OCRTextResult(text="", raw_texts=[])

        provider = self.provider
        # PaddleOCR API 模式：直接调用 API 获取文本
        if provider == "paddleocr_api":
            return self._extract_text_via_paddleocr(image_bytes)
        if provider == "mac_vision":
            mac_text = self._recognize_via_mac_vision_bytes(image_bytes)
            if mac_text is not None:
                return self._clean_extracted_text(mac_text)

        return self._extract_text_local(image_bytes)

    def _extract_text_local(self, image_bytes: bytes) -> OCRTextResult:
        """本地 RapidOCR 提取文字（带清洗和排序）"""
        try:
            # B-INJ-21：先做像素上限预检再 convert("RGB")（保留模块级 Image.open，
            # 不破坏既有 patch("...ocr_service.Image") 口径）
            from apps.core.utils.image_guard import check_image_pixels

            _raw_img = Image.open(io.BytesIO(image_bytes))
            check_image_pixels(_raw_img, context="ocr")
            img = _raw_img.convert("RGB")
            result = self._run_local_engine(img)

            txts = self._to_list(getattr(result, "txts", None))
            boxes = self._to_list(getattr(result, "boxes", None))
            scores = self._to_list(getattr(result, "scores", None))

            # 按位置排序
            indices = list(range(len(txts)))
            if boxes and len(boxes) == len(txts):
                indices.sort(key=lambda i: self._get_position_key(boxes[i]))

            # 清洗文本
            min_score = _resolve_min_score()
            cleaned: list[str] = []
            for i in indices:
                t = (txts[i] or "").strip()
                if not t:
                    continue

                # 过滤低置信度
                if scores and i < len(scores):
                    try:
                        if float(scores[i]) < min_score:
                            continue
                    except (TypeError, ValueError):
                        logger.exception("ocr_service._extract_text_local: 置信度数值转换失败")

                        pass

                # 移除空白字符
                t = re.sub(r"\s+", "", t)

                # 过滤时间戳文本
                if self._is_timestamp_text(t):
                    continue

                cleaned.append(t)

            merged = "|".join(cleaned)
            return OCRTextResult(text=merged, raw_texts=cleaned)
        except (OSError, RuntimeError, TypeError, ValueError) as e:
            logger.warning("RapidOCR 识别失败", extra={"error": str(e)}, exc_info=True)
            return OCRTextResult(text="", raw_texts=[])

    def _clean_extracted_text(self, text: str) -> OCRTextResult:
        """清洗纯文本 OCR 结果（去空白、过滤时间戳），返回 ``|`` 拼接的 OCRTextResult。"""
        cleaned: list[str] = []
        for line in text.split("\n"):
            t = line.strip()
            if not t:
                continue
            t = re.sub(r"\s+", "", t)
            if self._is_timestamp_text(t):
                continue
            cleaned.append(t)
        return OCRTextResult(text="|".join(cleaned), raw_texts=cleaned)

    def _extract_text_via_paddleocr(self, image_bytes: bytes) -> OCRTextResult:  # pragma: no cover
        """通过 PaddleOCR API 提取文字"""
        try:
            api_result = self.paddleocr_engine.recognize_bytes(image_bytes, is_pdf=False)
            return self._clean_extracted_text(str(api_result.text))
        except Exception as e:
            logger.warning("PaddleOCR API 识别失败，降级到本地 RapidOCR: %s", e)
            return self._extract_text_local(image_bytes)
