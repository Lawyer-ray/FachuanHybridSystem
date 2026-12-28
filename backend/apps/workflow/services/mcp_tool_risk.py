"""工作流 ``mcp_tool`` 步骤的风险分级辅助（安全审计 P2）。

背景：Temporal 活动里没有审批弹窗。旧实现 ``execute_mcp_tool`` 直接调用
``mcp_server`` 的工具函数，**不经过** ``tool_approval_gate`` / ``request_approval``
的 ``classify_risk`` —— 只要模板里编排了一个高危工具（如 ``execute_guarantee``
``submit_court_sms`` ``execute_court_filing``），工作流就会无人值守地自动执行它，
Human-in-the-loop 的审批闸门被绕空。

取舍（最小可行、不引入弹窗）：
- **模板写入端**（``WorkflowTemplateService.validate_steps_for_user``）：任何
  HIGH / CRITICAL 的 ``mcp_tool`` 步骤，除超管限定外，还必须在步骤 config 里
  显式设置 ``allow_dangerous=true``，否则拒绝保存；显式确认时记审计日志。
- **执行端**（``activities.execute_mcp_tool``）：按同一份 ``classify_risk`` 再判
  一次，HIGH / CRITICAL 且未显式确认 → 抛非重试的 ``ApplicationError`` 拒绝执行。
  防止存量模板 / 遗漏校验的写入入口把高危工具调度出去（纵深防御）。

为什么用「显式确认 + 审计」而不是「一律禁掉」：``step_registry`` 里的既有步骤
（``execute_guarantee`` / ``submit_court_sms``）本身就是 HIGH；一律禁掉会让这类
业务工作流不可用。显式确认只允许超管写、且模板/执行两侧都留痕，比静默自动执行
可审计得多。
"""

from __future__ import annotations

from typing import Any

#: 步骤 config 里显式确认高危工具可被工作流自动执行的键（仅超管可写模板）。
CONFIG_ALLOW_DANGEROUS = "allow_dangerous"

#: 需要显式确认的风险等级（与 ``tool_approval_gate`` 的需人工审批口径一致）。
_DANGEROUS_LEVELS = ("high", "critical")


def classify_workflow_mcp_tool(tool_name: str, tool_args: dict[str, Any] | None = None) -> tuple[str, str, bool]:
    """判定工作流步骤所用 MCP 工具的风险等级。

    返回 ``(risk_value, risk_label, is_dangerous)``。复用审批闸门的权威分级
    （``classify_risk``：名字黑名单 + 参数敏感字段 + MCP 注解三层取较大者），
    不另起一套容易漂移的规则。

    懒导入 ``apps.agent`` / ``mcp_server``：本模块在模板校验与 Temporal 活动里
    都会被调用，import 期不应把 mcp_server 注册表一并拉起。
    """
    from apps.agent.services.approval.risk import classify_risk

    level = classify_risk(tool_name, tool_args)
    return str(level.value), str(level.label), str(level.value) in _DANGEROUS_LEVELS


def is_dangerous_acknowledged(config: Any) -> bool:
    """步骤 config 是否显式确认 ``allow_dangerous=true``（必须严格等于 True）。"""
    return isinstance(config, dict) and config.get(CONFIG_ALLOW_DANGEROUS) is True
