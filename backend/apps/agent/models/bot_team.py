"""Bot 协作编组（前店后厂产线模板）模型。

将多个 ``AgentBot`` 编排为可一键复用的「生产车间 + 评审车间 + 综合定稿」产线：
- ``producer_bot_ids``：生产环节并行参与的 1~5 个 Bot（按栏顺序）；
- ``enable_cross_critique``：是否在生产后开启受控 1 轮交叉质证；
- ``reviewer_bot_ids``：评审环节的质检 Bot 清单（对应评审模型与 Rubric）；
- ``synthesizer_bot_id``：综合定稿官 Bot（对应综合结论与威科引证核验）。
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class AgentBotTeam(models.Model):
    """一个可复用的前店后厂 Bot 编组。"""

    team_id = models.UUIDField(
        default=uuid.uuid4,
        primary_key=True,
        editable=False,
        verbose_name="编组标识",
    )
    name = models.CharField(max_length=80, verbose_name="编组名称")
    description = models.CharField(max_length=400, blank=True, default="", verbose_name="适用场景说明")
    #: 生产车间 Bot UUID 列表（顺序 = 栏的左右顺序）
    producer_bot_ids = models.JSONField(default=list, blank=True, verbose_name="生产车间 Bot 列表")
    #: 是否建议开启受控 1 轮交叉质证（同窗结构化互评）
    enable_cross_critique = models.BooleanField(default=True, verbose_name="开启交叉质证")
    #: 评审车间 Bot UUID 列表（为空则回落系统评审模型）
    reviewer_bot_ids = models.JSONField(default=list, blank=True, verbose_name="评审车间 Bot 列表")
    #: 综合定稿 Bot UUID（空串 = 使用默认综合执行器）
    synthesizer_bot_id = models.CharField(max_length=64, blank=True, default="", verbose_name="综合定稿 Bot")
    #: 指定评审 Rubric（空串 = 取评审 Bot 默认 Rubric 或系统默认）
    rubric_id = models.CharField(max_length=64, blank=True, default="", verbose_name="评审标准 Rubric")
    is_builtin = models.BooleanField(default=False, verbose_name="内置预设")
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="agent_bot_teams",
        verbose_name="所属用户",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        db_table = "agent_bot_team"
        verbose_name = "Bot 协作编组"
        verbose_name_plural = "Bot 协作编组"
        ordering = ["-is_builtin", "-updated_at"]

    def __str__(self) -> str:
        return self.name
