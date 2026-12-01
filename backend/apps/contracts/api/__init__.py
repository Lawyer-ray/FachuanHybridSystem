from __future__ import annotations

"""
Contracts App API 模块
"""

from ninja import Router

from .archive_api import router as archive_router
from .conflict_api import router as conflict_router
from .contract_api import router as contract_router
from .contract_folder_browse_api import router as contract_folder_browse_router
from .folder_organize_api import router as folder_organize_router
from .contractfinance_api import router as contractfinance_router
from .contractpayment_api import router as contractpayment_router

# 增强路由必须**先**注册：`/finance/invoices/{invoice_id}` 前缀与基础路由无冲突，
# 但 parse-text 与 `{payment_id}` 路径同层，晚注册会被通配先吃掉（405 DELETE/PUT）。
from .contractpayment_enhance_api import router as contractpayment_enhance_router
from .fee_clause_api import router as fee_clause_router
from .folder_binding_api import router as folder_binding_router
from .folder_scan_api import router as folder_scan_router
from .intake_api import router as intake_router
from .invoice_intake_api import router as invoice_intake_router
from .oa_backfill_bot_api import router as oa_backfill_bot_router
from .oa_link_api import router as oa_link_router
from .payment_intake_api import router as payment_intake_router
from .stages_api import router as stages_router
from .supplementary_agreement_api import router as supplementary_agreement_router

# 创建模块路由器
router = Router()

# 添加子路由，每个子模块有独立的 tag
router.add_router("", contract_router, tags=["合同管理"])
router.add_router("", contractpayment_enhance_router, tags=["合同收款"])
router.add_router("", contractpayment_router, tags=["合同收款"])
router.add_router("", contractfinance_router, tags=["财务统计"])
# 到账待认领：路径 /finance/intake/*，与 contractpayment 的 /finance/payments 不冲突
router.add_router("/finance/intake", payment_intake_router, tags=["到账待认领"])
# 发票待认领：路径 /finance/invoice-intake/*。必须与上面的 /finance/intake 并列——
# 若挂成 /finance/intake/invoices，会被 intake 的 `/{intake_id}` 通配路径吃掉。
router.add_router("/finance/invoice-intake", invoice_intake_router, tags=["发票待认领"])
router.add_router("", supplementary_agreement_router, tags=["补充协议"])
router.add_router("", folder_binding_router, tags=["文件夹绑定"])
router.add_router("", folder_scan_router, tags=["文件夹自动捕获"])
router.add_router("", archive_router, tags=["归档材料管理"])
router.add_router("", contract_folder_browse_router, tags=["合同文件夹浏览"])
router.add_router("", folder_organize_router, tags=["合同文件夹整理"])
router.add_router("", stages_router, tags=["非诉专项阶段"])
# 与律所 OA 对接：按案号查 GUID / 预览回填 / 回写合同（admin「查询ID」的 REST 版）
router.add_router("", oa_link_router, tags=["律所OA对接"])
# OA 案号回填机器人：项目列表页面板的「读状态 / 存设置 / 立即跑一次」。路径是固定字面量
# （/oa-backfill-bot），不会撞上面的 `{contract_id}` 数字路径，注册顺序无影响。
router.add_router("", oa_backfill_bot_router, tags=["律所OA案号机器人"])
# AI 智能导入合同：拖一份合同 → LLM 解析 → 回填（admin 拖拽区的 REST 版）
router.add_router("", intake_router, tags=["AI导入合同"])
# 立项前的利冲预检（律所 OA「案件预检」）：固定字面量路径 /contracts/conflicts/check，
# 与 `{contract_id}` 数字路径不冲突，注册顺序无影响。
router.add_router("", conflict_router, tags=["合同利冲"])
# 风险代理收费条款起草：/contracts/fee-clause/draft（只读上下文、不写库，故不设权限门）。
router.add_router("", fee_clause_router, tags=["合同收费条款"])

__all__ = ["router"]
