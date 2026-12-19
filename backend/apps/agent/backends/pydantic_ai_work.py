"""法律任务检查单：仅用本轮实际回执更新。状态是取证进度，不是律师对内容的确认。"""

from __future__ import annotations

import os
import re
from typing import Any

from pydantic import ValidationError

from ..sse_types import WorkReport, WorkStep
from .base import RunContext
from .pydantic_ai_history import extract_latest_user_prompt

_MATERIAL = ("核对材料", ("read_agent_attachment", "read_folder_file", "extract_renewal_draft"))
_PRECEDENTS = ("类案检索", ("list_research_results", "capability_search"))
_VERIFY = ("核查引用", ("verify_citations", "check_law_references"))
_TASKS = {
    "续封核对": (
        _MATERIAL,
        ("核对期限", ("resolve_renewal_window", "extract_renewal_draft", "update_renewal_draft")),
        ("交付申请书", ("render_renewal_application",)),
    ),
    "合同审查": (
        _MATERIAL,
        ("审查条款", ("review_folder_file", "list_document_findings")),
        _VERIFY,
    ),
    "开庭准备": (
        ("核对案情", ("get_case", "list_cases", "search_cases")),
        _MATERIAL,
        _PRECEDENTS,
        _VERIFY,
    ),
    "法律研究": (_PRECEDENTS, _VERIFY),
}
_TOPICS = (
    ("续封核对", r"续封|续冻|续行冻结"),
    ("开庭准备", r"开庭准备|准备.{0,8}开庭|庭审提纲|庭审准备"),
    ("合同审查", r"合同审查|审查.{0,12}合同|审核.{0,8}合同|合同.{0,8}风险"),
    ("法律研究", r"类案检索|法律研究|检索.{0,8}类案"),
)
_HINTS = {
    "续封核对": "分笔对照实际执行回执和裁定，调用 resolve_renewal_window。止日和申请截止日不同，仅在明确要求出稿时才渲染。",
    "开庭准备": "先核对案情和材料，再按时间线、争点、举证责任、缺件、对方抗辩、庭审发问逐项交付。可把独立研究交给只读子任务。",
    "合同审查": "先确认审查立场；逐条列出原文、对我方风险和建议修改，未被要求落笔时不直接改文件。",
    "法律研究": "分别核验法条效力、适用时间、裁判层级及案情差异，列出相反观点。",
}


def current_request(ctx: RunContext) -> str:
    prompt, _ = extract_latest_user_prompt(ctx.prompt)
    return re.sub(
        r"^(?:\[(?:当前页面|已引用文件|当前业务|已上传附件|已引用选段|已引用目录)：[^\n]*\]\s*)+", "", prompt
    ).strip()


def topic_for(text: str) -> str:
    return next((topic for topic, pattern in _TOPICS if re.search(pattern, text[:1024])), "")


def route_model(ctx: RunContext) -> str | None:
    """仅在管理员显式配置且没有 Bot/单栏/多栏选型时分流，不改变裁判或受限任务。"""
    if (
        ctx.model
        or ctx.multi_lane
        or ctx.isolated
        or ctx.api_key
        or ctx.tool_selection
        or ctx.system_prompt is not None
    ):
        return ctx.model
    text = current_request(ctx)
    if topic_for(text) or "深度分析" in text:
        return os.getenv("FACHUAN_PYDANTIC_AI_DEEP_MODEL", "").strip() or None
    if text == ctx.prompt.strip() and re.fullmatch(
        r"(?:查询|查看|列出|显示)(?:我的|本周|今天|明天)?(?:案件|提醒|开庭|排期)(?:列表)?[？。]?", text
    ):
        return os.getenv("FACHUAN_PYDANTIC_AI_FAST_MODEL", "").strip() or None
    return None


async def start_report(ctx: RunContext) -> WorkReport:
    text = current_request(ctx)
    topic = topic_for(text)
    if not ctx.isolated and ctx.user_id and re.match(r"^继续办理(?:[：，。\s]|$)", text) and not ctx.multi_lane:
        from ..models import AgentMessage

        # 只读本会话上一份未作废的工作单。旧 K 号、引文不能冒充本轮新证据。
        previous = (
            await AgentMessage.objects.filter(
                session=ctx.session,
                session__user_id=ctx.user_id,
                agent_kind="pydantic-ai",
                role=AgentMessage.Role.ASSISTANT,
                metadata__work__topic__in=list(_TASKS),
            )
            .exclude(metadata__contains={"superseded": True})
            .order_by("-pk")
            .values_list("metadata", flat=True)
            .afirst()
        )
        if previous:
            try:
                report = WorkReport.model_validate(previous["work"])
            except (ValidationError, KeyError):
                pass
            else:
                if report.topic in _TASKS and topic in ("", report.topic):
                    report.resumed = True
                    report.quotes = []
                    report.notice = "沿用上次办理进度，原件及有效期仍需重新核对。"
                    return report
    steps = [WorkStep(label=label, state="pending") for label, _ in _TASKS.get(topic, ())]
    return WorkReport(topic=topic, steps=steps, artifacts=[], quotes=[])


def task_hint(report: WorkReport) -> str:
    if report.topic not in _TASKS:
        return ""
    steps = "、".join(f"{s.label}（{s.state}）" for s in report.steps)
    return (
        f"\n\n## 本轮工作单：{report.topic}\n{_HINTS[report.topic]}\n参考步骤：{steps}。"
        "仅按律师本次授权办理，不为完成检查单而写入。received 仅表示已收到相关回执，不代表内容正确。"
        "续办时先核对已有成果，绝不自动重做已执行的写入、外发或提交；不确定先询问。"
    )


def update_steps(report: WorkReport, name: str, *, review: bool) -> bool:
    changed = False
    for step, (label, tools) in zip(report.steps, _TASKS.get(report.topic, ()), strict=False):
        if name in tools and step.label == label:
            step.state = "check" if review else "received"
            changed = True
    return changed
