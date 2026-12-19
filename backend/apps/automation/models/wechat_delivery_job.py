"""微信（本机）投递任务模型"""

from __future__ import annotations

from typing import ClassVar

from django.db import models
from django.db.models import Q


class WeChatDeliveryJob(models.Model):
    """法院短信 → 客户个人微信（本机投递）任务

    一行 = 一次「把文字/文件发到某个微信会话」的投递。
    Provider（apps/automation/services/chat/wechat_local_provider.py）只落这一行，
    GUI 操作由 worker（apps/automation/workers/wechat_tasks.py）调本机 helper 完成，
    三道 OCR 闸门结果回写本表的 g1_pass / g2_pass / g3_pass。

    状态机语义（`PENDING → RUNNING → 终态`，认领靠条件原子更新，见 worker）：

    - ``SENT`` / ``SKIPPED`` / ``FAILED``：结果确定。``FAILED`` 表示「确定没发出去」，
      允许人工重投；``SKIPPED`` 表示按策略跳过（总开关关闭 / 演练 / 需切会话被禁）。
    - ``UNCERTAIN``：**已经越过发送点但拿不到确认**——helper 超时被 SIGKILL、退出码 5
      （已回车但没 OCR 到回执）、认领之后 worker 入口级异常。它**绝不能被自动重投**：
      重投就是把同一份文书再发给客户一次。只能由人工先在微信里核对，确认没发出去后
      再决定重投（重投走 provider 新建 job，不复活本行）。

    人工重投的**唯一**方式（worker 只认领 ``PENDING``，见 `wechat_tasks._claim_job`）：

    - ``FAILED`` / ``SKIPPED`` 想重投，必须先把 ``status`` 改回 ``PENDING``（并接受
      ``attempts`` 继续累加），否则把同一个 job id 丢回队列会被直接跳过；
    - ``UNCERTAIN`` 重投前**必须**先在微信里人工核对是否已发出；
    - **``RUNNING`` 僵尸行**：worker 在投递窗口内被强杀（进程被杀 / 机器重启）时
      `_mark_entry_failure` 根本不会执行，该行就**永远停在 RUNNING**（并占住
      ``idempotency_key``）。收口入口是 ``manage.py sweep_stale_wechat_delivery_jobs``：
      超过预算仍停在 ``RUNNING`` 的行置 ``UNCERTAIN``，由人工核对微信后再决定是否重投。
    """

    id: int

    class Status(models.TextChoices):
        PENDING = "pending", "待投递"
        RUNNING = "running", "投递中"
        SENT = "sent", "已送达"
        FAILED = "failed", "失败"
        SKIPPED = "skipped", "已跳过"
        #: 可能已发送：终态，且不允许任何自动重投（见类 docstring）
        UNCERTAIN = "uncertain", "结果不明，需人工确认"

    chat_name = models.CharField(max_length=200, verbose_name="微信会话名")
    text = models.TextField(blank=True, default="", verbose_name="随附文字")
    file_path = models.CharField(max_length=1000, blank=True, default="", verbose_name="文件绝对路径")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True, default="")
    exit_code = models.SmallIntegerField(null=True, blank=True, verbose_name="helper 退出码")
    g1_pass = models.BooleanField(default=False, verbose_name="会话标题校验通过")
    g2_pass = models.BooleanField(default=False, verbose_name="输入区校验通过")
    g3_pass = models.BooleanField(default=False, verbose_name="消息区回执校验通过")
    stdout_tail = models.TextField(blank=True, default="")
    idempotency_key = models.CharField(max_length=120, blank=True, default="", db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = "automation"
        verbose_name = "微信本机投递任务"
        verbose_name_plural = "微信本机投递任务"
        ordering: ClassVar = ["-id"]
        constraints = [
            # 同一幂等键只允许一条「在队列中」（PENDING/RUNNING）的行，空键不参与判重。
            # 判据必须落在数据库上：provider 的「先查后建」在两个请求并发时两边都会
            # 查空，各插一行 → 同一份文书发给客户两次（发出不可撤销）。终态行
            # （SENT/FAILED/SKIPPED）离开条件索引，人工重投不受影响。
            models.UniqueConstraint(
                fields=["idempotency_key"],
                condition=Q(idempotency_key__gt="") & Q(status__in=["pending", "running"]),
                name="wechat_job_active_idem_uniq",
            ),
        ]

    def __str__(self) -> str:
        return f"微信投递 #{self.id} - {self.chat_name} - {self.get_status_display()}"
