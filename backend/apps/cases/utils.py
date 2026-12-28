"""Utility functions."""

from __future__ import annotations

from typing import Any

CASE_LOG_ALLOWED_EXTENSIONS = {
    ".pdf",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".jpg",
    ".jpeg",
    ".png",
}

#: 日志附件单文件上限（B-INJ-15：原为 0（不限制），与 material_ingest 的 50MB 同口径）。
#: 保留 `> 0` 判定：部分旧调用方 / 测试会临时 patch 为 0 表示不限制。
CASE_LOG_MAX_FILE_SIZE = 50 * 1024 * 1024


def _basename(filename: str) -> str:
    name = str(filename or "")
    name = name.replace("\\", "/")
    return name.split("/")[-1]


def get_file_extension_lower(filename: str) -> str:
    base = _basename(filename).strip()
    if not base or base in {".", ".."}:
        return ""
    if "." not in base:
        return ""
    return "." + base.rsplit(".", 1)[-1].lower()


def validate_case_log_attachment(filename: str, size: int | None) -> tuple[bool, str | None]:
    ext = get_file_extension_lower(filename)
    if ext not in CASE_LOG_ALLOWED_EXTENSIONS:
        return False, "不支持的文件类型"
    if CASE_LOG_MAX_FILE_SIZE > 0 and size and size > CASE_LOG_MAX_FILE_SIZE:
        return False, f"文件大小超过{CASE_LOG_MAX_FILE_SIZE // 1024 // 1024}MB限制"
    return True, None


def check_case_log_attachment_content(file: Any) -> None:
    """日志附件内容魔数校验（B-INJ-15：与 `save_uploaded_file` 同一套 `check_content_matches_extension`）。

    与统一入口同口径：“宁放行、不误杀”——只在扩展名与文件头都认得且不一致时拒绝。
    读失败（流不可读 / 不可 seek）按「无法判定」放行，不影响既有上传。
    """
    from apps.core.exceptions import ValidationException
    from apps.core.services.storage_service import ensure_uploaded_content_matches_extension

    try:
        ensure_uploaded_content_matches_extension(file, str(getattr(file, "name", "") or ""))
    except ValidationException:
        raise
    except (AttributeError, OSError, ValueError):
        return


def normalize_case_number(number: str, ensure_hao: bool = False) -> str:
    if not number:
        return ""

    result = str(number)
    result = result.replace("(", "（").replace(")", "）")
    result = result.replace("〔", "（").replace("〕", "）")
    result = result.replace("[", "（").replace("]", "）")
    result = result.replace(" ", "").replace("\u3000", "")

    if ensure_hao and result and not result.endswith("号"):
        result += "号"

    return result
