"""劳动仲裁文书来源（各地市/区列表页）模型。"""

from __future__ import annotations

import logging
from typing import ClassVar

from django.db import models, transaction

logger = logging.getLogger(__name__)


class District(models.TextChoices):
    """佛山各区县。"""

    SHI_ZHI = "shizhi", "佛山市直"
    SHUN_DE = "shunde", "顺德区"
    CHAN_CHENG = "chancheng", "禅城区"
    NAN_HAI = "nanhai", "南海区"
    SAN_SHUI = "sanshui", "三水区"
    GAO_MING = "gaoming", "高明区"


class ParseBackend(models.TextChoices):
    """文档解析后端。"""

    LOCAL = "local", "本地 OCR (PyMuPDF)"
    MINERU = "mineru", "MinerU (云端)"
    TEXTIN = "textin", "TextIn (云端)"
    AUTO = "auto", "自动"


class CrawlStatus(models.TextChoices):
    """来源爬取状态。"""

    IDLE = "idle", "未爬取"
    RUNNING = "running", "爬取中"
    SUCCESS = "success", "成功"
    FAILED = "failed", "失败"


class ArbitrationDocumentSource(models.Model):
    """仲裁文书来源：佛山市人社局各区的仲裁裁决书公开列表页。"""

    id: int
    name = models.CharField("名称", max_length=128)
    district = models.CharField("区县", max_length=32, choices=District.choices, default=District.SHI_ZHI)
    list_url = models.URLField("列表页 URL", max_length=512, unique=True)
    category_id = models.PositiveIntegerField(
        "栏目 ID",
        null=True,
        blank=True,
        help_text="列表接口 postmeta/i/{category_id}.json 的栏目 ID，用于 HTTP 快速抓取",
    )
    enabled = models.BooleanField("启用", default=True)
    parse_backend = models.CharField(
        "解析后端", max_length=16, choices=ParseBackend.choices, default=ParseBackend.LOCAL
    )
    last_crawl_at = models.DateTimeField("上次爬取时间", null=True, blank=True)
    last_crawl_status = models.CharField(
        "上次爬取状态",
        max_length=16,
        choices=CrawlStatus.choices,
        default=CrawlStatus.IDLE,
    )
    last_crawl_summary = models.JSONField("上次爬取摘要", null=True, blank=True, default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "labor_arbitration"
        verbose_name = "仲裁文书来源"
        verbose_name_plural = "仲裁文书来源"
        ordering: ClassVar = ["district", "id"]

    def __str__(self) -> str:
        return f"{self.name} ({self.get_district_display()})"

    def trigger_update(self, limit: int | None = None) -> str | None:
        """提交增量爬取任务到后台队列，返回任务 ID。

        若该来源已在爬取/排队中（last_crawl_status == RUNNING）则返回 None，防止
        重复提交导致同一 detail_url 并发插入冲突。
        """
        from apps.core.tasking import submit_task
        from apps.core.tasking.submission import long_cluster_name

        with transaction.atomic():
            # 先条件占用 RUNNING 再入队：并发触发仅一次入队；入队失败回滚状态；
            # 入队后不再回写，worker 的终态不会被 stale save 覆盖回 running。
            updated = (
                ArbitrationDocumentSource.objects.filter(pk=self.pk)
                .exclude(last_crawl_status=CrawlStatus.RUNNING)
                .update(last_crawl_status=CrawlStatus.RUNNING)
            )
            if not updated:
                logger.info("[劳动仲裁] 来源 %s 已在爬取中，跳过重复提交", self.pk)
                return None
            task_id = submit_task(
                "apps.labor_arbitration.tasks.crawl_source",
                self.id,
                limit,
                task_name=f"labor_crawl_{self.id}",
                timeout=1800,
                cluster=long_cluster_name(),
            )
        self.last_crawl_status = CrawlStatus.RUNNING
        return task_id
