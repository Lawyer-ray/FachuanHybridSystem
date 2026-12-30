"""OA 系统适配器协议。

每个律所 OA 系统实现一组 Protocol，由 ScriptExecutorService 统一调度。
新增律所只需：
1. 在 oa_scripts/<firm>/ 下创建 adapter.py 实现这些 Protocol
2. 在 oa_firm_registry.py 中注册
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from apps.oa_filing.services.oa_data_models import OAListCaseCandidate


@runtime_checkable
class FilingAdapter(Protocol):
    """立案适配器协议。"""

    async def execute_filing(
        self,
        session: Any,
        credential: Any,
        contract_id: int,
        case_id: int | None,
    ) -> None:
        """执行立案操作。"""
        ...


@runtime_checkable
class StampAdapter(Protocol):
    """盖章适配器协议。"""

    async def execute_stamp(self, session: Any) -> None:
        """执行盖章申请。从 session 中读取凭证和表单数据。"""
        ...

    def build_stamp_takeover_hooks(
        self,
        credential: Any,
        *,
        oa_case_number: str = "",
    ) -> tuple[Any, Any]:
        """构造用印远程接管会话的两个可选钩子：cookie_injector(context) / prepare(page, context)。

        无头接管会话由 core 管理（不认识业务）；业务层通过本方法把「注入 OA 登录态」与
        「进用印页 + 搜案 + 填表（不点保存）」交给会话启动流程。登录态缺失/失效须抛
        可读 400 异常（OASessionMissingError），绝不在无头会话里阻塞等扫码。
        """
        ...


@runtime_checkable
class ArchiveAdapter(Protocol):
    """归档适配器协议。"""

    async def execute_archive(self, session: Any) -> None:
        """执行归档材料提交。从 session 中读取凭证和文件路径。"""
        ...

    async def open_oa_page(
        self,
        credential: Any,
        oa_case_number: str,
        description: str,
        file_paths: list[str] | None = None,
        project_id: str | None = None,
    ) -> None:
        """打开 OA 归档页面，填写案件编号和小结，保持浏览器打开。

        file_paths 非空时，选完案件后将对应文件上传到"案件业务卷宗"。
        project_id（律所ID/GUID）非空时直达带 keyid 的归档申请页（跳过查
        案件，填充逻辑不变）；None 时按 oa_case_number 查案件（备用方案）。
        """
        ...

    async def open_invoice_page(
        self,
        credential: Any,
        oa_case_number: str,
        amount: str | None = None,
        memo: str = "",
        project_id: str = "",
    ) -> None:
        """打开 OA 开票申请页并预填 普票/金额/备注，保持浏览器打开。

        amount 为两位小数字符串（未开票金额优先，其次固定律师费）；memo 为「案号-案件名称」；
        project_id（律所ID/GUID）非空时直达 FapiaoRequestReg.aspx，为空时按案号搜索。
        """
        ...

    def build_invoice_takeover_hooks(
        self,
        credential: Any,
        *,
        oa_case_number: str = "",
        amount: str | None = None,
        memo: str = "",
        project_id: str = "",
    ) -> tuple[Any, Any]:
        """构造开票远程接管会话的两个可选钩子：cookie_injector(context) / prepare(page, context)。

        无头接管会话由 core 管理（不认识业务）；业务层通过本方法把「注入 OA 登录态」与
        「直达/搜案 + 预填（不点保存）」交给会话启动流程。登录态缺失/失效须抛
        可读 400 异常（OASessionMissingError），绝不在无头会话里阻塞等扫码。
        """
        ...

    def build_archive_takeover_hooks(
        self,
        credential: Any,
        *,
        oa_case_number: str = "",
        description: str = "详见卷宗",
        file_paths: list[str] | None = None,
        project_id: str = "",
    ) -> tuple[Any, Any]:
        """构造归档远程接管会话的两个可选钩子：cookie_injector(context) / prepare(page, context)。

        无头接管会话由 core 管理（不认识业务）；业务层通过本方法把「注入 OA 登录态」与
        「直达/搜案 + 填小结 + 尝试上传（不点保存）」交给会话启动流程。登录态缺失/失效须抛
        可读 400 异常（OASessionMissingError），绝不在无头会话里阻塞等扫码。
        """
        ...

    async def open_stamp_page(
        self,
        credential: Any,
        oa_case_number: str,
    ) -> None:
        """打开 OA 盖章页面，登录→搜索案件→填表，保持浏览器打开。"""
        ...

    async def wait_open_browsers_closed(self) -> None:
        """等待 open_* 打开的半自动浏览器全部关闭并回收 Playwright 资源。

        调度器在 open_* 返回后调用本方法"压住"事件循环：浏览器交接给用户期间
        循环必须存活，否则 disconnected 事件永远无法触发，driver 进程泄漏。
        默认空实现（无半自动浏览器场景的律所无需关心）。
        """
        return None


@runtime_checkable
class ConflictCheckAdapter(Protocol):
    """利益冲突信息预检适配器协议。"""

    async def open_conflict_check_page(
        self,
        credential: Any,
        keyword: str,
    ) -> None:
        """打开 OA 利益冲突信息预检页面，填入当事人名称并搜索，保持浏览器打开。"""
        ...

    async def wait_open_browsers_closed(self) -> None:
        """等待半自动浏览器关闭并回收资源（见 ArchiveAdapter 中的说明）。"""
        return None


@runtime_checkable
class ConflictQueryAdapter(Protocol):
    """合同利冲 HTTP 直连查询协议（纯 HTTP，拿当事人名去 OA 利冲接口精确检索）。"""

    def conflict_name_variants(self, name: str) -> list[str]:
        """把当事人名展开成精确检索变体（顺序即优先级）。"""
        ...

    def load_conflict_cookies(self, credential: Any) -> dict[str, str]:
        """读该 OA 账号的利冲登录态 cookies（缺失时抛中性 OACookieMissingError）。"""
        ...

    def build_conflict_client(self, cookies: Mapping[str, str]) -> Any:
        """按 cookies 构造利冲查询客户端（需提供 query_projects(name) 与 close()）。"""
        ...


@runtime_checkable
class CaseImportAdapter(Protocol):
    """案件导入适配器协议。"""

    async def execute_case_import(self, session: Any) -> None:
        """执行案件导入。"""
        ...

    async def fetch_case_detail(self, case_no: str, credential: Any) -> Any | None:
        """从 OA 获取案件详情，返回 OACaseData 或 None。"""
        ...

    def search_cases(
        self,
        case_nos: list[str],
        credential: Any,
        *,
        workers: int = 2,
        headless: bool = True,
        progress_callback: Any = None,
    ) -> Any:
        """批量搜索案件，返回 AsyncGenerator[(case_no, OACaseData | None)]。"""
        ...

    def build_case_detail_url(self, oa_data: Any) -> str:
        """构建 OA 案件详情页 URL。"""
        ...

    async def ensure_name_search_ready(self) -> None:
        """预热按名称查询会话（供合同 OA 同步复用同一脚本实例的 HTTP worker 池）。"""
        ...

    async def search_cases_by_name(self, *, contract_name: str, limit: int = 6) -> list[OAListCaseCandidate]:
        """按案件名称查询 OA 列表候选项。"""
        ...

    async def search_case_candidates_via_case_guid(self, keyword: str) -> list[OAListCaseCandidate]:
        """按名称经案件 GUID 链路查询带案号的列表候选项（按名称检索的兜底路径）。"""
        ...

    async def close(self) -> None:
        """释放按名称查询期间创建的 HTTP 会话资源。"""
        ...


@runtime_checkable
class CaseGuidLookupAdapter(Protocol):
    """案号/案名/客户名 → OA 案件 GUID 查询，以及按 GUID 拉详情的适配器协议（纯 HTTP 只读）。"""

    async def lookup_case_guid(self, case_no: str, credential: Any) -> list[str]:
        """按案号查询案件 GUID（keyid），返回命中列表（仅当前账号可见的案件）。"""
        ...

    async def lookup_and_fetch_project(self, case_no: str, credential: Any) -> tuple[list[str], Any]:
        """按案号查 GUID；唯一命中时在同一会话内立即拉取案件详情，返回 (guids, OACaseData | None)。"""
        ...

    async def lookup_case_guid_by_name(self, case_name: str, credential: Any) -> list[str]:
        """按案名查询案件 GUID，返回命中列表（仅当前账号可见的案件）。"""
        ...

    async def search_case_candidates_by_name(self, case_name: str, credential: Any) -> list[Any]:
        """按名称搜候选（带案号/案名/链接），供按名称回填案号使用。"""
        ...

    async def lookup_case_guid_by_customer_name(self, customer_name: str, credential: Any) -> list[str]:
        """按客户名称查询案件 GUID，返回命中列表（仅当前账号可见的案件）。"""
        ...

    async def fetch_project_detail(self, keyid: str, credential: Any) -> Any:
        """按 GUID（keyid）拉取案件详情，返回 OACaseData 或 None（客户 / 案件信息 / 利冲一次 GET 全量；不可见或非法为 None）。"""
        ...


@runtime_checkable
class SessionRefreshAdapter(Protocol):
    """OA 会话健康检查与无感刷新协议（可选，纯 HTTP，不弹浏览器）。"""

    def check_oa_session_health(self, *, probe: bool = False) -> dict[str, Any]:
        """只读检查当前账号 cookie 健康（绝不启动浏览器）；probe=True 时额外探测本机飞连（≤2s）。

        返回 ``cookie_status``（valid / missing / expired）、``cookie_updated_at``
        （cookie 文件 mtime，epoch 秒或 None）、``feilian_local_ready``（bool 或 None）。
        """
        ...

    async def refresh_oa_cookies(self) -> bool:
        """尝试纯 HTTP 刷新当前账号 cookie 并写盘；成功返回 True，飞连不可用/失败返回 False。"""
        ...


@runtime_checkable
class SsoLoginAdapter(Protocol):
    """无头扫码登录协议（二维码截帧推送 + cookie 落盘）。"""

    async def sso_login_publish_qr(
        self,
        on_qr: Any,
        refresh_event: Any = None,
        abort_event: Any = None,
    ) -> list[dict[str, Any]]:
        """无头扫码登录并把二维码截帧通过 on_qr(png_bytes, note) 推给界面；成功返回 cookies。"""
        ...


@runtime_checkable
class ClientImportAdapter(Protocol):
    """客户导入适配器协议。"""

    async def execute_client_import(self, session: Any, *, headless: bool, limit: int | None) -> None:
        """执行客户导入。"""
        ...

    def iter_customers(self, session: Any, *, headless: bool, limit: int | None, progress_callback: Any = None) -> Any:
        """返回 AsyncGenerator[OACustomerData, None]，逐条 yield 客户数据。"""
        ...
