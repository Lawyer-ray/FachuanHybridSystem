"""机器人汇报（AutomationReport）—— 所有自动化机器人的统一「今日汇报」载体。

## 为什么要有这张表（而不是让每个机器人自己弹提示）

机器人是无人值守的：它跑完了没人看见，它挂了更没人看见。历史上每个自动化各写一套
通知（站内信 / 待办 / 小红点），于是首页永远拼不出「今天有哪几台机器干了什么」。

这张表把「汇报」抽成一个**与具体机器人无关**的形状：谁建的（owner）、哪台机器（kind）、
什么调门（level）、一句话结论（title）、几个数字（counts）、可点的条目（items）。
首页只认这个形状，**新增机器人不需要改首页**——机器人侧只要调一次
`AutomationReportService.upsert_daily(...)`。

## 为什么一天一条（owner, kind, report_date 唯一）

首页要回答的是「今天怎么样」，不是「跑了几次流水」。同一天多次运行（手动触发）
应更新同一条并累加 `run_count`，而不是刷出五条一样的汇报把首页占满。

## `kind` 与 `source_label` 为什么分开

`kind` 是**稳定标识**（前端可能要按它做特殊跳转、后端要按它统计），一旦发布不能改；
`source_label` 是展示名，可以随时改文案。混成一个字段，改名就等于换了一个机器人。
"""

from __future__ import annotations

from typing import ClassVar

from django.db import models


class AutomationReportLevel(models.TextChoices):
    """汇报调门。决定首页的排序与配色，机器人自己申报。"""

    INFO = "info", "正常"
    ATTENTION = "attention", "待处理"
    ERROR = "error", "失败"


class AutomationReport(models.Model):
    """一台机器人在某一天的一条汇报。"""

    id: int

    owner: models.ForeignKey = models.ForeignKey(
        "organization.Lawyer",
        on_delete=models.CASCADE,
        related_name="automation_reports",
        verbose_name="归属人（谁建的机器人，汇报给谁）",
    )
    kind: models.CharField = models.CharField(
        max_length=64,
        verbose_name="机器人标识（稳定，发布后不改）",
    )
    source_label: models.CharField = models.CharField(
        max_length=64,
        verbose_name="机器人显示名（可改，仅用于展示）",
    )
    level: models.CharField = models.CharField(
        max_length=16,
        choices=AutomationReportLevel.choices,
        default=AutomationReportLevel.INFO,
        verbose_name="调门",
    )
    report_date: models.DateField = models.DateField(
        verbose_name="归属日期（本地时区）",
    )
    title: models.CharField = models.CharField(
        max_length=255,
        verbose_name="一句话结论",
    )
    counts: models.JSONField = models.JSONField(
        default=dict,
        blank=True,
        verbose_name='计数（形如 {"filled": 3}，键由机器人自定）',
    )
    items: models.JSONField = models.JSONField(
        default=list,
        blank=True,
        verbose_name='可点条目（形如 [{"label": "...", "href": "..."}]）',
    )
    run_count: models.PositiveIntegerField = models.PositiveIntegerField(
        default=1,
        verbose_name="当天累计运行次数",
    )
    acknowledged_at: models.DateTimeField = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="已读时间（空 = 未读）",
    )
    created_at: models.DateTimeField = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at: models.DateTimeField = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "机器人汇报"
        verbose_name_plural = "机器人汇报"
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["owner", "kind", "report_date"],
                name="uniq_automation_report_owner_kind_date",
            ),
        ]
        indexes: ClassVar = [
            models.Index(fields=["owner", "-report_date"]),
            models.Index(fields=["owner", "acknowledged_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.source_label}@{self.report_date}: {self.title}"
