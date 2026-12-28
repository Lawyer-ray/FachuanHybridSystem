"""Business logic services."""

import base64
import io
import logging
from typing import Any

from PIL import Image

from apps.core.protocols import IOcrService

from ..transform.angles import to_pil_angle
from ..transform.pdf_transform import _ensure_rgb

logger = logging.getLogger("apps.image_rotation")


class OrientationDetectionService:
    """
    图片方向检测服务

    使用四方向 OCR 投票法检测图片方向:
    对图片分别做 0°/90°/180°/270° 旋转,用 OCR 识别,
    哪个方向识别出的文字置信度最高就是正确方向.
    """

    def __init__(self, ocr_service: IOcrService | None = None) -> None:
        self._ocr_service = ocr_service

    @property
    def ocr_service(self) -> IOcrService | None:
        if self._ocr_service is None:
            try:
                from apps.core.interfaces import ServiceLocator

                self._ocr_service = ServiceLocator.get_ocr_service()
            except Exception:
                logger.warning("OCR 服务未初始化")
                return None
        return self._ocr_service

    def detect_orientation(self, image_data: bytes) -> dict[str, Any]:
        if not self.ocr_service:
            return {
                "rotation": 0,
                "confidence": 0,
                "method": "none",
                "error": "OCR 引擎未初始化",
            }

        try:
            from apps.core.utils.image_guard import open_image_checked

            img = open_image_checked(image_data, context="orientation-vote")
            img = _ensure_rgb(img)

            scores: dict[int, float] = {}
            rotations: list[Any] = [0, 90, 180, 270]

            for pil_rotation in rotations:
                if pil_rotation == 0:
                    rotated_img = img
                else:
                    rotated_img = img.rotate(pil_rotation, expand=True)

                img_bytes = io.BytesIO()
                rotated_img.save(img_bytes, format="JPEG", quality=85)
                img_bytes_data = img_bytes.getvalue()

                result = self.ocr_service.recognize_raw(img_bytes_data)

                if result and result.txts and result.scores:
                    text_count = len(result.txts)
                    avg_confidence = sum(result.scores) / len(result.scores)
                    score = text_count * avg_confidence
                else:
                    score = 0

                # S27-20（2026-11-23 二轮审计）：投票循环里 `img.rotate(rotation)` 用的是
                # PIL 语义（正值 = 逆时针），而返回给调用方的 rotation 被当作界面/ONNX 的
                # 顺时针角消费（facade.py 再交给 to_pil_angle 取反一次）→ 90°/270° 方向整体反号，
                # 图仍横向且倒置。现在把每个候选角度先转成顺时针再入表，scores 的键与
                # 返回的 rotation 用同一套语义。
                clockwise_rotation = to_pil_angle(pil_rotation)
                scores[clockwise_rotation] = score
                logger.debug("方向 %s°: 得分=%.2f", clockwise_rotation, score)

            best_rotation = max(scores, key=lambda rotation: scores[rotation])
            best_score = scores[best_rotation]
            total_score = sum(scores.values())

            confidence = best_score / total_score if total_score > 0 else 0

            MIN_SCORE_THRESHOLD = 10.0
            if best_score < MIN_SCORE_THRESHOLD:
                logger.info("方向检测完成: 得分过低 (%.2f < %s),保持原方向", best_score, MIN_SCORE_THRESHOLD, extra={})
                return {
                    "rotation": 0,
                    "confidence": 0,
                    "method": "ocr_voting_low_score",
                    "scores": scores,
                    "reason": f"最高得分 {best_score:.2f} 低于阈值 {MIN_SCORE_THRESHOLD}",
                }

            logger.info("方向检测完成: 最佳方向=%s°, 置信度=%.2f", best_rotation, confidence, extra={})

            return {
                "rotation": best_rotation,
                "confidence": round(confidence, 2),
                "method": "ocr_voting",
                "scores": scores,
            }
        except Exception as e:
            logger.warning("图片方向检测失败: %s", e)
            return {
                "rotation": 0,
                "confidence": 0,
                "method": "none",
                "error": str(e),
            }

    def detect_orientation_with_text(self, image_data: bytes) -> dict[str, Any]:
        if not self.ocr_service:
            return {
                "rotation": 0,
                "confidence": 0,
                "method": "none",
                "error": "OCR 引擎未初始化",
                "ocr_text": "",
            }

        try:
            from apps.core.utils.image_guard import open_image_checked

            img = open_image_checked(image_data, context="orientation-vote-text")
            img = _ensure_rgb(img)

            scores: dict[int, float] = {}
            texts: dict[int, str] = {}
            rotations: list[Any] = [0, 90, 180, 270]

            for pil_rotation in rotations:
                if pil_rotation == 0:
                    rotated_img = img
                else:
                    rotated_img = img.rotate(pil_rotation, expand=True)

                img_bytes = io.BytesIO()
                rotated_img.save(img_bytes, format="JPEG", quality=85)
                img_bytes_data = img_bytes.getvalue()

                result = self.ocr_service.recognize_raw(img_bytes_data)

                # S27-20（2026-11-23 二轮审计）：同 detect_orientation，候选角度统一换成
                # 顺时针（界面/ONNX 语义）后再入表，scores/texts 的键与返回的 rotation 一致。
                clockwise_rotation = to_pil_angle(pil_rotation)
                if result and result.txts and result.scores:
                    text_count = len(result.txts)
                    avg_confidence = sum(result.scores) / len(result.scores)
                    score = text_count * avg_confidence
                    texts[clockwise_rotation] = "\n".join(result.txts)
                else:
                    score = 0
                    texts[clockwise_rotation] = ""

                scores[clockwise_rotation] = score
                logger.debug("方向 %s°: 得分=%.2f", clockwise_rotation, score)

            best_rotation = max(scores, key=lambda rotation: scores[rotation])
            best_score = scores[best_rotation]
            total_score = sum(scores.values())
            confidence = best_score / total_score if total_score > 0 else 0
            ocr_text = texts.get(best_rotation, "")

            MIN_SCORE_THRESHOLD = 10.0
            if best_score < MIN_SCORE_THRESHOLD:
                logger.info("方向检测完成: 得分过低 (%.2f < %s),保持原方向", best_score, MIN_SCORE_THRESHOLD, extra={})
                return {
                    "rotation": 0,
                    "confidence": 0,
                    "method": "ocr_voting_low_score",
                    "scores": scores,
                    "reason": f"最高得分 {best_score:.2f} 低于阈值 {MIN_SCORE_THRESHOLD}",
                    "ocr_text": texts.get(0, ""),
                }

            logger.info("方向检测完成: 最佳方向=%s°, 置信度=%.2f", best_rotation, confidence, extra={})

            return {
                "rotation": best_rotation,
                "confidence": round(confidence, 2),
                "method": "ocr_voting",
                "scores": scores,
                "ocr_text": ocr_text,
            }
        except Exception as e:
            logger.warning("图片方向检测失败: %s", e)
            return {
                "rotation": 0,
                "confidence": 0,
                "method": "none",
                "error": str(e),
                "ocr_text": "",
            }

    def detect_batch(self, images: list[dict[str, Any]]) -> list[dict[str, Any]]:
        results: list[Any] = []
        for img_item in images:
            try:
                data = img_item.get("data", "")
                if "," in data:
                    data = data.split(",", 1)[1]
                image_bytes = base64.b64decode(data)

                result = self.detect_orientation_with_text(image_bytes)
                result["filename"] = img_item.get("filename", "")
                results.append(result)
            except Exception as e:
                logger.exception("service.detect_batch: 单张图片方向识别失败")
                results.append(
                    {
                        "filename": img_item.get("filename", ""),
                        "rotation": 0,
                        "confidence": 0,
                        "error": str(e),
                        "ocr_text": "",
                    }
                )
        return results
