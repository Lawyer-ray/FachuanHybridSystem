"""受控 1 轮交叉质证（Cross-Critique）快照模型。

位于多栏独立盲答（生产）之后、独立 Rubric 评审之前：
各栏匿名查看其余栏的首轮结论，按固定三段结构（共识认可 / 异议质证 / 本方修正）
完成一次结构化互评，既实现同窗多 Agent 讨论，又严格限 1 轮防止无限群聊顺从与成本失控。
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from .session import AgentSession


class AgentCrossCritique(models.Model):
    """某轮多答的一次结构化交叉质证快照（可回放）。"""

    critique_id = models.CharField(max_length=64, unique=True, verbose_name="质证标识")
    session = models.ForeignKey(
        AgentSession,
        on_delete=models.CASCADE,
        related_name="cross_critiques",
        verbose_name="所属会话",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="发起人",
    )
    turn = models.IntegerField(verbose_name="轮次号")
    #: 参与质证的栏标识列表（与本轮多答同序）
    lanes = models.JSONField(default=list, blank=True, verbose_name="参与栏")
    #: 各栏质证条目列表：``[{lane, label, model, consensus, objections, revision, raw_text, error}]``
    entries = models.JSONField(default=list, blank=True, verbose_name="质证条目")
    summary = models.TextField(blank=True, default="", verbose_name="质证摘要")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")

    class Meta:
        db_table = "agent_cross_critique"
        verbose_name = "多答交叉质证"
        verbose_name_plural = "多答交叉质证"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["session", "turn", "-created_at"], name="agent_critique_sess_turn_idx"),
        ]

    def __str__(self) -> str:
        return f"CrossCritique(session={self.session_id}, turn={self.turn})"
