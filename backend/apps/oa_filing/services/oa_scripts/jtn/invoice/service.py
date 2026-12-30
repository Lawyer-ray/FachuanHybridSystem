"""金诚同达 OA 发票申请 — 门面服务。"""

from __future__ import annotations

from apps.core.services.browser import BrowserSessionHandle

from .playwright_invoice import PlaywrightInvoiceMixin


class JtnInvoiceScript(PlaywrightInvoiceMixin):
    """金诚同达 OA 发票申请门面类。"""

    def __init__(self, account: str, password: str) -> None:
        from ..auth.service import JtnAuthService

        self._account = account
        self._password = password
        self._auth = JtnAuthService(account, password)

    async def open_page(
        self,
        oa_case_number: str,
        amount: str | None = None,
        memo: str = "",
        project_id: str = "",
    ) -> BrowserSessionHandle:
        """打开开票申请页并预填 普票/金额/备注，返回浏览器会话句柄（长生命周期，交给用户操作）。

        project_id（律所ID/GUID）非空时直达开票申请页；为空时按案号搜索进入。
        amount 为两位小数字符串或 None；memo 为备注（案号-案件名称）。不点保存/不提交。
        """
        return await self._open_page(oa_case_number, amount, memo, project_id)
