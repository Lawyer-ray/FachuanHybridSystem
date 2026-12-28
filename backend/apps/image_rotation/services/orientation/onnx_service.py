"""基于 ConvNeXtV2-Atto 的图片方向检测服务

使用 Fachuan 微调的 ConvNeXtV2-Atto 方向分类 ONNX 模型：
- 模型来源: ml-training/train_model.py 微调导出，HuggingFace Hub 分发
- 输入: float32 [1, 3, 384, 384] (ImageNet 归一化)
- 输出: float32 [1, 4] → 0°/90°/180°/270°

推理流程: EXIF 转正 → ONNX 分类 → 返回旋转角度
模型在 EXIF 转正后的像素上训练，推理时需保持一致。
本地无模型时自动从 HuggingFace Hub 下载。
"""

import io
import logging
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from PIL import Image, ImageOps

if TYPE_CHECKING:
    import onnxruntime as ort

logger = logging.getLogger("apps.image_rotation")

# 模型路径（仅使用微调模型）
MODEL_DIR = Path(__file__).parent.parent.parent.parent.parent / "assets" / "ml_models" / "orientation"
MODEL_PATH = MODEL_DIR / "fachuan-orientation-classifier.onnx"

# 方向标签（与 ImageFolder 目录排序一致: 0, 180, 270, 90）
ORIENTATION_LABELS = {
    0: "0° (正常)",
    1: "180° (翻转)",
    2: "270° (逆时针)",
    3: "90° (顺时针)",
}

# 方向到旋转角度的映射
# ImageFolder 按目录名排序: '0'→0, '180'→1, '270'→2, '90'→3
# 训练时用 PIL rotate(angle) 逆时针旋转，后端用 rotate(-angle) 顺时针复原
ORIENTATION_TO_ROTATION = {
    0: 0,
    1: 180,
    2: -90,
    3: -270,
}


def _orientation_intra_op_threads() -> int:
    """方向分类是 384×384 单图推理：默认 1–2 线程足够，全核只会与 OCR 抢核。"""
    raw = (os.environ.get("FACHUAN_ORIENTATION_THREADS", "") or "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            logger.warning("FACHUAN_ORIENTATION_THREADS=%r 非整数，按默认值处理", raw)
    return max(1, min(2, os.cpu_count() or 1))


class ONNXOrientationService:
    """基于微调 BEiT 的方向检测服务

    推理时先 EXIF 转正，再运行 ONNX 分类器。
    置信度阈值: ≥0.65 时可自动旋转（4分类随机基线 0.25，0.65 已有充足置信余量）。
    """

    # 自动旋转的置信度阈值（4分类随机基线 0.25，0.65 以上视为有把握）
    AUTO_ROTATE_THRESHOLD = 0.65

    def __init__(self, model_path: str | None = None):
        self._session = None
        self._load_failed = False
        self._load_lock = threading.Lock()
        self._model_path = model_path or str(MODEL_PATH)

    @property
    def session(self) -> "ort.InferenceSession | None":
        """懒加载 ONNX 推理会话，本地无模型时自动从 HuggingFace Hub 下载"""
        if self._session is not None:
            return self._session
        if self._load_failed:
            return None
        with self._load_lock:
            # 并发首次调用只下载/加载一次；失败后缓存结果，避免每个请求都重试外部网络下载。
            if self._session is not None:
                return self._session
            if self._load_failed:
                return None
            try:
                import onnxruntime as ort

                if not Path(self._model_path).exists():
                    self._download_from_hub()

                if not Path(self._model_path).exists():
                    self._load_failed = True
                    logger.error(
                        "ONNX 微调模型不存在: %s，请运行 ml-training/train_model.py 训练或检查网络连接",
                        self._model_path,
                    )
                    return None

                sess_options = ort.SessionOptions()
                sess_options.intra_op_num_threads = _orientation_intra_op_threads()
                sess_options.inter_op_num_threads = 1
                self._session = ort.InferenceSession(
                    self._model_path,
                    sess_options=sess_options,
                    providers=["CPUExecutionProvider"],
                )
                logger.info("ONNX 方向分类器加载成功: %s", self._model_path)
            except ImportError:
                self._load_failed = True
                logger.error("onnxruntime 未安装")
                return None
            except Exception as e:
                self._load_failed = True
                logger.error("ONNX 模型加载失败: %s", e)
                return None
            return self._session

    def _download_from_hub(self) -> None:
        """从 HuggingFace Hub 下载模型"""
        try:
            from huggingface_hub import hf_hub_download

            MODEL_DIR.mkdir(parents=True, exist_ok=True)
            logger.info("本地无模型，正在从 HuggingFace Hub 下载...")
            # 自有仓库 Fachuan/orientation-classifier，
            # revision 固定为 v1.0 tag 防止供应链投毒（见下方 revision 参数）
            hf_hub_download(  # nosec B615
                repo_id="Fachuan/orientation-classifier",
                filename="fachuan-orientation-classifier.onnx",
                revision="v1.0",  # 固定版本防止供应链投毒
                local_dir=str(MODEL_DIR),
            )
            logger.info("模型下载完成")
        except ImportError:
            logger.error("huggingface_hub 未安装，无法自动下载模型")
        except Exception as e:
            logger.error("模型下载失败: %s", e)

    def preprocess_image(self, image_data: bytes) -> np.ndarray:
        """预处理图片为模型输入格式

        先应用 EXIF 转正，使像素排列与训练时一致，再缩放和归一化。

        ConvNeXtV2 模型要求:
        - 输入: float32 [1, 3, 384, 384]
        - 归一化: ImageNet 标准 (mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225])
        """
        from apps.core.utils.image_guard import open_image_checked

        img = open_image_checked(image_data, context="orientation-onnx")

        # EXIF 转正：与训练时 prepare_data.py 的 ImageOps.exif_transpose() 保持一致
        img = ImageOps.exif_transpose(img) or img

        # 转换为 RGB
        if img.mode != "RGB":
            img = img.convert("RGB")

        # 调整大小到 384x384（ConvNeXtV2 模型要求）
        img = img.resize((384, 384), Image.Resampling.LANCZOS)

        # 转换为 numpy 数组
        img_array = np.array(img, dtype=np.float32)

        # HWC -> CHW
        img_array = img_array.transpose(2, 0, 1)

        # ImageNet 归一化: (x/255 - mean) / std
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(3, 1, 1)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(3, 1, 1)
        img_array = (img_array / 255.0 - mean) / std

        # 添加 batch 维度
        img_array = np.expand_dims(img_array, axis=0)

        return img_array

    def detect_orientation(self, image_data: bytes) -> dict[str, Any]:
        """检测图片方向

        EXIF 转正后运行 ONNX 分类器，返回使图片正向所需的旋转角度。

        Args:
            image_data: 图片的字节数据

        Returns:
            包含 rotation, confidence, method, label 的字典
        """
        if not self.session:
            return {
                "rotation": 0,
                "confidence": 0,
                "method": "onnx_unavailable",
                "error": "ONNX 模型未加载",
            }

        try:
            # 预处理图片（EXIF 转正 + 缩放归一化）
            input_data = self.preprocess_image(image_data)

            # 运行推理（BEiT 模型输入名为 "pixel_values"）
            inputs = {"pixel_values": input_data}
            outputs = self.session.run(None, inputs)

            # 解析输出
            logits = outputs[0]

            # Softmax
            exp_logits = np.exp(logits - np.max(logits, axis=1, keepdims=True))
            probabilities = exp_logits / np.sum(exp_logits, axis=1, keepdims=True)

            # 获取预测结果
            predicted_class = int(np.argmax(probabilities, axis=1)[0])
            confidence = float(probabilities[0][predicted_class])

            # ONNX 预测的旋转角度（EXIF 转正后像素上的预测，直接作为旋转角度）
            rotation = ORIENTATION_TO_ROTATION[predicted_class]
            label = ORIENTATION_LABELS[predicted_class]

            logger.info("ONNX 方向检测: %s, 置信度: %.4f, rotation=%s°", label, confidence, rotation)

            # 判断是否可以自动旋转
            high_confidence = confidence >= self.AUTO_ROTATE_THRESHOLD

            can_auto_rotate = high_confidence and rotation != 0

            return {
                "rotation": rotation,
                "confidence": round(confidence, 4),
                "method": "onnx_classifier",
                "label": label,
                "can_auto_rotate": can_auto_rotate,
                "probabilities": {ORIENTATION_LABELS[i]: round(float(probabilities[0][i]), 4) for i in range(4)},
            }

        except Exception as e:
            logger.error("ONNX 方向检测失败: %s", e)
            return {
                "rotation": 0,
                "confidence": 0,
                "method": "onnx_error",
                "error": str(e),
            }

    def detect_orientation_from_file(self, image_path: str) -> dict[str, Any]:
        """从文件检测图片方向"""
        with open(image_path, "rb") as f:
            image_data = f.read()
        return self.detect_orientation(image_data)


# 全局单例
_onnx_service: ONNXOrientationService | None = None


def get_onnx_orientation_service() -> ONNXOrientationService:
    """获取 ONNX 方向检测服务单例"""
    global _onnx_service
    if _onnx_service is None:
        _onnx_service = ONNXOrientationService()
    return _onnx_service
