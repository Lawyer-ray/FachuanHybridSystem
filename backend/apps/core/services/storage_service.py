"""Shared media storage helpers."""

from __future__ import annotations

import logging
import mimetypes
import os
import re
import uuid
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, Protocol

from django.core.files.storage import default_storage

from apps.core.config import get_config
from apps.core.exceptions import ValidationException
from apps.core.filesystem.content_signature import HEAD_BYTES, check_content_matches_extension
from apps.core.filesystem.upload_paths import sanitize_filename

# ┌─────────────────────────────────────────────────────────────┐
# │ MEDIA FILE MANAGEMENT - UNIFIED ENTRY POINT                │
# │                                                            │
# │ 所有写入 media 目录的文件操作必须通过本模块的函数。           │
# │ 禁止直接使用 open("wb") / write_bytes() / Path.write_*()。 │
# │ 详见 CLAUDE.md「Media 文件管理规范」。                      │
# └─────────────────────────────────────────────────────────────┘

logger = logging.getLogger(__name__)

_WINDOWS_ABS_PATH = re.compile(r"^[A-Za-z]:[\\/]")

# MIME 类型校验常量（从 file_upload_service 合并）
ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".pdf", ".jpg", ".jpeg", ".png", ".doc", ".docx"})
ALLOWED_MIME_TYPES: frozenset[str] = frozenset(
    {
        "application/pdf",
        "image/jpeg",
        "image/png",
        "application/msword",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
)


class FileValidator(Protocol):
    def validate_uploaded_file(
        self,
        uploaded_file: Any,
        allowed_extensions: list[str] | None = None,
        max_size_bytes: int | None = None,
        field_name: str = "file",
    ) -> Any: ...


def _upload_file_extension(file: Any) -> str:
    """提取上传文件的小写扩展名（含前导点；无扩展名返回空串）。"""
    filename = str(getattr(file, "name", "") or "")
    return ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""


def _upload_file_size(file: Any) -> int:
    """提取上传文件大小（缺失 / None 按 0 处理）。"""
    return int(getattr(file, "size", 0) or 0)


class _DefaultFileValidator:
    """Fallback validator used outside app-specific adapters."""

    _EXECUTABLE_MAGIC: tuple[bytes, ...] = (
        b"MZ",
        b"\x7fELF",
        b"\xfe\xed\xfa\xce",
        b"\xfe\xed\xfa\xcf",
        b"\xce\xfa\xed\xfe",
        b"\xcf\xfa\xed\xfe",
    )

    def validate_uploaded_file(
        self,
        uploaded_file: Any,
        allowed_extensions: list[str] | None = None,
        max_size_bytes: int | None = None,
        field_name: str = "file",
    ) -> Any:
        if not uploaded_file:
            raise ValidationException("请选择要上传的文件", errors={field_name: "文件不能为空"})

        if allowed_extensions:
            normalized = {ext.lower() for ext in allowed_extensions}
            ext = _upload_file_extension(uploaded_file)
            if ext not in normalized:
                raise ValidationException(
                    f"不支持的文件格式: {ext}",
                    errors={field_name: f"允许的格式: {', '.join(sorted(normalized))}"},
                )

        size = _upload_file_size(uploaded_file)
        if max_size_bytes is not None and size > max_size_bytes:
            raise ValidationException(
                "文件大小超限",
                errors={field_name: f"文件大小不能超过 {max_size_bytes} 字节"},
            )

        # 校验 MIME 类型与扩展名一致性
        filename = str(getattr(uploaded_file, "name", "") or "")
        content_type = str(getattr(uploaded_file, "content_type", "") or "")
        if content_type and "." in filename:
            ext = ("." + filename.rsplit(".", 1)[-1].lower()).lower()
            expected_mime, _ = mimetypes.guess_type(f"file{ext}")
            if expected_mime and content_type != expected_mime:
                raise ValidationException(
                    "文件类型与扩展名不匹配",
                    errors={field_name: f"MIME {content_type} 与扩展名 {ext} 不一致"},
                )

        try:
            header: bytes = uploaded_file.read(8)
            uploaded_file.seek(0)
            if any(header.startswith(magic) for magic in self._EXECUTABLE_MAGIC):
                raise ValidationException(
                    "不允许上传可执行文件",
                    errors={field_name: "文件内容被识别为可执行文件"},
                )
        except (AttributeError, OSError):
            logger.debug("读取文件头做可执行文件检测失败（已忽略）: field=%s", field_name, exc_info=True)

        return uploaded_file


def validate_file(file: Any) -> None:
    """验证上传文件的扩展名和 MIME 类型。

    从已废弃的 FileUploadService.validate_file() 合并而来，
    提供 MIME 白名单校验 + MIME/扩展名一致性检查。

    Raises:
        ValidationException: 文件验证失败
    """
    file_size: int = int(getattr(file, "size", 0) or 0)
    if file_size > 20 * 1024 * 1024:
        raise ValidationException(
            "文件大小超过限制（最大 20MB）",
            code="FILE_TOO_LARGE",
        )

    file_name: str = str(getattr(file, "name", "") or "")
    file_ext = Path(file_name).suffix.lower()
    if file_ext not in ALLOWED_EXTENSIONS:
        raise ValidationException(
            f"不支持的文件类型：{file_ext}",
            code="INVALID_FILE_TYPE",
            errors={"allowed_types": sorted(ALLOWED_EXTENSIONS)},
        )

    content_type: str = str(getattr(file, "content_type", "") or "")
    if content_type not in ALLOWED_MIME_TYPES:
        raise ValidationException(
            f"不支持的 MIME 类型：{content_type}",
            code="INVALID_MIME_TYPE",
        )

    expected_mime, _ = mimetypes.guess_type(f"file{file_ext}")
    if expected_mime and content_type != expected_mime:
        raise ValidationException(
            "文件类型与扩展名不匹配",
            code="MIME_EXTENSION_MISMATCH",
        )


def validate_upload(
    file: Any,
    *,
    allowed_extensions: Iterable[str] | None = None,
    max_size_bytes: int | None = None,
    field: str = "file",
) -> None:
    """统一的上传前轻量校验（扩展名白名单 + 大小上限）。

    解耦（2026-10-19）：此前 9 处 API/Service 各自手写 ext+size 校验，本函数
    收敛为唯一入口，扩展名 / 大小的提取规则与 ``_DefaultFileValidator`` /
    ``save_uploaded_file`` 共用同一套 helpers（避免双份规则）。
    ``allowed_extensions`` 接受任意可迭代（set / frozenset / tuple / list 均可）。

    错误统一抛 ``ValidationException``，code 为 ``INVALID_FILE_TYPE`` /
    ``FILE_TOO_LARGE``。仅做不读文件内容的轻量检查（校验先于 read() 进内存）；
    MIME 一致性与可执行文件魔数检测仍由 ``save_uploaded_file`` 落盘前负责。
    """
    if not file:
        raise ValidationException("请选择要上传的文件", errors={field: "文件不能为空"})

    if allowed_extensions:
        normalized = {ext.lower() for ext in allowed_extensions}
        ext = _upload_file_extension(file)
        if ext not in normalized:
            raise ValidationException(
                f"不支持的文件格式: {ext or '(无扩展名)'}",
                code="INVALID_FILE_TYPE",
                errors={field: f"允许的格式: {', '.join(sorted(normalized))}"},
            )

    if max_size_bytes is not None and _upload_file_size(file) > max_size_bytes:
        raise ValidationException(
            "文件过大",
            code="FILE_TOO_LARGE",
            errors={field: f"文件大小不能超过 {max_size_bytes} 字节"},
        )


def sanitize_upload_filename(filename: str, max_length: int = 120) -> str:
    raw = (filename or "").replace("\\", "/").split("/")[-1].strip()
    raw = raw.strip(" .")
    if not raw:
        raw = "file"

    if "." in raw:
        stem, ext = raw.rsplit(".", 1)
        ext = "." + ext
    else:
        stem, ext = raw, ""

    stem = sanitize_filename(stem, allow_chinese=True)
    stem = stem or "file"

    # sanitize_filename 已去除危险字符，扩展名只需简单清洗
    ext = re.sub(r"[^A-Za-z0-9.]+", "", ext)
    ext = ext if ext.startswith(".") else ""

    safe = f"{stem}{ext}"
    if len(safe) > max_length:
        keep = max_length - len(ext)
        safe = f"{stem[:keep]}{ext}"
        safe = safe.strip(" .") or f"file{ext}"

    return safe


def is_absolute_path(path_str: str) -> bool:
    p = (path_str or "").strip()
    if not p:
        return False
    if p.startswith(("/", "\\")):
        return True
    return bool(_WINDOWS_ABS_PATH.match(p))


def _get_media_root() -> str | None:
    """Prefer Django settings MEDIA_ROOT, fallback to config."""
    from django.conf import settings as django_settings

    media_root = getattr(django_settings, "MEDIA_ROOT", None)
    if media_root:
        return str(media_root)
    result: str | None = get_config("django.media_root", None)
    return result


def _media_root_prefix() -> str:
    """MEDIA_ROOT 的规范化绝对路径（保证以路径分隔符结尾，用于前缀校验）。

    带分隔符的前缀可避免同名前缀目录混淆（如 ``/srv/media-evil`` 误判在
    ``/srv/media`` 之下）。使用 ``os.path.realpath`` 而非 ``Path.resolve()``，
    二者语义等价（非 strict、解析符号链接），但前者是静态分析认可的路径
    规范化点，不会被误判为文件系统访问。
    """
    media_root = _get_media_root()
    if not media_root:
        raise ValidationException(
            message="MEDIA_ROOT 未配置", code="MEDIA_ROOT_NOT_CONFIGURED", errors={"MEDIA_ROOT": "未配置"}
        )
    root = os.path.realpath(str(media_root))
    if not root.endswith(os.sep):
        root += os.sep
    return root


def _realpath_within_media_root(file_path: str) -> str:
    """把（可能是用户提供的）路径规范化为绝对路径，并校验收敛在 MEDIA_ROOT 内。

    流程：先 ``os.path.join`` 到 MEDIA_ROOT（绝对路径输入保持原样，随后统一校验），
    再 ``os.path.realpath`` 规范化（折叠 ``..`` 片段、解析符号链接），最后对
    MEDIA_ROOT 前缀做 startswith 校验。``../`` 穿越、绝对路径越界、符号链接
    逃逸、同前缀目录混淆均抛 ``ValidationException(FILE_PATH_OUTSIDE_MEDIA_ROOT)``。
    """
    root_prefix = _media_root_prefix()
    try:
        candidate = os.path.join(root_prefix, file_path)
        resolved = os.path.realpath(candidate)
    except (OSError, ValueError, RuntimeError):
        raise ValidationException(
            message="文件路径无效", code="INVALID_FILE_PATH", errors={"file_path": "无效"}
        ) from None
    if not resolved.startswith(root_prefix):
        raise ValidationException(
            message="文件路径不在 MEDIA_ROOT 下",
            code="FILE_PATH_OUTSIDE_MEDIA_ROOT",
            errors={"file_path": "文件路径不在 MEDIA_ROOT 下"},
        )
    return resolved


def to_media_abs(file_path: str) -> Path:
    if not file_path:
        raise ValidationException(
            message="文件路径不能为空", code="INVALID_FILE_PATH", errors={"file_path": "不能为空"}
        )
    return Path(_realpath_within_media_root(file_path))


def resolve_media_path(file_path: str) -> Path:
    """宽松的 media 路径解析：优先 to_media_abs，失败时按原样返回 Path。

    适用于存在性检查 / 读取 / 删除等场景：存量数据可能保存 media 外的绝对路径
    （历史脏数据或测试数据），此时回退为原始 Path，由调用方按旧逻辑处理，
    行为与手拼 ``Path(settings.MEDIA_ROOT) / x`` 时代完全兼容。
    """
    try:
        return to_media_abs(file_path)
    except ValidationException:
        return Path(file_path)


def normalize_to_media_rel(file_path: str) -> str:
    if not file_path:
        raise ValidationException(
            message="文件路径不能为空", code="INVALID_FILE_PATH", errors={"file_path": "不能为空"}
        )
    if not is_absolute_path(file_path):
        return file_path.replace("\\", "/").lstrip("/")

    root_prefix = _media_root_prefix()
    resolved = _realpath_within_media_root(file_path)
    root = root_prefix[: -len(os.sep)] or os.sep
    rel = os.path.relpath(resolved, root)
    return rel.replace("\\", "/")


def normalize_import_media_path(file_path: object) -> str | None:
    """把导入数据里的媒体路径收敛为安全的 MEDIA_ROOT 相对路径；非法值返回 None。

    安全审计 096-be-core-2：导入 JSON/ZIP 的 ``file_path`` 可能携带绝对路径或
    ``..`` 穿越，原样入库后会在 Admin 导出 ZIP 时被拼成任意文件读取。导入侧
    统一 fail-closed：绝对路径（含 Windows 盘符 / UNC）、含 ``..`` 路径段、
    空值或归一化异常均返回 ``None``，由调用方跳过该条；干净相对路径统一转成
    正斜杠形式。
    """
    if not isinstance(file_path, str):
        return None
    raw = file_path.strip()
    if not raw or "\x00" in raw:
        return None

    normalized = raw.replace("\\", "/")
    if is_absolute_path(normalized) or Path(normalized).is_absolute():
        return None
    if ".." in Path(normalized).parts:
        return None
    try:
        return normalize_to_media_rel(normalized)
    except ValidationException:
        return None


def ensure_uploaded_content_matches_extension(uploaded_file: Any, filename: str) -> None:
    """公开化的内容/扩展名一致性校验（B-INJ-15：非 `save_uploaded_file` 通道的上传也能复用同一套魔数规则）。"""
    _ensure_content_matches_extension(uploaded_file, filename)


def _ensure_content_matches_extension(uploaded_file: Any, filename: str) -> None:
    """拦「内容不是它自称的类型」（如 PNG 改名 .pdf）。

    失败语义：读不到文件头就放行（流不支持 read 的调用方不能被我们弄坏）；
    但**读了就必须 seek 回去**——seek 失败要报错，绝不能带着已被消费的流继续落盘，
    否则存下来的是个被截断的文件，比不校验更坑。
    """
    try:
        head: bytes = uploaded_file.read(HEAD_BYTES)
    except (AttributeError, OSError, ValueError):
        logger.debug("读取文件头做内容校验失败（已忽略）: file=%s", filename, exc_info=True)
        return
    try:
        uploaded_file.seek(0)
    except (AttributeError, OSError, ValueError) as e:
        raise ValidationException(
            message="无法重置上传文件读取位置",
            code="UPLOAD_SEEK_FAILED",
            errors={"file": "上传流不可重置，放弃保存以避免写入截断的文件"},
        ) from e

    ok, detail = check_content_matches_extension(head, filename)
    if not ok:
        logger.warning(
            "拒绝内容与扩展名不符的上传: file=%s detail=%s",
            filename,
            detail,
            extra={"action": "upload_content_extension_mismatch", "file": filename},
        )
        raise ValidationException(
            message="文件内容与扩展名不符",
            code="CONTENT_EXTENSION_MISMATCH",
            errors={"file": detail},
        )


def save_uploaded_file(
    uploaded_file: Any,
    rel_dir: str,
    preferred_filename: str | None = None,
    use_uuid_name: bool = True,
    max_size_bytes: int | None = None,
    allowed_extensions: list[str] | None = None,
    file_validator: FileValidator | None = None,
) -> tuple[str, str]:  # pragma: no cover
    if not hasattr(uploaded_file, "name"):
        raise ValidationException(message="上传文件缺少文件名", code="INVALID_UPLOAD", errors={"file": "缺少文件名"})

    original_name = str(getattr(uploaded_file, "name", "") or "")
    safe_original_name = sanitize_upload_filename(original_name)

    validator = file_validator if file_validator is not None else _DefaultFileValidator()
    _max_size_bytes = max_size_bytes if max_size_bytes is not None else 20 * 1024 * 1024
    validator.validate_uploaded_file(
        uploaded_file,
        field_name="file",
        max_size_bytes=_max_size_bytes,
        allowed_extensions=allowed_extensions,
    )

    # 内容 ↔ 扩展名相符性（读文件头，不信任声明值）。放在**落盘前**且只放这一处：
    # 本函数是全仓「存上传文件」的唯一入口，一处收口 = 所有调用方都受保护。
    # 只拦「两边都认得且不一致」，认不出的一律放行（宁放行、不误杀）。
    _ensure_content_matches_extension(uploaded_file, original_name)
    media_root = _get_media_root()
    if not media_root:
        raise ValidationException(
            message="MEDIA_ROOT 未配置", code="MEDIA_ROOT_NOT_CONFIGURED", errors={"MEDIA_ROOT": "未配置"}
        )
    # rel_dir 落盘前必须校验收敛在 MEDIA_ROOT 内：本函数是「存上传文件」的公共入口，
    # 现在所有调用方传的都是硬编码字面量，但一旦将来某个调用方把用户可控值
    # （如归档子目录、前端上传路径）透传进来，不校验就会变成路径穿越写任意目录。
    # 复用已有的 _realpath_within_media_root 口径（折叠 .. / 解析符号链接 / 前缀校验）。
    _realpath_within_media_root(rel_dir)
    base_dir = Path(media_root) / rel_dir
    base_dir.mkdir(parents=True, exist_ok=True)

    preferred = preferred_filename or safe_original_name
    preferred = sanitize_upload_filename(preferred)
    preferred_ext = Path(preferred).suffix
    if not preferred_ext:
        preferred_ext = Path(safe_original_name).suffix
    ext = preferred_ext if preferred_ext and len(preferred_ext) <= 16 else ""

    if use_uuid_name:
        filename = f"{uuid.uuid4().hex}{ext}"
    else:
        filename = preferred

    target_abs = base_dir / filename
    while target_abs.exists():
        filename = f"{uuid.uuid4().hex}{ext}" if use_uuid_name else f"{uuid.uuid4().hex}_{preferred}"
        target_abs = base_dir / filename

    rel_path = Path(rel_dir) / filename
    default_storage.save(str(rel_path), uploaded_file)
    return str(rel_path).replace("\\", "/"), safe_original_name


def delete_media_file(file_path: str) -> bool:  # pragma: no cover
    if not file_path:
        return False

    try:
        resolved = _realpath_within_media_root(file_path)
    except ValidationException:
        logger.debug("拒绝删除 MEDIA_ROOT 外的文件: file_path=%s", file_path)
        return False

    p = Path(resolved)
    try:
        p.unlink(missing_ok=True)
    except (OSError, ValueError):
        logger.exception("删除媒体文件失败", extra={"file_path": file_path})
        return False

    return True


__all__ = [
    "_get_media_root",
    "ALLOWED_EXTENSIONS",
    "ALLOWED_MIME_TYPES",
    "delete_media_file",
    "is_absolute_path",
    "normalize_import_media_path",
    "normalize_to_media_rel",
    "resolve_media_path",
    "ensure_uploaded_content_matches_extension",
    "sanitize_upload_filename",
    "save_uploaded_file",
    "to_media_abs",
    "validate_file",
    "validate_upload",
]
