"""固定中文问法的离线召回评测。无模型、无业务调用；排名不是任务完成率。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from django.core.management.base import BaseCommand, CommandError

# 操作目标与问法分开维护；混合短词、口语、长句、容易误选邻近工具的任务。
QUERIES = {
    "calculate_litigation_fee": "打官司要交多少钱|诉讼费|案件受理费|起诉费用|法院怎么收费",
    "calculate_interest": "欠款利息怎么算|计算利息|按贷款市场报价利率计息|按LPR核算|算逾期利息",
    "get_archive_checklist": "结案还缺哪些材料|归档清单|归档查缺漏|检查归档完成情况|归档前核对一下",
    "rewrite_folder_file": "把这段改成对我方更有利的表述|改写|保留修订痕迹|帮我替换原文|把选中的文字改一下",
    "create_new_reminder": "到时候提前叫我一声|创建提醒|开庭前提醒我|提前三天通知我|设置付款提醒",
    "download_power_of_attorney": "给我出一份授权书|授权委托书|下载单个客户授权委托书|办委托手续|给当事人开授权书",
    "get_company_shareholders": "这家公司谁出的钱|股东|查持股比例|这家公司都有谁出资|查出资人",
    "verify_citations": "核一下这几个法条有没有引错|法条核查|检查法条和案号引用|核对法律引用|这条法条是否有效",
    "create_payment": "把这笔到账记上|新增收款|登记回款|收款记录录入|记一笔收款",
    "render_renewal_application": "帮我写个续封申请|续封申请书|生成续冻文书|出一份续封材料|把续封申请导出Word",
    "download_authority_letter": "所函|律师事务所函|下载所函|律所出函|开具所函",
    "review_folder_file": "审查合同|帮我审一下这份合同|合同有哪些风险|合同审查|找出合同里的不利条款",
    "resolve_renewal_window": "续保期限|冻结多久|查封哪天到期|保全快到期了|算冻结止日",
    "get_company_risks": "对方公司有没有被执行过|企业风险|是否失信|看看公司涉诉情况|周边风险",
    "create_pdf_split_job": "拆分PDF|帮我把这份扫描件拆开|拆成几个文件|按页拆分|创建PDF拆解任务",
    "list_folder_files": "列出文件夹|案件目录有哪些文件|浏览文件夹|列出文件夹内的内容|列出合同文件夹所有文件",
    "read_folder_file": "读取文件夹文件|读合同目录里的正文|读取合同绑定文件夹的文件|读一下引用文件|查看文件夹中的文书原文",
    "add_case_party": "添加案件当事人|给本案加被告|新增案件当事人|把客户加入案件|追加案件当事人",
    "get_reminder_calendar": "提醒日历|本月日程表|整月提醒|按月看日历|查一下每个月有哪些提醒",
    "list_renewal_records": "续封历史|查续封申请留痕|续封记录|找回上次生成的稿子|之前的续封申请书在哪",
}


def evaluate_retrieval() -> tuple[int, int, list[str]]:
    from pydantic_evals import Case, Dataset

    from apps.agent.backends.pydantic_ai_backend import TOOL_SEARCH_MAX_RESULTS
    from apps.agent.backends.pydantic_ai_mcp import BLOCKED_TOOL_NAMES, is_direct_tool, search_legal_tools
    from mcp_server.server import mcp
    from mcp_server.tool_face import tool_face_from_mcp

    tools = [
        SimpleNamespace(name=t["name"], description=t["description"])
        for t in tool_face_from_mcp(mcp)
        if t["name"] not in BLOCKED_TOOL_NAMES and not is_direct_tool(t["name"])
    ]
    cases: list[Case[str, list[str], str]] = [
        Case(name=f"{target}-{i}", inputs=query, metadata=target)
        for target, queries in QUERIES.items()
        for i, query in enumerate(queries.split("|"), 1)
    ]

    def rank(text: str) -> list[str]:
        return search_legal_tools(None, [text], tools)[:TOOL_SEARCH_MAX_RESULTS]

    report = Dataset(name="legal_tool_retrieval", cases=cases).evaluate_sync(rank, progress=False, max_concurrency=1)
    if len(report.cases) != len(cases):
        raise CommandError("检索执行失败，不能将缺失样本计为通过")
    misses = [str(item.name) for item in report.cases if item.metadata not in item.output]
    first = sum(1 for item in report.cases if item.output and item.output[0] == item.metadata)
    return len(cases), first, misses


class Command(BaseCommand):
    help = "用 Pydantic Evals 在当前 MCP 注册表上离线评测中文工具检索，不触发模型或业务操作"

    def handle(self, *args: Any, **options: Any) -> None:
        total, first, misses = evaluate_retrieval()
        self.stdout.write(f"Top 1: {first}/{total} · Top 12: {total - len(misses)}/{total}")
        if misses:
            self.stdout.write("未召回：" + "、".join(misses))
