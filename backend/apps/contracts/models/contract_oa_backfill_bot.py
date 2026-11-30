"""合同 OA 案号回填机器人模型。

## 为什么需要这张表

主项目（合同）必须填 `law_firm_oa_case_number` 才能开票 / 出所函 / 申请归档。
历史流程是"OA 立案 → 等审核通过 → 人工把案号复制回法穿"，人一忙就积压。

机器人解决的就是这一段的等待：按**创建人自己的 OA 凭证**定时去律所 OA 扫一遍，
唯一命中且合同当前案号为空时直接回填（案号 + 详情链接 + 律所ID）。

## 设计约束（与需求 1:1 对应）

- **账号归属**：`owner` 即"谁创建的机器人"，执行时一律用 `owner` 的 OA 凭证
  （与 `ContractOASyncService._resolve_oa_credential(lawyer_id=...)` 同口径）。
  OA 可见性按凭证账号过滤，所以换人 = 换可见范围，不共用凭证。
- **时间起点**：`watch_since` 是**合同侧**闸门（只回填该时间之后创建的合同）。
  OA 列表页没有日期筛选能力，时间窗只能落在合同侧。
- **只填空**：机器人永不覆盖已有案号（见 `_oa_field_mixin` 的 fill-only-empty 守卫）。
- **一个律师一个机器人**：`owner` 唯一——同一账号跑两个机器人只会互相抢 OA 会话。
"""

from __future__ import annotations

from typing import ClassVar

from django.db import models

#: 触发器类型：定时 / 仅手动
TRIGGER_SCHEDULE = "schedule"
TRIGGER_MANUAL = "manual"


class ContractOaBackfillBot(models.Model):
    """合同 OA 案号回填机器人（项目列表页创建，按创建人 OA 凭证定时扫描）。"""

    id: int

    owner: models.ForeignKey = models.ForeignKey(
        "organization.Lawyer",
        on_delete=models.CASCADE,
        related_name="contract_oa_backfill_bots",
        verbose_name="创建人（决定使用谁的 OA 凭证）",
    )
    is_enabled: models.BooleanField = models.BooleanField(default=True, verbose_name="是否启用")
    watch_since: models.DateTimeField = models.DateTimeField(
        verbose_name="时间起点（只回填该时间之后创建的合同）",
    )
    interval_minutes: models.PositiveIntegerField = models.PositiveIntegerField(
        default=1440,
        verbose_name="运行间隔（分钟）",
    )
    schedule_name: models.CharField = models.CharField(
        max_length=64,
        blank=True,
        default="",
        verbose_name="Django-Q 调度名称",
    )
    last_run_at: models.DateTimeField = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="上次运行开始时间",
    )
    last_finished_at: models.DateTimeField = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="上次运行结束时间",
    )
    last_summary: models.JSONField = models.JSONField(
        default=dict,
        blank=True,
        verbose_name="上次运行结果摘要",
    )
    consecutive_failures: models.PositiveIntegerField = models.PositiveIntegerField(
        default=0,
        verbose_name="连续失败次数",
    )
    disabled_reason: models.CharField = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name="自动停用原因",
    )
    last_session: models.ForeignKey = models.ForeignKey(
        "contracts.ContractOASyncSession",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="上次同步会话",
    )
    created_at: models.DateTimeField = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at: models.DateTimeField = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "合同OA案号回填机器人"
        verbose_name_plural = "合同OA案号回填机器人"
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["owner"], name="uniq_contract_oa_backfill_bot_owner"),
        ]
        indexes: ClassVar = [
            models.Index(fields=["is_enabled", "-created_at"]),
        ]

    def __str__(self) -> str:
        return f"OA案号回填机器人 #{self.id} - owner={self.owner_id}"
