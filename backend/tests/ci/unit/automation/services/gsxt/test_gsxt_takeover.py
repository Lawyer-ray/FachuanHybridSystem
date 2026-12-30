"""GSXT 无头接管服务单测（全打桩，不起真浏览器、不触库）。

覆盖：
- ``start_gsxt_takeover``：调 ``start_for_user(user_id, GSXT_LOGIN_URL, prepare=...)``，
  ``prepare`` 填 ``#UserName`` / ``#gsxtp``、点登录、并把推进协程挂到
  ``session.add_background``；
- ``run_flow`` 四阶段成功（登录 → 搜索 → 详情 → 发送弹窗 → WAITING_EMAIL + 调度邮件）；
- 超时（登录/搜索/极验）→ FAILED；页面异常 → FAILED 且不抛到 loop 外；
- API 端点 ``POST /clients/{id}/gsxt-takeover`` 权限/主体/凭证校验与成功返回，
  且不调旧 ``start_login``。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

_MOD = "apps.automation.services.gsxt.gsxt_takeover"
_LOGIN_URL = "https://shiming.gsxt.gov.cn/socialuser-use-rllogin.html"
_SEARCH_URL = "https://shiming.gsxt.gov.cn/corp-query-homepage.html"
_SEARCH_RESULT_URL = "https://shiming.gsxt.gov.cn/corp-query-search-1.html"
_DETAIL_URL = "https://shiming.gsxt.gov.cn/corp-query-entprise-info-xxgg-100000.html"


# ── Fake Playwright 对象 ────────────────────────────────────────


class FakeDialog:
    def __init__(self, message: str) -> None:
        self.message = message
        self.accepted = False

    async def accept(self) -> None:
        self.accepted = True


class FakeDetailPage:
    def __init__(self, *, dialog_message: str = "报告已发送，请注意查收", captcha_after: int = 1) -> None:
        self.url = _DETAIL_URL
        self.fill_calls: list[tuple[str, str]] = []
        self.click_calls: list[tuple[str, dict[str, Any]]] = []
        self.waited_selectors: list[tuple[str, dict[str, Any]]] = []
        self.load_state_calls: list[tuple[str, dict[str, Any]]] = []
        self.handlers: dict[str, list[Any]] = {}
        self.captcha_after = captcha_after
        self.evaluate_calls = 0
        self._dialog_message = dialog_message

    async def wait_for_load_state(self, state: str = "domcontentloaded", **kwargs: Any) -> None:
        self.load_state_calls.append((state, kwargs))

    async def wait_for_selector(self, selector: str, **kwargs: Any) -> None:
        self.waited_selectors.append((selector, kwargs))

    async def click(self, selector: str, **kwargs: Any) -> None:
        self.click_calls.append((selector, kwargs))
        if "sendPdf" in selector:
            for handler in list(self.handlers.get("dialog", [])):
                await handler(FakeDialog(self._dialog_message))

    async def evaluate(self, script: str, *args: Any) -> Any:
        self.evaluate_calls += 1
        return self.evaluate_calls >= self.captcha_after

    def on(self, event: str, handler: Any) -> None:
        self.handlers.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler: Any) -> None:
        if handler in self.handlers.get(event, []):
            self.handlers[event].remove(handler)


class FakeFlowPage:
    """登录/搜索页：第一次读 url 还是登录页，下一次读已离开 rllogin；点查询后进结果页。"""

    def __init__(self) -> None:
        self._url = _LOGIN_URL
        self._url_reads = 0
        self.fill_calls: list[tuple[str, str]] = []
        self.click_calls: list[tuple[str, dict[str, Any]]] = []
        self.goto_calls: list[tuple[str, dict[str, Any]]] = []
        self.search_done = True
        self.search_after_reads = 1

    @property
    def url(self) -> str:
        self._url_reads += 1
        if self._url == _LOGIN_URL and self._url_reads > 1:
            self._url = _SEARCH_URL
        elif self._url == _SEARCH_RESULT_URL and self.search_after_reads >= 0:
            pass
        return self._url

    async def goto(self, url: str, **kwargs: Any) -> None:
        self.goto_calls.append((url, kwargs))
        self._url = url

    async def fill(self, selector: str, value: str) -> None:
        self.fill_calls.append((selector, value))

    async def click(self, selector: str, **kwargs: Any) -> None:
        self.click_calls.append((selector, kwargs))
        if selector == "#btn_query" and self.search_done:
            self._url = _SEARCH_RESULT_URL


class FakeSession:
    def __init__(self, user_id: int, url: str) -> None:
        self.user_id = user_id
        self.url = url
        self.session_id = "sess-gsxt-test"
        self.status = "running"
        self.background: list[Any] = []
        self.closed = False
        self._page: Any = None
        self._context: Any = None

    def current_page(self) -> Any:
        return self._page

    @property
    def context(self) -> Any:
        return self._context

    def add_background(self, coro: Any) -> Any:
        self.background.append(coro)
        return MagicMock()

    def close(self) -> None:
        self.closed = True
        self.status = "closed"


class FakeManager:
    def __init__(self, *, page: Any, context: Any) -> None:
        self.page = page
        self.context = context
        self.calls: list[dict[str, Any]] = []
        self.session = FakeSession(user_id=7, url=_LOGIN_URL)

    def start_for_user(self, user_id: int, url: str, *, cookie_injector: Any = None, prepare: Any = None) -> Any:
        self.calls.append({"user_id": user_id, "url": url, "cookie_injector": cookie_injector, "prepare": prepare})
        self.session.user_id = user_id
        self.session.url = url
        self.session._page = self.page
        self.session._context = self.context
        if prepare is not None:
            asyncio.run(prepare(self.page, self.context))
        return self.session


# ── start_gsxt_takeover ─────────────────────────────────────────


def test_start_gsxt_takeover_prepares_login_and_spawns_background() -> None:
    from apps.automation.services.gsxt import gsxt_takeover

    page = FakeFlowPage()
    context = SimpleNamespace()
    manager = FakeManager(page=page, context=context)
    credential = SimpleNamespace(account="acct-placeholder", password="pw-placeholder")

    with patch("apps.core.services.browser.takeover.manager.get_takeover_manager", return_value=manager):
        session = gsxt_takeover.start_gsxt_takeover(
            user_id=7,
            credential=credential,
            task_id=99,
            company_name="某甲公司",
            credit_code="91330000PLACEHOLDER",
        )

    assert session is manager.session
    assert len(manager.calls) == 1
    call = manager.calls[0]
    assert call["user_id"] == 7
    assert call["url"] == _LOGIN_URL
    assert callable(call["prepare"])
    # prepare 填了账号密码并点了登录
    assert ("#UserName", "acct-placeholder") in page.fill_calls
    assert ("#gsxtp", "pw-placeholder") in page.fill_calls
    assert "#btn_query" not in [c[0] for c in page.click_calls]
    assert [c[0] for c in page.click_calls] == ["button:has-text('登录')"]
    # 推进协程挂在会话 loop 上（未 await，直接 close 避免未 awaited 警告）
    assert len(session.background) == 1
    session.background[0].close()


def test_start_gsxt_takeover_raises_when_no_page() -> None:
    from apps.automation.services.gsxt import gsxt_takeover

    session = FakeSession(user_id=7, url=_LOGIN_URL)
    session.add_background = MagicMock()

    class _Mgr:
        def start_for_user(self, user_id: int, url: str, *, cookie_injector: Any = None, prepare: Any = None) -> Any:
            return session

    with (
        patch("apps.core.services.browser.takeover.manager.get_takeover_manager", return_value=_Mgr()),
        pytest.raises(gsxt_takeover.GsxtTakeoverError),
    ):
        gsxt_takeover.start_gsxt_takeover(user_id=7, credential=SimpleNamespace(), task_id=1, company_name="某公司")
    session.add_background.assert_not_called()


def test_start_gsxt_takeover_wraps_add_background_failure() -> None:
    from apps.automation.services.gsxt import gsxt_takeover

    page = FakeFlowPage()
    manager = FakeManager(page=page, context=SimpleNamespace())
    manager.session.add_background = MagicMock(side_effect=RuntimeError("loop dead"))

    with (
        patch("apps.core.services.browser.takeover.manager.get_takeover_manager", return_value=manager),
        pytest.raises(gsxt_takeover.GsxtTakeoverError),
    ):
        gsxt_takeover.start_gsxt_takeover(
            user_id=7, credential=SimpleNamespace(account="a", password="b"), task_id=1, company_name="某公司"
        )


# ── run_flow 四阶段 ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_flow_success_reaches_waiting_email() -> None:
    from apps.automation.services.gsxt import gsxt_takeover

    page = FakeFlowPage()
    detail = FakeDetailPage()
    context = SimpleNamespace()
    session = FakeSession(user_id=7, url=_LOGIN_URL)
    session._page = page
    status_calls: list[tuple[int, str, str]] = []

    async def fake_set_status(task_id: int, status: str, message: str) -> None:
        status_calls.append((task_id, status, message))

    with (
        patch.object(gsxt_takeover, "_set_task_status", side_effect=fake_set_status),
        patch.object(gsxt_takeover, "_schedule_email_check", new=AsyncMock()) as schedule,
        patch.object(gsxt_takeover, "_click_company_detail", new=AsyncMock(return_value=detail)),
        patch.object(gsxt_takeover, "_sleep", new=AsyncMock()),
    ):
        await gsxt_takeover.run_flow(
            session,
            page,
            context,
            task_id=99,
            company_name="某甲公司",
            credit_code="91330000PLACEHOLDER",
            credential=None,
        )

    # 阶段状态推进：登录 → 搜索 → 详情 → WAITING_EMAIL
    statuses = [c[1] for c in status_calls]
    assert statuses[0] == "waiting_captcha"
    assert statuses[-1] == "waiting_email"
    assert all(c[0] == 99 for c in status_calls)
    assert "报告已发送到邮箱" in status_calls[-1][2]

    # 搜索页填企业名并点查询
    assert ("#keyword", "某甲公司") in page.fill_calls
    assert any(c[0] == "#btn_query" for c in page.click_calls)
    # 详情页：更多 → 发送报告 → 弹窗发送 → 等极验
    clicked = [c[0] for c in detail.click_calls]
    assert "#moreActionsToggle" in clicked
    assert "#btn_send_pdf" in clicked
    assert any("sendPdf" in sel for sel in clicked)
    assert "#moreActionsMenu" in [w[0] for w in detail.waited_selectors]
    assert "send_pdf_dialog" in " ".join(w[0] for w in detail.waited_selectors)
    # 调度邮件轮询 + 等待 15s 后 close 会话
    schedule.assert_awaited_once_with(99, "某甲公司")
    assert session.closed is True


@pytest.mark.asyncio
async def test_run_flow_login_timeout_marks_failed() -> None:
    from apps.automation.services.gsxt import gsxt_takeover

    class _StuckLoginPage:
        url = _LOGIN_URL

        async def fill(self, selector: str, value: str) -> None:  # pragma: no cover
            return None

        async def click(self, selector: str, **kwargs: Any) -> None:  # pragma: no cover
            return None

        async def goto(self, url: str, **kwargs: Any) -> None:  # pragma: no cover
            return None

    status_calls: list[tuple[int, str, str]] = []

    async def fake_set_status(task_id: int, status: str, message: str) -> None:
        status_calls.append((task_id, status, message))

    with (
        patch.object(gsxt_takeover, "LOGIN_WAIT_TIMEOUT", 0.0),
        patch.object(gsxt_takeover, "_set_task_status", side_effect=fake_set_status),
        patch.object(gsxt_takeover, "_sleep", new=AsyncMock()),
    ):
        await gsxt_takeover.run_flow(
            FakeSession(user_id=7, url=_LOGIN_URL),
            _StuckLoginPage(),
            SimpleNamespace(),
            task_id=55,
            company_name="某公司",
        )

    assert status_calls[-1][1] == "failed"
    assert "等待登录验证码超时" in status_calls[-1][2]


@pytest.mark.asyncio
async def test_run_flow_search_timeout_marks_failed() -> None:
    from apps.automation.services.gsxt import gsxt_takeover

    page = FakeFlowPage()
    page.search_done = False
    status_calls: list[tuple[int, str, str]] = []

    async def fake_set_status(task_id: int, status: str, message: str) -> None:
        status_calls.append((task_id, status, message))

    with (
        patch.object(gsxt_takeover, "SEARCH_WAIT_TIMEOUT", 0.0),
        patch.object(gsxt_takeover, "_set_task_status", side_effect=fake_set_status),
        patch.object(gsxt_takeover, "_sleep", new=AsyncMock()),
    ):
        await gsxt_takeover.run_flow(
            FakeSession(user_id=7, url=_LOGIN_URL),
            page,
            SimpleNamespace(),
            task_id=56,
            company_name="某公司",
        )

    assert status_calls[-1][1] == "failed"
    assert "等待搜索结果超时" in status_calls[-1][2]


@pytest.mark.asyncio
async def test_run_flow_captcha_timeout_marks_failed() -> None:
    from apps.automation.services.gsxt import gsxt_takeover

    page = FakeFlowPage()
    detail = FakeDetailPage(captcha_after=999)
    status_calls: list[tuple[int, str, str]] = []

    async def fake_set_status(task_id: int, status: str, message: str) -> None:
        status_calls.append((task_id, status, message))

    with (
        patch.object(gsxt_takeover, "SEND_CAPTCHA_TIMEOUT", 0.0),
        patch.object(gsxt_takeover, "_set_task_status", side_effect=fake_set_status),
        patch.object(gsxt_takeover, "_click_company_detail", new=AsyncMock(return_value=detail)),
        patch.object(gsxt_takeover, "_sleep", new=AsyncMock()),
    ):
        await gsxt_takeover.run_flow(
            FakeSession(user_id=7, url=_LOGIN_URL),
            page,
            SimpleNamespace(),
            task_id=57,
            company_name="某公司",
        )

    assert status_calls[-1][1] == "failed"
    assert "等待发送报告验证码超时" in status_calls[-1][2]


@pytest.mark.asyncio
async def test_run_flow_dialog_failure_message_marks_failed() -> None:
    from apps.automation.services.gsxt import gsxt_takeover

    page = FakeFlowPage()
    detail = FakeDetailPage(dialog_message="发送失败：企业信息有误")
    status_calls: list[tuple[int, str, str]] = []

    async def fake_set_status(task_id: int, status: str, message: str) -> None:
        status_calls.append((task_id, status, message))

    with (
        patch.object(gsxt_takeover, "_set_task_status", side_effect=fake_set_status),
        patch.object(gsxt_takeover, "_click_company_detail", new=AsyncMock(return_value=detail)),
        patch.object(gsxt_takeover, "_sleep", new=AsyncMock()),
    ):
        await gsxt_takeover.run_flow(
            FakeSession(user_id=7, url=_LOGIN_URL),
            page,
            SimpleNamespace(),
            task_id=58,
            company_name="某公司",
        )

    assert status_calls[-1][1] == "failed"
    assert "发送报告失败" in status_calls[-1][2]


@pytest.mark.asyncio
async def test_run_flow_exception_marks_failed_and_does_not_raise() -> None:
    from apps.automation.services.gsxt import gsxt_takeover

    page = FakeFlowPage()
    status_calls: list[tuple[int, str, str]] = []

    async def fake_set_status(task_id: int, status: str, message: str) -> None:
        status_calls.append((task_id, status, message))

    with (
        patch.object(gsxt_takeover, "_set_task_status", side_effect=fake_set_status),
        patch.object(gsxt_takeover, "_click_company_detail", new=AsyncMock(side_effect=RuntimeError("boom"))),
        patch.object(gsxt_takeover, "_sleep", new=AsyncMock()),
    ):
        await gsxt_takeover.run_flow(
            FakeSession(user_id=7, url=_LOGIN_URL),
            page,
            SimpleNamespace(),
            task_id=59,
            company_name="某公司",
        )

    assert status_calls[-1][1] == "failed"
    # 不把堆栈写进 DB：只是可读短语
    assert "Traceback" not in status_calls[-1][2]
    assert "页面操作失败" in status_calls[-1][2]


# ── API 端点 POST /clients/{id}/gsxt-takeover ──────────────────


def _user(*perms: str) -> MagicMock:
    user = MagicMock(is_authenticated=True, is_admin=False, is_staff=False, is_superuser=False, id=7)
    user.has_perm.side_effect = lambda perm: perm in perms
    return user


def _request(user: Any) -> SimpleNamespace:
    return SimpleNamespace(user=user, auth=None, method="POST", path="/api/v1/client/clients/1/gsxt-takeover")


def _client_row(client_type: str = "legal") -> SimpleNamespace:
    return SimpleNamespace(
        id=1,
        name="某" + "公司",
        client_type=client_type,
        id_number="PLACEHOLDER" + "CREDITCODE01",
        owner_id=None,
    )


def test_gsxt_takeover_endpoint_creates_task_and_returns_session() -> None:
    from apps.client.api.client_gsxt_api import submit_gsxt_takeover

    cred_port = MagicMock()
    cred_port.get_gsxt_credential.return_value = SimpleNamespace(id=42, account="acct-placeholder")
    gsxt_port = MagicMock()
    gsxt_port.create_report_task.return_value = 77
    gsxt_port.start_takeover.return_value = {
        "session_id": "sess-77",
        "status": "running",
        "url": _LOGIN_URL,
    }

    service_mod = "apps.client.services.client_gsxt_report_service"
    with (
        patch(f"{service_mod}.ClientInternalQueryService.get_client", return_value=_client_row("legal")),
        patch(f"{service_mod}.get_credential_port", return_value=cred_port),
        patch(f"{service_mod}.get_gsxt_report_port", return_value=gsxt_port),
    ):
        result = submit_gsxt_takeover(_request(_user("client.change_client")), client_id=1)

    gsxt_port.create_report_task.assert_called_once_with(
        client_id=1,
        company_name="某" + "公司",
        credit_code="PLACEHOLDER" + "CREDITCODE01",
    )
    gsxt_port.start_takeover.assert_called_once_with(
        credential_id=42,
        task_id=77,
        user_id=7,
        company_name="某" + "公司",
        credit_code="PLACEHOLDER" + "CREDITCODE01",
    )
    # 旧的有头/CDP 登录链路不得被调
    gsxt_port.start_login.assert_not_called()
    assert result.task_id == 77
    assert result.session_id == "sess-77"
    assert result.status == "running"
    assert result.url == _LOGIN_URL
    payload = result.model_dump()
    assert set(payload) == {"task_id", "session_id", "status", "url"}
    assert "acct-placeholder" not in str(payload)
    assert "password" not in str(payload).lower()
