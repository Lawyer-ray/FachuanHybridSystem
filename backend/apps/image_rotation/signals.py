from __future__ import annotations

import logging
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from apps.core.filesystem.upload_paths import MediaEntity

from .models import ImageRotationJob, ImageRotationPage

logger = logging.getLogger("apps.image_rotation")


@receiver(post_delete, sender=ImageRotationPage)
def _cleanup_page_files(sender: type, instance: ImageRotationPage, **kwargs: object) -> None:  # pragma: no cover
    if instance.source_image:
        try:
            transaction.on_commit(lambda f=instance.source_image: f.delete(save=False))  # type: ignore[misc]  # mypy 对带默认参 lambda 的推断限制
        except Exception:
            logger.exception("清理 page source_image 失败: %s", instance.id)


@receiver(post_delete, sender=ImageRotationJob)
def _cleanup_job_files(sender: type, instance: ImageRotationJob, **kwargs: object) -> None:  # pragma: no cover
    job_id = instance.id
    media_root = Path(str(settings.MEDIA_ROOT))
    export_urls = (instance.export_zip_url, instance.export_pdf_url)

    def _do_cleanup() -> None:
        # 清理导出文件：只删本任务专属目录下的文件，旧 flat 导出不再按 URL 直接 unlink
        # （安全审计 152-be-image_rotation-2：存量/异常 URL 可逃出 MEDIA_ROOT 或删他人导出）
        job_dir = (media_root / MediaEntity.IMAGE_ROTATION / "jobs" / str(job_id)).resolve()
        export_root = job_dir / "exports"
        for url in export_urls:
            if not url:
                continue
            rel = url.removeprefix(str(settings.MEDIA_URL))
            candidate = (media_root / rel).resolve()
            if not candidate.is_relative_to(export_root):
                logger.warning("跳过非本任务目录的导出文件清理: %s", candidate.name)
                continue
            try:
                candidate.unlink(missing_ok=True)
            except Exception:
                logger.exception("清理导出文件失败: %s", candidate.name)

        # 兜底：删除整个 job 目录（含 source/ 与 exports/）
        import shutil

        shutil.rmtree(job_dir, ignore_errors=True)

    transaction.on_commit(_do_cleanup)
