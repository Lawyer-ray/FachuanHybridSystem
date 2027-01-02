"""Agent 会话消息模型（审计与回放的权威）。"""

from __future__ import annotations

from django.db import models
from django.db.models import Q

from .session import AgentSession


class AgentMessage(models.Model):
    """会话中的一条消息。"""

    class Role(models.TextChoices):
        USER = "user", "用户"
        ASSISTANT = "assistant", "助手"
        TOOL = "tool", "工具"

    session = models.ForeignKey(
        AgentSession,
        on_delete=models.CASCADE,
        related_name="messages",
        verbose_name="所属会话",
    )
    role = models.CharField(max_length=16, choices=Role.choices, verbose_name="角色")
    #: 这条消息是哪个 agent 说的。
    #:
    #: 为什么消息级需要它（会话级已经有 ``AgentSession.agent_kind``）：
    #: 「同一问题同时问 pi 和 dsh」模式下，同一轮的助手回答有**两条**，都挂在
    #: 同一个 ``session`` 外键下。只有会话标识就分不出哪条是谁说的——历史回放
    #: 时两栏会混成一段，律师看到的是「AI 自相矛盾」而不是「两个模型的不同意见」。
    #: 工具结果（``role=tool``）同理：哪些证据属于哪一栏必须能还原。
    #:
    #: 空串表示**旧数据 / 未标注**（不是错误）：引入本字段之前的消息没有 agent
    #: 概念，回填时猜成 ``pi`` 会把「其实来自别的后端」的旧记录坐实成错的。
    #: 前端渲染时把空串当 ``pi`` 处理——引入双答之前本系统只有 pi 在跑。
    #: 本轮轮次号（会话内 1 起递增，与 ``AgentRun.turn_no`` / ``run_id`` 同源）。
    #: 前端转录分组、成本按轮聚合、评审定位都靠它；0 = 引入本字段前的旧数据。
    turn_no = models.IntegerField(default=0, db_index=True, verbose_name="轮次号")
    agent_kind = models.CharField(max_length=64, blank=True, default="", db_index=True, verbose_name="Agent 后端/栏位")
    content = models.TextField(blank=True, default="", verbose_name="内容")
    tool_name = models.CharField(max_length=200, blank=True, default="", verbose_name="工具名")
    tool_call_id = models.CharField(max_length=200, blank=True, default="", verbose_name="工具调用标识")
    #: 客户端幂等键（同一次发送的重试复用同一个值；目前只有用户消息会带）。
    #:
    #: 为什么需要它：**同一次发送的重试**（401 刷新后 ky 重发、反向代理重放、
    #: 两个标签页里的同一次操作）会把同一句提问送进来两次，服务端各建一轮、
    #: 各调一次后端——律师付两份钱，历史里还出现两个一模一样的提问。
    #:
    #: 它**不负责**「用户又发了一遍」（那是新意图，应该新开一轮）：前端在每次用户
    #: 操作时生成新键（``store/turn.ts`` → ``idempotency.ts``），双击那一层由
    #: ``sending`` / ``streaming`` 锁挡住。所以本字段的语义边界是「一次发送 = 一个键」。
    #:
    #: 另外：MySQL 不支持条件唯一索引（本仓默认 PG），迁移里的 ``AddConstraint``
    #: 会被静默跳过 —— 切库前必须先换实现方式，否则去重只剩「先查后写」。
    #:
    #: 判据交给**数据库**的那个部分唯一索引（见 ``Meta.constraints``）而不是服务层
    #: 「先查后写」：并发的两个请求都会查空。
    #:
    #: 空串 = 未带键（老客户端 / 后台任务），**不参与去重**——与引入本字段前的
    #: 行为逐字一致。
    idempotency_key = models.CharField(max_length=64, blank=True, default="", verbose_name="幂等键")
    metadata = models.JSONField(default=dict, blank=True, verbose_name="附加数据")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")

    class Meta:
        verbose_name = "Agent 消息"
        verbose_name_plural = "Agent 消息"
        ordering = ["created_at", "id"]
        indexes = [
            models.Index(fields=["session", "created_at"], name="agent_msg_session_idx"),
        ]
        constraints = [
            # 同一会话里同一个幂等键只允许一条（空串除外：老客户端与后台任务不带键，
            # 不能让它们互相判重）。条件必须写在数据库上，服务层的「先查后写」在
            # 两个 worker 同时收到重试时两边都会查空（见 ``services/chat/stream.py``
            # 的 ``record_user_message``）。
            models.UniqueConstraint(
                fields=["session", "role", "idempotency_key"],
                condition=Q(idempotency_key__gt=""),
                name="agent_msg_idempotency_uniq",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.role}: {self.content[:40]}"
