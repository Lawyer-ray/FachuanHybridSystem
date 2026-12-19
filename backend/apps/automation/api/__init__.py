"""
Automation App API 模块
"""

import logging

from ninja import Router

from .auto_namer_api import router as auto_namer_router
from .automation_report_api import router as automation_report_router
from .captcha_manual_api import router as captcha_manual_router
from .captcha_recognition_api import router as captcha_recognition_router
from .court_sms_api import router as court_sms_router
from .court_sms_collect_api import router as court_sms_collect_router
from .document_processor_api import router as document_processor_router
from .main_api import router as main_router

logger = logging.getLogger("apps.automation")

try:
    from plugins.court_automation.preservation_quote.api_endpoint import router as preservation_quote_router
except ImportError as exc:
    # b-0039-f6（2026-12-19 全仓审计）：原实现裸 `except ImportError: ... = None`，异常被丢弃
    # 且本模块无 logger —— 插件已 checkout 但自身依赖/符号坏掉时，这组端点静默从路由表与
    # OpenAPI 消失、无处归因。插件未装仍不阻断启动，但必须留下异常；口径同 MCP 侧 S01-10。
    logger.warning("REST 路由「财产保全询价」导入失败，该组端点不注册：%s", exc, exc_info=True)
    preservation_quote_router = None  # type: ignore[assignment]

# 创建模块路由器
router = Router()

# 添加子路由，每个子模块有独立的 tag
router.add_router("/document-processor", document_processor_router, tags=["文档处理"])
router.add_router("/auto-namer", auto_namer_router, tags=["自动命名"])
router.add_router("/captcha", captcha_recognition_router, tags=["验证码识别"])  # 验证码识别 API
router.add_router("/captcha/manual", captcha_manual_router, tags=["手动验证码"])  # 手动验证码 API
if preservation_quote_router is not None:
    router.add_router("", preservation_quote_router, tags=["财产保全询价"])  # 财产保全询价 API
# 「按手机号收送达」必须排在 court_sms_router **之前**：它有 `/court-sms/collect`
# 这条两段路径，而 court_sms_router 里的 `/court-sms/{sms_id}` 同样是两段，
# 注册顺序反了就会先撞上 int 参数解析。
router.add_router("", court_sms_collect_router, tags=["法院短信处理"])  # 手机号代收
router.add_router("", court_sms_router, tags=["法院短信处理"])  # 法院短信处理 API
router.add_router("", main_router, tags=["AI工具"])
router.add_router("/reports", automation_report_router, tags=["机器人汇报"])  # 机器人汇报 API

__all__ = ["router"]
