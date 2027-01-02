"""Agent 知识库模型 —— 统一承载「私有文档知识库」与「外部法律/商业数据库 MCP 源」。

设计目的：
让同一窗口内的不同 Agent / Bot 可以自由绑定**不同或相同**的知识库：
- ``documents``：律师/律所上传或录入的私有法规、判例、合规制度、案情资料，切块入库后
  按相关性检索召回并带出处注入该栏上下文；
- ``mcp_source``：绑定到具体的法律或商业数据库 MCP 工具集（如威科先行、聚法案例、
  企查查、天眼查、或用户自配的北大法宝外部 MCP 服务），运行时既收窄该栏工具白名单，
  又注入数据源路由约束（如 ``provider="qichacha"``），打破单库「一言堂」。
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class AgentKnowledgeBase(models.Model):
    """一个可挂载给 Agent / Bot 的知识库（私有文档库或 MCP 数据源）。"""

    class KbType(models.TextChoices):
        DOCUMENTS = "documents", "私有文档知识库"
        MCP_SOURCE = "mcp_source", "外部数据库 / MCP 工具源"

    class Scope(models.TextChoices):
        LAWYER = "lawyer", "个人私有"
        LAW_FIRM = "law_firm", "所内共享"
        BUILTIN = "builtin", "内置预设"

    kb_id = models.UUIDField(
        default=uuid.uuid4,
        primary_key=True,
        editable=False,
        verbose_name="知识库标识",
    )
    #: 只读注水属性（文档数 / 切片数 / 关联外部 MCP 名称），由 service 层批量补齐
    document_count: int = 0
    chunk_count: int = 0
    mcp_server_title: str = ""

    name = models.CharField(max_length=80, verbose_name="名称")
    description = models.CharField(max_length=400, blank=True, default="", verbose_name="说明")
    kb_type = models.CharField(
        max_length=24,
        choices=KbType.choices,
        default=KbType.DOCUMENTS,
        verbose_name="知识库类型",
    )
    scope = models.CharField(
        max_length=16,
        choices=Scope.choices,
        default=Scope.LAWYER,
        verbose_name="可见范围",
    )
    #: ``mcp_source`` 类型的工具白名单模式（如 ``["*weike*", "capability_search"]``）
    tool_patterns = models.JSONField(default=list, blank=True, verbose_name="MCP 工具白名单模式")
    #: 关联 ``AgentMcpServer.id``（如北大法宝外部 MCP）；普通 UUID 非外键，删服务不崩库
    mcp_server_id = models.UUIDField(null=True, blank=True, verbose_name="关联外部 MCP 服务")
    #: 数据源路由提示（如 ``weike`` / ``jufa`` / ``pkulaw`` / ``qichacha`` / ``tianyancha``）
    provider_hint = models.CharField(max_length=80, blank=True, default="", verbose_name="数据源标识")
    #: 绑定该知识库时附加给 Agent 的检索与引用纪律说明
    source_instructions = models.TextField(blank=True, default="", verbose_name="数据源使用指令")
    is_builtin = models.BooleanField(default=False, verbose_name="内置预设")
    builtin_key = models.CharField(max_length=64, blank=True, default="", db_index=True, verbose_name="内置键")
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="agent_knowledge_bases",
        verbose_name="所属用户",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        db_table = "agent_knowledge_base"
        verbose_name = "Agent 知识库"
        verbose_name_plural = "Agent 知识库"
        ordering = ["-is_builtin", "-updated_at"]
        indexes = [
            models.Index(fields=["kb_type", "scope"], name="agent_kb_type_scope_idx"),
            models.Index(fields=["owner", "scope"], name="agent_kb_owner_scope_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.name}（{self.get_kb_type_display()}）"


class AgentKnowledgeDocument(models.Model):
    """私有文档知识库中的一条文档。"""

    doc_id = models.UUIDField(
        default=uuid.uuid4,
        primary_key=True,
        editable=False,
        verbose_name="文档标识",
    )
    kb = models.ForeignKey(
        AgentKnowledgeBase,
        on_delete=models.CASCADE,
        related_name="documents",
        verbose_name="所属知识库",
    )
    title = models.CharField(max_length=160, verbose_name="文档标题")
    source_filename = models.CharField(max_length=200, blank=True, default="", verbose_name="原始文件名")
    content = models.TextField(blank=True, default="", verbose_name="全文内容")
    char_count = models.IntegerField(default=0, verbose_name="字符数")
    chunk_count = models.IntegerField(default=0, verbose_name="切片数")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="上传人",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        db_table = "agent_knowledge_document"
        verbose_name = "知识库文档"
        verbose_name_plural = "知识库文档"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["kb", "-created_at"], name="agent_kb_doc_kb_idx"),
        ]

    def __str__(self) -> str:
        return self.title


class AgentKnowledgeChunk(models.Model):
    """知识库文档切片（用于精准检索与出处溯源）。"""

    kb = models.ForeignKey(
        AgentKnowledgeBase,
        on_delete=models.CASCADE,
        related_name="chunks",
        verbose_name="所属知识库",
    )
    document = models.ForeignKey(
        AgentKnowledgeDocument,
        on_delete=models.CASCADE,
        related_name="chunks",
        verbose_name="所属文档",
    )
    chunk_index = models.IntegerField(default=0, verbose_name="切片序号")
    content = models.TextField(verbose_name="切片正文")
    char_count = models.IntegerField(default=0, verbose_name="字符数")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")

    class Meta:
        db_table = "agent_knowledge_chunk"
        verbose_name = "知识库切片"
        verbose_name_plural = "知识库切片"
        ordering = ["document_id", "chunk_index"]
        indexes = [
            models.Index(fields=["kb", "document", "chunk_index"], name="agent_kb_chunk_kb_doc_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.document_id}#{self.chunk_index}"
