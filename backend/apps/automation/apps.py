import os

from django.apps import AppConfig


def ocr_warmup_requested() -> bool:
    """启动期是否预热本地 OCR 引擎（``FACHUAN_OCR_WARMUP=1``，默认关）。

    默认关的理由：预热会同步加载 ONNX 模型（数秒 + 常驻内存），而 migrate、
    管理命令、测试进程大多一次识别都不做，硬加载只会拖慢启动。
    """
    return (os.environ.get("FACHUAN_OCR_WARMUP", "") or "").strip() == "1"


def _invalidate_ocr_provider_on_system_config_save(sender: object, instance: object, **kwargs: object) -> None:
    """OCR_PROVIDER 保存后递增跨进程配置代次，让常驻进程下一次识别即用新值。

    不依赖进程重启：``OCRService.provider`` 按代次缓存解析结果，代次变了就重读。
    放在 transaction.on_commit：提交前换代会让并发读把旧值写回缓存。
    """
    if str(getattr(instance, "key", "") or "").strip().upper() != "OCR_PROVIDER":
        return
    from django.db import transaction

    def _bump() -> None:
        from apps.automation.services.ocr.ocr_service import invalidate_ocr_provider_cache

        invalidate_ocr_provider_cache()

    transaction.on_commit(_bump)


class AutomationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.automation"
    verbose_name = "自动化工具"

    def ready(self) -> None:  # pragma: no cover
        """应用启动时的配置"""
        from django.contrib import admin

        from .admin.scraper.scraper_admin_site import customize_admin_index

        customize_admin_index(admin.site)

        from django.db.models.signals import post_save

        from apps.core.models.system_config import SystemConfig

        from . import signals

        post_save.connect(
            _invalidate_ocr_provider_on_system_config_save,
            sender=SystemConfig,
            dispatch_uid="ocr_provider_invalidate_on_system_config_save",
        )

        if ocr_warmup_requested():
            # 放 ready() 而不是首次识别：首次识别在请求线程里，预热代价会落到
            # 第一个用户身上。预热内部吞掉引擎缺失/加载异常，启动不会因它失败。
            from apps.automation.services.ocr.ocr_service import warmup_ocr_engine

            warmup_ocr_engine()
