"""法律任务到工具的弱先验。仅给 SDK 已过滤的候选打分，绝不新增工具或执行操作。"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

# 先写意图再排工具；第一项是最直接的操作，其后是常一起用的步骤。
_INTENTS = tuple(
    (re.compile(pattern), names.split())
    for pattern, names in (
        (r"诉讼费|受理费|法院.{0,6}收费|打官司.{0,8}(?:交|收费|多少钱)|起诉.{0,5}费用", "calculate_litigation_fee"),
        (r"利息|计息|利率|lpr", "calculate_interest get_latest_lpr_rate"),
        (r"结案.{0,9}(?:缺|材料|齐)|归档.{0,6}(?:清单|缺|检查|核对)", "get_archive_checklist"),
        (
            r"改写|修订痕迹|选中.{0,6}改|这段.{0,6}(?:改|润色)|替换原文",
            "rewrite_folder_file propose_write_patch apply_document_revisions",
        ),
        (r"审查合同|合同审查|审一[审下]|合同.{0,7}(?:风险|不利|漏洞)", "review_folder_file list_document_findings"),
        (r"提前.{0,6}(?:叫|通知|提醒)|提醒我|到时.{0,6}叫我|创建提醒|设.{0,4}提醒", "create_new_reminder"),
        (r"开庭时间|举证期限|快到期|本周排期|哪天开庭", "list_upcoming_deadlines list_reminders_by_target"),
        (r"授权(?:委托)?书|委托手续", "download_power_of_attorney download_authorization_package"),
        (r"所函|律师事务所函|律所.{0,3}出函", "download_authority_letter"),
        (r"股东|持股|谁.{0,5}出.{0,3}(?:钱|资)|出资人", "get_company_shareholders search_companies"),
        (r"被执行|公司.{0,6}(?:诉讼|风险|涉诉)|失信", "get_company_risks search_companies"),
        (r"核.{0,9}(?:法条|引用|案号)|法条.{0,8}(?:核查|引错|有效|过期)", "verify_citations check_law_references"),
        (r"类案|相似判决|判例|裁判观点", "capability_search create_research_task list_research_results"),
        (r"到账.{0,5}(?:记|录)|(?:记|录|新增|登记).{0,5}(?:收款|回款|到账)", "create_payment list_payments"),
        (
            r"续[封冻保].{0,4}申请|(?:写|出|生成).{0,6}续[封冻保]",
            "render_renewal_application extract_renewal_draft resolve_renewal_window",
        ),
        (r"(?:查封|保全|冻结|续封|续保).{0,12}(?:到期|期限|哪天|多久)", "resolve_renewal_window list_renewal_records"),
        (r"提取.{0,5}(?:续封|冻结)|续封要素", "extract_renewal_draft update_renewal_draft"),
        (r"续封.{0,8}(?:历史|留痕|记录|找回)|之前.{0,4}续封|找回.{0,6}稿子", "list_renewal_records"),
        (r"(?:浏览|列出).{0,6}文件夹|目录.{0,5}哪些文件", "list_folder_files"),
        (r"读.{0,8}(?:文件夹|目录|引用文件)|文件夹.{0,6}原文", "read_folder_file"),
        (r"(?:新?增|添加|追加).{0,4}案件当事人|本案.{0,3}加.{0,2}(?:被告|原告)|客户加入案件", "add_case_party"),
        (r"提醒日历|按月看日历|月.{0,6}提醒|月日程表", "get_reminder_calendar"),
        (r"拆分|拆开|拆成.{0,4}(?:份|文件)", "create_pdf_split_job"),
    )
)


def intent_weights(query: str) -> dict[str, int]:
    scores: dict[str, int] = {}
    text = query[:1500].lower()
    for pattern, names in _INTENTS:
        if pattern.search(text):
            for pos, name in enumerate(names):
                scores[name] = max(scores.get(name, 0), (60, 22, 14)[pos])
    return scores


@lru_cache(maxsize=1024)
def _schema_cost(name: str, desc: str, schema: str) -> int:
    from .pydantic_ai_history import estimate_text_tokens

    return estimate_text_tokens(name + desc + schema)


def request_tool_tokens(parameters: Any, discovered: set[str] | None = None) -> int:
    """使用本次 SDK 实际准备的定义（含 search_tools、已加载长尾及结构化输出）。"""
    import json

    # before_model_request 在 provider 的 prepare_request 之前，SDK 仍持有整个检索库。
    revealed = set(getattr(parameters, "revealed_tool_names", ())) | (discovered or set())
    tools = [*getattr(parameters, "function_tools", ()), *getattr(parameters, "output_tools", ())]
    return sum(
        _schema_cost(
            tool.name,
            tool.description or "",
            json.dumps(tool.parameters_json_schema, ensure_ascii=False, separators=(",", ":"), default=str),
        )
        for tool in tools
        if not tool.defer_loading or tool.name in revealed
    )
