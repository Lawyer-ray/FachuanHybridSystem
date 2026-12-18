"""Phase 0 本地 AI 算子微基准。

覆盖四个纯本地算子：
- orientation: ONNXOrientationService（CPUExecutionProvider，单张/批量延迟 + RSS）
- mac_vision: MacVisionOCREngine.recognize(path)（macOS Vision，不可用则 skipped）
- rapidocr: OCRService(provider="local")（本地 RapidOCR，首次加载单独记 cold）
- docling: LayoutBackend.parse_document（fixtures/text.pdf 存在时 1 页解析）

输出：docs/analysis/macos-perf-2026-12-16/results/ai-ops-<label>.json
测试图为 PIL 匿名合成图，缓存于 docs/analysis/macos-perf-2026-12-16/golden/ai-ops/。
"""

from __future__ import annotations

import argparse
import glob
import importlib.metadata
import importlib.util
import json
import logging
import os
import platform
import re
import resource
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT / "backend"
ANALYSIS_DIR = ROOT / "docs" / "analysis" / "macos-perf-2026-12-16"
RESULTS_DIR = ANALYSIS_DIR / "results"
GOLDEN_DIR = ANALYSIS_DIR / "golden" / "ai-ops"
FIXTURE_PDF_CANDIDATES = (
    ANALYSIS_DIR / "golden" / "fixtures" / "text.pdf",
    GOLDEN_DIR / "text.pdf",
)

IMAGE_WIDTH = 1024
IMAGE_HEIGHT = 768
FONT_CANDIDATES = (
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    # Linux/Ubuntu：Noto CJK / 文泉驿 / 文鼎（缺字体时中文 golden 图会退化成豆腐块）
    "/usr/share/fonts/opentype/noto/NotoSansCJK-*.ttc",
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-*.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-*.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
)
ANNOTATION_LINES = (
    "匿名测试文书 第 1 页",
    "甲方：示例甲方公司（匿名）",
    "乙方：示例乙方公司（匿名）",
    "标的金额：人民币壹佰万元整",
    "签订日期：二零二六年十二月十六日",
    "本文件仅用于性能测试，不含任何真实信息",
)

# 各算子加载/运行失败时允许捕获的具体异常（禁宽 except Exception）。
_OPERATOR_FAILURES: tuple[type[BaseException], ...] = (
    ImportError,
    AttributeError,
    IndexError,
    KeyError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)


def _percentile_ms(samples: list[float], percentile: float) -> float | None:
    """线性插值百分位（samples 为空返回 None）。"""
    if not samples:
        return None
    ordered = sorted(samples)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    pos = (len(ordered) - 1) * percentile / 100.0
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    frac = pos - lo
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * frac, 3)


def _latency_stats(
    samples_ms: list[float],
    cold_ms: float | None,
    cold_round_ms: list[float] | None = None,
) -> dict[str, Any]:
    """把样本整理为 cold（首轮单独记）+ warm（去首轮）p50/p95/mean/min/max。"""
    mean_ms = round(float(np.mean(samples_ms)), 3) if samples_ms else None
    stats: dict[str, Any] = {
        "cold_first_ms": round(cold_ms, 3) if cold_ms is not None else None,
        "warm": {
            "n": len(samples_ms),
            "p50_ms": _percentile_ms(samples_ms, 50),
            "p95_ms": _percentile_ms(samples_ms, 95),
            "mean_ms": mean_ms,
            "min_ms": round(min(samples_ms), 3) if samples_ms else None,
            "max_ms": round(max(samples_ms), 3) if samples_ms else None,
        },
    }
    if cold_round_ms:
        stats["cold_round"] = {
            "n": len(cold_round_ms),
            "mean_ms": round(float(np.mean(cold_round_ms)), 3),
            "p50_ms": _percentile_ms(cold_round_ms, 50),
            "p95_ms": _percentile_ms(cold_round_ms, 95),
        }
    return stats


def _current_rss_mb() -> float:
    """当前进程 RSS（MB），ps -o rss 在 macOS 单位为 KB。"""
    try:
        out = subprocess.check_output(
            ["/bin/ps", "-o", "rss=", "-p", str(os.getpid())],
            text=True,
            timeout=5,
        )
        return round(int(out.strip()) / 1024.0, 1)
    except (subprocess.SubprocessError, OSError, ValueError):
        return 0.0


def _peak_rss_mb() -> float:
    """进程峰值 RSS（MB）；macOS ru_maxrss 单位为字节，Linux 为 KB。"""
    raw = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    if sys.platform == "darwin":
        return round(raw / (1024.0 * 1024.0), 1)
    return round(raw / 1024.0, 1)


def _rss_snapshot(before_mb: float, after_load_mb: float) -> dict[str, Any]:
    """统一格式的 RSS 记录：峰值与「算子加载前」增量。"""
    peak = _peak_rss_mb()
    return {
        "before_op_mb": before_mb,
        "after_load_mb": after_load_mb,
        "after_runs_mb": _current_rss_mb(),
        "peak_rss_mb": peak,
        "peak_delta_mb": round(max(0.0, peak - before_mb), 1),
        "note": "peak=ru_maxrss；delta 相对本算子加载前 RSS（单算子运行最准）",
    }


def _run_text(command: list[str], timeout_s: float = 10.0) -> str:
    """执行只读环境快照命令，失败返回空串（不抛异常）。"""
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        return (proc.stdout or "").strip()
    except (subprocess.SubprocessError, OSError):
        return ""


def _environment_snapshot() -> dict[str, Any]:
    """CONTRACT §2.4 要求的测量窗口现场快照（macOS 字段保持原样，Linux 追加 meminfo 等）。"""
    uptime = _run_text(["uptime"])
    if sys.platform == "darwin":
        ps_top = _run_text(["ps", "-Ao", "pid,%cpu,comm", "-r"]).splitlines()[:8]
        vm_stat = _run_text(["vm_stat"])
        vm_focus = [
            line.strip()
            for line in vm_stat.splitlines()
            if "swap" in line.lower() or "compressor" in line.lower()
        ]
        pmset_batt = _run_text(["pmset", "-g", "batt"])
        meminfo: list[str] = []
        cpu_count = _run_text(["sysctl", "-n", "hw.ncpu"])
        loadavg = ""
    else:
        ps_top = _run_text(["ps", "-eo", "pid,%cpu,comm", "--sort=-%cpu"]).splitlines()[:8]
        meminfo = _run_text(["free", "-m"]).splitlines()[:3]
        cpu_count = _run_text(["nproc"])
        loadavg = _run_text(["cat", "/proc/loadavg"])
        vm_focus = meminfo
        pmset_batt = ""
    return {
        "uptime": uptime,
        "ps_top_cpu": ps_top,
        "vm_stat_swap_compressor": vm_focus,
        "pmset_batt": pmset_batt,
        "meminfo": meminfo,
        "cpu_count": cpu_count,
        "loadavg": loadavg,
    }


def _load_annotation_font(size: int = 44) -> ImageFont.ImageFont:
    """加载中文字体（支持 glob 候选），失败时退回 PIL 默认字体。"""
    for pattern in FONT_CANDIDATES:
        for font_path in sorted(glob.glob(pattern)):
            if not Path(font_path).exists():
                continue
            try:
                return ImageFont.truetype(font_path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _base_document_image() -> Image.Image:
    """生成 1024x768 匿名中文文档底图。"""
    image = Image.new("RGB", (IMAGE_WIDTH, IMAGE_HEIGHT), "white")
    draw = ImageDraw.Draw(image)
    font = _load_annotation_font()
    y = 80
    for line in ANNOTATION_LINES:
        draw.text((70, y), line, fill=(20, 20, 30), font=font)
        y += 100
    draw.rectangle((60, 50, IMAGE_WIDTH - 60, IMAGE_HEIGHT - 50), outline=(80, 80, 90), width=3)
    return image


def _ensure_images(image_count: int) -> list[dict[str, Any]]:
    """生成/复用匿名合成图（旋转 0/90/180/270 + 噪点图）。"""
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    base = _base_document_image()
    expected_text = "\n".join(ANNOTATION_LINES)
    rotations = [0, 90, 180, 270][: min(image_count, 4)]
    noise_count = max(0, image_count - len(rotations))
    samples: list[dict[str, Any]] = []

    for angle in rotations:
        path = GOLDEN_DIR / f"ori_{angle:03d}.png"
        if not path.exists():
            # PIL rotate 逆时针为正；顺时针旋转 angle 度用 rotate(-angle)
            rotated = base.rotate(-angle, expand=angle in (90, 270), fillcolor="white")
            rotated.save(path, format="PNG")
        samples.append(
            {
                "name": path.name,
                "path": str(path),
                "kind": "rotation",
                "rotation": angle,
                "expected_text": expected_text,
            }
        )

    for index in range(noise_count):
        path = GOLDEN_DIR / f"noise_{index + 1:02d}.png"
        if not path.exists():
            rng = np.random.default_rng(20261216 + index)
            noise_array = rng.integers(0, 256, size=(IMAGE_HEIGHT, IMAGE_WIDTH, 3), dtype=np.uint8)
            noise_image = Image.fromarray(noise_array, mode="RGB")
            noisy = Image.blend(base, noise_image, 0.12)
            noisy.save(path, format="PNG")
        samples.append(
            {
                "name": path.name,
                "path": str(path),
                "kind": "noise",
                "rotation": 0,
                "expected_text": expected_text,
            }
        )

    samples.sort(key=lambda item: item["name"])
    return samples


def _char_recall(expected_text: str, recognized_text: str) -> float | None:
    """匿名合成图字符覆盖率（去空白后的唯一字符召回）。"""
    expected = set(re.sub(r"\s+", "", expected_text))
    if not expected:
        return None
    got = set(re.sub(r"\s+", "", recognized_text))
    return round(len(expected & got) / len(expected), 4)


def _ops_common_healthcheck() -> dict[str, Any]:
    """确认脚本入口环境变量指向 perf_fachuan（绝不触碰 fachuan_dev）。"""
    return {
        "DB_NAME": os.environ.get("DB_NAME"),
        "DB_HOST": os.environ.get("DB_HOST"),
        "DB_PORT": os.environ.get("DB_PORT"),
    }


def _bootstrap_django() -> float:
    """配置 Django 环境并 setup，返回 setup 耗时 ms（仅做 app registry 初始化）。"""
    sys.path.insert(0, str(BACKEND_DIR))
    sys.path.insert(0, str(BACKEND_DIR / "apiSystem"))
    os.environ["DJANGO_SETTINGS_MODULE"] = "apiSystem.settings"
    os.environ["DJANGO_DEBUG"] = "true"
    os.environ["DB_NAME"] = "perf_fachuan"
    os.environ["DB_PORT"] = "18084"
    os.environ["DB_HOST"] = "127.0.0.1"
    os.environ["DB_USER"] = "postgres"
    os.environ["SMOKE_ADMIN_PASSWORD"] = "x"
    sys.argv = ["bench", "test"]
    logging.disable(logging.INFO)
    import django

    started = time.perf_counter()
    django.setup()
    return round((time.perf_counter() - started) * 1000.0, 1)


def _bench_orientation(images: list[dict[str, Any]], rounds: int) -> dict[str, Any]:
    """ONNX 方向检测：session 加载、预处理、单张、batch=4 session.run。"""
    rss_before = _current_rss_mb()
    started = time.perf_counter()

    ort_import_started = time.perf_counter()
    import onnxruntime as ort

    ort_import_ms = round((time.perf_counter() - ort_import_started) * 1000.0, 1)
    providers = list(ort.get_available_providers())
    rss_after_import = _current_rss_mb()

    from apps.image_rotation.services.orientation.onnx_service import MODEL_PATH, ONNXOrientationService

    service = ONNXOrientationService()
    load_started = time.perf_counter()
    session = service.session
    session_load_ms = round((time.perf_counter() - load_started) * 1000.0, 1)
    rss_after_load = _current_rss_mb()

    base_result: dict[str, Any] = {
        "status": "ok",
        "model_path": str(MODEL_PATH),
        "model_exists": MODEL_PATH.exists(),
        "ort_version": ort.__version__,
        "providers": providers,
        "coreml_available": "CoreMLExecutionProvider" in providers,
        "coreml_enabled_in_service": False,
        "timings_ms": {"ort_import": ort_import_ms, "session_load": session_load_ms},
    }
    if session is None:
        base_result["status"] = "failed"
        base_result["reason"] = "ONNXOrientationService.session is None"
        base_result["rss"] = _rss_snapshot(rss_before, rss_after_load)
        return base_result

    input_name = session.get_inputs()[0].name
    base_result["input_name"] = input_name
    ort_failures = (ort.capi.onnxruntime_pybind11_state.Fail, RuntimeError, ValueError, TypeError)
    batch_size = min(4, len(images))

    # 首次冷调用（不计入 warm 统计）
    first_image = images[0]

    preprocess_samples: list[float] = []
    single_run_samples: list[float] = []
    e2e_samples: list[float] = []
    batch_samples: list[float] = []
    cold_preprocess: list[float] = []
    cold_single: list[float] = []
    cold_e2e: list[float] = []
    cold_batch: float | None = None
    predictions: list[dict[str, Any]] = []
    batch_error: str | None = None

    def _time_ms(func: Any, *args: Any) -> tuple[Any, float]:
        t0 = time.perf_counter()
        value = func(*args)
        return value, (time.perf_counter() - t0) * 1000.0

    for round_index in range(rounds):
        prepped: list[np.ndarray] = []
        for item in images:
            data = Path(item["path"]).read_bytes()
            input_data, pre_ms = _time_ms(service.preprocess_image, data)
            if round_index == 0:
                cold_preprocess.append(pre_ms)
            else:
                preprocess_samples.append(pre_ms)

            _, run_ms = _time_ms(
                lambda arr: session.run(None, {input_name: arr}),  # type: ignore[union-attr]
                input_data,
            )
            if round_index == 0:
                cold_single.append(run_ms)
            else:
                single_run_samples.append(run_ms)

            detection, e2e_ms = _time_ms(service.detect_orientation, data)
            if round_index == 0:
                cold_e2e.append(e2e_ms)
                if item is first_image:
                    predictions.append(
                        {
                            "image": item["name"],
                            "rotation_expected": item["rotation"],
                            "rotation_predicted": detection.get("rotation"),
                            "confidence": detection.get("confidence"),
                            "method": detection.get("method"),
                            "label": detection.get("label"),
                        }
                    )
            else:
                e2e_samples.append(e2e_ms)

            if len(prepped) < batch_size:
                prepped.append(input_data)

        if len(prepped) == batch_size:
            stacked = np.concatenate(prepped, axis=0)
            try:
                _, batch_ms = _time_ms(
                    lambda arr: session.run(None, {input_name: arr}),  # type: ignore[union-attr]
                    stacked,
                )
            except ort_failures as exc:
                batch_error = f"{type(exc).__name__}: {exc}"
            else:
                if round_index == 0:
                    cold_batch = batch_ms
                else:
                    batch_samples.append(batch_ms)

    timings = base_result["timings_ms"]
    timings["preprocess_image"] = _latency_stats(
        preprocess_samples,
        cold_preprocess[0] if cold_preprocess else None,
        cold_preprocess,
    )
    timings["session_run_single"] = _latency_stats(
        single_run_samples,
        cold_single[0] if cold_single else None,
        cold_single,
    )
    timings["detect_orientation_e2e"] = _latency_stats(
        e2e_samples,
        cold_e2e[0] if cold_e2e else None,
        cold_e2e,
    )
    if batch_error is None:
        batch_stats = _latency_stats(batch_samples, cold_batch)
        batch_stats["batch_size"] = batch_size
        batch_warm_mean = batch_stats["warm"]["mean_ms"]
        if batch_warm_mean:
            batch_stats["per_image_mean_ms"] = round(batch_warm_mean / batch_size, 3)
            batch_stats["per_image_p50_ms"] = (
                round(batch_stats["warm"]["p50_ms"] / batch_size, 3)
                if batch_stats["warm"]["p50_ms"] is not None
                else None
            )
        timings[f"session_run_batch{batch_size}"] = batch_stats
    else:
        timings[f"session_run_batch{batch_size}"] = {"status": "failed", "error": batch_error}

    e2e_warm_mean = timings["detect_orientation_e2e"]["warm"]["mean_ms"]
    throughput: dict[str, Any] = {
        "detect_orientation_img_per_s": round(1000.0 / e2e_warm_mean, 2) if e2e_warm_mean else None,
    }
    batch_warm_mean = timings.get(f"session_run_batch{batch_size}", {}).get("warm", {}).get("mean_ms")
    if batch_warm_mean:
        throughput[f"session_run_batch{batch_size}_img_per_s"] = round(
            batch_size * 1000.0 / batch_warm_mean, 2
        )

    base_result["predictions_first_round"] = predictions
    base_result["throughput"] = throughput
    base_result["rss"] = _rss_snapshot(rss_before, rss_after_load)
    base_result["rss"]["after_import_mb"] = rss_after_import
    base_result["wall_ms"] = round((time.perf_counter() - started) * 1000.0, 1)
    return base_result


def _bench_mac_vision(images: list[dict[str, Any]], rounds: int) -> dict[str, Any]:
    """macOS Vision OCR：recognize(path) 单页延迟 + 字数。"""
    rss_before = _current_rss_mb()
    started = time.perf_counter()
    from apps.automation.services.ocr.mac_vision import MacVisionOCREngine, is_mac_vision_available

    available = is_mac_vision_available()
    if not available:
        return {
            "status": "skipped",
            "reason": "is_mac_vision_available() returned False",
            "rss": _rss_snapshot(rss_before, _current_rss_mb()),
        }

    engine = MacVisionOCREngine()
    rss_after_load = _current_rss_mb()
    try:
        import Vision

        rss_after_load = _current_rss_mb()
    except ImportError:
        pass

    records: list[dict[str, Any]] = []
    cold_round_ms: list[float] = []
    warm_samples: list[float] = []
    per_image_chars: dict[str, int] = {}
    per_image_recall: dict[str, float | None] = {}

    for round_index in range(rounds):
        for item in images:
            t0 = time.perf_counter()
            text = engine.recognize(str(item["path"]))
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            chars = len(re.sub(r"\s+", "", text))
            recall = _char_recall(item["expected_text"], text)
            per_image_chars[item["name"]] = chars
            per_image_recall[item["name"]] = recall
            records.append(
                {
                    "round": round_index,
                    "image": item["name"],
                    "ms": elapsed_ms,
                    "chars": chars,
                    "char_recall": recall,
                }
            )
            if round_index == 0:
                cold_round_ms.append(elapsed_ms)
            else:
                warm_samples.append(elapsed_ms)

    warm_mean = round(float(np.mean(warm_samples)), 3) if warm_samples else None
    avg_chars = round(float(np.mean(list(per_image_chars.values()))), 1) if per_image_chars else 0.0
    result: dict[str, Any] = {
        "status": "ok",
        "api": "MacVisionOCREngine.recognize(path)",
        "latency": _latency_stats(
            warm_samples,
            cold_round_ms[0] if cold_round_ms else None,
            cold_round_ms,
        ),
        "chars": {
            "per_image": per_image_chars,
            "avg": avg_chars,
        },
        "char_recall": {
            "per_image": per_image_recall,
            "avg": round(
                float(np.mean([v for v in per_image_recall.values() if v is not None])),
                4,
            )
            if per_image_recall
            else None,
        },
        "throughput": {
            "pages_per_min": round(60000.0 / warm_mean, 2) if warm_mean else None,
        },
        "rss": _rss_snapshot(rss_before, rss_after_load),
        "wall_ms": round((time.perf_counter() - started) * 1000.0, 1),
        "rounds": rounds,
    }
    return result


def _bench_rapidocr(images: list[dict[str, Any]], rounds: int) -> dict[str, Any]:
    """本地 RapidOCR（OCRService(provider='local')）：冷加载 + 单页延迟 + 字数。"""
    rss_before = _current_rss_mb()
    started = time.perf_counter()
    from apps.automation.services.ocr.ocr_service import OCRService

    try:
        rapidocr_version = importlib.metadata.version("rapidocr")
    except importlib.metadata.PackageNotFoundError:
        rapidocr_version = "unknown"

    service = OCRService(use_v5=True, provider="local")
    load_started = time.perf_counter()
    try:
        engine = service.ocr
    except _OPERATOR_FAILURES as exc:
        return {
            "status": "failed",
            "reason": f"OCRService.ocr load failed: {type(exc).__name__}: {exc}",
            "rapidocr_version": rapidocr_version,
            "rss": _rss_snapshot(rss_before, _current_rss_mb()),
        }
    engine_load_ms = round((time.perf_counter() - load_started) * 1000.0, 1)
    rss_after_load = _current_rss_mb()

    records: list[dict[str, Any]] = []
    cold_round_ms: list[float] = []
    warm_samples: list[float] = []
    per_image_chars: dict[str, int] = {}
    per_image_recall: dict[str, float | None] = {}
    failed_reason: str | None = None

    for round_index in range(rounds):
        for item in images:
            t0 = time.perf_counter()
            try:
                text = service.recognize(str(item["path"]))
            except _OPERATOR_FAILURES as exc:
                failed_reason = f"{type(exc).__name__}: {exc}"
                break
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            chars = len(re.sub(r"\s+", "", text or ""))
            recall = _char_recall(item["expected_text"], text or "")
            per_image_chars[item["name"]] = chars
            per_image_recall[item["name"]] = recall
            records.append(
                {
                    "round": round_index,
                    "image": item["name"],
                    "ms": elapsed_ms,
                    "chars": chars,
                    "char_recall": recall,
                }
            )
            if round_index == 0:
                cold_round_ms.append(elapsed_ms)
            else:
                warm_samples.append(elapsed_ms)
        if failed_reason is not None:
            break

    if failed_reason is not None and not cold_round_ms and not warm_samples:
        return {
            "status": "failed",
            "reason": failed_reason,
            "rapidocr_version": rapidocr_version,
            "engine_load_ms": engine_load_ms,
            "engine_type": type(engine).__name__,
            "rss": _rss_snapshot(rss_before, rss_after_load),
        }

    warm_mean = round(float(np.mean(warm_samples)), 3) if warm_samples else None
    avg_chars = round(float(np.mean(list(per_image_chars.values()))), 1) if per_image_chars else 0.0
    result: dict[str, Any] = {
        "status": "ok" if failed_reason is None else "partial",
        "api": "OCRService(use_v5=True, provider='local').recognize(path)",
        "rapidocr_version": rapidocr_version,
        "engine_type": type(engine).__name__,
        "last_call_exposed": hasattr(service, "last_call"),
        "engine_load_ms_cold": engine_load_ms,
        "latency": _latency_stats(
            warm_samples,
            cold_round_ms[0] if cold_round_ms else None,
            cold_round_ms,
        ),
        "chars": {
            "per_image": per_image_chars,
            "avg": avg_chars,
        },
        "char_recall": {
            "per_image": per_image_recall,
            "avg": round(
                float(np.mean([v for v in per_image_recall.values() if v is not None])),
                4,
            )
            if per_image_recall
            else None,
        },
        "throughput": {
            "pages_per_min": round(60000.0 / warm_mean, 2) if warm_mean else None,
        },
        "rss": _rss_snapshot(rss_before, rss_after_load),
        "wall_ms": round((time.perf_counter() - started) * 1000.0, 1),
        "rounds": rounds,
    }
    if failed_reason is not None:
        result["reason"] = failed_reason
    return result


def _bench_docling(rounds: int) -> dict[str, Any]:
    """Docling LayoutBackend 单页解析（fixtures/text.pdf 存在时）。"""
    rss_before = _current_rss_mb()
    started = time.perf_counter()
    fixture = next((path for path in FIXTURE_PDF_CANDIDATES if path.exists()), None)
    if fixture is None:
        return {
            "status": "skipped",
            "reason": "fixtures/text.pdf 不存在",
            "checked_paths": [str(path) for path in FIXTURE_PDF_CANDIDATES],
            "rss": _rss_snapshot(rss_before, _current_rss_mb()),
        }
    if importlib.util.find_spec("docling") is None:
        return {
            "status": "skipped",
            "reason": "docling 未安装",
            "fixture": str(fixture),
            "rss": _rss_snapshot(rss_before, _current_rss_mb()),
        }

    import_started = time.perf_counter()
    try:
        import docling

        docling_import_ms = round((time.perf_counter() - import_started) * 1000.0, 1)
    except (ImportError, OSError) as exc:
        return {
            "status": "skipped",
            "reason": f"docling import failed: {type(exc).__name__}: {exc}",
            "fixture": str(fixture),
            "rss": _rss_snapshot(rss_before, _current_rss_mb()),
        }

    from apps.document_parsing.services.backends.layout_backend import LayoutBackend

    backend = LayoutBackend()
    rss_after_load = _current_rss_mb()

    records: list[dict[str, Any]] = []
    cold_round_ms: list[float] = []
    warm_samples: list[float] = []
    pages_per_run = 1
    unavailable_reason: str | None = None
    parse_methods: set[str] = set()

    for round_index in range(rounds):
        t0 = time.perf_counter()
        try:
            parsed = backend.parse_document(
                str(fixture),
                file_type="pdf",
                images_scale=2.0,
                lang=["zh-Hans"],
            )
        except _OPERATOR_FAILURES as exc:
            unavailable_reason = f"{type(exc).__name__}: {exc}"
            break
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        metadata = parsed.metadata or {}
        if metadata.get("layout_unavailable_reason"):
            unavailable_reason = str(metadata["layout_unavailable_reason"])
        if parsed.parse_method:
            parse_methods.add(parsed.parse_method)
        pages = int(metadata.get("page_count") or 0)
        if pages > 0:
            pages_per_run = pages
        records.append(
            {
                "round": round_index,
                "ms": elapsed_ms,
                "parse_method": parsed.parse_method,
                "layout_backend": metadata.get("layout_backend"),
                "page_count": pages,
                "chars": len(re.sub(r"\s+", "", parsed.text or "")),
                "table_grids": len(metadata.get("table_grids") or []),
            }
        )
        if round_index == 0:
            cold_round_ms.append(elapsed_ms)
        else:
            warm_samples.append(elapsed_ms)

    warm_mean = round(float(np.mean(warm_samples)), 3) if warm_samples else None
    status = "ok"
    if not records:
        status = "failed"
    elif any(record.get("layout_backend") != "docling" for record in records):
        status = "fallback"
    warm_p50 = _percentile_ms(warm_samples, 50)
    cold_ms = cold_round_ms[0] if cold_round_ms else None
    ms_per_page = {
        "cold_first": round(cold_ms / pages_per_run, 3)
        if cold_ms is not None and pages_per_run
        else None,
        "warm_mean": round(warm_mean / pages_per_run, 3)
        if warm_mean and pages_per_run
        else None,
        "warm_p50": round(warm_p50 / pages_per_run, 3)
        if warm_p50 is not None and pages_per_run
        else None,
    }
    result: dict[str, Any] = {
        "status": status,
        "fixture": str(fixture),
        "api": "LayoutBackend.parse_document(path, file_type='pdf', images_scale=2.0, lang=['zh-Hans'])",
        "requested_options_note": "LayoutBackend 内部已固定 OcrMacOptions(lang=zh-Hans,en-US) 与 images_scale=2.0",
        "docling_import_ms_cold": docling_import_ms,
        "parse_methods": sorted(parse_methods),
        "page_count": pages_per_run,
        "ms_per_page": ms_per_page,
        "latency": _latency_stats(
            warm_samples,
            cold_ms,
            cold_round_ms,
        ),
        "throughput": {
            "pages_per_min": round(pages_per_run * 60000.0 / warm_mean, 2) if warm_mean else None,
        },
        "records": records,
        "rss": _rss_snapshot(rss_before, rss_after_load),
        "wall_ms": round((time.perf_counter() - started) * 1000.0, 1),
        "rounds": rounds,
    }
    if unavailable_reason:
        result["layout_unavailable_reason"] = unavailable_reason
    return result


def _format_summary(payload: dict[str, Any]) -> list[str]:
    """生成 ≤20 行的人类可读汇总。"""
    lines: list[str] = [
        "[ai-ops] label={label} op={op} rounds={rounds} images={images} branch_env={db}".format(
            label=payload["label"],
            op=payload["config"]["op"],
            rounds=payload["config"]["rounds"],
            images=payload["config"]["images"],
            db=payload["environment"].get("db_target", {}).get("DB_NAME"),
        )
    ]
    for op_name, result in payload["results"].items():
        status = result.get("status", "unknown")
        rss = result.get("rss", {})
        if op_name == "orientation":
            timings = result.get("timings_ms", {})
            e2e = timings.get("detect_orientation_e2e", {}).get("warm", {})
            pre = timings.get("preprocess_image", {}).get("warm", {})
            single = timings.get("session_run_single", {}).get("warm", {})
            batch = timings.get("session_run_batch4", {})
            batch_warm = batch.get("warm", {})
            lines.append(
                f"[orientation] status={status} coreml_available={result.get('coreml_available')} "
                f"session_load={timings.get('session_load')}ms"
            )
            lines.append(
                f"[orientation] e2e cold={timings.get('detect_orientation_e2e', {}).get('cold_first_ms')}ms "
                f"warm p50={e2e.get('p50_ms')}ms p95={e2e.get('p95_ms')}ms n={e2e.get('n')} "
                f"tp={result.get('throughput', {}).get('detect_orientation_img_per_s')} img/s"
            )
            lines.append(
                f"[orientation] preprocess p50={pre.get('p50_ms')}ms session.run p50={single.get('p50_ms')}ms "
                f"batch4 p50={batch_warm.get('p50_ms')}ms per_img={batch.get('per_image_mean_ms')}ms "
                f"rss_peak={rss.get('peak_rss_mb')}MB delta={rss.get('peak_delta_mb')}MB"
            )
        elif op_name in ("mac_vision", "rapidocr"):
            warm = result.get("latency", {}).get("warm", {})
            latency = result.get("latency", {})
            chars = result.get("chars", {})
            extra = (
                f"engine_load={result.get('engine_load_ms_cold')}ms ver={result.get('rapidocr_version')}"
                if op_name == "rapidocr"
                else f"recall_avg={result.get('char_recall', {}).get('avg')}"
            )
            lines.append(
                f"[{op_name}] status={status} cold={latency.get('cold_first_ms')}ms "
                f"warm p50={warm.get('p50_ms')}ms p95={warm.get('p95_ms')}ms n={warm.get('n')} "
                f"pages/min={result.get('throughput', {}).get('pages_per_min')} "
                f"chars_avg={chars.get('avg')} {extra} "
                f"rss_peak={rss.get('peak_rss_mb')}MB delta={rss.get('peak_delta_mb')}MB"
            )
            if status != "ok":
                lines.append(f"[{op_name}] reason={result.get('reason')}")
        elif op_name == "docling":
            warm = result.get("latency", {}).get("warm", {})
            latency = result.get("latency", {})
            ms_per_page = result.get("ms_per_page", {})
            lines.append(
                f"[docling] status={status} cold={latency.get('cold_first_ms')}ms "
                f"warm p50={warm.get('p50_ms')}ms n={warm.get('n')} "
                f"ms/page cold={ms_per_page.get('cold_first')} warm_p50={ms_per_page.get('warm_p50')} "
                f"pages/min={result.get('throughput', {}).get('pages_per_min')} "
                f"pages={result.get('page_count')} parse_methods={result.get('parse_methods')} "
                f"rss_peak={rss.get('peak_rss_mb')}MB delta={rss.get('peak_delta_mb')}MB"
            )
            if status != "ok":
                lines.append(
                    f"[docling] reason={result.get('reason') or result.get('layout_unavailable_reason')}"
                )
    lines.append(f"[json] {payload['output_path']}")
    return lines[:20]


def parse_args(argv: list[str]) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(description="法穿本地 AI 算子微基准（Phase 0）")
    parser.add_argument(
        "--op",
        choices=["orientation", "mac_vision", "rapidocr", "docling", "all"],
        default="all",
    )
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--label", default="baseline")
    parser.add_argument("--images", type=int, default=6)
    args = parser.parse_args(argv)
    if args.rounds < 1:
        parser.error("--rounds 必须 >= 1")
    if args.images < 1:
        parser.error("--images 必须 >= 1")
    return args


def main(argv: list[str] | None = None) -> int:
    """入口：生成测试图 → 逐算子测量 → 写 JSON → 打印汇总。"""
    args = parse_args(sys.argv[1:] if argv is None else argv)
    django_setup_ms = _bootstrap_django()
    images = _ensure_images(args.images)

    op_names = (
        ["orientation", "mac_vision", "rapidocr", "docling"] if args.op == "all" else [args.op]
    )
    results: dict[str, Any] = {}
    for op_name in op_names:
        if op_name == "orientation":
            results[op_name] = _bench_orientation(images, args.rounds)
        elif op_name == "mac_vision":
            results[op_name] = _bench_mac_vision(images, args.rounds)
        elif op_name == "rapidocr":
            results[op_name] = _bench_rapidocr(images, args.rounds)
        else:
            results[op_name] = _bench_docling(args.rounds)

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    output_path = RESULTS_DIR / f"ai-ops-{args.label}.json"
    payload: dict[str, Any] = {
        "schema": "fachuan-perf-ai-ops-v1",
        "label": args.label,
        "generated_at": datetime.now(UTC).astimezone().isoformat(timespec="seconds"),
        "platform": {
            "system": platform.system(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "config": {
            "op": args.op,
            "rounds": args.rounds,
            "images": args.images,
            "golden_dir": str(GOLDEN_DIR),
        },
        "environment": {
            **_environment_snapshot(),
            "db_target": _ops_common_healthcheck(),
            "django_setup_ms": django_setup_ms,
        },
        "images": [
            {"name": item["name"], "kind": item["kind"], "rotation": item["rotation"]}
            for item in images
        ],
        "results": results,
        "output_path": str(output_path),
    }
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    for line in _format_summary(payload):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
