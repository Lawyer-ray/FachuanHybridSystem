"""格式规范化服务入口。

路径协议：落库一律存 media 相对路径；规范化产物经 default_storage
落入 ``contract_review/output``，禁止直写 media 目录。
"""

from __future__ import annotations

import logging
import subprocess
import tempfile
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

from apps.core.filesystem.upload_paths import MediaEntity
from apps.core.services.storage_service import sanitize_upload_filename

from .docx_format_normalizer import DocxFormatNormalizer

logger = logging.getLogger(__name__)

__all__ = ["DocxFormatNormalizer", "normalize_to_media"]


def _as_docx(path: Path, work_dir: Path) -> Path:
    """把 ``.doc`` 转成 ``.docx``（其余后缀原样返回）。

    三个入口（admin 单条 / admin 批量 / 开放 API）都汇合到 ``normalize_to_media``，
    而下游 ``python-docx`` 只认 OOXML：``.doc`` 直连必崩，且异常类型随入参形态变
    （路径入参 ``PackageNotFoundError``、``BytesIO`` 入参 ``BadZipFile``），
    任何一处按异常类型兜底都会漏 —— 只能在这一层按后缀拦住。

    文件不存在时原样返回：参考文档缺失沿用“有就按参考格式、没有就用默认格式”
    的既有语义（`DocxFormatNormalizer.normalize` 自己会判 `.exists()`）。
    """
    if path.suffix.lower() != ".doc" or not path.exists():
        return path

    # 函数内导入：`apps.doc_converter.services` 的包 `__init__` 会连带拉起
    # doc_converter 模型与 dependencies 依赖图，没必要让本模块的每个 import 承担。
    from apps.doc_converter.services.engine import convert_single

    try:
        return Path(convert_single(str(path), str(work_dir)))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f".doc 转换超时（{exc.timeout}s），文件可能过大或 LibreOffice 无响应: {path.name}") from exc
    except FileNotFoundError as exc:
        raise RuntimeError(f".doc 转换后未见 .docx 产物（LibreOffice 静默失败）: {path.name}") from exc


def normalize_to_media(  # pragma: no cover
    original_path: Path,
    reference_path: Path | None = None,
    use_llm: bool = True,
    llm_backend: str = "openai_compatible",
) -> str:
    """执行格式规范化并将产物经 default_storage 写入 media，返回相对路径。

    规范化在临时目录内完成，产物最终保存到
    ``{MediaEntity.CONTRACT_REVIEW_OUTPUT}/{清洗后的文件名}``，
    返回 default_storage 实际保存的相对路径（重名时由 storage 自动改名）。
    """
    original = Path(original_path)
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_root = Path(tmp_dir)
        # 转换产物必须落在临时目录内，随 with 结束一起清掉；
        # 原始/参考各占一个子目录，否则两份同名 `.doc` 的 .docx 会互相覆盖。
        original = _as_docx(original, tmp_root / "original")
        reference = _as_docx(Path(reference_path), tmp_root / "reference") if reference_path else None
        tmp_output = tmp_root / f"{original.stem}_规范化{original.suffix}"
        normalizer = DocxFormatNormalizer(original, tmp_output, reference_path=reference)
        result_path = normalizer.normalize(use_llm=use_llm, llm_backend=llm_backend)
        content = result_path.read_bytes()
        output_name = sanitize_upload_filename(result_path.name)

    rel_path = f"{MediaEntity.CONTRACT_REVIEW_OUTPUT}/{output_name}"
    saved_name = default_storage.save(rel_path, ContentFile(content))
    logger.info("格式规范化产物已保存: %s", saved_name)
    return saved_name
