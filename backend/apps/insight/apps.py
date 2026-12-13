"""apps.insight Django 应用配置。"""

from __future__ import annotations

from django.apps import AppConfig


class InsightConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.insight"
    verbose_name = "办案洞察与事件流"
