"""Admin 导入导出公共 Mixin（ZIP 格式，含文件）。"""

from __future__ import annotations

import io
import json
import logging
import zipfile
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import path

from apps.core.http.download import content_disposition

if TYPE_CHECKING:
    from django.db.models import QuerySet

logger = logging.getLogger("apps.core")

#: ZIP 导入上限（安全审计 B-INJ-08）：先拦上传体再 read()/解压，防大文件把 worker 内存打满。
IMPORT_MAX_ZIP_BYTES = 50 * 1024 * 1024
#: 单个成员解压后上限（防 zip bomb 单文件）。
IMPORT_MAX_MEMBER_BYTES = 50 * 1024 * 1024
#: 全部成员解压后总量上限（防大量小文件聚合打满磁盘/内存）。
IMPORT_MAX_TOTAL_BYTES = 200 * 1024 * 1024
#: 单成员压缩比上限（解压后 / 压缩后；正常 JSON/文本远低于此）。
IMPORT_MAX_COMPRESSION_RATIO = 100


def _human_mb(num_bytes: int) -> str:
    return f"{num_bytes // (1024 * 1024)}MB"


class AdminImportExportMixin:  # pragma: no cover
    """
    为 ModelAdmin 提供 ZIP 格式导入导出功能。

    ZIP 结构：
        data.json          ← 纯数据，file_path 字段保持相对路径
        files/             ← 媒体文件（按需，可无）
            client_docs/zhangsan_id_card.pdf
            ...

    子类需实现：
    - export_model_name: str
    - handle_json_import(data: list[dict], user: str, zip_file: zipfile.ZipFile | None)
      → tuple[int, int, list[str]]  (成功, 跳过, 错误列表)
    - serialize_queryset(queryset) → list[dict]
    - get_file_paths(queryset) → list[str]  （返回需要打包的相对路径列表，默认空）
    """

    export_model_name: str = "export"

    def get_file_paths(self, queryset: QuerySet[Any]) -> list[str]:  # pragma: no cover
        """子类覆盖此方法返回需要打包进 ZIP 的文件相对路径列表。"""
        return []

    def get_urls(self) -> list[Any]:  # pragma: no cover
        urls = super().get_urls()  # type: ignore[misc]
        custom = [
            path("import/", self.admin_site.admin_view(self.import_view), name=f"{self.export_model_name}_import"),  # type: ignore[attr-defined]
        ]
        return custom + urls  # type: ignore[no-any-return]

    def import_view(self, request: HttpRequest) -> HttpResponse:  # pragma: no cover
        if request.method != "POST":
            return redirect(
                f"admin:{self.model._meta.app_label}_{self.model._meta.model_name}_changelist"  # type: ignore[attr-defined]
            )
        if not self.has_add_permission(request):  # type: ignore[attr-defined]
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied

        uploaded = request.FILES.get("json_file")
        if not uploaded:
            messages.error(request, "请选择文件")
        else:
            try:
                success, skipped, errors = self._process_import(uploaded, str(request.user))
                messages.success(
                    request,
                    "导入完成：成功 %(s)d 条，跳过 %(k)d 条" % {"s": success, "k": skipped},
                )
                for err in errors:
                    messages.warning(request, err)
            except Exception as exc:
                logger.exception("导入失败")
                messages.error(request, "导入失败: %(err)s" % {"err": str(exc)})

        return redirect(
            f"admin:{self.model._meta.app_label}_{self.model._meta.model_name}_changelist"  # type: ignore[attr-defined]
        )

    def _validate_zip_limits(self, zf: zipfile.ZipFile) -> None:
        """ZIP 解压前上限校验（安全审计 B-INJ-08）：单成员 / 总量 / 压缩比。

        只看 ``ZipInfo`` 里的声明值（不写盘、不读内容），在 ``zf.read(...)`` 与
        ``_extract_files`` 之前调用；越界一律失败，不静默跳过。
        """
        total_uncompressed = 0
        for info in zf.infolist():
            if info.is_dir():
                continue
            if info.file_size > IMPORT_MAX_MEMBER_BYTES:
                raise ValueError(
                    "ZIP 成员 %(name)s 解压后过大（%(size)d 字节，最大 %(max)s）"
                    % {"name": info.filename, "size": info.file_size, "max": _human_mb(IMPORT_MAX_MEMBER_BYTES)}
                )
            if info.file_size > 0:
                if info.compress_size <= 0:
                    raise ValueError("ZIP 成员 %(name)s 压缩数据异常（压缩后 0 字节）" % {"name": info.filename})
                if info.file_size / info.compress_size > IMPORT_MAX_COMPRESSION_RATIO:
                    raise ValueError(
                        "ZIP 成员 %(name)s 压缩比过高（%(ratio).1f，最大 %(max)d），疑似 zip bomb"
                        % {
                            "name": info.filename,
                            "ratio": info.file_size / info.compress_size,
                            "max": IMPORT_MAX_COMPRESSION_RATIO,
                        }
                    )
            total_uncompressed += info.file_size
        if total_uncompressed > IMPORT_MAX_TOTAL_BYTES:
            raise ValueError(
                "ZIP 解压后总量过大（%(size)d 字节，最大 %(max)s）"
                % {"size": total_uncompressed, "max": _human_mb(IMPORT_MAX_TOTAL_BYTES)}
            )

    def _process_import(self, uploaded: Any, user: str) -> tuple[int, int, list[str]]:  # pragma: no cover
        # 先按上传声明大小拦一道（uploaded.read() 会把整份文件读进内存）；
        # 再按实际读到字节数兜底（声明 size 可缺失/不可信）。
        declared_size = getattr(uploaded, "size", None)
        if isinstance(declared_size, int) and declared_size > IMPORT_MAX_ZIP_BYTES:
            raise ValueError("ZIP 文件过大（最大 %(max)s）" % {"max": _human_mb(IMPORT_MAX_ZIP_BYTES)})
        raw_bytes: bytes = uploaded.read()
        if len(raw_bytes) > IMPORT_MAX_ZIP_BYTES:
            raise ValueError("ZIP 文件过大（最大 %(max)s）" % {"max": _human_mb(IMPORT_MAX_ZIP_BYTES)})

        if not zipfile.is_zipfile(io.BytesIO(raw_bytes)):
            raise ValueError("请上传 ZIP 文件")

        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            self._validate_zip_limits(zf)
            if "data.json" not in zf.namelist():
                raise ValueError("ZIP 中缺少 data.json")
            envelope = json.loads(zf.read("data.json").decode("utf-8"))
            # 校验 _type 标记
            if not isinstance(envelope, dict) or envelope.get("_type") != self.export_model_name:
                raise ValueError(
                    "文件类型不匹配：期望 %(expected)s，实际 %(actual)s"
                    % {
                        "expected": self.export_model_name,
                        "actual": envelope.get("_type") if isinstance(envelope, dict) else type(envelope).__name__,
                    }
                )
            data_list = envelope.get("data", [])
            if not isinstance(data_list, list):
                raise ValueError("data.json 格式错误：data 字段必须为数组")
            # 校验每条记录必填字段
            required = getattr(self, "import_required_fields", ())
            for i, item in enumerate(data_list, 1):
                if not isinstance(item, dict):
                    raise ValueError("第 %(i)d 条记录格式错误" % {"i": i})
                missing = [f for f in required if not item.get(f)]
                if missing:
                    raise ValueError("第 %(i)d 条记录缺少必填字段: %(fields)s" % {"i": i, "fields": ", ".join(missing)})
            self._extract_files(zf)
            return self.handle_json_import(data_list, user, zf)  # type: ignore[attr-defined,no-any-return]

    def _extract_files(self, zf: zipfile.ZipFile) -> None:  # pragma: no cover
        """把 ZIP 内 files/ 目录下的文件写入 MEDIA_ROOT。"""
        self._validate_zip_limits(zf)
        from django.core.files.base import ContentFile
        from django.core.files.storage import default_storage

        from apps.core.services.storage_service import _get_media_root

        media_root = _get_media_root()
        if not media_root:
            return
        root = Path(media_root).resolve()
        for name in zf.namelist():
            if not name.startswith("files/") or name.endswith("/"):
                continue
            # rel 为相对 MEDIA_ROOT 的 storage 键（zip 内统一使用 / 分隔符）
            rel = name[len("files/") :]
            # 防止 Zip Slip 路径遍历攻击（relative_to 抛异常即拒绝）
            try:
                (root / rel).resolve().relative_to(root)
            except ValueError:
                logger.warning("跳过可疑路径", extra={"path": name})
                continue
            if default_storage.exists(rel):  # 已存在则不覆盖
                continue
            default_storage.save(rel, ContentFile(zf.read(name)))
            logger.info("还原文件", extra={"path": rel})

    # ── 导出 actions ──────────────────────────────────────────────

    def _audit_export(self, request: HttpRequest, scope: str, count: int) -> None:
        """导出审计留痕（安全审计）：全量导出含身份证等敏感数据，必须记录
        操作人 / 模型 / 范围 / 条数（时间由日志记录自身时间戳承载）。"""
        model_label = f"{self.model._meta.app_label}.{self.model._meta.model_name}"  # type: ignore[attr-defined]
        logger.info(
            "Admin 导出审计: user=%s model=%s scope=%s count=%d",
            getattr(request.user, "username", None),
            model_label,
            scope,
            count,
        )

    def export_selected_as_json(
        self, request: HttpRequest, queryset: QuerySet[Any]
    ) -> HttpResponse:  # pragma: no cover
        count = queryset.count()
        self._audit_export(request, scope="selected", count=count)
        filename = f"{self.export_model_name}_selected_{count}_export_{date.today().strftime('%Y%m%d')}.zip"
        return self._build_zip_response(queryset, filename)

    export_selected_as_json.short_description = "导出选中"  # type: ignore[attr-defined]

    def export_all_as_json(self, request: HttpRequest, queryset: QuerySet[Any]) -> HttpResponse:  # pragma: no cover
        all_qs = self.get_queryset(request)  # type: ignore[attr-defined]
        count = all_qs.count()
        self._audit_export(request, scope="all", count=count)
        filename = f"{self.export_model_name}_all_export_{date.today().strftime('%Y%m%d')}.zip"
        return self._build_zip_response(all_qs, filename)

    export_all_as_json.short_description = "导出全部"  # type: ignore[attr-defined]

    def _build_zip_response(self, queryset: QuerySet[Any], filename: str) -> HttpResponse:  # pragma: no cover
        from apps.core.services.storage_service import _get_media_root

        data = self.serialize_queryset(queryset)  # type: ignore[attr-defined]
        file_paths = self.get_file_paths(queryset)

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            envelope = {"_type": self.export_model_name, "data": data}
            zf.writestr("data.json", json.dumps(envelope, ensure_ascii=False, indent=2, default=str))

            if file_paths:
                media_root = _get_media_root()
                if not media_root:
                    # 安全审计 096-be-core-2：MEDIA_ROOT 为空时不得回退到 Path(rel_path)
                    # 按进程 cwd 解析，否则可把任意本地文件打进 ZIP。
                    logger.warning("MEDIA_ROOT 未配置，跳过导出文件打包", extra={"count": len(file_paths)})
                else:
                    root = Path(media_root).resolve()
                    for rel_path in file_paths:
                        if not rel_path:
                            continue
                        normalized_rel = str(rel_path).replace("\\", "/")
                        if ".." in Path(normalized_rel).parts:
                            logger.warning("导出路径越界，跳过", extra={"path": normalized_rel})
                            continue
                        try:
                            # 安全审计 096-be-core-2：绝对路径、.. 穿越、符号链接逃逸
                            # 统一 resolve 后校验必须落在 MEDIA_ROOT 内，越界 fail-closed 跳过。
                            abs_path = (root / normalized_rel).resolve()
                            rel_safe = abs_path.relative_to(root)
                        except (ValueError, OSError, RuntimeError):
                            logger.warning("导出路径越界，跳过", extra={"path": normalized_rel})
                            continue
                        if not abs_path.is_file():
                            logger.warning("导出时文件不存在，跳过", extra={"path": str(abs_path)})
                            continue
                        zf.write(abs_path, f"files/{rel_safe.as_posix()}")

        buf.seek(0)
        response = HttpResponse(buf.read(), content_type="application/zip")
        # 解耦（2026-10-19）：裸拼改走统一 RFC 5987 实现
        response["Content-Disposition"] = content_disposition(filename)
        return response
