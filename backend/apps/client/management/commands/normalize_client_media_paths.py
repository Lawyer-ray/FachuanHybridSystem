"""Django management command."""

from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import IntegrityError, transaction


class Command(BaseCommand):
    help: str = "将 apps.client 内涉及文件的绝对路径统一归一化为 MEDIA_ROOT 相对路径"

    def handle(self, *args: Any, **options: Any) -> None:
        from apps.client.models import ClientIdentityDoc, PropertyClueAttachment

        root = Path(settings.MEDIA_ROOT).resolve()
        updated = 0
        skipped = 0
        conflicts = 0

        def normalize(path_str: str) -> str | None:
            if not path_str:
                return None
            p = Path(path_str)
            if not p.is_absolute():
                return path_str.replace("\\", "/").lstrip("/") or None
            try:
                rel = p.resolve().relative_to(root)
            except ValueError:
                return None
            return str(rel).replace("\\", "/") or None

        updated, skipped, conflicts = self._normalize_model_paths(
            ClientIdentityDoc, normalize, updated, skipped, conflicts
        )
        updated, skipped, conflicts = self._normalize_model_paths(
            PropertyClueAttachment, normalize, updated, skipped, conflicts
        )
        self.stdout.write(
            self.style.SUCCESS(
                "完成：更新 %(u)d 条，跳过 %(s)d 条，冲突 %(c)d 条" % {"u": updated, "s": skipped, "c": conflicts}
            )
        )

    def _normalize_model_paths(
        self,
        model_class: Any,
        normalize_fn: Any,
        updated: int,
        skipped: int,
        conflicts: int,
    ) -> tuple[int, int, int]:
        """逐行归一化 file_path；撞唯一约束的行跳过并打印明细，不中断整条命令。"""
        for obj in model_class.objects.exclude(file_path="").iterator():
            new_path = normalize_fn(obj.file_path)
            if new_path is None:
                # 跳过原因分桶：待上传占位（空值）与路径落在 MEDIA_ROOT 之外要能区分开
                reason = "空值" if not obj.file_path else "落在 MEDIA_ROOT 之外"
                self.stdout.write(f"跳过：{model_class.__name__}#{obj.pk} {obj.file_path!r}（{reason}）")
                skipped += 1
                continue
            if new_path != obj.file_path:
                try:
                    # 单行一个保存点：撞约束只丢这一行，不连累整批（整段 atomic 会整批回滚）
                    with transaction.atomic():
                        model_class.objects.filter(id=obj.id).update(file_path=new_path)
                except IntegrityError:
                    detail = f"{model_class.__name__}#{obj.pk} {obj.file_path!r} -> {new_path!r}"
                    self.stdout.write(self.style.WARNING(f"冲突未更新：{detail}"))
                    conflicts += 1
                    continue
                updated += 1
        return (updated, skipped, conflicts)
