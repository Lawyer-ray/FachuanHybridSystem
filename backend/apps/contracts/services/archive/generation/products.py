"""归档文件夹里**已经生成**的产物清单（只读盘，不生成）。

## 为什么要有这个模块

`generate-folder` 的回包只活在这一次请求里：前端把它放在组件状态，一刷新、一重开工作台
就只剩「还没有生成归档文件夹」——而磁盘上的 `5-Final案卷材料…pdf` 明明在。于是律师想
「先把完整卷宗调出来看一眼、核对是不是残卷」时，被迫先点一次「生成」（几十秒、还会覆盖
绑定目录里的既有文件），点完产物还只存在这一次会话里。

所以这里提供**只读盘、不生成**的口径：工作台一打开就能拿到「上次生成了什么、最新哪份、
多少页」，点是「生成」还是「查看」由用户决定，不由数据可见性决定。

## 边界

- **只读**：不生成、不删除、不改名。目录不存在 / 未绑定 / 云端列出失败 → 返回
  `has_folder=False` 的空结果，不抛错（工作台据此显示「还没有生成」）。
- **命名同源**：目录取 `ARCHIVE_FOLDER_NAME`、最终卷宗前缀取 `FINAL_PDF_PREFIX`，
  与 `folder_builder.generate_archive_folder()`、`resolve_latest_final_archive_file()`
  是同一套字符串；改命名必须三处一起改，否则界面「看得见」的文件点开是 404。
- **去重按前缀**：同一个前缀会有多份日期变体（`_20261202` / `_20261202_1` / `_20261203`），
  只保留每类最新的一份——否则扫一遍目录会把 19 个文件名糊在一条产物栏里。
- 页数只在**本地存储**时读（pymupdf 打开本地文件是毫秒级）；云端要下载整份才能数页，
  代价远超这条展示的价值，所以云端返回 None。
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from django.utils import timezone

from apps.cloud_storage.exceptions import CloudStorageError
from apps.contracts.models import Contract
from apps.contracts.models.folder_binding import ContractFolderBinding

from ..constants import ARCHIVE_FOLDER_NAME

logger = logging.getLogger("apps.contracts.archive")

# 最终卷宗的固定前缀：与 `folder_builder._compile_final_archive_pdf` 的 dest 名、
# `resolve_latest_final_archive_file` 的 glob 同源。
FINAL_PDF_PREFIX = "5-Final案卷材料"


def list_archive_products(contract: Contract) -> dict[str, Any]:  # pragma: no cover
    """列出绑定目录「归档文件夹」里已经生成的产物（本地 / 云存储同一返回结构）。"""
    binding = _binding_or_none(contract)
    if binding is None or not binding.folder_path:
        return _empty()

    storage_type = getattr(binding, "storage_type", "local")
    if storage_type != "local":
        return _list_cloud(binding)

    archive_dir = Path(binding.folder_path) / ARCHIVE_FOLDER_NAME
    if not archive_dir.is_dir():
        return _empty(archive_dir=str(archive_dir))

    latest_by_prefix: dict[str, Path] = {}
    for item in sorted(archive_dir.iterdir()):
        if not item.is_file():
            continue
        prefix = _prefix_of(item.name)
        prev = latest_by_prefix.get(prefix)
        if prev is None or item.stat().st_mtime >= prev.stat().st_mtime:
            latest_by_prefix[prefix] = item

    files = [_file_entry(p) for p in sorted(latest_by_prefix.values(), key=lambda x: x.name)]
    final = _pick_final([p.name for p in latest_by_prefix.values()])
    final_path = next((p for p in latest_by_prefix.values() if p.name == final), None)

    return {
        "has_folder": True,
        "archive_dir": str(archive_dir),
        "is_cloud": False,
        "files": files,
        "final_pdf_name": final,
        "final_pdf_page_count": _pdf_page_count(final_path) if final_path else None,
        "final_pdf_size_bytes": final_path.stat().st_size if final_path else None,
        "final_pdf_modified_at": _iso(final_path.stat().st_mtime) if final_path else None,
    }


def _list_cloud(binding: ContractFolderBinding) -> dict[str, Any]:  # pragma: no cover
    """云存储绑定：产物在 provider 上，列一次目录；页数不读（要整份下载）。"""
    from apps.cloud_storage.factory import create_provider_for_binding

    archive_path = f"{binding.folder_path.rstrip('/')}/{ARCHIVE_FOLDER_NAME}"
    try:
        provider = create_provider_for_binding(binding)
        items = provider.list_directory(archive_path)
    # 「列不出目录就显示空」的失败面只有三类：provider 自己抛的 `CloudStorageError`、
    # 网络/磁盘的 `OSError`、绑定配置不全时的 `ValueError` / `KeyError`。
    # 写宽了会把「代码写错了」也变成「这个绑定没有产物」，律师永远等不到那份卷宗。
    except (CloudStorageError, OSError, ValueError, KeyError):
        logger.warning("list_archive_products_cloud_failed", extra={"archive_path": archive_path})
        return _empty(archive_dir=archive_path, is_cloud=True)

    latest_by_prefix: dict[str, Any] = {}
    for item in items:
        if item.is_dir:
            continue
        prefix = _prefix_of(item.name)
        prev = latest_by_prefix.get(prefix)
        if prev is None or (item.modified_at or 0) >= (prev.modified_at or 0):
            latest_by_prefix[prefix] = item

    files = [
        {
            "name": it.name,
            "size_bytes": int(it.size or 0),
            "is_final_pdf": _is_final(it.name),
            "modified_at": _iso(it.modified_at),
        }
        for it in sorted(latest_by_prefix.values(), key=lambda x: x.name)
    ]
    final_name = _pick_final([it.name for it in latest_by_prefix.values()])
    final_item = next((it for it in latest_by_prefix.values() if it.name == final_name), None)

    return {
        "has_folder": True,
        "archive_dir": archive_path,
        "is_cloud": True,
        "files": files,
        "final_pdf_name": final_name,
        "final_pdf_page_count": None,
        "final_pdf_size_bytes": int(final_item.size or 0) if final_item else None,
        "final_pdf_modified_at": _iso(final_item.modified_at) if final_item else None,
    }


def _binding_or_none(contract: Contract) -> ContractFolderBinding | None:
    try:
        return contract.folder_binding
    except ContractFolderBinding.DoesNotExist:
        return None


def _empty(archive_dir: str = "", is_cloud: bool = False) -> dict[str, Any]:
    return {
        "has_folder": False,
        "archive_dir": archive_dir,
        "is_cloud": is_cloud,
        "files": [],
        "final_pdf_name": None,
        "final_pdf_page_count": None,
        "final_pdf_size_bytes": None,
        "final_pdf_modified_at": None,
    }


def _prefix_of(name: str) -> str:
    """`1-案卷封面（合同名）_20261203.docx` → `1-案卷封面`（全角/半角括号都切）。"""
    return name.split("（", 1)[0].split("(", 1)[0]


def _is_final(name: str) -> bool:
    return name.startswith(FINAL_PDF_PREFIX) and name.lower().endswith(".pdf")


def _pick_final(names: list[str]) -> str | None:
    """最新一份 Final（同批去重后每类只留一份，这里只要前缀匹配的最后一份）。"""
    finals = sorted(n for n in names if _is_final(n))
    return finals[-1] if finals else None


def _file_entry(path: Path) -> dict[str, Any]:
    stat = path.stat()
    return {
        "name": path.name,
        "size_bytes": stat.st_size,
        "is_final_pdf": _is_final(path.name),
        "modified_at": _iso(stat.st_mtime),
    }


def _pdf_page_count(path: Path | None) -> int | None:
    if path is None:
        return None
    try:
        import fitz  # pymupdf
    except ImportError:  # pragma: no cover - 部署包缺 pymupdf 时整条产物流水线都会先报错
        return None
    try:
        with fitz.open(str(path)) as doc:
            return int(doc.page_count)
    # 页数只是「完整卷宗」的旁证：文件损坏 / 半截写入（`FileDataError` 是
    # `RuntimeError` 的子类）或权限问题时就不显示，不让整条产物栏因此 500。
    except (OSError, RuntimeError, ValueError):
        logger.warning("读取最终卷宗页数失败: %s", path.name, extra={"path": str(path)})
        return None


def _iso(timestamp: float | None) -> str | None:
    if not timestamp:
        return None
    return datetime.fromtimestamp(timestamp, tz=timezone.get_current_timezone()).isoformat()
