"""AI 建项草稿 app config。"""

from __future__ import annotations

from django.apps import AppConfig


class IntakeConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.intake"
    verbose_name = "建项草稿"
