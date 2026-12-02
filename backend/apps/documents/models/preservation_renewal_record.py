"""续封申请书留痕记录。

``/extract`` 与 ``/render`` 都是无状态的：请求进来 → 返回 JSON / docx，进程里不留任何东西。
但要回答「上周给示例申请人出的那份续封书，当时识别成了哪几笔账户、到期日是怎么算的」，
就必须有一条落库的痕迹——所以每次调用各落一行，失败也落。

``draft_json`` 存的是那一刻的完整 ``RenewalDraft``（含 ``derivation`` / ``missing`` /
``warnings``），它是「这份文书为什么长这样」的唯一证据链：``output_file`` 里的 docx
只有结果，没有推导过程。
"""

from __future__ import annotations

from typing import ClassVar

from django.conf import settings
from django.db import models

from apps.core.filesystem.upload_paths import DatedUUIDPath, MediaEntity


class PreservationRenewalRecord(models.Model):
    """一次续封申请书调用的留痕（识别 / 生成 / 失败各一种状态）。"""

    class Status(models.TextChoices):
        #: extract 落这条：要素已识别，但还没有产物文件
        DRAFT = "draft", "已识别"
        #: render 成功：draft_json 是用户最终确认的版本，output_file 是产出的 docx
        SUCCESS = "success", "已生成"
        FAILED = "failed", "失败"

    #: 原文件名列表。多份文书合并识别，所以是列表而不是单值
    original_names = models.JSONField("原文件名", default=list)
    #: [{"name","size","mime"}]。只记摘要不存原文：上传件是一次性的输入，
    #: 真要回看内容，律师手里本来就有原文件；存原文反而让 media 目录无限膨胀
    source_files = models.JSONField("上传文件摘要", default=list)
    #: 当时送去渲染 / 识别出来的完整 draft（含 missing / warnings / derivation）
    draft_json = models.JSONField("识别结果", default=dict)
    status = models.CharField("状态", max_length=16, choices=Status.choices, default=Status.DRAFT)
    error_message = models.TextField("错误信息", blank=True, default="")
    output_file = models.FileField(
        "产物文件",
        upload_to=DatedUUIDPath(MediaEntity.PRESERVATION_RENEWAL_OUTPUT),
        blank=True,
        default="",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="preservation_renewal_records",
        verbose_name="发起人",
    )
    #: 这份申请书属于哪个案件。识别时带 ``case_id`` 才有值——有了它才能从案件档案取
    #: 法院联系人写进正文，历史列表也能按案件归属。案件被删时置空（留痕本身不能跟着没）。
    case = models.ForeignKey(
        "cases.Case",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="renewal_records",
        verbose_name="关联案件",
    )
    #: 自动续封扫描「已为这条记录处理过的到期日」。有值即不再重复生成——
    #: 扫描每天跑一次，没有这个标记同一份文书会被生成几十次。
    #: 识别时算好的「窗口内最早到期日」，扫描任务直接按它做 range 查询（走索引）。
    #: 不存这个字段就只能把留痕拉进内存解析 JSON，留痕一多就会漏。
    next_due_date = models.DateField("最近到期日", null=True, blank=True, db_index=True)
    auto_due_date = models.DateField("自动续封基准到期日", null=True, blank=True, db_index=True)
    #: 自动生成连续失败次数。到上限就放弃并通知人工——否则一条坏数据会每天失败一次，永远重试。
    auto_failures = models.PositiveSmallIntegerField("自动生成连续失败次数", default=0)
    #: 只有**自动生成出来**的记录才有值（人工生成留空），用于在历史里区分来源。
    auto_generated_at = models.DateTimeField("自动生成时间", null=True, blank=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        app_label = "documents"
        ordering: ClassVar = ["-created_at"]
        verbose_name = "续封申请书留痕"
        verbose_name_plural = "续封申请书留痕"
        indexes: ClassVar = [
            models.Index(fields=["created_at"]),
            models.Index(fields=["status"]),
            models.Index(fields=["created_by"]),
        ]

    def __str__(self) -> str:
        return f"#{self.id} {', '.join(self.original_names or [])} ({self.get_status_display()})"


class PreservationRenewalScanRun(models.Model):
    """自动续封扫描的运行台账（一天一行）。

    存在的唯一目的：**发现机器人自己挂了**。定时任务不跑时没有任何东西会报错，
    律师只会发现"该来的续封申请书没来"——那时已经离到期很近了。看门狗读这张表，
    超过 30 小时没成功就发告警。
    """

    started_at = models.DateTimeField("开始时间", auto_now_add=True, db_index=True)
    finished_at = models.DateTimeField("结束时间", null=True, blank=True)
    generated = models.PositiveSmallIntegerField("生成份数", default=0)
    skipped = models.PositiveSmallIntegerField("跳过条数", default=0)
    failed = models.PositiveSmallIntegerField("失败条数", default=0)
    error_message = models.TextField("异常信息", blank=True, default="")

    class Meta:
        ordering = ["-started_at"]
        verbose_name = "续封扫描运行记录"
        verbose_name_plural = "续封扫描运行记录"

    def __str__(self) -> str:
        return f"{self.started_at:%Y-%m-%d %H:%M} 生成{self.generated}/失败{self.failed}"
