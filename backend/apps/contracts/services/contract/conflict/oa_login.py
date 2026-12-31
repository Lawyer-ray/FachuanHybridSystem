"""律所 OA 扫码登录会话（进程内单例）。

═══ 这条链路解决什么 ═══
利冲预查用的是**律师自己的 OA 登录态**（cookie 文件）。cookie 过期时后端只能回
「没查成：OA 登录态已失效」——但这句话对律师没有可执行性：他既不知道去哪里登录，
也不知道登录完要回来重查。于是把「拉起扫码登录窗口」做成一个可被界面调用的动作：
点一下 → 后端开一个有头浏览器 → 扫企业微信 → cookie 落盘 → 界面自动重查。

═══ 为什么是进程内、按律师分键 ═══
浏览器窗口必须由**真正在跑登录的那个 worker** 持有，跨 worker 共享状态没有意义
（另一个 worker 弹不出窗口）。按律师分键是硬要求：一份会话若进程级共享，任一已登录
律师轮询就能读到别人的二维码、还能 restart 中止别人的登录会话。同一个律师并发点两次
不该开出两个浏览器，所以每个会话用互斥锁 + 单线程收口；dev（uvicorn 单进程）与
gunicorn 单 worker 都成立，多 worker 时最多是「每个 worker 每个律师各有一个窗口」——
比把这个状态塞进 Redis 再互相抢要简单得多。

═══ 不吞错 ═══
登录失败（超时没人扫、账密错、网关拦）要能被界面读到：`failed` + 具体原因，
前端据此给「重新打开登录窗口」而不是干等。
"""

from __future__ import annotations

import asyncio
import base64
import logging
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any, Literal

from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME, SUPPORTED_SITES, create_adapter

logger = logging.getLogger(__name__)

OaLoginState = Literal["idle", "running", "success", "failed"]

#: 扫码窗口的等待上限（与 `JtnAuthService.perform_sso_login` 的 180s 对齐，留一点余量）
_WAIT_HINT_SECONDS = 180

#: 登录线程可能抛出的异常：超时没人扫（asyncio/Playwright 的 TimeoutError）、
#: 账密错 / 网关拦（RuntimeError）、浏览器起不来（OSError / Playwright Error）。
#: 不用 `except Exception`：仓库有宽 except 棘轮门禁（pre-commit 的
#: `forbid-new-broad-except` + `tests/ci/structure/test_exception_ratchet.py`）。
_LOGIN_ERRORS: tuple[type[BaseException], ...] = (RuntimeError, OSError, asyncio.TimeoutError)
try:  # pragma: no cover - playwright 是 oa_filing 的既有依赖
    from playwright.async_api import Error as _PlaywrightError

    _LOGIN_ERRORS = (*_LOGIN_ERRORS, _PlaywrightError)
except ImportError:  # pragma: no cover
    pass


def _failure_message(exc: BaseException) -> str:
    """把登录线程的底层异常收敛成固定对外文案（不泄露路径/网关响应/站点清单）。

    080-be-contracts-2：``OaLoginStatus.message`` 经 GET oa-login 原样返回给前端，
    底层异常文本（Playwright/OSError/RuntimeError）只进服务端日志。
    """
    if isinstance(exc, OSError):
        return "登录失败：浏览器启动失败，请稍后重试"
    return "登录失败：OA 登录流程失败，请稍后重试"


@dataclass
class OaLoginStatus:
    """一次登录会话的对外状态（原样序列化给 API）。

    `qr_png` 是二维码截帧的 base64：登录跑在无头浏览器里，界面拿这张图自己渲染，
    律师不再需要「去看后端弹出来的那个窗口」。
    """

    state: OaLoginState
    message: str
    updated_at: float
    qr_png: str | None = None


def start_oa_login_for_lawyer(
    lawyer_id: int,
    refresh: bool = False,
    restart: bool = False,
    site_name: str | None = None,
) -> dict[str, Any]:
    """取该律师登记的 OA 账号，拉起一次扫码登录（服务层持有 ORM，API 层不碰 Model）。

    ``site_name`` 可选：显式传入时只查该站点；缺省时在 ``SUPPORTED_SITES`` 内按最近登录
    选凭证（默认站点存在凭证时与旧行为等价）。

    Raises:
        ValidationException: 该律师没有登记律所 OA 账号（无法扫码登录）。
    """
    from apps.core.exceptions import ValidationException
    from apps.organization.models.credential import AccountCredential

    if site_name:
        credential = (
            AccountCredential.objects.filter(lawyer_id=lawyer_id, site_name=site_name)
            .order_by("-last_login_success_at", "-id")
            .first()
        )
    else:
        credential = (
            AccountCredential.objects.filter(lawyer_id=lawyer_id, site_name__in=SUPPORTED_SITES)
            .order_by("-last_login_success_at", "-id")
            .first()
        )
    if credential is None:
        raise ValidationException(
            message="该律师尚未在「账号密码」里登记律所 OA 账号，无法扫码登录",
            code="OA_CREDENTIAL_MISSING",
        )
    resolved_site = site_name or str(getattr(credential, "site_name", "") or DEFAULT_SITE_NAME)
    return OaLoginManager.for_lawyer(lawyer_id).start(
        account=credential.account,
        password=credential.password,
        site_name=resolved_site,
        refresh=refresh,
        restart=restart,
    )


class OaLoginManager:
    """一个律师的 OA 扫码登录会话（状态 + 登录线程）。

    每个律师一份，经 `for_lawyer(lawyer_id)` 取：别人的会话既读不到也中止不了。
    """

    _sessions: dict[int, OaLoginManager] = {}
    _sessions_lock = threading.Lock()

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._status = OaLoginStatus(state="idle", message="", updated_at=0.0)
        self._thread: threading.Thread | None = None
        #: 当前会话使用的 OA 站点（由 start 写入，登录线程按它经注册表取 adapter）
        self._site_name: str = DEFAULT_SITE_NAME
        #: 界面点「刷新二维码」时置位：登录线程在等扫码的循环里看到就重截一张
        self._refresh = threading.Event()
        #: 界面点「重新登录」时置位：等扫码的循环看到就放弃本次会话（可能已卡死）
        self._abort = threading.Event()

    @classmethod
    def for_lawyer(cls, lawyer_id: int) -> OaLoginManager:
        """取该律师自己的会话（首次调用时创建）。"""
        with cls._sessions_lock:
            if lawyer_id not in cls._sessions:
                cls._sessions[lawyer_id] = cls()
            return cls._sessions[lawyer_id]

    def status(self) -> dict[str, Any]:
        with self._lock:
            return asdict(self._status)

    def start(
        self,
        *,
        account: str,
        password: str,
        site_name: str = DEFAULT_SITE_NAME,
        refresh: bool = False,
        restart: bool = False,
    ) -> dict[str, Any]:
        """拉起一次扫码登录；已在跑就直接返回当前状态（不开第二个窗口）。

        - `refresh=True`：二维码看不清/想换一张时重截一次，**不重启浏览器**；
        - `restart=True`：**放弃当前会话**并重新开始。用于「卡住了、一直是转圈、
          二维码压根没出来」——先让等待中的循环退出，再起新会话，否则界面会一直
          收到那个卡死会话的旧状态。
        """
        if restart:
            self._abort_current()
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                if refresh:
                    self._refresh.set()
                return asdict(self._status)
            self._refresh.clear()
            self._abort.clear()
            self._site_name = site_name or DEFAULT_SITE_NAME
            self._status = OaLoginStatus(
                state="running",
                message=f"已弹出 OA 登录窗口，请用企业微信扫码（最多 {_WAIT_HINT_SECONDS} 秒）",
                updated_at=time.time(),
            )
            self._thread = threading.Thread(
                target=self._run,
                args=(account, password),
                name="oa-sso-login",
                daemon=True,
            )
            self._thread.start()
            return asdict(self._status)

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _abort_current(self) -> None:
        """让正在跑的会话退出（幂等）。等不到就放弃等待，不阻塞界面请求。"""
        thread = self._thread
        if thread is None or not thread.is_alive():
            return
        self._abort.set()
        thread.join(timeout=3)
        logger.info("OA 扫码登录: 已中止上一次会话，准备重新开始")

    def _set(self, state: OaLoginState, message: str, qr_png: str | None = None) -> None:
        with self._lock:
            self._status = OaLoginStatus(state=state, message=message, updated_at=time.time(), qr_png=qr_png)
        logger.info("OA 扫码登录状态 → %s: %s", state, message)

    def _publish_qr(self, png: bytes, note: str) -> None:
        """登录线程回调：把二维码截帧挂到状态上，前端轮询即可拿到。"""
        encoded = base64.b64encode(png).decode("ascii")
        with self._lock:
            self._status = OaLoginStatus(state="running", message=note, updated_at=time.time(), qr_png=encoded)
        logger.info("OA 扫码登录: 已推送二维码（%d bytes）", len(png))

    def _run(self, account: str, password: str) -> None:
        try:
            # 经注册表按站点取 adapter（所目录外不直接 import 具体所脚本）。
            adapter = create_adapter(self._site_name, account, password)

            # 无头 + 二维码推流：律师在网页里扫码，不再依赖后端弹窗。
            # refresh/abort 事件必须传进去，否则「刷新二维码」不换码、restart 也收不到中止信号。
            cookies = asyncio.run(
                adapter.sso_login_publish_qr(
                    self._publish_qr,
                    refresh_event=self._refresh,
                    abort_event=self._abort,
                )
            )
            self._set("success", f"登录成功（{len(cookies)} 个 cookie），可以重查利冲了")
        except TimeoutError as exc:
            # TimeoutError 是 OSError 子类，必须先于 _LOGIN_ERRORS 捕获
            logger.warning("OA 扫码登录超时: %s", exc)
            self._set("failed", "登录失败：扫码超时，请重新打开登录窗口")
        except ValueError as exc:
            # 080-be-contracts-2：create_adapter 对未登记 OA 站点抛 ValueError，
            # 原文带站点清单；对外只给固定文案，详情进服务端日志
            logger.warning("OA 扫码登录站点不支持: %s", exc)
            self._set("failed", "登录失败：当前 OA 站点不支持，请联系管理员")
        except _LOGIN_ERRORS as exc:  # 任何失败都要落成状态给界面看
            logger.warning("OA 扫码登录失败: %s", exc)
            self._set("failed", _failure_message(exc))
        except (ImportError, LookupError, TypeError) as exc:
            # 导入失败 / cookies=None 时 len / 键缺失等：不落状态界面会无限轮询「请扫码」
            logger.warning("OA 扫码登录异常失败: %s", exc)
            self._set("failed", "登录失败：OA 登录流程异常，请稍后重试")
        finally:
            # 兜底：任何未预期异常（如 AttributeError）逃出线程也不能让状态停在 running
            with self._lock:
                still_running = self._status.state == "running"
            if still_running:
                logger.error("OA 扫码登录线程异常退出")
                self._set("failed", "登录失败：登录线程异常退出")
