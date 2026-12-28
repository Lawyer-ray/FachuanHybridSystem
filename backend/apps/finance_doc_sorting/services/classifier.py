"""OCR 关键词分类服务 - 将图片分为对账单/出库单/收款凭证/其他"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import os
import re
from dataclasses import dataclass, field
from importlib import import_module
from typing import Any

from asgiref.sync import sync_to_async

logger = logging.getLogger("apps.finance_doc_sorting")

# 文件类型常量
TYPE_STATEMENT = "statement"  # 对账单
TYPE_DELIVERY = "delivery"  # 出库单/出仓单
TYPE_RECEIPT = "receipt"  # 收款凭证
TYPE_OTHER = "other"  # 其他

# 关键词权重表
_KEYWORDS: dict[str, list[str]] = {
    TYPE_STATEMENT: ["对账单", "对帐单", "对账", "月结", "月度汇总"],
    TYPE_DELIVERY: [
        "出库单",
        "出仓单",
        "出货单",
        "发货单",
        "送货单",
        "承运单",
        "提货单",
        "出库",
        "出仓",
    ],
    TYPE_RECEIPT: [
        "收款",
        "转账",
        "付款",
        "汇款",
        "收到",
        "到账",
        "银行回单",
        "电子回单",
        "交易成功",
        "支付成功",
        "中国农业银行",
        "中国工商银行",
        "中国建设银行",
        "中国银行",
        "招商银行",
        "微信支付",
        "支付宝",
    ],
}


#: 方向检测回退开关：设 ``1`` 时用 4xOCR 投票（旧行为），默认走 ONNX 分类器
_ORIENTATION_VOTING_ENV = "FACHUAN_ORIENTATION_OCR_VOTING"


def _orientation_voting_enabled() -> bool:
    """方向检测是否回退到 4xOCR 投票（``FACHUAN_ORIENTATION_OCR_VOTING=1``）。

    默认关：ONNX 分类器判方向 + 正向图单次 OCR 取文，每张图只需 1 次 OCR（投票法要 4 次）。
    投票法留作 ONNX 模型不可用 / 没校准时的退路。
    """
    return (os.environ.get(_ORIENTATION_VOTING_ENV, "") or "").strip() == "1"


def _rotate_clockwise(image_bytes: bytes, rotation: int) -> bytes:
    """把图片按顺时针角度转正（``rotation=0`` 原样返回），供单次 OCR 使用。

    角度语义走 ``to_pil_angle``：ONNX 与界面侧都是顺时针为正，而 PIL 是逆时针为正，
    直接递给 ``img.rotate`` 会把 90/270 转反。
    """
    if rotation == 0:
        return image_bytes

    from apps.core.utils.image_guard import open_image_checked
    from apps.image_rotation.services.transform.angles import to_pil_angle

    with open_image_checked(image_bytes, context="finance-doc-sorting") as img:
        rotated = img.rotate(to_pil_angle(rotation), expand=True)
        if rotated.mode != "RGB":
            rotated = rotated.convert("RGB")
        buffer = io.BytesIO()
        rotated.save(buffer, format="JPEG", quality=85)
        return buffer.getvalue()


def _decode_image_bytes(data: str) -> bytes:
    """解码前端提交的 base64 图片数据（兼容 `data:image/xxx;base64,` 前缀）。

    非法 base64 会抛 `binascii.Error`，由调用方按单张失败处理。
    """
    raw_data = data.split(",", 1)[-1] if "," in data else data
    return base64.b64decode(raw_data)


@dataclass
class ClassifiedImage:
    """分类后的图片"""

    filename: str
    category: str  # statement / delivery / receipt / other
    ocr_text: str
    date: str | None = None  # YYYYMMDD
    amount: str | None = None  # 如 "65500"
    signed: bool | None = None  # 对账单是否签名
    confidence: float = 0.0
    image_data: str = ""  # base64
    rotation: int = 0


@dataclass
class ClassifyResult:
    """分类结果"""

    images: list[ClassifiedImage] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class ClassifierService:
    """图片 OCR + 关键词分类"""

    def __init__(self) -> None:
        self._ocr_service: Any | None = None
        self._orientation_service: Any | None = None

    def _get_ocr_service(self) -> Any:
        """本地 OCR 引擎（给转正后的图取文）"""
        if self._ocr_service is None:
            from apps.core.interfaces import ServiceLocator

            self._ocr_service = ServiceLocator.get_ocr_service()
        return self._ocr_service

    def _get_orientation_service(self) -> Any:
        """4xOCR 投票方向检测服务（仅 ``FACHUAN_ORIENTATION_OCR_VOTING=1`` 时用）"""
        if self._orientation_service is None:
            module = import_module("apps.image_rotation.services.orientation.service")
            self._orientation_service = module.OrientationDetectionService()
        return self._orientation_service

    def _get_onnx_orientation_service(self) -> Any:
        """ONNX 方向分类器（默认路径）"""
        module = import_module("apps.image_rotation.services.orientation.onnx_service")
        return module.get_onnx_orientation_service()

    def _detect_orientation_and_text(self, image_bytes: bytes) -> dict[str, Any]:
        """方向 + 取文（返回形状与 ``OrientationDetectionService.detect_orientation_with_text`` 一致）。

        默认（ONNX 优先）：分类器先判正向角度，把图转正后只跑 **1 次** OCR 取文（旧投票法
        每张图跑 4 次 0/90/180/270 OCR，是图片分类最贵的一步）。
        ``FACHUAN_ORIENTATION_OCR_VOTING=1`` 时回到旧投票法。
        """
        if _orientation_voting_enabled():
            voting: dict[str, Any] = self._get_orientation_service().detect_orientation_with_text(image_bytes)
            return voting

        from apps.image_rotation.services.transform.angles import normalize_rotation

        orientation = self._get_onnx_orientation_service().detect_orientation(image_bytes)
        rotation = normalize_rotation(orientation.get("rotation"))
        return {
            "ocr_text": self._recognize_text(_rotate_clockwise(image_bytes, rotation)),
            "rotation": rotation,
            "confidence": float(orientation.get("confidence") or 0.0),
            "method": str(orientation.get("method") or "onnx_classifier"),
        }

    def _recognize_text(self, image_bytes: bytes) -> str:
        """一次本地 OCR，把识别出的文本行拼成一段文字。"""
        result = self._get_ocr_service().recognize_raw(image_bytes)
        txts = getattr(result, "txts", None) or []
        return "\n".join(str(text) for text in txts)

    def classify_images(self, images: list[dict[str, Any]]) -> ClassifyResult:
        """
        批量 OCR + 分类（同步）

        Args:
            images: [{"filename": str, "data": str(base64)}]

        Returns:
            ClassifyResult
        """
        result = ClassifyResult()

        for idx, img in enumerate(images):
            filename: str = img.get("filename", f"image_{idx}")
            data: str = img.get("data", "")
            try:
                # OCR + 方向检测
                ocr_result = self._detect_orientation_and_text(_decode_image_bytes(data))
                classified = self._build_classified_image(filename, data, ocr_result)
            except Exception as e:
                classified = self._fallback_image(filename, data, e, result.errors)
            result.images.append(classified)

        logger.info(
            "分类完成: %d 张图片, %d 个错误",
            len(result.images),
            len(result.errors),
        )
        return result

    async def classify_images_async(self, images: list[dict[str, Any]]) -> ClassifyResult:
        """
        异步批量 OCR + 分类（并发处理，提升吞吐量）

        Args:
            images: [{"filename": str, "data": str(base64)}]

        Returns:
            ClassifyResult
        """
        result = ClassifyResult()
        detect_fn = sync_to_async(self._detect_orientation_and_text, thread_sensitive=False)

        async def _classify_one(idx: int, img: dict[str, Any]) -> ClassifiedImage:
            filename: str = img.get("filename", f"image_{idx}")
            data: str = img.get("data", "")
            try:
                ocr_result = await detect_fn(_decode_image_bytes(data))
                return self._build_classified_image(filename, data, ocr_result)
            except Exception as e:
                return self._fallback_image(filename, data, e, result.errors)

        # gather 保持入参顺序：result.images 与前端提交的 images 一一对应
        result.images = list(await asyncio.gather(*(_classify_one(idx, img) for idx, img in enumerate(images))))

        logger.info(
            "分类完成(并发): %d 张图片, %d 个错误",
            len(result.images),
            len(result.errors),
        )
        return result

    def _build_classified_image(self, filename: str, data: str, ocr_result: dict[str, Any]) -> ClassifiedImage:
        """把一次 OCR 结果映射成分类结果。

        S01-08（2026-11-23 二轮审计）：原实现里 `classify_images`（同步）与
        `classify_images_async` 各抄一份这段约 25 行的「OCR 结果 → ClassifiedImage」
        映射与失败兜底，只有 OCR 调用方式不同，改一侧必漏另一侧 → 现在两条路径
        共用 `_build_classified_image` / `_fallback_image` / `_decode_image_bytes`，
        差异只剩取文那一次调用（`_detect_orientation_and_text` vs `await detect_fn`）。
        """
        ocr_text: str = ocr_result.get("ocr_text", "")
        rotation: int = ocr_result.get("rotation", 0)
        confidence: float = ocr_result.get("confidence", 0.0)

        # 关键词分类
        category = self._classify_by_keywords(ocr_text, filename)

        # 提取日期和金额
        date = self._extract_date(ocr_text)
        amount = self._extract_amount(ocr_text)

        # 对账单检测签名
        signed: bool | None = None
        if category == TYPE_STATEMENT:
            signed = self._detect_signed(ocr_text)

        return ClassifiedImage(
            filename=filename,
            category=category,
            ocr_text=ocr_text,
            date=date,
            amount=amount,
            signed=signed,
            confidence=confidence,
            image_data=data,
            rotation=rotation,
        )

    def _fallback_image(self, filename: str, data: str, exc: Exception, errors: list[str]) -> ClassifiedImage:
        """单张图片失败：记错误并按「其他」保留原图（不中断整批）。"""
        logger.warning("分类失败: %s - %s", filename, exc)
        errors.append(f"{filename}: {exc!s}")
        return ClassifiedImage(
            filename=filename,
            category=TYPE_OTHER,
            ocr_text="",
            image_data=data,
        )

    def _classify_by_keywords(self, text: str, filename: str = "") -> str:
        """关键词匹配分类，返回匹配数最多的类型"""
        if not text:
            # OCR 识别不出文字的 PNG 文件，大概率是对账单截图
            if filename.lower().endswith(".png"):
                return TYPE_STATEMENT
            return TYPE_OTHER

        scores: dict[str, int] = dict.fromkeys(_KEYWORDS, 0)
        for category, keywords in _KEYWORDS.items():
            for kw in keywords:
                if kw in text:
                    scores[category] += 1

        best = max(scores, key=lambda k: scores[k])
        if scores[best] == 0:
            return TYPE_OTHER
        return best

    def _extract_date(self, text: str) -> str | None:
        """从 OCR 文本提取日期 → YYYYMMDD"""
        # 匹配 YYYY年MM月DD日 / YYYY-MM-DD / YYYY/MM/DD
        patterns = [
            r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日",
            r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})",
        ]
        for pat in patterns:
            m = re.search(pat, text)
            if m:
                y, mo, d = m.group(1), m.group(2).zfill(2), m.group(3).zfill(2)
                return f"{y}{mo}{d}"
        return None

    def _extract_amount(self, text: str) -> str | None:
        """从 OCR 文本提取金额"""
        # 匹配 ¥123,456.78 / 123456.78元 / 金额:123456 等
        patterns = [
            r"[¥￥]\s*([\d,]+\.?\d*)",
            r"([\d,]+\.?\d*)\s*元",
            r"金额[：:]\s*([\d,]+\.?\d*)",
            r"合计[：:]\s*([\d,]+\.?\d*)",
            r"总计[：:]\s*([\d,]+\.?\d*)",
        ]
        amounts: list[float] = []
        for pat in patterns:
            for m in re.finditer(pat, text):
                try:
                    val = float(m.group(1).replace(",", ""))
                    amounts.append(val)
                except ValueError:
                    # OCR 文本里的金额片段不保证可解析（如 "1,2,3"），跳过该片段继续扫下一个
                    logger.debug("金额片段无法解析，已跳过: %r", m.group(1))
        if amounts:
            # 返回最大金额
            best = max(amounts)
            # 保留小数（如果有）
            if best == int(best):
                return str(int(best))
            return str(best)
        return None

    def _detect_signed(self, text: str) -> bool:
        """检测对账单是否有签名痕迹（通过 OCR 文本中的签名相关关键词）"""
        sign_keywords = ["签名", "签章", "盖章", "确认", "签字"]
        # 如果 OCR 文本中有大量手写体识别（置信度低的文字），可能有签名
        # 简单策略：检查关键词
        return any(kw in text for kw in sign_keywords)
