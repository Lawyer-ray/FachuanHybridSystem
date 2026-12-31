"""IntakeDraft / IntakeDraftCommand —— AI 建项/建案的可持久化草稿与指令日志。

## 为什么单独建表

现有的合同导入 / 多当事人文书导入都只在内存里返回草稿、不落库；AI + BOT 场景下
材料包一关、浏览器刷新或 BOT 异步跑完，草稿就没了，也无法「先抽再追问补材料，
最后一次性确认」。这里把草稿持久化，但不写任何业务表（Client / Contract / Case）：
提交动作属于后续的 commit 服务，本 app 本阶段只提供数据模型。

与既有 ``PaymentIntake`` / ``InvoiceIntake`` 同构：``source_key`` 唯一约束做幂等，
状态机 + CheckConstraint 守提交不变量，JSON 列存开放集字段与字段级 provenance。

## 隐私

``draft`` / ``provenance`` / ``instruction_text`` 可能含当事人信息：本模块不在日志、
``__str__`` 或 admin 列表里输出它们的任何内容，只输出 id / status / source_key。
"""

from __future__ import annotations

from typing import Any, ClassVar

from django.db import models


class IntakeDraft(models.Model):
    """一次「材料 → 建项/建案」的可持久化草稿。

    ``draft`` 是开放集 JSON，本阶段不校验结构；典型形状::

        {
          "project": {"name": "甲某委托乙公司合同纠纷案", "case_type": "civil",
                       "fee_mode": "FIXED", "fixed_amount": "23000",
                       "representation_stages": ["first_instance"]},
          "case": {"name": "", "cause_of_action": "", "current_stage": "first_instance"},
          "parties": [
            {"temp_id": "p1", "name": "甲某", "role": "PRINCIPAL",
             "is_our_client": True, "client_type": "natural",
             "address": "某市某路", "client_id": None}
          ],
          "materials": [{"name": "委托代理合同.pdf", "role": "contract"}],
          "reminders": [], "todos": [], "missing_materials": [], "questions": []
        }

    ``provenance`` 记录字段级来源（文件 + 页 + 原文 + 置信度 + 确认态）::

        {
          "project.name": {
            "file": "委托代理合同.pdf", "page": 1, "quote": "甲方：甲某",
            "confidence": 0.93, "state": "auto", "source": "llm"
          }
        }

    ``state`` 取值：``auto`` / ``confirmed`` / ``edited`` / ``rejected``；
    ``source`` 取值：``llm`` / ``ocr`` / ``regex`` / ``manual``。
    """

    class Status(models.TextChoices):
        """草稿状态机。"""

        DRAFT = "draft", "草稿"
        ANALYZING = "analyzing", "分析中"
        READY = "ready", "待确认"
        COMMITTED = "committed", "已建项"
        DISCARDED = "discarded", "已丢弃"
        FAILED = "failed", "失败"

    id: int
    # 幂等键：同一来源（材料包 / 消息 / 上传文件哈希 / BOT 轮次）只产生一条草稿。
    # 生成规则属于调用方，例：msg:<inbox_message_id>:sha:<sha256前16> /
    # upload:<sha256> / bot:<session_id>:<turn_id>。
    source_key = models.CharField(max_length=160, unique=True, verbose_name="幂等键")
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
        verbose_name="状态",
    )

    # 归属 / 来源：全部可空 + SET_NULL，删律师/删会话不得级联抹掉草稿留痕。
    created_by = models.ForeignKey(
        "organization.Lawyer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="intake_drafts_created",
        verbose_name="创建人",
    )
    law_firm = models.ForeignKey(
        "organization.LawFirm",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="intake_drafts",
        verbose_name="所属律所",
    )
    agent_session = models.ForeignKey(
        "agent.AgentSession",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="intake_drafts",
        verbose_name="来源 Agent 会话",
    )
    inbox_message = models.ForeignKey(
        "message_hub.InboxMessage",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="intake_drafts",
        verbose_name="来源收件箱消息",
    )

    # 律师一句话指令原文（如「律师费写 23000 元；仅包含一审阶段的答辩与反诉」）
    instruction_text = models.TextField(blank=True, default="", verbose_name="律师指令原文")
    draft = models.JSONField(default=dict, blank=True, verbose_name="草稿内容")
    provenance = models.JSONField(default=dict, blank=True, verbose_name="字段级来源")
    warnings = models.JSONField(default=list, blank=True, verbose_name="提示与告警")
    needs_review = models.JSONField(default=list, blank=True, verbose_name="待复核字段")
    model = models.CharField(max_length=120, blank=True, default="", verbose_name="抽取模型")
    analyzed_at = models.DateTimeField(null=True, blank=True, verbose_name="分析完成时间")

    # 提交回填：提交时在同一事务里写入，供幂等返回与事后追溯
    committed_at = models.DateTimeField(null=True, blank=True, verbose_name="提交时间")
    committed_by = models.ForeignKey(
        "organization.Lawyer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="intake_drafts_committed",
        verbose_name="提交人",
    )
    contract = models.ForeignKey(
        "contracts.Contract",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="source_intake_drafts",
        verbose_name="生成的项目合同",
    )
    case = models.ForeignKey(
        "cases.Case",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="source_intake_drafts",
        verbose_name="生成的案件",
    )
    commit_result = models.JSONField(default=dict, blank=True, verbose_name="提交结果")

    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "建项草稿"
        verbose_name_plural = "建项草稿"
        ordering: ClassVar = ["-created_at"]
        indexes: ClassVar = [
            # 按状态 + 创建时间倒序取待办草稿
            models.Index(fields=["status", "-created_at"]),
            models.Index(fields=["inbox_message"]),
        ]
        constraints: ClassVar = [
            # 已提交必须有 contract 或 case 目标之一
            models.CheckConstraint(
                condition=(~models.Q(status="committed"))
                | models.Q(contract__isnull=False)
                | models.Q(case__isnull=False),
                name="chk_intake_draft_committed_has_target",
            ),
        ]

    def __str__(self) -> str:
        # 只输出标识与状态：draft / provenance / instruction_text 可能含当事人隐私
        return f"IntakeDraft#{self.pk} [{self.status}] {self.source_key}"


class IntakeDraftCommand(models.Model):
    """指令/对话日志：BOT/律师对草稿下的每一次指令（只增不改，追加只读）。

    ``actor_kind`` 取值：``lawyer`` / ``bot`` / ``system``。
    ``kind`` 取值：``analyze`` / ``patch`` / ``answer`` / ``skip`` / ``confirm`` /
    ``reject`` / ``commit`` / ``undo`` / ``merge``。
    """

    id: int
    draft = models.ForeignKey(
        IntakeDraft,
        on_delete=models.CASCADE,
        related_name="commands",
        verbose_name="所属草稿",
    )
    seq = models.PositiveIntegerField(verbose_name="序号")
    at = models.DateTimeField(auto_now_add=True, verbose_name="指令时间")
    actor = models.ForeignKey(
        "organization.Lawyer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="intake_draft_commands",
        verbose_name="操作律师",
    )
    actor_kind = models.CharField(max_length=16, default="lawyer", verbose_name="操作者类型")
    session = models.ForeignKey(
        "agent.AgentSession",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="intake_draft_commands",
        verbose_name="来源 Agent 会话",
    )
    kind = models.CharField(max_length=32, verbose_name="指令类型")
    payload = models.JSONField(default=dict, blank=True, verbose_name="指令参数")
    result = models.JSONField(default=dict, blank=True, verbose_name="执行结果")
    request_id = models.CharField(max_length=64, blank=True, default="", db_index=True, verbose_name="请求幂等键")

    class Meta:
        verbose_name = "建项草稿指令"
        verbose_name_plural = "建项草稿指令"
        ordering: ClassVar = ["draft", "seq"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["draft", "seq"], name="uniq_intake_cmd_draft_seq"),
            # 同一草稿内非空 request_id 唯一；空串表示调用方未提供幂等键，可多条
            models.UniqueConstraint(
                fields=["draft", "request_id"],
                condition=~models.Q(request_id=""),
                name="uniq_intake_cmd_request_id",
            ),
        ]

    def __str__(self) -> str:
        return f"IntakeDraftCommand#{self.pk} draft={self.draft_id} seq={self.seq} kind={self.kind}"
