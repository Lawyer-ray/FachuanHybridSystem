"""
Cases App API 模块
"""

from __future__ import annotations

from ninja import Router

from .case_api import router as case_router
from .case_folder_browse_api import router as case_folder_browse_router
from .case_material_api import router as case_material_router
from .case_readiness_api import router as case_readiness_router
from .caseaccess_api import router as caseaccess_router
from .caseassignment_api import router as caseassignment_router
from .caselog_api import router as caselog_router
from .casenumber_api import router as casenumber_router
from .caseparty_api import router as caseparty_router
from .cause_court_api import router as cause_court_router
from .folder_binding_api import router as folder_binding_router
from .folder_generation_api import router as folder_generation_router
from .folder_scan_api import router as folder_scan_router
from .litigation_fee_api import router as litigation_fee_router
from .template_binding_api import router as template_binding_router
from .yizhangwang_sync_api import router as yizhangwang_sync_router

# 创建模块路由器
router = Router()

# 添加子路由，每个子模块有独立的 tag
router.add_router("", case_router, tags=["案件管理"])
router.add_router("", caseparty_router, tags=["案件当事人"])
router.add_router("", caseassignment_router, tags=["案件指派"])
router.add_router("", caselog_router, tags=["案件日志"])
router.add_router("", caseaccess_router, tags=["案件授权"])
router.add_router("", casenumber_router, tags=["案件案号"])
router.add_router("", cause_court_router, tags=["案由主管机关"])
router.add_router("", litigation_fee_router, tags=["诉讼费计算"])
router.add_router("", folder_generation_router, tags=["案件文件夹生成"])
router.add_router("", folder_binding_router, tags=["案件文件夹绑定"])
router.add_router("", case_folder_browse_router, tags=["案件文件夹浏览"])
router.add_router("", case_material_router, tags=["案件材料"])
router.add_router("", case_readiness_router, tags=["案件就绪度"])
router.add_router("", folder_scan_router, tags=["案件文件夹自动捕获"])
router.add_router("", template_binding_router, tags=["案件模板绑定"])
router.add_router("", yizhangwang_sync_router, tags=["案件一张网同步"])

__all__ = ["router"]
