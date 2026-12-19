import os

from django.apps import AppConfig


def ocr_warmup_requested() -> bool:
    """启动期是否预热本地 OCR 引擎（``FACHUAN_OCR_WARMUP=1``，默认关）。

    默认关的理由：预热会同步加载 ONNX 模型（数秒 + 常驻内存），而 migrate、
    管理命令、测试进程大多一次识别都不做，硬加载只会拖慢启动。
    """
    return (os.environ.get("FACHUAN_OCR_WARMUP", "") or "").strip() == "1"


class AutomationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.automation"
    verbose_name = "自动化工具"

    def ready(self) -> None:  # pragma: no cover
        """应用启动时的配置"""
        from django.contrib import admin

        from .admin.scraper.scraper_admin_site import customize_admin_index

        customize_admin_index(admin.site)

        from . import signals

        if ocr_warmup_requested():
            # 放 ready() 而不是首次识别：首次识别在请求线程里，预热代价会落到
            # 第一个用户身上。预热内部吞掉引擎缺失/加载异常，启动不会因它失败。
            from apps.automation.services.ocr.ocr_service import warmup_ocr_engine

            warmup_ocr_engine()
