"""
系统配置模型

用于存储系统级别的配置项,支持在 Django Admin 中进行管理.
"""

# mypy: ignore-errors

from typing import ClassVar

from django.db import models


class SystemConfig(models.Model):
    """系统配置模型

    用于存储系统级别的配置项,支持在 Django Admin 中进行管理.
    配置项按分类组织,支持加密存储敏感信息.
    """

    id: int

    class Category(models.TextChoices):
        """配置分类"""

        FEISHU = "feishu", "飞书配置"
        DINGTALK = "dingtalk", "钉钉配置"
        WECHAT_WORK = "wechat_work", "企业微信配置"
        TELEGRAM = "telegram", "Telegram 配置"
        COURT_SMS = "court_sms", "法院短信配置"
        AI = "ai", "AI 服务配置"
        LLM = "llm", "LLM 大模型配置"
        ENTERPRISE_DATA = "enterprise_data", "企业数据配置"
        SCRAPER = "scraper", "爬虫配置"
        OCR = "ocr", "OCR 服务配置"
        DOCUMENT_PARSING = "document_parsing", "文档解析配置"
        EMAIL = "email", "邮件配置"
        CLOUD_STORAGE = "cloud_storage", "云存储配置"
        # OnlyOffice：0036 加过、0038（删 docspace 时整份重写 choices）误删过一次，
        # 导致 3 条 ONLYOFFICE_* 活配置在 admin 列表页隐形、编辑页分类下拉里也没有当前值。
        # 0042 恢复；改动 choices 时请勿整份复制旧列表。
        ONLYOFFICE = "onlyoffice", "OnlyOffice 编辑器配置"
        GENERAL = "general", "通用配置"
        WECHAT_LOCAL = "wechat_local", "微信（本机）配置"
        # 社交登录配置已独立为 SocialAuthProvider 表（apps/social_auth），
        # 不再作为本模型的分类

    key = models.CharField(
        max_length=100, unique=True, verbose_name="配置键", help_text="配置项的唯一标识符,如 FEISHU_APP_ID"
    )
    value = models.TextField(blank=True, default="", verbose_name="配置值", help_text="配置项的值")
    category = models.CharField(
        max_length=50,
        choices=Category.choices,
        default=Category.GENERAL,
        verbose_name="分类",
        help_text="配置项所属分类",
    )
    description = models.CharField(
        max_length=255, blank=True, default="", verbose_name="描述", help_text="配置项的说明"
    )
    is_secret = models.BooleanField(
        default=False,
        verbose_name="敏感信息",
        help_text="是否为敏感信息(如密钥、密码等)",
    )
    is_active = models.BooleanField(default=True, verbose_name="启用", help_text="是否启用此配置项")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "系统配置"
        verbose_name_plural = "系统配置"
        ordering: ClassVar = ["category", "key"]
        indexes: ClassVar = [
            models.Index(fields=["category"], name="core_system_categor_aa7ba2_idx"),
            # key 为 unique 字段自带唯一索引，勿重复声明
        ]

    def __str__(self) -> str:
        return f"{self.get_category_display()} - {self.key}"
