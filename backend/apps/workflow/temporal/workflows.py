"""Temporal Workflow 定义。

Workflow 函数必须满足确定性约束：
  ✅ 可以做: 调 activity、if/else、for 循环、信号接收
  ❌ 不能做: datetime.now()、random、I/O、ORM 调用
所有"脏活"放 Activity，workflow 只做编排。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError, TemporalError

with workflow.unsafe.imports_passed_through():
    from apps.workflow.temporal import activities as act

logger = logging.getLogger(__name__)


@dataclass
class SimpleWorkflowInput:
    case_id: int
    run_id: int  # Django WorkflowRun ID


@dataclass
class GateResult:
    approved: bool = False
    comment: str = ""


# 通用选项
QUICK_TIMEOUT = timedelta(seconds=30)
QUICK_RETRY = RetryPolicy(maximum_attempts=3)
LLM_TIMEOUT = timedelta(minutes=5)
LLM_RETRY = RetryPolicy(maximum_attempts=2)
#: 有外部副作用的 MCP 工具：超时/响应丢失后重试会重复写日志、重复提交，禁止自动重试
NO_RETRY = RetryPolicy(maximum_attempts=1)
NON_IDEMPOTENT_MCP_TOOLS: frozenset[str] = frozenset(
    {
        "create_case_log",
        "execute_guarantee",
        "submit_court_sms",
        "auto_namer_process",
        "process_document",
        "convert_document",
        "create_new_reminder",
        "create_research_task",
        "execute_court_filing",
    }
)
LONG_TIMEOUT = timedelta(hours=2)
LONG_RETRY = RetryPolicy(maximum_attempts=2)


# ── step_id → activity 映射（用于 DynamicWorkflow 动态分发）──────
# 对于有 mcp_tool 的步骤，DynamicWorkflow 会走 execute_mcp_tool；
# 对于纯 internal activity 的步骤，走这里对应的 activity 引用。
INTERNAL_ACTIVITY_MAP: dict[str, Any] = {
    "collect_case_facts": act.collect_case_facts,
    "list_case_materials": act.list_case_materials,
    "analyze_single_evidence": act.analyze_single_evidence,
    "summarize_evidence": act.summarize_evidence,
    "suggest_arrangement": act.suggest_arrangement,
    "apply_arrangement": act.apply_arrangement,
    "build_litigation_context": act.build_litigation_context,
    "generate_complaint_simple": act.generate_complaint_simple,
    "generate_complaint": act.generate_complaint,
    "review_complaint_quality": act.review_complaint_quality,
    "download_litigation_document": act.download_litigation_document,
}

# 有 mcp_tool 的步骤 → MCP 工具名（DynamicWorkflow 走 execute_mcp_tool）
MCP_TOOL_MAP: dict[str, str] = {
    "collect_case_facts": "get_case",
    "list_case_materials": "list_bind_candidates",
    "create_case_log": "create_case_log",
    "generate_complaint": "generate_complaint",
    "generate_defense": "generate_defense",
    "download_litigation_document": "download_litigation_document",
    "download_authorization_package": "download_authorization_package",
    "download_preservation_docs": "download_full_preservation_package",
    "execute_guarantee": "execute_guarantee",
    "submit_court_sms": "submit_court_sms",
    "search_companies": "search_companies",
    "get_company_profile": "get_company_profile",
    "get_company_risks": "get_company_risks",
    "create_research_task": "create_research_task",
    "check_law_references": "check_law_references",
    "create_reminder": "create_new_reminder",
    "auto_namer": "auto_namer_process",
    "process_document": "process_document",
    "convert_document": "convert_document",
    "calculate_litigation_fee": "calculate_litigation_fee",
    "calculate_interest": "calculate_interest",
}
if act._HAS_COURT_FILING:
    MCP_TOOL_MAP["execute_court_filing"] = "execute_court_filing"


@workflow.defn
class SalesContractDisputeWorkflow:
    """买卖合同纠纷 —— 测试用简化流程

    流程: 收集事实 → 人工确认 → 生成起诉状 → 人工审批 → 完成
    """

    def __init__(self) -> None:
        self._gate: GateResult | None = None

    @workflow.run
    async def run(self, inp: dict) -> dict[str, Any]:
        case_id: int = inp["case_id"]
        run_id: int = inp["run_id"]

        # Step 1: 收集案件事实
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, "collect_facts", "收集案件事实", "activity", "running"),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        facts = await workflow.execute_activity(
            act.collect_case_facts,
            args=(case_id,),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, "collect_facts", "收集案件事实", "activity", "success", facts),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )

        # Step 2: 人工确认事实
        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "waiting_human", "confirm_facts"),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, "confirm_facts", "确认事实", "gate", "waiting"),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )

        self._gate = None
        await workflow.wait_condition(lambda: self._gate is not None)
        assert self._gate is not None
        gate = self._gate

        await workflow.execute_activity(
            act.record_step,
            args=(
                run_id,
                "confirm_facts",
                "确认事实",
                "gate",
                "success" if gate.approved else "failed",
                {"comment": gate.comment},
            ),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )

        if not gate.approved:
            await workflow.execute_activity(
                act.update_run_status,
                args=(run_id, "failed", "confirm_facts"),
                start_to_close_timeout=QUICK_TIMEOUT,
                retry_policy=QUICK_RETRY,
            )
            return {"status": "rejected", "phase": "confirm_facts", "comment": gate.comment}

        # Step 3: 生成起诉状
        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "running", "draft_complaint"),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, "draft_complaint", "生成起诉状", "activity", "running"),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        draft = await workflow.execute_activity(
            act.generate_complaint_simple,
            args=(case_id, facts),
            start_to_close_timeout=LLM_TIMEOUT,
            retry_policy=LLM_RETRY,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, "draft_complaint", "生成起诉状", "activity", "success", draft),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )

        # Step 4: 人工审批起诉状
        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "waiting_human", "review_complaint"),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, "review_complaint", "审批起诉状", "gate", "waiting"),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )

        self._gate = None
        await workflow.wait_condition(lambda: self._gate is not None)
        assert self._gate is not None
        gate = self._gate

        await workflow.execute_activity(
            act.record_step,
            args=(
                run_id,
                "review_complaint",
                "审批起诉状",
                "gate",
                "success" if gate.approved else "failed",
                {"comment": gate.comment},
            ),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )

        if not gate.approved:
            await workflow.execute_activity(
                act.update_run_status,
                args=(run_id, "failed", "review_complaint"),
                start_to_close_timeout=QUICK_TIMEOUT,
                retry_policy=QUICK_RETRY,
            )
            return {"status": "rejected", "phase": "review_complaint", "comment": gate.comment}

        # Step 5: 完成
        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "completed", ""),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        return {"status": "completed", "complaint": draft}

    @workflow.signal
    async def confirm_facts_approved(self, data: dict) -> None:
        """确认事实审批信号"""
        self._gate = GateResult(
            approved=data.get("approved", False),
            comment=data.get("comment", ""),
        )

    @workflow.signal
    async def review_complaint_approved(self, data: dict) -> None:
        """审批起诉状信号"""
        self._gate = GateResult(
            approved=data.get("approved", False),
            comment=data.get("comment", ""),
        )

    @workflow.query
    def current_state(self) -> dict:
        return {
            "gate": self._gate.__dict__ if self._gate else None,
        }


# ════════════════════════════════════════════════════════════════
# DynamicWorkflow — 通用动态工作流引擎
# 读取 WorkflowTemplate.steps_schema，按顺序执行各步骤。
# ════════════════════════════════════════════════════════════════

# 各 workflow 类注册的审批信号名（与类内 @workflow.signal handler 一一对应）。
# 审批入口（mcp/workflow_tools.approve_workflow_step）发送信号前据此校验：
# 向未注册信号的 workflow 发送会被 Temporal 静默丢弃，必须提前拒绝。
WORKFLOW_SIGNAL_HANDLERS: dict[str, frozenset[str]] = {
    "SalesContractDisputeWorkflow": frozenset({"confirm_facts_approved", "review_complaint_approved"}),
    "DynamicWorkflow": frozenset({"gate_approved", "confirm_facts_approved", "review_complaint_approved"}),
}


def _resolve_dotted(obj: Any, path: str) -> Any:
    """按点号路径从 dict 中取值，如 'previous_step.result.need_complaint'"""
    for key in path.split("."):
        if isinstance(obj, dict):
            obj = obj.get(key)
        else:
            return None
    return obj


def _eval_condition(step: dict, context: dict) -> bool:
    """求值 condition 步骤的条件表达式"""
    cfg = step.get("config", {})
    field_path = cfg.get("field", "")
    operator = cfg.get("operator", "eq")
    value = cfg.get("value", "")

    # 支持 previous_step.result.xxx 路径解析
    if field_path.startswith("previous_step."):
        sub_path = field_path[len("previous_step.") :]
        # 从 step_outputs 中找到上一个已执行步骤的输出
        step_outputs = context.get("step_outputs", {})
        prev_output = context.get("_last_output", {})
        if not prev_output and step_outputs:
            # 取最后一个 step_output 作为 fallback
            prev_output = next(reversed(list(step_outputs.values())), {})
        actual = _resolve_dotted(prev_output, sub_path)
    else:
        actual = _resolve_dotted(context, field_path)

    if operator == "eq":
        return str(actual) == str(value)
    if operator == "neq":
        return str(actual) != str(value)
    if operator == "gt":
        return float(actual or 0) > float(value)
    if operator == "lt":
        return float(actual or 0) < float(value)
    if operator == "contains":
        return value in str(actual or "")
    if operator == "exists":
        return actual is not None
    return False


_HTTP_PREVIOUS_STEP_REF_RE = re.compile(r"\{\{\s*previous_step\b[^}]*\}\}")


def http_url_has_previous_step_template(url: str) -> bool:
    """http 步骤 URL 是否引用了 ``{{previous_step.*}}``（B-INJ-09：前序输出不可作为 URL）。"""
    return bool(_HTTP_PREVIOUS_STEP_REF_RE.search(url or ""))


def _build_step_args(step: dict, context: dict, case_id: int, run_id: int) -> list:
    """根据步骤定义和上下文，构建 activity 参数列表。

    约定:
    - config 中的 template 变量 {{xxx}} 会从 context 中解析
    - case_id / run_id 始终可从 workflow input 获取
    """
    cfg = step.get("config") or {}
    step_type = step.get("type", "activity")

    def _resolve_template(val: str) -> str:
        """解析 {{variable.path}} 模板（含 previous_step.* 前序输出引用）"""

        def _replace(m: re.Match) -> str:
            path = m.group(1).strip()
            if path.startswith("previous_step."):
                sub_path = path[len("previous_step.") :]
                prev_output = context.get("_last_output", {})
                result = _resolve_dotted(prev_output, sub_path)
            else:
                result = _resolve_dotted(context, path)
            return str(result) if result is not None else ""

        return re.sub(r"\{\{(.+?)\}\}", _replace, val)

    if step_type == "llm":
        system_prompt = _resolve_template(cfg.get("system_prompt", ""))
        user_prompt = _resolve_template(cfg.get("user_prompt_template", ""))
        return [system_prompt, user_prompt]

    if step_type == "delay":
        return [float(cfg.get("duration_minutes", 5))]

    if step_type == "http":
        url = str(cfg.get("url", "") or "")
        # B-INJ-09：前序 LLM/工具输出可被外部文本注入，不得作为 http 步骤 URL（否则可把请求
        # 引导到内网/攻击者地址）；模板写入端与运行时双防线。
        if http_url_has_previous_step_template(url):
            raise ApplicationError(
                f"http 步骤 url 不允许使用 {{{{previous_step.*}}}} 模板变量: {url}",
                type="HttpUrlTemplateForbidden",
                non_retryable=True,
            )
        return [
            cfg.get("method", "GET"),
            url,
            cfg.get("headers", ""),
            cfg.get("body", ""),
        ]

    if step_type == "code":
        # code 步骤: 传入 code + 当前 context
        return [cfg.get("code", ""), context]

    # activity / 默认: 传 case_id + context
    return [case_id]


def _resolve_on_fail(step: dict) -> str:
    """解析步骤失败策略：顶层 on_fail 优先（写入端 StepConfigIn/MCP/种子模板），
    兼容存量模板的 config.on_fail 内嵌表达，缺省 abort。"""
    return str(step.get("on_fail") or (step.get("config") or {}).get("on_fail") or "abort")


@workflow.defn
class DynamicWorkflow:
    """通用动态工作流引擎。

    根据 WorkflowTemplate.steps_schema 逐步执行，支持 8 种步骤类型：
    activity, gate, wait, condition, delay, llm, http, code

    信号: gate 步骤配置了 signal_key 时使用对应命名信号
    （见 WORKFLOW_SIGNAL_HANDLERS），否则使用通用 gate_approved，
    均通过 data.step_id 路由到正确 gate。
    """

    def __init__(self) -> None:
        # {step_id: GateResult}
        self._pending_gates: dict[str, GateResult] = {}
        # 当前活跃的 gate step_id（用于 query）
        self._current_gate_step_id: str | None = None

    @workflow.run
    async def run(self, inp: dict) -> dict[str, Any]:
        case_id: int = inp["case_id"]
        run_id: int = inp["run_id"]
        template_id: int = inp["template_id"]

        # 1) 读取模板 schema（失败也要把 run 置 failed，不能停在 running）
        try:
            steps = await self._fetch_steps(template_id)
        except (TemporalError, ValueError, TypeError, KeyError) as exc:
            logger.exception("读取工作流模板 %s 失败", template_id)
            await workflow.execute_activity(
                act.update_run_status,
                args=(run_id, "failed", ""),
                start_to_close_timeout=QUICK_TIMEOUT,
            )
            return {"status": "failed", "error": str(exc)}
        if not steps:
            await workflow.execute_activity(
                act.update_run_status,
                args=(run_id, "completed", ""),
                start_to_close_timeout=QUICK_TIMEOUT,
            )
            return {"status": "completed", "message": "模板无步骤定义"}

        # 2) 逐步执行
        context: dict[str, Any] = {
            "case_id": case_id,
            "run_id": run_id,
            "step_outputs": {},  # step_id → output_data
        }

        for step in steps:
            step_id: str = step.get("id", "unknown")
            step_name: str = step.get("name", step_id)
            step_type: str = step.get("type", "activity")
            mcp_tool: str | None = step.get("mcp_tool")
            on_fail: str = _resolve_on_fail(step)
            timeout_hours: float = (step.get("config") or {}).get("timeout_hours", 1)

            # 处理条件跳过逻辑
            if self._skip_step_if_needed(step_id, context):
                continue

            try:
                result = await self._execute_step(
                    step=step,
                    step_id=step_id,
                    step_name=step_name,
                    step_type=step_type,
                    mcp_tool=mcp_tool,
                    case_id=case_id,
                    run_id=run_id,
                    context=context,
                    timeout_hours=timeout_hours,
                )
            except Exception as exc:
                terminal_result = await self._handle_step_failure(
                    exc,
                    run_id=run_id,
                    step_id=step_id,
                    step_name=step_name,
                    step_type=step_type,
                    on_fail=on_fail,
                    context=context,
                )
                if terminal_result is not None:
                    return terminal_result
                continue

            terminal_result = await self._apply_step_result(
                step,
                step_type=step_type,
                step_id=step_id,
                run_id=run_id,
                result=result,
                context=context,
                steps=steps,
            )
            if terminal_result is not None:
                return terminal_result

        # 3) 完成
        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "completed", ""),
            start_to_close_timeout=QUICK_TIMEOUT,
        )
        return {
            "status": "completed",
            "step_outputs": context["step_outputs"],
        }

    async def _fetch_steps(self, template_id: int) -> list[dict]:
        """读取模板 steps_schema（兼容 {"steps": [...]} 包裹形式），返回步骤列表。"""
        schema_data = await workflow.execute_activity(
            act.fetch_template_schema,
            args=(template_id,),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        steps: Any = schema_data.get("steps_schema", [])
        if isinstance(steps, dict):
            steps = steps.get("steps", [])
        if not isinstance(steps, list) or not all(isinstance(step, dict) for step in steps):
            raise ValueError("模板 steps_schema 必须为步骤对象列表")
        return steps

    def _skip_step_if_needed(self, step_id: str, context: dict) -> bool:
        """处理前一 condition 步骤留下的跳过标记；返回 True 表示本步骤应跳过。"""
        if context.get("_skip_next"):
            context.pop("_skip_next", None)
            context["step_outputs"][step_id] = {"skipped": True, "reason": "condition_false_skip"}
            logger.info("步骤 %s 被跳过（前一条件为 False）", step_id)
            return True
        if context.get("_skip_until"):
            if step_id != context["_skip_until"]:
                context["step_outputs"][step_id] = {"skipped": True, "reason": "condition_goto_false"}
                logger.info("步骤 %s 被跳过（等待跳转目标 %s）", step_id, context["_skip_until"])
                return True
            context.pop("_skip_until", None)
            logger.info("到达跳转目标步骤 %s，恢复执行", step_id)
        return False

    async def _handle_step_failure(
        self,
        exc: Exception,
        *,
        run_id: int,
        step_id: str,
        step_name: str,
        step_type: str,
        on_fail: str,
        context: dict,
    ) -> dict[str, Any] | None:
        """记录失败步骤并按 on_fail 策略处理；返回非 None 表示本次 run 以该结果终止。"""
        logger.exception("步骤 %s 执行失败", step_id)
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, step_id, step_name, step_type, "failed", None, str(exc)),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        if on_fail == "skip":
            context["step_outputs"][step_id] = {"skipped": True, "error": str(exc)}
            return None
        # abort（默认）
        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "failed", step_id),
            start_to_close_timeout=QUICK_TIMEOUT,
        )
        return {"status": "failed", "failed_step": step_id, "error": str(exc)}

    async def _apply_step_result(
        self,
        step: dict,
        *,
        step_type: str,
        step_id: str,
        run_id: int,
        result: dict | None,
        context: dict,
        steps: list[dict] | None = None,
    ) -> dict[str, Any] | None:
        """消费步骤输出：gate 拒绝即终止、condition 置跳转标记、累积输出。

        返回非 None 表示本次 run 需立即以该结果结束。
        """
        # gate 被拒绝
        if step_type == "gate" and result is not None and not result.get("approved", True):
            await workflow.execute_activity(
                act.update_run_status,
                args=(run_id, "failed", step_id),
                start_to_close_timeout=QUICK_TIMEOUT,
            )
            return {"status": "rejected", "phase": step_id, "comment": result.get("comment", "")}

        # condition 结果为 False → 跳转到 goto_false 目标（或跳过下一个步骤）
        skip_to_step_id: str | None = None
        if step_type == "condition" and result is not None and not result.get("met", True):
            goto_false = (step.get("config") or {}).get("goto_false")
            if goto_false:
                step_ids = [s.get("id") for s in (steps or [])]
                current_idx = step_ids.index(step_id) if step_id in step_ids else len(step_ids) - 1
                if goto_false in step_ids and step_ids.index(goto_false) > current_idx:
                    skip_to_step_id = goto_false
                else:
                    # 目标不存在或在当前步骤之前：退回「跳过下一步」，
                    # 否则 _skip_until 永不命中，后续步骤全部被静默跳过
                    logger.warning(
                        "condition 步骤 %s 的 goto_false=%s 不存在或在当前步骤之前，改为跳过下一步",
                        step_id,
                        goto_false,
                    )
                    skip_to_step_id = "__skip_next__"
            else:
                # 没有 goto_false，标记跳过下一个步骤
                skip_to_step_id = "__skip_next__"

        # 写入 _last_output 供后续步骤的 {{previous_step.*}} 引用
        if result is not None:
            context["_last_output"] = result

        # 累积输出（condition false 时合并跳过标记，避免被 result 覆盖丢失）
        if result is not None:
            context["step_outputs"][step_id] = result
        if skip_to_step_id is not None:
            context["step_outputs"][step_id] = {
                **(result or {}),
                "skipped": True,
                "condition_met": False,
            }

        # 处理条件跳转：跳过后续步骤直到目标 step_id
        if skip_to_step_id == "__skip_next__":
            # 跳过下一个步骤（在 for 循环中设置标志，下次迭代检查）
            context["_skip_next"] = True
        elif skip_to_step_id is not None:
            context["_skip_until"] = skip_to_step_id
        return None

    async def _execute_step(
        self,
        step: dict,
        step_id: str,
        step_name: str,
        step_type: str,
        mcp_tool: str | None,
        case_id: int,
        run_id: int,
        context: dict,
        timeout_hours: float,
    ) -> dict | None:
        """执行单个步骤，返回步骤输出（gate rejected 返回 {"approved": False}）"""

        # ── code: 代码执行 ──
        # 安全审计 A-01（纵深防御）：generic_code_exec 的 AST 黑名单沙箱可逃逸，
        # activity 已从 worker 注册表物理下线（见 start_temporal_worker）。
        # 此处同样拒绝 code 步骤：即使某个写入入口漏了步骤类型校验（历史上 MCP
        # 的 create_workflow_template 正是如此），存量/新增模板也无法触发执行。
        # 这是拒绝分支而不是 handler：code 不进分派表，保证永不调度任何 activity。
        if step_type == "code":
            raise ApplicationError(
                f"步骤类型 code 已被禁用（安全审计 A-01）: step={step_id}",
                type="StepTypeForbidden",
                non_retryable=True,
            )

        # 正常步骤类型分派表；未列出的类型沿用 activity handler（历史默认行为）。
        # handler 签名统一为 (step, *, step_id, step_name, run_id, case_id, mcp_tool,
        # context, timeout_hours)，本类型用不到的参数忽略。
        handler = {
            "gate": self._step_gate,
            "wait": self._step_wait,
            "condition": self._step_condition,
            "delay": self._step_delay,
            "llm": self._step_llm,
            "http": self._step_http,
            "activity": self._step_activity,
        }.get(step_type, self._step_activity)
        return await handler(
            step,
            step_id=step_id,
            step_name=step_name,
            run_id=run_id,
            case_id=case_id,
            mcp_tool=mcp_tool,
            context=context,
            timeout_hours=timeout_hours,
        )

    async def _step_gate(
        self,
        step: dict,
        *,
        step_id: str,
        step_name: str,
        run_id: int,
        case_id: int,
        mcp_tool: str | None,
        context: dict,
        timeout_hours: float,
    ) -> dict:
        """执行 gate（人工审批门）步骤"""
        # 清理陈旧信号必须在对外暴露 waiting_human 之前：否则审批 API 可在此期间
        # 发出信号，被这里的 pop 丢弃，wait_condition 永远等不到
        self._current_gate_step_id = step_id
        self._pending_gates.pop(step_id, None)

        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "waiting_human", step_id),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, step_id, step_name, "gate", "waiting"),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )

        # 等待 gate_approved 信号中包含匹配的 step_id
        await workflow.wait_condition(
            lambda: self._pending_gates.get(step_id) is not None,
        )
        gate = self._pending_gates.pop(step_id)
        self._current_gate_step_id = None

        await workflow.execute_activity(
            act.record_step,
            args=(
                run_id,
                step_id,
                step_name,
                "gate",
                "success" if gate.approved else "failed",
                {"comment": gate.comment},
            ),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )

        # 更新 run status 回 running（审批后继续）
        if gate.approved:
            await workflow.execute_activity(
                act.update_run_status,
                args=(run_id, "running", step_id),
                start_to_close_timeout=QUICK_TIMEOUT,
            )

        return {"approved": gate.approved, "comment": gate.comment}

    async def _step_wait(
        self,
        step: dict,
        *,
        step_id: str,
        step_name: str,
        run_id: int,
        case_id: int,
        mcp_tool: str | None,
        context: dict,
        timeout_hours: float,
    ) -> dict:
        """执行 wait（等待外部事件）步骤"""
        cfg = {}
        for s in context.get("_steps_schema", []):
            if s.get("id") == step_id:
                cfg = s.get("config", {})
                break

        # 同 gate：清理陈旧信号必须早于对外暴露 waiting_event
        self._current_gate_step_id = step_id
        self._pending_gates.pop(step_id, None)

        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "waiting_event", step_id),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, step_id, step_name, "wait", "waiting"),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )

        # 复用 gate_approved 信号机制（wait 也通过审批 API 触发）
        try:
            await workflow.wait_condition(
                lambda: self._pending_gates.get(step_id) is not None,
                timeout=timedelta(hours=timeout_hours),
            )
        except TimeoutError as exc:
            logger.warning("wait 步骤 %s 超时 (%s 小时): %s", step_id, timeout_hours, exc)
            await workflow.execute_activity(
                act.record_step,
                args=(run_id, step_id, step_name, "wait", "failed", None, f"等待超时: {timeout_hours}小时"),
                start_to_close_timeout=QUICK_TIMEOUT,
                retry_policy=QUICK_RETRY,
            )
            self._current_gate_step_id = None
            self._pending_gates.pop(step_id, None)
            return {"received": False, "timeout": True, "comment": f"等待超时: {timeout_hours}小时"}

        event_data = self._pending_gates.pop(step_id)
        self._current_gate_step_id = None

        await workflow.execute_activity(
            act.record_step,
            args=(run_id, step_id, step_name, "wait", "success", {"comment": event_data.comment}),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "running", step_id),
            start_to_close_timeout=QUICK_TIMEOUT,
        )

        return {"received": True, "comment": event_data.comment}

    async def _step_condition(
        self,
        step: dict,
        *,
        step_id: str,
        step_name: str,
        run_id: int,
        case_id: int,
        mcp_tool: str | None,
        context: dict,
        timeout_hours: float,
    ) -> dict:
        """执行 condition（条件分支）步骤"""
        met = _eval_condition(step, context)
        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "running", step_id),
            start_to_close_timeout=QUICK_TIMEOUT,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, step_id, step_name, "condition", "success", {"met": met}),
            start_to_close_timeout=QUICK_TIMEOUT,
        )
        return {"met": met}

    async def _step_delay(
        self,
        step: dict,
        *,
        step_id: str,
        step_name: str,
        run_id: int,
        case_id: int,
        mcp_tool: str | None,
        context: dict,
        timeout_hours: float,
    ) -> dict:
        """执行 delay（延时等待）步骤"""
        cfg = step.get("config", {})
        duration = float(cfg.get("duration_minutes", 5))
        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "running", step_id),
            start_to_close_timeout=QUICK_TIMEOUT,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, step_id, step_name, "delay", "running"),
            start_to_close_timeout=QUICK_TIMEOUT,
        )
        await workflow.execute_activity(
            act.generic_delay,
            args=(duration,),
            start_to_close_timeout=timedelta(hours=max(timeout_hours, duration / 60 + 1)),
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, step_id, step_name, "delay", "success"),
            start_to_close_timeout=QUICK_TIMEOUT,
        )
        return {}

    async def _step_llm(
        self,
        step: dict,
        *,
        step_id: str,
        step_name: str,
        run_id: int,
        case_id: int,
        mcp_tool: str | None,
        context: dict,
        timeout_hours: float,
    ) -> dict | None:
        """执行 llm（LLM 调用）步骤"""
        args = _build_step_args(step, context, case_id, run_id)
        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "running", step_id),
            start_to_close_timeout=QUICK_TIMEOUT,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, step_id, step_name, "llm", "running"),
            start_to_close_timeout=QUICK_TIMEOUT,
        )
        result = await workflow.execute_activity(
            act.generic_llm_call,
            args=tuple(args),
            start_to_close_timeout=LLM_TIMEOUT,
            retry_policy=LLM_RETRY,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, step_id, step_name, "llm", "success", result),
            start_to_close_timeout=QUICK_TIMEOUT,
        )
        return result  # type: ignore[no-any-return]

    async def _step_http(
        self,
        step: dict,
        *,
        step_id: str,
        step_name: str,
        run_id: int,
        case_id: int,
        mcp_tool: str | None,
        context: dict,
        timeout_hours: float,
    ) -> dict | None:
        """执行 http（HTTP 请求）步骤"""
        args = _build_step_args(step, context, case_id, run_id)
        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "running", step_id),
            start_to_close_timeout=QUICK_TIMEOUT,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, step_id, step_name, "http", "running"),
            start_to_close_timeout=QUICK_TIMEOUT,
        )
        result = await workflow.execute_activity(
            act.generic_http_request,
            args=tuple(args),
            start_to_close_timeout=timedelta(seconds=60),
            retry_policy=QUICK_RETRY,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, step_id, step_name, "http", "success", result),
            start_to_close_timeout=QUICK_TIMEOUT,
        )
        return result  # type: ignore[no-any-return]

    async def _step_activity(
        self,
        step: dict,
        *,
        step_id: str,
        step_name: str,
        run_id: int,
        case_id: int,
        mcp_tool: str | None,
        context: dict,
        timeout_hours: float,
    ) -> dict | None:
        """执行 activity（业务步骤）：优先走 MCP 工具，其次走 internal activity"""
        await workflow.execute_activity(
            act.update_run_status,
            args=(run_id, "running", step_id),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        await workflow.execute_activity(
            act.record_step,
            args=(run_id, step_id, step_name, "activity", "running"),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )

        if mcp_tool:
            # 走 MCP 工具调度
            kwargs = _build_mcp_kwargs(step, context, case_id, run_id)
            result = await workflow.execute_activity(
                act.execute_mcp_tool,
                args=(mcp_tool, kwargs),
                start_to_close_timeout=LLM_TIMEOUT,
                retry_policy=NO_RETRY if mcp_tool in NON_IDEMPOTENT_MCP_TOOLS else LLM_RETRY,
            )
        else:
            # 走 internal activity
            internal_act = INTERNAL_ACTIVITY_MAP.get(step_id)
            if internal_act is None:
                raise ValueError(f"步骤 {step_id} 无 mcp_tool 且无 internal activity 映射")
            args = _build_step_args(step, context, case_id, run_id)
            timeout = (
                LLM_TIMEOUT
                if step_id in ("generate_complaint", "generate_defense", "review_complaint_quality")
                else QUICK_TIMEOUT
            )
            result = await workflow.execute_activity(
                internal_act,
                args=tuple(args),
                start_to_close_timeout=timeout,
                retry_policy=LLM_RETRY if timeout == LLM_TIMEOUT else QUICK_RETRY,
            )

        await workflow.execute_activity(
            act.record_step,
            args=(run_id, step_id, step_name, "activity", "success", result),
            start_to_close_timeout=QUICK_TIMEOUT,
            retry_policy=QUICK_RETRY,
        )
        return result  # type: ignore[no-any-return]

    # ── 通用信号 ──

    def _record_gate_result(self, data: dict) -> None:
        """记录一次审批结果（gate/wait 共用），按 data.step_id 路由。"""
        step_id = data.get("step_id", "")
        self._pending_gates[step_id] = GateResult(
            approved=data.get("approved", False),
            comment=data.get("comment", ""),
        )

    @workflow.signal
    async def gate_approved(self, data: dict) -> None:
        """通用 gate/wait 审批信号

        data 必须包含:
          - step_id: 目标步骤 ID
          - approved: bool
          - comment: str (可选)
        """
        self._record_gate_result(data)

    @workflow.signal
    async def confirm_facts_approved(self, data: dict) -> None:
        """按 gate 步骤配置 signal_key 命名的审批信号（行为与 gate_approved 等价）"""
        self._record_gate_result(data)

    @workflow.signal
    async def review_complaint_approved(self, data: dict) -> None:
        """按 gate 步骤配置 signal_key 命名的审批信号（行为与 gate_approved 等价）"""
        self._record_gate_result(data)

    @workflow.query
    def current_state(self) -> dict:
        return {
            "current_gate_step_id": self._current_gate_step_id,
            "pending_gates": {k: v.__dict__ for k, v in self._pending_gates.items()},
        }


def _build_mcp_kwargs(step: dict, context: dict, case_id: int, run_id: int) -> dict:
    """根据步骤 config 和上下文构建 MCP 工具的 kwargs

    约定:
    - case_id 自动注入
    - config 中的 template 变量 {{xxx}} 会从 context 中解析
    - 上一个步骤的输出可通过 previous_step 引用
    """
    cfg = step.get("config") or {}
    kwargs: dict[str, Any] = {"case_id": case_id}

    # 将上一个步骤的输出放入上下文方便引用
    prev_output = context.get("_last_output", {})

    def _resolve_template(val: str) -> str:
        def _replace(m: re.Match) -> str:
            path = m.group(1).strip()
            if path.startswith("previous_step."):
                sub_path = path[len("previous_step.") :]
                result = _resolve_dotted(prev_output, sub_path)
            else:
                result = _resolve_dotted(context, path)
            return str(result) if result is not None else ""

        return re.sub(r"\{\{(.+?)\}\}", _replace, val)

    for key, val in cfg.items():
        if isinstance(val, str):
            kwargs[key] = _resolve_template(val)
        elif isinstance(val, (int, float, bool)):
            kwargs[key] = val

    return kwargs
