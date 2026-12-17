"""扫描 MEDIA_ROOT 下没有数据库引用的孤儿文件。"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import cast

from django.apps import apps
from django.conf import settings
from django.core.files.base import File
from django.core.management.base import BaseCommand, CommandParser
from django.db import DatabaseError
from django.db.models.fields.files import FieldFile

logger = logging.getLogger(__name__)

#: 由**代码**直接写盘、DB 里没有 FileField 指向它们的 media 顶层目录。
#:
#: 为什么必须显式登记：本命令的「引用集」只来自 FileField/ImageField，看不到
#: 「路径存在 CharField 里」或「按内容哈希寻址」的文件。不登记的话，`--delete`
#: 一跑就会把活数据当孤儿删掉。
#:
#: 每一项都要能指到证据，不要凭印象加。
CODE_MANAGED_MEDIA_DIRS: dict[str, str] = {
    "pdf_splitting": (
        "PdfSplitJob 用 CharField 存路径（无 FileField）；jobs/<id>/ 里有一份完整源 PDF 副本、"
        "ocr_cache/<sha256>/ 是 OCR 页缓存，见 apps/pdf_splitting/services/cleanup_service.py"
    ),
    "doc_snapshots": "文档工作面版本快照，内容寻址；DB 只存 sha256（DocSnapshot.sha256），无 FileField",
    "demo-sessions": "OnlyOffice 演示沙盒，代码按 sid 建/删，见 apps/onlyoffice/services/demo_session.py",
}


def _skip_reason(top_level: str, referenced_tops: set[str], include_dirs: set[str]) -> str | None:
    """返回跳过该顶层目录的理由；None = 可以扫。

    两道防线：
    1. 显式登记的代码写盘目录——即使以后有人给它们加了 FileField 也仍然跳过；
    2. **安全网**：DB 里根本没任何 FileField 指向这个顶层目录时，宁可不删并告警——
       它可能是代码写盘（P0：`media/pdf_splitting/jobs/*` 含完整源 PDF），
       也可能是「整目录已无引用」的真孤儿，这两种情况**本命令分不出来**，不能猜。
    """
    if top_level in include_dirs:
        return None
    registered = CODE_MANAGED_MEDIA_DIRS.get(top_level)
    if registered:
        return f"代码直接写盘：{registered}"
    if top_level not in referenced_tops:
        return (
            "DB 里没有任何 FileField 指向该目录（可能是代码写盘，也可能整目录已无引用）；"
            "确认它确实该清后，用 --include-dirs 强制扫描"
        )
    return None


class Command(BaseCommand):
    help = "扫描 MEDIA_ROOT 下没有数据库引用的孤儿文件"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--delete",
            action="store_true",
            help="实际删除孤儿文件（默认只报告）",
        )
        parser.add_argument(
            "--older-than",
            type=int,
            default=0,
            metavar="DAYS",
            help="只处理修改时间超过 N 天的文件",
        )
        parser.add_argument(
            "--exclude-dirs",
            nargs="*",
            default=["tmp", "exports"],
            help="排除的目录名（默认: tmp exports）",
        )
        parser.add_argument(
            "--include-dirs",
            nargs="*",
            default=[],
            metavar="DIR",
            help=(
                "强制扫描这些顶层目录（默认会跳过：已登记的代码写盘目录，"
                "以及 DB 里没有任何 FileField 指向的目录）。只在你确认那些文件确实是孤儿时才用。"
            ),
        )

    def handle(self, *args: object, **options: object) -> None:  # pragma: no cover
        delete: bool = options["delete"]  # type: ignore[assignment]
        older_than: int = options["older_than"]  # type: ignore[assignment]
        exclude_dirs: list[str] = options["exclude_dirs"]  # type: ignore[assignment]

        media_root = Path(settings.MEDIA_ROOT)
        if not media_root.is_dir():
            self.stderr.write(self.style.ERROR(f"MEDIA_ROOT 不存在: {media_root}"))
            return

        # 1. 收集数据库中所有 FileField/ImageField 引用的文件路径
        db_files, collection_errors = self._collect_db_file_paths(media_root)
        if collection_errors:
            # 引用集不完整时孤儿判定不可信（失败模型的真实文件会被当成孤儿，
            # 配合 --delete 直接 unlink 活数据）：宁可中止，让错误暴露。
            self.stderr.write(
                self.style.ERROR(
                    f"收集数据库文件引用失败（{len(collection_errors)} 处），已中止以免误删: "
                    + "、".join(collection_errors)
                )
            )
            return
        self.stdout.write(f"数据库引用文件数: {len(db_files)}")

        # 2. 扫描物理文件
        cutoff = time.time() - older_than * 86400 if older_than > 0 else 0
        orphan_files: list[Path] = []

        referenced_tops = {p.split("/", 1)[0] for p in db_files if p}
        include_dirs: set[str] = set(cast("list[str]", options["include_dirs"] or []))
        skipped: dict[str, str] = {}

        for dirpath, dirnames, filenames in os.walk(media_root):
            rel_dir = os.path.relpath(dirpath, media_root)
            top_level = rel_dir.split(os.sep)[0]

            # MEDIA_ROOT 自身（rel_dir="."）没有顶层目录名：不要在这里剪枝，
            # 否则 dirnames.clear() 会把整棵树一次性跳掉。
            if top_level in ("", "."):
                continue

            if top_level in exclude_dirs:
                dirnames.clear()
                continue

            reason = _skip_reason(top_level, referenced_tops, include_dirs)
            if reason is not None:
                skipped.setdefault(top_level, reason)
                dirnames.clear()
                continue

            for fname in filenames:
                fpath = Path(dirpath) / fname
                rel_path = str(fpath.relative_to(media_root)).replace("\\", "/")

                # 检查是否在数据库引用中
                if rel_path in db_files:
                    continue

                # 检查文件年龄
                if cutoff > 0 and fpath.stat().st_mtime >= cutoff:
                    continue

                orphan_files.append(fpath)

        self.stdout.write(f"发现孤儿文件数: {len(orphan_files)}")

        if skipped:
            self.stdout.write(self.style.WARNING(f"已跳过 {len(skipped)} 个顶层目录（不参与孤儿判定）:"))
            for name in sorted(skipped):
                self.stdout.write(f"  - {name}/: {skipped[name]}")

        if not orphan_files:
            self.stdout.write(self.style.SUCCESS("没有发现孤儿文件"))
            return

        total_size = 0
        for fpath in orphan_files:
            size = fpath.stat().st_size
            total_size += size
            rel_path = str(fpath.relative_to(media_root))
            if delete:
                try:
                    fpath.unlink()
                    self.stdout.write(self.style.WARNING(f"已删除: {rel_path} ({size} bytes)"))
                except OSError as e:
                    self.stderr.write(self.style.ERROR(f"删除失败: {rel_path} ({e})"))
            else:
                self.stdout.write(f"  {rel_path} ({size} bytes)")

        size_mb = total_size / (1024 * 1024)
        if delete:
            self.stdout.write(self.style.SUCCESS(f"已清理 {len(orphan_files)} 个孤儿文件，释放 {size_mb:.2f} MB"))
        else:
            self.stdout.write(self.style.WARNING(f"共 {len(orphan_files)} 个孤儿文件，占用 {size_mb:.2f} MB"))
            self.stdout.write("使用 --delete 参数实际删除")

    def _collect_db_file_paths(self, media_root: Path) -> tuple[set[str], list[str]]:
        """遍历所有 Model，收集 FileField/ImageField 中存储的文件路径。

        返回 ``(db_files, collection_errors)``：任一 Model/字段扫描失败都会记入
        ``collection_errors``，调用方据此中止（不完整引用集不能做孤儿判定）。
        """
        db_files: set[str] = set()
        collection_errors: list[str] = []

        for model in apps.get_models():
            try:
                for field in model._meta.get_fields():
                    if not hasattr(field, "storage"):
                        continue
                    # FileField 或 ImageField
                    try:
                        for obj in model.objects.all().only(field.name):  # type: ignore[attr-defined]
                            field_file: FieldFile = getattr(obj, field.name)
                            # ``hasattr(field, "storage")`` 不够：有些自定义字段也带 storage，
                            # 但取出来的值是 str。健壮地取 .name，否则这个 Model 的引用会被
                            # 外层 except 整批丢掉 —— 结果是它的文件全被当成孤儿。
                            raw_name = getattr(field_file, "name", None)
                            if isinstance(raw_name, str) and raw_name:
                                db_files.add(raw_name.replace("\\", "/"))
                    except (DatabaseError, LookupError, AttributeError, TypeError):
                        # 漏抓的异常类型仍应暴露；记录失败并让调用方 fail-closed，
                        # 不能带着缺了该字段的引用集继续判定孤儿。
                        collection_errors.append(f"{model._meta.label}.{field.name}")
                        logger.warning(
                            "扫描 Model 文件字段失败: model=%s field=%s",
                            model._meta.label,
                            field.name,
                            exc_info=True,
                        )
                        continue
            except Exception:
                # 跳过 managed=False 等异常 Model，但记为引用集不完整
                collection_errors.append(model._meta.label)
                logger.warning("遍历 Model 字段失败: model=%s", model._meta.label, exc_info=True)
                continue

        return db_files, collection_errors
