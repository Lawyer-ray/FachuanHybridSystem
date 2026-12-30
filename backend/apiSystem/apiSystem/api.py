"""
API 主入口
统一注册所有路由和异常处理
支持 API 版本控制
"""

from __future__ import annotations

import json
from typing import Any

from django.http import HttpRequest, HttpResponse, JsonResponse
from ninja import NinjaAPI
from ninja.renderers import BaseRenderer

# 兼容 django-ninja 1.6 Router API 变更（ninja-extra 仍访问 Router.api）
from ninja_extra.router import Router as NinjaExtraRouter

if not hasattr(NinjaExtraRouter, "api"):
    NinjaExtraRouter.api = None  # type: ignore[attr-defined]

from ninja_jwt.routers.obtain import obtain_pair_router
from ninja_jwt.routers.verify import verify_router

from apps.core.exceptions import register_exception_handlers
from apps.core.infrastructure import (
    HealthChecker,
    ResourceUsage,
    get_resource_status,
    get_resource_usage,
    resource_monitor,
)
from apps.core.infrastructure.throttling import rate_limit_from_settings
from apps.core.security.admin_access import ensure_admin_request
from apps.core.security.auth import JWTOrSessionAuth

# API 版本号
API_VERSION = "1.0.0"


class UTF8JSONRenderer(BaseRenderer):
    """支持中文的 JSON 渲染器（附带 insight 非阻塞白名单响应摘要采集钩子）"""

    media_type = "application/json"

    def render(self, request: Any, data: Any, *, response_status: int) -> str:
        from apps.insight.services.capture import capture_api_response

        capture_api_response(request, data, response_status)
        # 保留 default=str 的日期时间、Decimal 和枚举格式，只移除分隔符空格。
        return json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"))


# ============================================================
# API v1 实例
# ============================================================
# OpenAPI tags 定义（按业务模块排序，含中文描述）
_OPENAPI_TAGS: list[dict[str, str]] = [
    {"name": "系统", "description": "系统信息与健康检查"},
    {"name": "资源监控", "description": "服务器资源使用与监控"},
    {"name": "仪表盘", "description": "工作台仪表盘统计"},
    {"name": "全局搜索", "description": "跨业务全局搜索"},
    {"name": "JWT认证", "description": "JWT 令牌获取与验证"},
    {"name": "认证登录", "description": "用户登录、登出与信息"},
    {"name": "律师管理", "description": "律师信息管理"},
    {"name": "账号凭证", "description": "外部系统账号凭证"},
    {"name": "律所管理", "description": "律师事务所管理"},
    {"name": "团队管理", "description": "律师团队管理"},
    {"name": "客户管理", "description": "客户信息的增删改查"},
    {"name": "客户证件", "description": "客户身份证件管理"},
    {"name": "财产线索", "description": "客户财产线索管理"},
    {"name": "客户导入", "description": "批量导入客户数据"},
    {"name": "客户上传链接", "description": "客户自助上传材料链接"},
    {"name": "案件管理", "description": "案件信息管理"},
    {"name": "案件当事人", "description": "案件当事人管理"},
    {"name": "案件指派", "description": "案件律师指派"},
    {"name": "案件日志", "description": "案件日志记录"},
    {"name": "案件授权", "description": "案件访问授权"},
    {"name": "案件案号", "description": "案件案号管理"},
    {"name": "案由主管机关", "description": "案由与主管机关查询"},
    {"name": "诉讼费计算", "description": "诉讼费用计算器"},
    {"name": "案件文件夹生成", "description": "案件文件夹自动生成"},
    {"name": "案件文件夹绑定", "description": "案件文件夹绑定"},
    {"name": "案件材料", "description": "案件材料管理"},
    {"name": "案件文件夹自动捕获", "description": "案件文件夹自动捕获"},
    {"name": "案件导入", "description": "批量导入案件数据"},
    {"name": "合同管理", "description": "合同信息管理"},
    {"name": "合同收款", "description": "合同收款记录"},
    {"name": "财务统计", "description": "合同财务统计"},
    {"name": "补充协议", "description": "合同补充协议"},
    {"name": "文件夹绑定", "description": "合同文件夹绑定"},
    {"name": "文件夹自动捕获", "description": "合同文件夹自动捕获"},
    {"name": "合同审查", "description": "AI 合同审查"},
    {"name": "回传件核对", "description": "回传件与原件差异核对"},
    {"name": "文件模板", "description": "文档模板管理"},
    {"name": "文件夹模板", "description": "文件夹模板管理"},
    {"name": "替换词", "description": "文档占位符/替换词管理"},
    {"name": "文档生成", "description": "基于模板生成文档"},
    {"name": "诉讼文书生成", "description": "AI 辅助诉讼文书生成"},
    {"name": "授权委托材料生成", "description": "授权委托书材料生成"},
    {"name": "财产保全材料生成", "description": "财产保全材料生成"},
    {"name": "续封申请书", "description": "财产保全续封申请书生成"},
    {"name": "案件模板下载", "description": "案件模板文件下载"},
    {"name": "外部模板", "description": "外部文档模板管理"},
    {"name": "证据管理", "description": "证据材料管理"},
    {"name": "案件材料整理", "description": "案件证据材料分类整理"},
    {"name": "模拟庭审", "description": "AI 模拟庭审"},
    {"name": "案例检索", "description": "法律案例检索"},
    {"name": "域外法查明", "description": "东盟域外法条查明与核验"},
    {"name": "梳理聊天记录", "description": "聊天记录梳理与导出"},
    {"name": "买卖纠纷计算", "description": "买卖合同纠纷利息计算"},
    {"name": "LPR利率", "description": "LPR 利率查询"},
    {"name": "法院短信处理", "description": "法院短信解析与处理"},
    {"name": "文书送达自动下载", "description": "法院文书自动下载"},
    {"name": "财产保全询价", "description": "财产保全询价查询"},
    {"name": "财产保全日期识别", "description": "财产保全日期 AI 识别"},
    {"name": "一张网立案", "description": "一张网在线立案"},
    {"name": "一张网担保", "description": "一张网担保信息查询"},
    {"name": "OA立案", "description": "OA 系统自动立案"},
    {"name": "OA盖章", "description": "OA 系统文书盖章申请"},
    {"name": "OA归档", "description": "OA 系统文书归档"},
    {"name": "要素式转换", "description": "传统文书转要素式文书"},
    {"name": "LLM 服务", "description": "大语言模型服务接口"},
    {"name": "性能监控", "description": "自动化性能监控"},
    {"name": "文档处理", "description": "文档内容提取与处理"},
    {"name": "文档解析", "description": "文档版面解析（MinerU / Textin）"},
    {"name": "DOC 转 DOCX", "description": "DOC 文档转 DOCX"},
    {"name": "自动命名", "description": "AI 自动文件命名"},
    {"name": "AI工具", "description": "AI 集成工具接口"},
    {"name": "验证码识别", "description": "验证码 AI 识别"},
    {"name": "图片旋转", "description": "图片旋转校正"},
    {"name": "发票识别", "description": "发票 OCR 识别"},
    {"name": "法院文书识别", "description": "法院文书 AI 识别"},
    {"name": "PDF 拆解", "description": "PDF 文件拆分"},
    {"name": "批量打印", "description": "批量打印管理"},
    {"name": "故事可视化", "description": "案件故事可视化"},
    {"name": "企业数据查询", "description": "企业工商信息查询"},
    {"name": "重要日期提醒", "description": "案件重要日期提醒"},
    {"name": "收件箱", "description": "消息收件箱"},
    {"name": "快递查询", "description": "快递物流轨迹查询"},
    {"name": "任务队列", "description": "后台任务队列查询"},
    {"name": "案件工作人员", "description": "案件工作人员联系方式管理"},
    {"name": "社交登录", "description": "微信/Google 等社交平台登录"},
    {"name": "工作流引擎", "description": "诉讼工作流管理与审批"},
    {"name": "微信来件", "description": "客户微信文件自动入卷与合同审查"},
]

from django.conf import settings as django_settings

api_v1 = NinjaAPI(
    title="法穿SI Copilot API",
    version=API_VERSION,
    description="律师事务所案件、合同、客户管理系统",
    urls_namespace="api_v1",
    renderer=UTF8JSONRenderer(),
    servers=[{"url": "/", "description": "当前服务器"}],
    openapi_extra={"tags": _OPENAPI_TAGS},
    # 生产环境禁用交互式 API 文档，防止信息泄露
    docs_url=None if not getattr(django_settings, "DEBUG", False) else "/docs",
    openapi_url=None if not getattr(django_settings, "DEBUG", False) else "/openapi.json",
)

# 注册全局异常处理器
register_exception_handlers(api_v1)

# ============================================================
# 注册应用路由
# ============================================================


def _register_app_routers() -> None:
    from ninja import Router

    from apps.automation.api import router as automation_router

    court_filing_router: Router | None = None
    court_guarantee_router: Router | None = None
    try:
        from plugins.court_automation.filing.api_endpoint import router as _filing_r

        court_filing_router = _filing_r
    except ImportError:
        pass
    try:
        from plugins.court_automation.guarantee.api_endpoint import router as _guarantee_r

        court_guarantee_router = _guarantee_r
    except ImportError:
        pass
    from apps.batch_printing.api import router as batch_printing_router
    from apps.cases.api import router as cases_router
    from apps.chat_records.api import router as chat_records_router
    from apps.client.api import router as client_router
    from apps.contacts.api import router as contacts_router
    from apps.contract_review.api.review_api import router as contract_review_router
    from apps.contracts.api import router as contracts_router
    from apps.core.api import router as config_router
    from apps.core.api.ninja_llm_api import llm_router
    from apps.doc_verify.api import artifact_router as doc_verify_artifact_router
    from apps.doc_verify.api import policy_router as doc_verify_policy_router
    from apps.doc_verify.api import router as doc_verify_router
    from apps.document_recognition.api import router as document_recognition_router
    from apps.documents.api import (
        authorization_material_router,
        case_template_download_router,
        document_router,
        external_template_router,
        folder_template_router,
        generation_router,
        litigation_generation_router,
        placeholder_router,
        preservation_materials_router,
        preservation_renewal_router,
    )
    from apps.enterprise_data.api import router as enterprise_data_router
    from apps.evidence.api import evidence_case_router, evidence_router
    from apps.finance_doc_sorting.api import router as finance_doc_sorting_router
    from apps.image_rotation.api import router as image_rotation_router
    from apps.invoice_recognition.api import router as invoice_recognition_router
    from apps.legal_research.api import foreign_law_router
    from apps.legal_research.api import router as legal_research_router
    from apps.litigation_ai.api.litigation_api import router as litigation_router
    from apps.litigation_ai.api.mock_trial_api import router as mock_trial_router
    from apps.message_hub.api import router as inbox_router
    from apps.onlyoffice.api.demo_api import router as onlyoffice_demo_router
    from apps.onlyoffice.api.onlyoffice_api import router as onlyoffice_router
    from apps.organization.api import router as organization_router
    from apps.pdf_splitting.api import router as pdf_splitting_router
    from apps.reminders.api import router as reminders_router
    from apps.story_viz.api import router as story_viz_router
    from apps.wechat_intake.api import router as wechat_intake_router

    api_v1.add_router("/config", config_router)
    api_v1.add_router("/llm", llm_router)
    api_v1.add_router("/organization", organization_router, auth=JWTOrSessionAuth())
    api_v1.add_router("/client", client_router, auth=JWTOrSessionAuth())
    api_v1.add_router("/cases", cases_router, auth=JWTOrSessionAuth())
    api_v1.add_router("/contacts", contacts_router, auth=JWTOrSessionAuth())
    api_v1.add_router("/contracts", contracts_router, auth=JWTOrSessionAuth())
    api_v1.add_router("/automation", automation_router, auth=JWTOrSessionAuth())
    api_v1.add_router("/image-rotation", image_rotation_router, auth=JWTOrSessionAuth())
    api_v1.add_router("/invoice-recognition", invoice_recognition_router, auth=JWTOrSessionAuth())
    api_v1.add_router("/document-recognition", document_recognition_router, auth=JWTOrSessionAuth())
    api_v1.add_router("/pdf-splitting", pdf_splitting_router, auth=JWTOrSessionAuth())
    api_v1.add_router("/doc-verify", doc_verify_router, auth=JWTOrSessionAuth(), tags=["回传件核对"])
    api_v1.add_router("/doc-verify", doc_verify_artifact_router, auth=JWTOrSessionAuth(), tags=["回传件核对"])
    api_v1.add_router("/doc-verify", doc_verify_policy_router, auth=JWTOrSessionAuth(), tags=["回传件核对"])
    api_v1.add_router("/batch-printing", batch_printing_router, auth=JWTOrSessionAuth())
    api_v1.add_router("/story-viz", story_viz_router, auth=JWTOrSessionAuth())
    api_v1.add_router("/enterprise-data", enterprise_data_router, auth=JWTOrSessionAuth(), tags=["企业数据查询"])
    api_v1.add_router("/reminders", reminders_router)
    api_v1.add_router("/inbox", inbox_router)
    # 客户上传链接公开端点：无登录，token（X-Upload-Token 头）即凭证，
    # 端点各自 auth=None + 限流（见 apps/message_hub/api/public_upload_api.py）
    from apps.message_hub.api.public_upload_api import router as public_upload_router

    api_v1.add_router("/public", public_upload_router, tags=["客户上传链接"])
    api_v1.add_router("/chat-records", chat_records_router, tags=["梳理聊天记录"])
    # router 自带 JWTOrSessionAuth；/file 与 /callback 端点在自身装饰器上 auth=None
    api_v1.add_router("/onlyoffice", onlyoffice_router)
    # 演示域（demo-session / demo/<sid>/file / demo/<sid>/evidence）：
    # 只读写 MEDIA_ROOT 下的会话副本，不进入任何真实业务域
    api_v1.add_router("/onlyoffice", onlyoffice_demo_router)

    # 文档工作面：以「项目文件夹里的那一份文件」为坐标的写通道。
    # 与 /contract-review/direct-edit 的区别：不要 task_id、不产生第二份产物 docx。
    from apps.doc_workspace.api.review_api import router as doc_workspace_review_router
    from apps.doc_workspace.api.snapshot_api import router as doc_workspace_snapshot_router
    from apps.doc_workspace.api.write_api import router as doc_workspace_write_router

    api_v1.add_router("/doc-workspace", doc_workspace_write_router)
    api_v1.add_router("/doc-workspace", doc_workspace_snapshot_router)
    api_v1.add_router("/doc-workspace", doc_workspace_review_router)

    from apps.express_query.api import router as express_query_router

    api_v1.add_router("/express-query", express_query_router, auth=JWTOrSessionAuth(), tags=["快递查询"])

    from apps.core.api.task_queue_api import router as task_queue_router

    api_v1.add_router("/task-queue", task_queue_router, auth=JWTOrSessionAuth(), tags=["任务队列"])

    api_v1.add_router("/documents", document_router, tags=["文件模板"])
    api_v1.add_router("/documents", folder_template_router, tags=["文件夹模板"])
    api_v1.add_router("/documents", placeholder_router, tags=["替换词"])
    api_v1.add_router("/documents", generation_router, tags=["文档生成"])
    api_v1.add_router("/documents", litigation_generation_router, tags=["诉讼文书生成"])
    api_v1.add_router("/documents", authorization_material_router, tags=["授权委托材料生成"])
    api_v1.add_router("/documents", preservation_materials_router, tags=["财产保全材料生成"])
    # 前缀必须带在挂载点上：router 内部路径是 /extract、/render、/records，
    # 少了这一段会变成 /documents/extract，与前端和 MCP 工具的地址对不上（静默 404）
    api_v1.add_router("/documents/preservation-renewal", preservation_renewal_router, tags=["续封申请书"])
    api_v1.add_router("/documents", case_template_download_router, tags=["案件模板下载"])
    api_v1.add_router("/documents/external-templates", external_template_router, tags=["外部模板"])
    api_v1.add_router("/evidence", evidence_router, tags=["证据管理"])
    # 同前缀第二条 router：读清单/明细 + 明细增删改 + 体检（apps/evidence/api/evidence_case_api.py）。
    # 拆开而不并入 evidence_router，是为了让「旧 3 个端点不动」与「新读写面」各自可回滚。
    api_v1.add_router("/evidence", evidence_case_router, tags=["证据管理"])
    api_v1.add_router("/evidence-sorting", finance_doc_sorting_router, tags=["案件材料整理"])
    api_v1.add_router("/litigation", litigation_router, auth=JWTOrSessionAuth(), tags=["诉讼文书生成"])
    api_v1.add_router("/mock-trial", mock_trial_router, auth=JWTOrSessionAuth(), tags=["模拟庭审"])
    api_v1.add_router("/contract-review", contract_review_router, auth=JWTOrSessionAuth(), tags=["合同审查"])
    api_v1.add_router("/wechat-intake", wechat_intake_router, auth=JWTOrSessionAuth(), tags=["微信来件"])

    from apps.contract_review.api.format_api import router as format_normalize_router

    api_v1.add_router("/contract-review/format", format_normalize_router, auth=JWTOrSessionAuth(), tags=["合同审查"])

    # 划词直改：框选一段 + 说一句要求 → 出候选 → 采纳落成 Word 修订。
    # 与 /contract-review 的「任务式审查」不是同一套逻辑（无立场、无全篇扫、无报告），
    # 所以单独挂一个前缀，避免被误以为要传 task_id。
    from apps.contract_review.api.direct_edit_api import router as direct_edit_router

    api_v1.add_router("/contract-review/direct-edit", direct_edit_router, auth=JWTOrSessionAuth(), tags=["合同审查"])
    api_v1.add_router("/legal-research", legal_research_router, auth=JWTOrSessionAuth(), tags=["案例检索"])

    # 东盟域外法查明（BARLC）：/legal-research/foreign-law/{verify,search,countries}。
    # 只读端点，router 自带 JWTOrSessionAuth；供前端「核验法条」按钮直调，
    # 底层即 MCP 的 asean_law_* 工具，出参原样透出。
    api_v1.add_router("/legal-research/foreign-law", foreign_law_router, auth=JWTOrSessionAuth(), tags=["域外法查明"])

    from apps.document_parsing.api import router as document_parsing_router
    from apps.document_parsing.api import webhook_router as document_parsing_webhook_router

    api_v1.add_router("/document-parsing", document_parsing_router, auth=JWTOrSessionAuth(), tags=["文档解析"])

    # 云端（MinerU / Textin）完成回调：外部服务调不到也拿不到 JWT，所以必须单独
    # 一个 auth=None 的 router —— 上一行的挂载级 auth 会覆盖端点上的 auth=None，
    # 混进同一个 router 就永远打不进来。安全边界由签名校验承担。
    api_v1.add_router("/document-parsing", document_parsing_webhook_router, auth=None, tags=["文档解析"])

    from apps.oa_filing.api.filing_api import router as oa_filing_router

    api_v1.add_router("/oa-filing", oa_filing_router, auth=JWTOrSessionAuth(), tags=["OA立案"])

    from apps.doc_convert.api import router as doc_convert_router

    api_v1.add_router("/doc-convert", doc_convert_router, auth=JWTOrSessionAuth(), tags=["要素式转换"])

    from apps.oa_filing.api.client_import_api import router as client_import_router

    # client_import_router 内部路径已包含 /client-import，前缀保持空避免变成 /client-import/client-import
    api_v1.add_router("", client_import_router, auth=JWTOrSessionAuth(), tags=["客户导入"])

    from apps.oa_filing.api.case_import_api import router as case_import_router

    # case_import_router 内部路径已包含 /case-import，前缀保持空避免变成 /case-import/case-import
    api_v1.add_router("", case_import_router, auth=JWTOrSessionAuth(), tags=["案件导入"])

    from apps.oa_filing.api.stamp_api import router as stamp_router

    api_v1.add_router("/oa-stamp", stamp_router, auth=JWTOrSessionAuth(), tags=["OA盖章"])

    from apps.oa_filing.api.archive_api import router as archive_router

    api_v1.add_router("/oa-archive", archive_router, auth=JWTOrSessionAuth(), tags=["OA归档"])

    # LPR金融工具
    from apps.finance.api.lpr_api import router as lpr_router

    api_v1.add_router("/lpr", lpr_router, auth=JWTOrSessionAuth(), tags=["LPR利率"])

    from apps.core.api.search_api import router as search_router

    api_v1.add_router("/search", search_router, auth=JWTOrSessionAuth(), tags=["全局搜索"])

    from apps.core.api.dashboard_api import router as dashboard_router

    api_v1.add_router("/dashboard", dashboard_router, auth=JWTOrSessionAuth(), tags=["仪表盘"])

    # 短时下载票据签发（安全审计 M-2：JWT 退出 ?token= 后的替代凭证）
    from apps.core.api.download_ticket_api import router as download_ticket_router

    api_v1.add_router("", download_ticket_router, auth=JWTOrSessionAuth())

    from apps.agent.api import router as agent_router

    api_v1.add_router("/agent", agent_router)

    # Agent 记忆工具面(mcp_server agent_memory)的后端端点:工具调
    # /agent/memory/*,router 不注册则 5 个工具运行时静默 404(契约门禁
    # test_rest_path_contract / test_output_contract 报红即此因)。
    from apps.agent.api.memory_api import router as agent_memory_router

    api_v1.add_router("/agent/memory", agent_memory_router)

    from apps.insight.api import router as insight_router

    api_v1.add_router("/insight", insight_router)

    from apps.doc_converter.api import router as doc_converter_router

    api_v1.add_router("/doc-converter", doc_converter_router, auth=JWTOrSessionAuth(), tags=["DOC 转 DOCX"])

    if court_filing_router is not None:
        api_v1.add_router("/court-filing", court_filing_router, auth=JWTOrSessionAuth(), tags=["一张网立案"])
    if court_guarantee_router is not None:
        api_v1.add_router("/court-guarantee", court_guarantee_router, auth=JWTOrSessionAuth(), tags=["一张网担保"])

    from apps.social_auth.api import router as social_auth_router

    api_v1.add_router("/social", social_auth_router, tags=["社交登录"])

    from apps.workflow.api.workflow_api import router as workflow_router

    api_v1.add_router("/workflow", workflow_router, auth=JWTOrSessionAuth(), tags=["工作流引擎"])

    from apps.core.api.browser_capabilities_api import router as browser_capabilities_router
    from apps.core.api.browser_takeover_api import router as browser_takeover_router

    api_v1.add_router("/browser-capabilities", browser_capabilities_router, auth=JWTOrSessionAuth(), tags=["系统"])
    api_v1.add_router("/browser-takeover", browser_takeover_router, auth=JWTOrSessionAuth(), tags=["系统"])


# 防止 uvicorn reload 导致重复注册 - 在 api_v1 对象上设置标志
def _ensure_routers_registered() -> None:
    if getattr(api_v1, "_routers_registered", False):
        return
    api_v1._routers_registered = True  # type: ignore[attr-defined]
    _register_app_routers()


_ensure_routers_registered()

# JWT 认证路由
api_v1.add_router("/token", router=obtain_pair_router, tags=["JWT认证"])
api_v1.add_router("/token", router=verify_router, tags=["JWT认证"])

# ============================================================
# 系统端点
# ============================================================


@api_v1.get("/", tags=["系统"])
def api_root(request: HttpRequest) -> dict[str, str]:
    """API 根路径，返回基本信息"""
    return {
        "message": "法律事务管理系统 API",
        "version": API_VERSION,
        "docs": "/api/v1/docs",
    }


@api_v1.get("/health", tags=["系统"])
def health_check(request: HttpRequest) -> dict[str, Any]:
    """
    健康检查端点
    返回系统整体健康状态
    """
    health = HealthChecker.get_system_health(include_details=False)
    # 安全审计（2026-10-19）：端点保持无认证（探针常无凭证调用），输出最小化——
    # to_dict 默认剥离 diagnostic_info/system_info，message 换固定短句，
    # 不再泄露 Redis 连接串、DB 拓扑与原始异常串
    return health.to_dict(include_details=False)


@api_v1.get("/health/detail", tags=["系统"], auth=JWTOrSessionAuth())
def health_check_detail(request: HttpRequest) -> dict[str, Any]:
    """
    详细健康检查端点
    返回包含磁盘空间等详细信息的健康状态
    """
    ensure_admin_request(request, message="无权限访问健康检查详情", code="PERMISSION_DENIED")

    health = HealthChecker.get_system_health(include_details=True)
    # 安全审计（2026-10-19）：详情端点已挂管理员认证，内部排障保留完整 diagnostic_info
    return health.to_dict(include_details=True)


@api_v1.get("/health/live", tags=["系统"])
def liveness_probe(request: HttpRequest) -> dict[str, Any]:
    """
    存活探针 (Kubernetes liveness probe)
    仅检查应用是否运行
    """
    return HealthChecker.liveness_check()


@api_v1.get("/health/ready", tags=["系统"])
def readiness_probe(request: HttpRequest) -> HttpResponse:
    """
    就绪探针 (Kubernetes readiness probe)
    检查应用是否可以接收流量
    """
    # 未就绪必须回 503（K8s / 负载均衡据此摘流量），ninja 默认会把 dict 渲染成 200；
    # 两个分支都直接构造 HttpResponse，JSON body 形状因此保持一致。
    result = HealthChecker.readiness_check()
    status_code = 200 if result.get("status") == "ready" else 503
    return HttpResponse(
        json.dumps(result, ensure_ascii=False),
        content_type="application/json",
        status=status_code,
    )


# ============================================================
# 资源监控端点
# Requirements: 4.1, 4.2, 4.3, 4.4
# ============================================================


def _require_admin(request: HttpRequest) -> None:
    """检查当前用户是否为管理员，非管理员抛出 PermissionDenied"""
    ensure_admin_request(request, message="无权限访问资源监控", code="PERMISSION_DENIED")


@api_v1.get("/resource/status", tags=["资源监控"], auth=JWTOrSessionAuth())
def resource_status(request: HttpRequest) -> dict[str, Any]:
    """
    获取资源状态
    Requirements: 4.1, 4.2, 4.3, 4.4 - 资源监控和状态查询
    """
    _require_admin(request)
    return get_resource_status()


@api_v1.get("/resource/usage", tags=["资源监控"], auth=JWTOrSessionAuth())
def resource_usage(request: HttpRequest) -> dict[str, Any]:
    """
    获取资源使用情况
    Requirements: 4.1, 4.2 - 资源使用情况查询
    """
    _require_admin(request)
    usage: ResourceUsage | None = get_resource_usage()
    if usage:
        return {
            "cpu_percent": usage.cpu_percent,
            "memory_percent": usage.memory_percent,
            "memory_used_mb": usage.memory_used_mb,
            "memory_total_mb": usage.memory_total_mb,
            "disk_percent": usage.disk_percent,
            "disk_used_gb": usage.disk_used_gb,
            "disk_total_gb": usage.disk_total_gb,
            "timestamp": usage.timestamp.isoformat(),
        }
    return {"error": "Resource monitoring not available"}


@api_v1.get("/resource/recommendations", tags=["资源监控"], auth=JWTOrSessionAuth())
def resource_recommendations(request: HttpRequest) -> dict[str, Any]:
    """
    获取资源优化建议
    Requirements: 4.1, 4.2 - 动态资源分配建议
    """
    _require_admin(request)
    return resource_monitor.get_resource_recommendations()


@api_v1.get("/resource/health", tags=["资源监控"], auth=JWTOrSessionAuth())
def resource_health(request: HttpRequest) -> dict[str, Any]:
    """
    资源健康检查（用于外部监控系统）
    Requirements: 4.3, 4.4 - 资源健康状态检查
    """
    _require_admin(request)
    return resource_monitor.check_resource_health()


@api_v1.get("/resource/metrics", tags=["资源监控"], auth=JWTOrSessionAuth())
@rate_limit_from_settings("EXPORT", by_user=True)
def resource_metrics(request: HttpRequest, window_minutes: int = 10, top: int = 10) -> dict[str, Any]:
    _require_admin(request)
    from apps.core.telemetry.metrics import snapshot

    return snapshot(window_minutes=int(window_minutes or 10), top=int(top or 10))


@api_v1.get("/resource/metrics/prometheus", tags=["资源监控"], auth=JWTOrSessionAuth())
@rate_limit_from_settings("EXPORT", by_user=True)
def resource_metrics_prometheus(request: HttpRequest, window_minutes: int = 10) -> HttpResponse:
    _require_admin(request)
    from apps.core.telemetry.metrics import snapshot_prometheus

    payload = snapshot_prometheus(window_minutes=int(window_minutes or 10))
    return HttpResponse(payload, content_type="text/plain; version=0.0.4; charset=utf-8")


# 兼容性别名
api = api_v1
