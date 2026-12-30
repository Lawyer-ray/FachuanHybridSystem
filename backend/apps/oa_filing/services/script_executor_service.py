"""OA 立案/盖章/归档/导入 通用调度器。

通过 oa_firm_registry 按 site_name 分发到对应律所适配器。
本文件不含任何律所特有逻辑。
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, cast

import httpx
from django.apps import apps as django_apps

from apps.core.infrastructure.db_workers import db_worker
from apps.core.infrastructure.sync_async_bridge import run_coro_sync
from apps.oa_filing.services.session_heartbeat import heartbeat, reap_if_stale
from apps.oa_filing.services.stamp_lookup_service import lookup_by_file_path

from .oa_firm_registry import DEFAULT_SITE_NAME, create_adapter

logger = logging.getLogger("apps.oa_filing")

_executor = ThreadPoolExecutor(max_workers=2)

# 排队上限：共享池只有 2 个 worker，浏览器流程一跑就是几分钟起；两个槽占满后
# 后续任务只会无限静默排队（进程重启即丢失且用户无感知）。超过上限的新任务
# 立即置 FAILED 并报错，把「卡死」变成「可见的失败」。
_MAX_QUEUED_JOBS = 4
_queued_slots = threading.Semaphore(_MAX_QUEUED_JOBS)


def _submit_session_job(
    session_model: Any,
    session_id: int,
    failed_status: Any,
    label: str,
    fn: Any,
    /,
    *args: Any,
) -> None:
    """提交 OA 任务到共享池；排队满时立即把会话置 FAILED 并抛 ScriptExecutionError。"""
    from apps.oa_filing.services.exceptions import ScriptExecutionError

    if not _queued_slots.acquire(blocking=False):
        from django.utils import timezone

        session_model.objects.filter(pk=session_id).update(
            status=failed_status,
            updated_at=timezone.now(),
            error_message=f"{label}排队已满（前序任务仍在执行），请稍后重试",
        )
        raise ScriptExecutionError(f"{label}排队已满，请稍后重试")

    def _run(*a: Any) -> None:
        _queued_slots.release()  # 已开始执行，腾出排队名额（运行时长不受此限制）
        db_worker(fn)(*a)

    try:
        future = _executor.submit(_run, *args)
    except Exception:
        _queued_slots.release()
        raise
    # 为什么留这个观察者：future 以前被直接丢掉，于是从 _run 里逃出来的异常（例如
    # 落库那一步自己撞上 DB 抖动）连一行日志都没有。任务体已经自己落库，这里只补可观测。
    future.add_done_callback(lambda fut: _log_escaped_job_error(fut, session_id, label))


def _log_escaped_job_error(future: Any, session_id: int, label: str) -> None:
    """记录从任务包装层逃到 Future 的异常（正常情况下不应该发生）。"""
    if future.cancelled():
        logger.warning("%s任务被取消: session=%s", label, session_id)
        return
    exc = future.exception()
    if exc is not None:
        logger.error("%s任务逃逸异常（已不再上抛）: session=%s, error=%r", label, session_id, exc, exc_info=exc)


def _friendly_error_message(exc: Exception) -> str:
    """将技术异常转换为用户友好的错误提示。"""
    from apps.core.exceptions import BusinessException

    if isinstance(exc, BusinessException):
        # 业务异常自带用户可读文案；str() 会拼上 CODE 前缀，会话里只展示原文案
        return str(exc.message)
    raw = str(exc).lower()
    if "timeout" in raw or "connecttimeout" in raw or "timed out" in raw:
        return "连接 OA 系统超时，请检查 VPN 是否已连接后重试"
    if "name or service not known" in raw or "getaddrinfo failed" in raw or "nodename nor servname" in raw:
        return "无法解析 OA 域名，请检查 VPN 是否已连接后重试"
    if "connection refused" in raw or "connectionreset" in raw:
        return "OA 服务器拒绝连接，请检查 VPN 是否已连接或 OA 系统是否正在维护"
    return str(exc)


#: 单个 OA 会话任务的硬超时（秒）。
#:
#: 取值口径：正常流程的最长路径是「SSO 扫码 180s + 建卷表单 + 上传合同附件」，
#: 实测几分钟；30 分钟只是**病态挂死**的安全网（等一个永远不会来的选择器、
#: TCP 半开）。不设它时挂死的 await 会把共享池的 2 个 worker 永久占走，
#: 之后所有 OA 动作都只剩「排队已满」——比任务失败更糟。
_JOB_MAX_SECONDS = 1800


def _mark_session(session_model: Any, session_id: int, status: Any, *, error_message: str | None = None) -> None:
    """写终态。必须显式给 `updated_at`：`auto_now` 不服管 `QuerySet.update()`。"""
    from django.utils import timezone

    fields: dict[str, Any] = {"status": status, "updated_at": timezone.now()}
    if error_message is not None:
        # `error_message` 是 TextField，但超时堆栈可能很长；会话行只装人话摘要
        fields["error_message"] = error_message[:4000]
    session_model.objects.filter(pk=session_id).update(**fields)


def _failure_text(exc: BaseException, label: str) -> str:
    """把任意异常（含 BaseException）变成会话里那句可读的失败原因。

    `TimeoutError` 单独说：`_friendly_error_message` 会把它读成「连 OA 超时，检查 VPN」，
    而这里超时其实是「整个任务跑了 30 分钟没结束」，两者排查方向完全不同。
    """
    if isinstance(exc, TimeoutError):
        return f"{label}超过 {_JOB_MAX_SECONDS // 60} 分钟仍未结束，已主动中断；请重试（若反复卡住，先确认 OA 是否能正常打开）"
    text = _friendly_error_message(exc).strip() if isinstance(exc, Exception) else str(exc).strip()
    # 空消息真会发生：`asyncio.CancelledError()` 的 str() 就是空串——那正是「进程被换掉」
    # 的典型现场，不能让用户只看到一个没有原因的红点。
    return text or f"{label}被中断（执行线程提前退出，通常是后端进程重启），请重试"


def _ensure_contract_access(contract_id: int, user: Any) -> None:
    """校验用户对合同的访问权限（与 contracts API 同口径；安全审计 A-04）。"""
    from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

    ContractAccessPolicy().ensure_access(contract_id=contract_id, user=user, org_access=None)


def _ensure_case_access(case_id: int, user: Any) -> None:
    """校验用户对案件的访问权限（与 cases API 同口径；安全审计 A-04）。"""
    from apps.cases.services.case.case_access_policy import CaseAccessPolicy

    CaseAccessPolicy().ensure_access(case_id=case_id, user=user, org_access=None)


def _ensure_oa_site_ready(user: Any, site_name: str) -> Any:
    """OA 前置校验：站点插件已注册 + 当前用户有该站点凭证，返回凭证。

    必须在请求线程里跑：凭证为空时后台线程会在 ``credential.account`` 上抛
    AttributeError，会话里只剩 "'NoneType' object has no attribute 'account'"。
    缺凭证 → OACredentialMissingError（HTTP 400）；站点插件未注册 → ServiceUnavailableError（503）。
    """
    from apps.core.exceptions import ServiceUnavailableError
    from apps.oa_filing.services.exceptions import OACredentialMissingError
    from apps.oa_filing.services.oa_firm_registry import SUPPORTED_SITES

    if site_name not in SUPPORTED_SITES:
        raise ServiceUnavailableError(
            message=f"OA 插件缺失或未注册（站点：{site_name}），请联系管理员",
            code="OA_PLUGIN_UNAVAILABLE",
            service_name="oa_filing",
        )
    credential = _find_credential(user, site_name)
    if credential is None:
        raise OACredentialMissingError()
    return credential


class ScriptExecutorService:
    """OA 通用调度器。按 site_name 分发到对应律所适配器。"""

    # ------------------------------------------------------------------
    # Session 查询（公共）
    # ------------------------------------------------------------------

    def _get_session_with_owner_check(
        self, session_model: Any, session_id: int, user: Any, *, in_progress: str, failed: str
    ) -> Any:
        """按属主过滤查询会话，属主不匹配与会话不存在同样抛 DoesNotExist（安全审计 A-04）。

        顺带做**懒判死**：`in_progress` 但心跳已冻结（进程被 reload / OOM / 硬杀）的
        会话在这里当场置失败并带上可读原因，前端下一次轮询就能收尾，不必一直转圈。
        判据与阈值见 `services/session_heartbeat.py`；这里只负责“读到旧会话时再看一眼”。
        """
        qs = session_model.objects.filter(pk=session_id)
        if user is not None and not _can_view_all_sessions(user):
            qs = qs.filter(user_id=getattr(user, "id", None))
        session = qs.get()
        if session.status == in_progress and reap_if_stale(
            model=session_model,
            session_id=session_id,
            in_progress=in_progress,
            failed=failed,
        ):
            # 只多查一次，且只在“真的判死了”的罕见路径上发生
            session = qs.get()
        return session

    def get_session(self, session_id: int, user: Any = None) -> Any:
        from apps.oa_filing.models import FilingSession, SessionStatus

        return self._get_session_with_owner_check(
            FilingSession,
            session_id,
            user,
            in_progress=SessionStatus.IN_PROGRESS,
            failed=SessionStatus.FAILED,
        )

    def get_stamp_session(self, session_id: int, user: Any = None) -> Any:
        from apps.oa_filing.models import StampSession, StampSessionStatus

        return self._get_session_with_owner_check(
            StampSession,
            session_id,
            user,
            in_progress=StampSessionStatus.IN_PROGRESS,
            failed=StampSessionStatus.FAILED,
        )

    def get_archive_session(self, session_id: int, user: Any = None) -> Any:
        from apps.oa_filing.models import ArchiveSession, ArchiveSessionStatus

        return self._get_session_with_owner_check(
            ArchiveSession,
            session_id,
            user,
            in_progress=ArchiveSessionStatus.IN_PROGRESS,
            failed=ArchiveSessionStatus.FAILED,
        )

    # ------------------------------------------------------------------
    # 业务归属校验（安全审计 A-04）：_ensure_contract_access / _ensure_case_access
    # 为模块级纯函数（见文件顶部），此处不再以方法形式持有。
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 凭证查找（公共）
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 立案
    # ------------------------------------------------------------------

    def execute(
        self,
        site_name: str,
        contract_id: int,
        case_id: int | None,
        user: Any,
    ) -> Any:
        from apps.oa_filing.models import FilingSession, SessionStatus
        from apps.oa_filing.services.exceptions import ScriptExecutionError

        # 安全审计 A-04：校验用户对合同/案件的归属权限
        _ensure_contract_access(contract_id, user)
        if case_id is not None:
            _ensure_case_access(case_id, user)

        credential = _find_credential(user, site_name)
        if credential is None:
            raise ScriptExecutionError(f"未找到匹配凭证: 站点名称={site_name}")
        if case_id is not None:
            from apps.cases.models import Case
            from apps.core.exceptions import ValidationException

            if not Case.objects.filter(pk=case_id, contract_id=contract_id).exists():
                raise ValidationException(message="案件不属于所选合同，请核对后重试", code="CASE_CONTRACT_MISMATCH")

        session = FilingSession.objects.create(
            contract_id=contract_id,
            case_id=case_id,
            oa_config=None,
            credential=credential,
            user=user,
            status=SessionStatus.IN_PROGRESS,
        )
        logger.info("开始立案: session=%d, site=%s", session.id, site_name)

        _submit_session_job(
            FilingSession,
            session.id,
            SessionStatus.FAILED,
            "立案",
            self._run_in_thread,
            session.id,
            site_name,
            credential,
            contract_id,
            case_id,
        )
        return FilingSession.objects.get(pk=session.id)

    def _execute_session_job(
        self,
        *,
        session_model: Any,
        session_id: int,
        completed: str,
        failed: str,
        label: str,
        coro_factory: Any,
    ) -> None:
        """跑一个 OA 会话任务，全程刷心跳，并把**任何**退出路径都落到库里。

        ## 为什么 `except BaseException` 而不是 `except Exception`

        `asyncio.CancelledError` 在 3.8+ 继承 `BaseException`，而「事件循环被拆、协程被取消」
        正是进程重启时最常见的死法。只捕 `Exception` 时它一路穿透：线程静默结束，
        Future 里的异常没人看，会话永远停在 `in_progress`（2026-12-02 立案会话 112）。
        心跳线程能复现同样的效果：任何不走 `with heartbeat` 收尾的退出都不写库，
        所以心跳冻结后由 `services.session_heartbeat` 判死兜底。

        `KeyboardInterrupt` / `SystemExit` 是真正要求停下来的信号：先落库再继续上抛，
        既不让会话卡死，也不吞掉进程退出意图。

        ## 维护约束（未变）

        `coro_factory` 返回的协程链内禁止 sync ORM（须 aget/aupdate 或 sync_to_async 包裹），
        否则运行中的事件循环会立刻抛 `SynchronousOnlyOperation`；`run_coro_sync` 返回后
        事件循环已关闭，下面的 sync update 在普通工作线程上执行，安全。
        """
        with heartbeat(session_model, session_id):
            try:
                # 硬超时是**病态挂死**的安全网，不是 UX 手段：挂死的 await（Playwright
                # 等一个永远不来的选择器 / TCP 半开）会把共享池的 worker 永久占走，
                # 2 个都挂上后整条 OA 链路只剩「排队已满」。
                run_coro_sync(coro_factory(), timeout=_JOB_MAX_SECONDS)
            except BaseException as exc:  # 见 docstring：取消/中断也必须落库
                _mark_session(
                    session_model,
                    session_id,
                    failed,
                    error_message=_failure_text(exc, label),
                )
                logger.error(
                    "%s失败: session=%d, error=%r",
                    label,
                    session_id,
                    exc,
                    exc_info=not isinstance(exc, Exception),
                )
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                return
            _mark_session(session_model, session_id, completed)
            logger.info("%s完成: session=%d", label, session_id)

    def _run_in_thread(
        self,
        session_id: int,
        site_name: str,
        credential: Any,
        contract_id: int,
        case_id: int | None,
    ) -> None:
        from apps.oa_filing.models import FilingSession, SessionStatus

        self._execute_session_job(
            session_model=FilingSession,
            session_id=session_id,
            completed=SessionStatus.COMPLETED,
            failed=SessionStatus.FAILED,
            label="立案",
            coro_factory=lambda: self._dispatch_filing(site_name, credential, contract_id, case_id),
        )

    async def _dispatch_filing(self, site_name: str, credential: Any, contract_id: int, case_id: int | None) -> None:
        adapter = create_adapter(site_name, str(credential.account), str(credential.password))
        await adapter.execute_filing(session=None, credential=credential, contract_id=contract_id, case_id=case_id)

    # ------------------------------------------------------------------
    # 盖章
    # ------------------------------------------------------------------

    def execute_stamp(self, file_path: str, user: Any, site_name: str = DEFAULT_SITE_NAME) -> Any:
        from apps.oa_filing.models import StampSession, StampSessionStatus

        lookup = lookup_by_file_path(file_path)
        # 安全审计 A-04：校验反查出的合同归属权限
        _ensure_contract_access(lookup.contract_id, user)
        credential = _ensure_oa_site_ready(user, site_name)

        session = StampSession.objects.create(
            contract_id=lookup.contract_id,
            credential=credential,
            user=user,
            oa_case_number=lookup.oa_case_number,
            file_path=file_path,
            status=StampSessionStatus.IN_PROGRESS,
        )
        logger.info("开始盖章: session=%d, oa_no=%s", session.id, lookup.oa_case_number)
        _submit_session_job(
            StampSession,
            session.id,
            StampSessionStatus.FAILED,
            "盖章",
            self._run_stamp_in_thread,
            session.id,
            site_name,
        )
        return StampSession.objects.get(pk=session.id)

    def _run_stamp_in_thread(self, session_id: int, site_name: str) -> None:
        from apps.oa_filing.models import StampSession, StampSessionStatus

        self._execute_session_job(
            session_model=StampSession,
            session_id=session_id,
            completed=StampSessionStatus.COMPLETED,
            failed=StampSessionStatus.FAILED,
            label="盖章",
            coro_factory=lambda: self._dispatch_stamp(session_id, site_name),
        )

    async def _dispatch_stamp(self, session_id: int, site_name: str) -> None:
        from apps.oa_filing.models import StampSession
        from apps.oa_filing.services.exceptions import OACredentialMissingError

        session = await StampSession.objects.select_related("credential").aget(pk=session_id)
        credential = session.credential
        if credential is None:
            raise OACredentialMissingError()
        adapter = create_adapter(site_name, str(credential.account), str(credential.password))
        await adapter.execute_stamp(session)

    # ------------------------------------------------------------------
    # 归档
    # ------------------------------------------------------------------

    def ensure_open_oa_ready(self, contract_id: int, user: Any, site_name: str = DEFAULT_SITE_NAME) -> None:
        """「提交归档 / 打开 OA 归档页」前置校验：合同权限 → OA 凭证 → 律所 OA 案号。

        校验放在 service 且发生在请求路径上（不是后台线程）：缺凭证时旧代码要到
        `_dispatch_archive` 的 ``session.credential.account`` 才炸 AttributeError，
        缺案号时反查抛裸异常，两者都落成 500「系统错误,请稍后重试」。
        缺凭证 → OACredentialMissingError(400)，缺案号 → OACaseNumberMissingError(400)，
        站点插件未注册 → ServiceUnavailableError(503)；API 只按序装配调用。
        """
        from apps.contracts.models import Contract
        from apps.core.exceptions import NotFoundError
        from apps.oa_filing.services.stamp_lookup_service import OACaseNumberMissingError

        # 安全审计 A-04：校验用户对合同的归属权限
        _ensure_contract_access(contract_id, user)
        _ensure_oa_site_ready(user, site_name)
        contract = Contract.objects.filter(pk=contract_id).first()
        if contract is None:
            raise NotFoundError(message="合同不存在", code="CONTRACT_NOT_FOUND")
        if not str(contract.law_firm_oa_case_number or ""):
            raise OACaseNumberMissingError()

    def execute_archive(self, file_paths: list[str], user: Any, site_name: str = DEFAULT_SITE_NAME) -> Any:
        from apps.oa_filing.models import ArchiveSession, ArchiveSessionStatus

        if not file_paths:
            from apps.core.exceptions import ValidationException

            raise ValidationException(message="归档文件列表不能为空", code="FILE_PATHS_EMPTY")
        # 站点插件 / OA 凭证前置校验：没凭证时不再建 session，直接回 400 可读文案
        credential = _ensure_oa_site_ready(user, site_name)
        # 安全审计：对 file_paths 中每个路径逐一反查校验（含 .. 拒绝与绑定目录收敛），
        # 修复「只校 file_paths[0]、其余路径原样存 session 后被上传到外部 OA」的任意文件外带
        lookups = [lookup_by_file_path(path) for path in file_paths]
        lookup = lookups[0]
        if any(item.contract_id != lookup.contract_id for item in lookups):
            from apps.oa_filing.services.exceptions import ScriptExecutionError

            raise ScriptExecutionError("归档文件分属不同合同，请逐个合同分别提交")
        # 安全审计 A-04：校验反查出的合同归属权限（全部路径均须通过）
        for item in lookups:
            _ensure_contract_access(item.contract_id, user)

        session = ArchiveSession.objects.create(
            contract_id=lookup.contract_id,
            credential=credential,
            user=user,
            oa_case_number=lookup.oa_case_number,
            file_paths=file_paths,
            status=ArchiveSessionStatus.IN_PROGRESS,
        )
        logger.info("开始归档: session=%d, oa_no=%s", session.id, lookup.oa_case_number)
        _submit_session_job(
            ArchiveSession,
            session.id,
            ArchiveSessionStatus.FAILED,
            "归档",
            self._run_archive_in_thread,
            session.id,
            site_name,
        )
        return ArchiveSession.objects.get(pk=session.id)

    def _run_archive_in_thread(self, session_id: int, site_name: str) -> None:
        from apps.oa_filing.models import ArchiveSession, ArchiveSessionStatus

        self._execute_session_job(
            session_model=ArchiveSession,
            session_id=session_id,
            completed=ArchiveSessionStatus.COMPLETED,
            failed=ArchiveSessionStatus.FAILED,
            label="归档",
            coro_factory=lambda: self._dispatch_archive(session_id, site_name),
        )

    async def _dispatch_archive(self, session_id: int, site_name: str) -> None:
        from apps.oa_filing.models import ArchiveSession
        from apps.oa_filing.services.exceptions import OACredentialMissingError

        session = await ArchiveSession.objects.select_related("credential").aget(pk=session_id)
        credential = session.credential
        if credential is None:
            # 修复前这里直接走 ``None.account``，会话失败文案变成不可读的 AttributeError
            raise OACredentialMissingError()
        adapter = create_adapter(site_name, str(credential.account), str(credential.password))
        await adapter.execute_archive(session)

    # ------------------------------------------------------------------
    # 打开 OA 页面（半自动：浏览器交接给用户操作）
    # ------------------------------------------------------------------

    def _spawn_open_page_thread(self, method_name: str, site_name: str, credential: Any, *args: Any) -> None:
        """半自动 open_* 流程跑在独立 daemon 线程上，不占共享 2-worker 池。

        线程要活到用户关闭浏览器为止：open_* 返回后调用 adapter 的
        wait_open_browsers_closed 压住事件循环，等浏览器关闭并回收 Playwright
        driver 后线程才退出。此前协程一返回 asyncio.run 就退出关闭循环，
        disconnected 事件永远无法触发，node driver 进程随每次操作泄漏。
        """

        def _run() -> None:
            async def _main() -> None:
                try:
                    adapter = create_adapter(site_name, str(credential.account), str(credential.password))
                    await getattr(adapter, method_name)(credential, *args)
                    await adapter.wait_open_browsers_closed()
                except Exception:
                    logger.exception("打开 OA 页面或等待浏览器关闭异常: %s", method_name)
                    return
                logger.info("OA 半自动浏览器已关闭，资源已回收: %s", method_name)

            # _main 协程链纯 async Playwright（open_* + wait_open_browsers_closed），
            # 全程无任何 ORM 调用，无需 allow_async_unsafe。
            # 统一桥接：一次性 loop + 退出前清理 Django 连接（旧为裸 asyncio.run）
            run_coro_sync(_main(), thread_name_prefix="oa-open-page")

        threading.Thread(target=_run, daemon=True, name=f"oa-open-{method_name}").start()

    def open_oa_page(
        self, contract_id: int, user: Any, description: str = "详见卷宗", site_name: str = DEFAULT_SITE_NAME
    ) -> None:
        """打开 OA 归档页面，填写案件编号和小结，保持浏览器打开。

        若归档文件夹中已生成 "5-Final案卷材料"，附带其路径，最后一步自动上传到
        "案件业务卷宗"；否则保持原样，不上传。
        """
        from apps.contracts.models import Contract
        from apps.contracts.services.archive.generation.service import ArchiveGenerationService

        # 安全审计 A-04：校验用户对合同的归属权限
        _ensure_contract_access(contract_id, user)

        credential = _find_credential(user, site_name)
        if credential is None:
            raise RuntimeError(f"未找到匹配凭证: 站点名称={site_name}")

        contract = Contract.objects.filter(pk=contract_id).first()
        oa_case_number = contract.law_firm_oa_case_number if contract else ""
        # 律所ID（OA 案件 GUID）非空时直达归档申请页（keyid 定位案件，跳过
        # 弹窗查案件，填充逻辑不变）；空则按案号查案件（备用方案）
        project_id = str(contract.law_firm_oa_guid or "") if contract else ""

        final_file = (
            ArchiveGenerationService().resolve_latest_final_archive_file(contract) if contract is not None else None
        )
        file_paths = [str(final_file)] if final_file is not None else []
        if file_paths:
            logger.info(
                "打开 OA 自动上传归档材料: %s",
                file_paths[0],
                extra={"contract_id": contract_id},
            )
        else:
            logger.info("未找到 5-Final案卷材料，打开 OA 跳过自动上传", extra={"contract_id": contract_id})

        self._spawn_open_page_thread(
            "open_oa_page", site_name, credential, oa_case_number, description, file_paths, project_id
        )

    # ------------------------------------------------------------------
    # 申请开票
    # ------------------------------------------------------------------

    def open_invoice_page(self, contract_id: int, user: Any, site_name: str = DEFAULT_SITE_NAME) -> None:
        """打开 OA 开票申请页并预填 普票/金额/备注，保持浏览器打开交给律师核对提交。

        金额口径：该合同未开票金额（已收款 - 已开票）> 0 时取它，否则回退固定律师费，
        都为空/0 则不填金额；备注 = 案件编号-案件名称；有律所ID（GUID）时直达开票申请页。
        """
        from apps.contracts.models import Contract
        from apps.oa_filing.services.invoice_prefill import build_invoice_prefill

        # 安全审计 A-04：校验用户对合同的归属权限
        _ensure_contract_access(contract_id, user)

        credential = _find_credential(user, site_name)
        if credential is None:
            raise RuntimeError(f"未找到匹配凭证: 站点名称={site_name}")

        contract = Contract.objects.filter(pk=contract_id).first()
        prefill = build_invoice_prefill(contract)

        # 日志不记录 memo 内容（含案件名称），只记布尔摘要
        logger.info(
            "打开开票申请页: contract=%s, 金额已填=%s, 备注已填=%s, 有律所ID=%s",
            contract_id,
            bool(prefill.amount),
            bool(prefill.memo),
            bool(prefill.project_id),
        )
        self._spawn_open_page_thread(
            "open_invoice_page",
            site_name,
            credential,
            prefill.oa_case_number,
            prefill.amount,
            prefill.memo,
            prefill.project_id,
        )

    def prepare_invoice_takeover(
        self,
        contract_id: int,
        user: Any,
        site_name: str = DEFAULT_SITE_NAME,
    ) -> Any:
        """请求线程里完成「申请开票」接管会话的前置：权限/凭证/能力/预填载荷 + 钩子构造。

        不启动浏览器（启动在 Playwright 线程）；返回 ``InvoiceTakeoverPrep`` 供 API
        交给 ``get_takeover_manager().start_for_user``。缺凭证 → OACredentialMissingError
        （400）；接管关闭 → ServiceUnavailableError（503）。
        """
        from apps.contracts.models import Contract
        from apps.core.exceptions import ServiceUnavailableError
        from apps.core.services.browser.capabilities import get_browser_capabilities
        from apps.oa_filing.services.invoice_prefill import InvoiceTakeoverPrep, build_invoice_prefill
        from apps.oa_filing.services.oa_firm_registry import SUPPORTED_SITES

        _ensure_contract_access(contract_id, user)

        if site_name not in SUPPORTED_SITES:
            raise ServiceUnavailableError(
                message=f"OA 插件缺失或未注册（站点：{site_name}），请联系管理员",
                code="OA_PLUGIN_UNAVAILABLE",
                service_name="oa_filing",
            )
        credential = _find_credential(user, site_name)
        if credential is None:
            from apps.oa_filing.services.exceptions import OACredentialMissingError

            raise OACredentialMissingError()

        caps = get_browser_capabilities()
        if not caps.get("takeover_available"):
            raise ServiceUnavailableError(
                message="远程浏览器接管已关闭（BROWSER_TAKEOVER_ENABLED=false）",
                code="BROWSER_TAKEOVER_DISABLED",
                service_name="oa_filing",
            )

        contract = Contract.objects.filter(pk=contract_id).first()
        prefill = build_invoice_prefill(contract)
        adapter = create_adapter(site_name, str(credential.account), str(credential.password))
        cookie_injector, prepare = adapter.build_invoice_takeover_hooks(
            credential,
            oa_case_number=prefill.oa_case_number,
            amount=prefill.amount,
            memo=prefill.memo,
            project_id=prefill.project_id,
        )
        # 日志不记录 memo 内容（含案件名称），只记布尔摘要
        logger.info(
            "准备开票接管会话: contract=%s, 金额已填=%s, 备注已填=%s, 有律所ID=%s",
            contract_id,
            bool(prefill.amount),
            bool(prefill.memo),
            bool(prefill.project_id),
        )
        return InvoiceTakeoverPrep(cookie_injector=cookie_injector, prepare=prepare)

    def prepare_archive_takeover(
        self,
        contract_id: int,
        user: Any,
        description: str = "详见卷宗",
        site_name: str = DEFAULT_SITE_NAME,
    ) -> Any:
        """请求线程里完成「归档页」接管会话的前置：权限/凭证/能力/载荷 + 钩子构造。

        不启动浏览器（启动在 Playwright 线程）；返回 ``TakeoverPrep`` 供 API 交给
        ``get_takeover_manager().start_for_user``。缺凭证 / 合同不存在 / 既无 OA 案号
        也无律所ID（GUID）→ 可读 400；接管关闭 → 503。
        """
        from apps.contracts.models import Contract
        from apps.contracts.services.archive.generation.service import ArchiveGenerationService
        from apps.core.exceptions import NotFoundError, ServiceUnavailableError
        from apps.core.services.browser.capabilities import get_browser_capabilities
        from apps.oa_filing.services.exceptions import OACredentialMissingError
        from apps.oa_filing.services.invoice_prefill import TakeoverPrep
        from apps.oa_filing.services.oa_firm_registry import SUPPORTED_SITES
        from apps.oa_filing.services.stamp_lookup_service import OACaseNumberMissingError

        _ensure_contract_access(contract_id, user)

        if site_name not in SUPPORTED_SITES:
            raise ServiceUnavailableError(
                message=f"OA 插件缺失或未注册（站点：{site_name}），请联系管理员",
                code="OA_PLUGIN_UNAVAILABLE",
                service_name="oa_filing",
            )
        credential = _find_credential(user, site_name)
        if credential is None:
            raise OACredentialMissingError()

        caps = get_browser_capabilities()
        if not caps.get("takeover_available"):
            raise ServiceUnavailableError(
                message="远程浏览器接管已关闭（BROWSER_TAKEOVER_ENABLED=false）",
                code="BROWSER_TAKEOVER_DISABLED",
                service_name="oa_filing",
            )

        contract = Contract.objects.filter(pk=contract_id).first()
        if contract is None:
            raise NotFoundError(message="合同不存在", code="CONTRACT_NOT_FOUND")
        oa_case_number = str(contract.law_firm_oa_case_number or "").strip()
        project_id = str(contract.law_firm_oa_guid or "").strip()
        if not oa_case_number and not project_id:
            raise OACaseNumberMissingError()

        final_file = ArchiveGenerationService().resolve_latest_final_archive_file(contract)
        file_paths = [str(final_file)] if final_file is not None else []

        adapter = create_adapter(site_name, str(credential.account), str(credential.password))
        cookie_injector, prepare = adapter.build_archive_takeover_hooks(
            credential,
            oa_case_number=oa_case_number,
            description=description,
            file_paths=file_paths,
            project_id=project_id,
        )
        logger.info(
            "准备归档接管会话: contract=%s, 有案号=%s, 有律所ID=%s, 附件数=%d",
            contract_id,
            bool(oa_case_number),
            bool(project_id),
            len(file_paths),
        )
        return TakeoverPrep(cookie_injector=cookie_injector, prepare=prepare)

    def prepare_stamp_takeover(
        self,
        case_id: int,
        user: Any,
        site_name: str = DEFAULT_SITE_NAME,
    ) -> Any:
        """请求线程里完成「所函盖章」接管会话的前置：权限/凭证/能力/案号 + 钩子构造。

        不启动浏览器；返回 ``TakeoverPrep``。缺凭证 → 400；缺律所 OA 案号 → 400
        （OACaseNumberMissingError）；接管关闭 → 503。
        """
        from apps.cases.models import Case
        from apps.core.exceptions import ServiceUnavailableError
        from apps.core.services.browser.capabilities import get_browser_capabilities
        from apps.oa_filing.services.exceptions import OACredentialMissingError
        from apps.oa_filing.services.invoice_prefill import TakeoverPrep
        from apps.oa_filing.services.oa_firm_registry import SUPPORTED_SITES
        from apps.oa_filing.services.stamp_lookup_service import OACaseNumberMissingError

        _ensure_case_access(case_id, user)

        if site_name not in SUPPORTED_SITES:
            raise ServiceUnavailableError(
                message=f"OA 插件缺失或未注册（站点：{site_name}），请联系管理员",
                code="OA_PLUGIN_UNAVAILABLE",
                service_name="oa_filing",
            )
        credential = _find_credential(user, site_name)
        if credential is None:
            raise OACredentialMissingError()

        caps = get_browser_capabilities()
        if not caps.get("takeover_available"):
            raise ServiceUnavailableError(
                message="远程浏览器接管已关闭（BROWSER_TAKEOVER_ENABLED=false）",
                code="BROWSER_TAKEOVER_DISABLED",
                service_name="oa_filing",
            )

        case = Case.objects.filter(pk=case_id).first()
        contract = getattr(case, "contract", None) if case is not None else None
        oa_case_number = str(getattr(contract, "law_firm_oa_case_number", None) or "").strip()
        if not oa_case_number:
            raise OACaseNumberMissingError(message="案件所属合同缺少律所 OA 案号，请先同步 OA 案号")

        adapter = create_adapter(site_name, str(credential.account), str(credential.password))
        cookie_injector, prepare = adapter.build_stamp_takeover_hooks(credential, oa_case_number=oa_case_number)
        logger.info("准备用印接管会话: case=%s, 有案号=%s", case_id, bool(oa_case_number))
        return TakeoverPrep(cookie_injector=cookie_injector, prepare=prepare)

    # ------------------------------------------------------------------
    # 申请所函盖章
    # ------------------------------------------------------------------

    def open_stamp_page(self, case_id: int, user: Any, site_name: str = DEFAULT_SITE_NAME) -> None:
        """打开 OA 盖章页面，登录→搜索案件→填表，保持浏览器打开。"""
        from apps.cases.models import Case

        # 安全审计 A-04：校验用户对案件的归属权限
        _ensure_case_access(case_id, user)

        credential = _find_credential(user, site_name)
        if credential is None:
            raise RuntimeError(f"未找到匹配凭证: 站点名称={site_name}")

        case = Case.objects.filter(pk=case_id).first()
        oa_case_number = ""
        if case and case.contract:
            oa_case_number = case.contract.law_firm_oa_case_number or ""

        self._spawn_open_page_thread("open_stamp_page", site_name, credential, oa_case_number)

    # ------------------------------------------------------------------
    # 利益冲突信息预检
    # ------------------------------------------------------------------

    def open_conflict_check_page(
        self,
        keyword: str,
        user: Any,
        site_name: str = DEFAULT_SITE_NAME,
    ) -> None:
        """打开 OA 利益冲突信息预检页面，填入当事人名称并搜索，保持浏览器打开。"""
        credential = _find_credential(user, site_name)
        if credential is None:
            raise RuntimeError(f"未找到匹配凭证: 站点名称={site_name}")

        self._spawn_open_page_thread("open_conflict_check_page", site_name, credential, keyword)

    # ------------------------------------------------------------------
    # OA 会话无感刷新（纯 HTTP，供跨 app 调用，不直接 import jtn）
    # ------------------------------------------------------------------

    def refresh_oa_cookies(self, user: Any, site_name: str = DEFAULT_SITE_NAME) -> bool:
        """纯 HTTP 尝试无感刷新当前用户 OA 登录态并写盘（飞连一键登录 + 账密）；成功返回 True。

        供 contracts 利冲等跨 app 场景在遇到 cookie 缺失/网关重定向时先续期一次再重查，
        避免直接弹窗扫码。无凭证返回 False（不抛错）；飞连不可用也返回 False。
        """
        credential = _find_credential(user, site_name)
        if credential is None:
            return False
        try:
            adapter = create_adapter(site_name, str(credential.account), str(credential.password))
            refresh = getattr(adapter, "refresh_oa_cookies", None)
            if refresh is None:
                return False
            return bool(
                run_coro_sync(
                    refresh(),
                    timeout=60,
                    thread_name_prefix="oa-cookie-refresh",
                )
            )
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError) as exc:
            logger.info("OA 会话无感刷新失败（保持原登录态）: %s", exc)
            return False

    def check_oa_session_health(
        self,
        user: Any,
        site_name: str = DEFAULT_SITE_NAME,
        *,
        probe: bool = False,
    ) -> dict[str, Any]:
        """只读检查当前用户的 OA 会话健康（不启动浏览器；probe=True 时额外探测本机飞连 ≤2s）。

        只查 ``lawyer=user`` 自己的凭证与 cookie 文件，不读他人会话。
        """
        credential = _find_credential(user, site_name)
        if credential is None:
            return {
                "has_credential": False,
                "cookie_status": "missing",
                "cookie_updated_at": None,
                "feilian_local_ready": None,
            }
        try:
            # 健康检查只读 cookie 文件，不需要解密密码
            adapter = create_adapter(site_name, str(credential.account), "")
            check = getattr(adapter, "check_oa_session_health", None)
            if check is None:
                return {
                    "has_credential": True,
                    "cookie_status": "missing",
                    "cookie_updated_at": None,
                    "feilian_local_ready": None,
                }
            result = check(probe=probe)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError) as exc:
            logger.info("OA 会话健康检查失败: %s", exc)
            return {
                "has_credential": True,
                "cookie_status": "missing",
                "cookie_updated_at": None,
                "feilian_local_ready": None,
            }
        if not isinstance(result, dict):
            return {
                "has_credential": True,
                "cookie_status": "missing",
                "cookie_updated_at": None,
                "feilian_local_ready": None,
            }
        return {
            "has_credential": True,
            "cookie_status": str(result.get("cookie_status") or "missing"),
            "cookie_updated_at": result.get("cookie_updated_at"),
            "feilian_local_ready": result.get("feilian_local_ready"),
        }

    def refresh_oa_session(
        self,
        user: Any,
        site_name: str = DEFAULT_SITE_NAME,
    ) -> dict[str, Any]:
        """无感刷新当前用户 OA 会话；飞连不可用/无凭证时返回 need_qr=True 让前端拉起扫码。"""
        credential = _find_credential(user, site_name)
        if credential is None:
            return {
                "ok": False,
                "need_qr": True,
                "message": "未找到当前用户的 OA 凭证，请先在账号密码中配置后再试",
            }
        if self.refresh_oa_cookies(user, site_name):
            return {"ok": True, "need_qr": False, "message": "OA 会话已通过飞连一键续期"}
        return {
            "ok": False,
            "need_qr": True,
            "message": "飞连一键续期不可用，请使用企业微信扫码登录 OA",
        }

    # ------------------------------------------------------------------
    # 案号查 GUID（纯 HTTP 只读）
    # ------------------------------------------------------------------

    def lookup_oa_case_guid(self, case_no: str, user: Any, site_name: str = DEFAULT_SITE_NAME) -> list[str]:
        """按案号查询 OA 案件 GUID（案件选择对话框搜索，纯 HTTP；仅当前账号可见的案件）。"""
        credential = _find_credential(user, site_name)
        if credential is None:
            raise RuntimeError(f"未找到匹配凭证: 站点名称={site_name}")

        adapter = create_adapter(site_name, str(credential.account), str(credential.password))
        try:
            return cast(
                "list[str]",
                run_coro_sync(
                    adapter.lookup_case_guid(str(case_no).strip(), credential),
                    timeout=60,
                    thread_name_prefix="oa-guid-lookup",
                ),
            )
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError) as exc:
            raise RuntimeError(_friendly_error_message(exc)) from exc

    def lookup_and_fetch_oa_project(
        self,
        case_no: str,
        user: Any,
        site_name: str = DEFAULT_SITE_NAME,
    ) -> dict[str, Any]:
        """按案号一键查 GUID 并在同一 OA 会话内拉案件详情（新建合同「一键同步」）。

        返回结构：
        - 唯一命中且有详情：{"matched": 1, "guid": ..., "oa_data": OACaseData}
        - 多命中：{"matched": N, "guids": [...]}
        - 0 命中：{"matched": 0}
        唯一命中但详情页拿不到（GUID 不可见/非详情结构）按业务错误抛 RuntimeError。
        不在此层拼合同同步载荷（build_sync_payload 属 contracts，由 admin 层调用）。
        """
        credential = _find_credential(user, site_name)
        if credential is None:
            raise RuntimeError(f"未找到匹配凭证: 站点名称={site_name}")

        adapter = create_adapter(site_name, str(credential.account), str(credential.password))
        try:
            guids, detail = run_coro_sync(
                adapter.lookup_and_fetch_project(str(case_no).strip(), credential),
                timeout=120,
                thread_name_prefix="oa-case-lookup-fetch",
            )
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError) as exc:
            raise RuntimeError(_friendly_error_message(exc)) from exc

        if not guids:
            return {"matched": 0}
        if len(guids) > 1:
            return {"matched": len(guids), "guids": list(guids)}
        if detail is None:
            raise RuntimeError("未读到 OA 案件详情：律所ID 无效，或当前 OA 账号无权查看该案件")
        return {"matched": 1, "guid": guids[0], "oa_data": detail}

    def lookup_oa_case_guid_by_name(self, case_name: str, user: Any, site_name: str = DEFAULT_SITE_NAME) -> list[str]:
        """按案名查询 OA 案件 GUID（同一对话框入口 project_name，纯 HTTP 只读）。"""
        credential = _find_credential(user, site_name)
        if credential is None:
            raise RuntimeError(f"未找到匹配凭证: 站点名称={site_name}")

        adapter = create_adapter(site_name, str(credential.account), str(credential.password))
        try:
            return cast(
                "list[str]",
                run_coro_sync(
                    adapter.lookup_case_guid_by_name(str(case_name).strip(), credential),
                    timeout=60,
                    thread_name_prefix="oa-guid-lookup",
                ),
            )
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError) as exc:
            raise RuntimeError(_friendly_error_message(exc)) from exc

    def search_oa_case_candidates_by_name(
        self, case_name: str, user: Any, site_name: str = DEFAULT_SITE_NAME
    ) -> list[Any]:
        """按名称搜 OA 候选案件（带**案号**/案名/链接，纯 HTTP 只读）。

        与 `lookup_oa_case_guid_by_name` 走同一条会话与回传口径，区别只在于把列表行
        解析成候选：详情页解析不出案号，列表行里才有。
        """
        credential = _find_credential(user, site_name)
        if credential is None:
            raise RuntimeError(f"未找到匹配凭证: 站点名称={site_name}")

        adapter = create_adapter(site_name, str(credential.account), str(credential.password))
        try:
            return cast(
                "list[Any]",
                run_coro_sync(
                    adapter.search_case_candidates_by_name(str(case_name).strip(), credential),
                    timeout=90,
                    thread_name_prefix="oa-candidate-search",
                ),
            )
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError) as exc:
            raise RuntimeError(_friendly_error_message(exc)) from exc

    def lookup_oa_case_guid_by_customer_name(
        self, customer_name: str, user: Any, site_name: str = DEFAULT_SITE_NAME
    ) -> list[str]:
        """按客户名称查询 OA 案件 GUID（同一对话框入口 project_customer_name，纯 HTTP 只读）。"""
        credential = _find_credential(user, site_name)
        if credential is None:
            raise RuntimeError(f"未找到匹配凭证: 站点名称={site_name}")

        adapter = create_adapter(site_name, str(credential.account), str(credential.password))
        try:
            return cast(
                "list[str]",
                run_coro_sync(
                    adapter.lookup_case_guid_by_customer_name(str(customer_name).strip(), credential),
                    timeout=60,
                    thread_name_prefix="oa-guid-lookup",
                ),
            )
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError) as exc:
            raise RuntimeError(_friendly_error_message(exc)) from exc

    def fetch_oa_project_detail(
        self,
        keyid: str,
        user: Any,
        site_name: str = DEFAULT_SITE_NAME,
    ) -> Any:
        """按律所ID（OA 案件 GUID）拉取案件详情（客户 / 案件信息 / 利冲，纯 HTTP 只读）。

        用请求者本人的 OA 凭证发起（谁登录用谁的账号，案件可见性按该账号过滤）。
        拿不到详情（GUID 非法 / 不可见 / 非详情页结构）按业务错误抛 RuntimeError，
        调用方统一按「ok=false + error 文案」返回前端。
        """
        credential = _find_credential(user, site_name)
        if credential is None:
            raise RuntimeError(f"未找到匹配凭证: 站点名称={site_name}")

        adapter = create_adapter(site_name, str(credential.account), str(credential.password))
        try:
            detail = run_coro_sync(
                adapter.fetch_project_detail(str(keyid).strip(), credential),
                timeout=60,
                thread_name_prefix="oa-project-detail",
            )
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, httpx.HTTPError) as exc:
            raise RuntimeError(_friendly_error_message(exc)) from exc
        if detail is None:
            raise RuntimeError("未读到 OA 案件详情：律所ID 无效，或当前 OA 账号无权查看该案件")
        return detail


# ↓↓ 由 ScriptExecutorService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _find_credential(user: Any, site_name: str) -> Any:
    """查找用户在指定站点的登录凭证。"""
    credential_model = django_apps.get_model("organization", "AccountCredential")
    return credential_model.objects.filter(lawyer=user, site_name=site_name).first()


# ↓↓ 由 ScriptExecutorService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _can_view_all_sessions(user: Any) -> bool:
    """admin 豁免：仅超级管理员可查看全部会话。

    安全审计（2026-10-19）：此前所管理员（is_admin）也可跨账号读任意立案/盖章/归档会话
    （含 OA 案号与文件路径），收敛为 superuser——单机单所部署下现有账号不受影响。
    """
    return bool(getattr(user, "is_superuser", False))
