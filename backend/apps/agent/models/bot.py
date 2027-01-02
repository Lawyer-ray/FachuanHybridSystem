"""Bot 模型 —— 律师可命名的「Bot」= 存下来的 (agent + model + 范围 + 审批档位 + 技能)。

## 为什么需要它

``AgentSession`` 已经能记住「这个会话用哪个后端、哪个模型」，但那是**会话级**的
一次性选择：律师每次新开会话都要重新挑一遍后端 / 模型 / 审批档位，而「办建设工程
案件时固定用这一套」这种偏好没有地方能存。Bot 就是那份可命名的存档——建会话时
带上 ``bot_id``，服务端按它把 ``agent_kind`` / ``model`` 落到会话上。

## 与 ``AgentSession.bot_id`` 的关系

会话上记的是**普通 UUID 字段**，不是外键，理由与 ``AgentSession.case_id`` 相同：
Bot 被删不该让会话跟着失败，也不该让每一次读会话都被迫 join 一张配置表。删掉 Bot
之后旧会话上仍留着那个 id——那是「当时由哪个 Bot 服务」的历史事实，不是引用完整性。

## 为什么内置 Bot 也在这张表里

``is_builtin=True`` 是「全所默认、不可删」的那几条（由运维 / 管理侧写入）。它们与
律师自建行同表，是因为读路径只有一条（``services/bot_service.list_bots``）：分两张表
的话，每次「可见 Bot 清单」都要 union，而唯一约束（同范围不同名）也得各写一遍。
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class AgentBot(models.Model):
    """一条命名 Bot：agent 后端 + 模型 + 适用范围 + 审批档位 + 技能清单。"""

    class ScopeOrigin(models.TextChoices):
        """适用范围的类型（与 ``AgentSession`` 的业务入口同词汇，但少了 chat/task）。

        只有能被「范围」限定住的入口才收进来：对话页与任务式会话没有业务锚点，
        它们的 Bot 就是 ``global`` 那一档。
        """

        GLOBAL = "global", "全局"
        CONTRACT = "contract", "项目"
        CASE = "case", "案件"

    class ApprovalTier(models.TextChoices):
        """工具调用的审批档位（律师对这个 Bot 的放手程度）。"""

        ASK_ALL = "ask_all", "每次都问"
        ASK_RISKY = "ask_risky", "只问有风险的"
        OBSERVE_ONLY = "observe_only", "只观察不动手"

    class StageRole(models.TextChoices):
        """前店后厂岗位定位：生产车间 / 评审质控 / 综合定稿。"""

        PRODUCER = "producer", "生产车间"
        REVIEWER = "reviewer", "评审质控"
        SYNTHESIZER = "synthesizer", "综合定稿"

    bot_id = models.UUIDField(
        default=uuid.uuid4,
        primary_key=True,
        editable=False,
        verbose_name="Bot 标识",
    )
    #: 业务范围名透传属性（读出口由 ``services/bot_service.annotate_scope_titles``
    #: 批量注水，非库字段；类级默认让未注水的读取安全返回空串，与
    #: ``AgentSession.scope_name`` 同构）
    scope_title: str = ""
    name = models.CharField(max_length=60, verbose_name="名称")
    #: 前店后厂岗位：生产 / 评审 / 综合
    stage_role = models.CharField(
        max_length=16,
        choices=StageRole.choices,
        default=StageRole.PRODUCER,
        verbose_name="岗位定位",
    )
    #: 与 ``AgentSession.agent_kind`` 同词汇（``apps.agent.backends`` 注册表里的 kind）
    agent_kind = models.CharField(max_length=32, blank=True, default="pi", verbose_name="Agent 后端")
    #: 空串 = 用平台默认模型（与 ``SessionIn`` 不接受模型参数同口径：模型由服务端解析）
    model = models.CharField(max_length=100, blank=True, default="", verbose_name="模型")
    scope_origin = models.CharField(
        max_length=16,
        choices=ScopeOrigin.choices,
        default=ScopeOrigin.GLOBAL,
        verbose_name="适用范围",
    )
    #: ``contract_id`` 或 ``case_id``；``global`` 时为空。不加外键（见模块 docstring）
    scope_ref_id = models.BigIntegerField(null=True, blank=True, verbose_name="范围标识")
    approval_tier = models.CharField(
        max_length=16,
        choices=ApprovalTier.choices,
        default=ApprovalTier.ASK_RISKY,
        verbose_name="审批档位",
    )
    #: 知识域收窄（``cases`` / ``contracts`` / ``legal_research`` / ``web`` / ``documents``；空串 = 不限）
    knowledge_scope = models.CharField(max_length=32, blank=True, default="", verbose_name="知识域")
    #: 绑定的知识库 UUID 字符串列表（支持私有文档库与威科/法宝/企查查/天眼查等 MCP 数据源）
    knowledge_base_ids = models.JSONField(default=list, blank=True, verbose_name="绑定知识库")
    #: 评审型 Bot 的默认 Rubric 标识（空串 = 使用系统默认）
    default_rubric_id = models.CharField(max_length=64, blank=True, default="", verbose_name="默认评审标准")
    #: 技能名清单（``builtin:<name>`` / ``skill:<uuid>``，与 ``AgentSkillPreference.skill_key`` 同形）
    skills = models.JSONField(default=list, blank=True, verbose_name="技能清单")
    #: 固定附加到系统提示的指令（律师自己的口径要求）
    instructions = models.TextField(blank=True, default="", verbose_name="附加指令")
    #: 全所默认：不可删，且只允许改 agent_kind / model / approval_tier（见 ``services/bot_service``）
    is_builtin = models.BooleanField(default=False, verbose_name="内置")
    #: 空 = 所内共享（含内置），非空 = 该律师私有
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="agent_bots",
        verbose_name="所属用户",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "Agent Bot"
        verbose_name_plural = "Agent Bot"
        ordering = ["is_builtin", "created_at"]
        db_table = "agent_bot"
        indexes = [
            models.Index(fields=["scope_origin", "scope_ref_id"], name="agent_bot_scope_idx"),
        ]
        constraints = [
            # 同一范围下同名只允许一条。注意 Postgres 里 NULL 互不相等，所以 ``global``
            # （``scope_ref_id IS NULL``）这一档该约束实际不拦——重名由
            # ``services/bot_service._ensure_name_free`` 先查一次补上。
            models.UniqueConstraint(
                fields=["scope_origin", "scope_ref_id", "name"],
                name="uniq_agent_bot_scope_name",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name}（{self.get_scope_origin_display()}）"
