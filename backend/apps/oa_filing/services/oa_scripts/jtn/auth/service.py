"""金诚同达 OA 统一登录服务。

集中管理 SSO 扫码登录、HTTP POST 登录、Cookie 持久化。
所有子模块（filing / case_import / client_import）统一使用此服务。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from .constants import _HTTP_HEADERS, _LOGIN_URL, cookie_path

logger = logging.getLogger("apps.oa_filing.jtn_auth")

# 同一进程内保护 cookies 文件读写的线程锁（后台线程与请求线程可能同时刷新会话）。
_COOKIE_IO_LOCK = threading.RLock()

#: 等企业微信扫码的上限（毫秒）。单独抽常量：日志文案里的秒数必须由它派生，
#: 否则调大调小之后「日志说 180 秒、实际等 300 秒」这种漂移没人会发现。
SSO_SCAN_TIMEOUT_MS = 180_000

#: Playwright 的 TimeoutError 与 asyncio 的是两个类，捕获时必须写准；
#: playwright 不在环境里时退化成 asyncio.TimeoutError（不会误吞业务异常）。
try:  # pragma: no cover - playwright 是既有依赖，但允许缺席
    from playwright.async_api import TimeoutError as _PWTimeoutError

    _PW_TIMEOUT: tuple[type[BaseException], ...] = (_PWTimeoutError, asyncio.TimeoutError)
except ImportError:  # pragma: no cover
    _PW_TIMEOUT = (asyncio.TimeoutError,)


class JtnAuthService:  # pragma: no cover
    """金诚同达 OA 统一登录服务。

    使用方式::

        auth = JtnAuthService("account", "password")

        # 确保有有效 cookies（优先缓存，过期则重新登录）
        cookies = await auth.ensure_cookies()

        # 注入到 httpx
        inject_to_httpx(client, cookies)

        # 注入到 Playwright
        await inject_to_context(context, cookies)
    """

    def __init__(self, account: str, password: str) -> None:
        self._account = account
        self._password = password
        self._cookie_path = cookie_path(account)

    # ------------------------------------------------------------------
    # Cookie 持久化（按 OA 账号隔离）
    # ------------------------------------------------------------------

    def save_cookies(self, cookies: list[dict[str, Any]]) -> None:
        """原子保存 cookies 到磁盘（同目录临时文件 + os.replace，0600 权限）。

        并发读写时直接 write_text 会让另一线程读到半截 JSON；先写临时文件再
        os.replace 保证要么是旧文件、要么是完整新文件。
        """
        with _COOKIE_IO_LOCK:
            self._cookie_path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(cookies, indent=2, ensure_ascii=False)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(self._cookie_path.parent), prefix=f".{self._cookie_path.name}.", suffix=".tmp"
            )
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.chmod(tmp_path, 0o600)
                os.replace(tmp_path, self._cookie_path)
            except BaseException:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
        logger.info("已保存 %d 个 cookies 到 %s", len(cookies), self._cookie_path)

    def load_cookies(self) -> list[dict[str, Any]] | None:
        """从磁盘加载 cookies，过滤已过期的。"""
        with _COOKIE_IO_LOCK:
            if not self._cookie_path.exists():
                return None
            try:
                cookies = json.loads(self._cookie_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return None

        if not isinstance(cookies, list):
            return None
        now = time.time()
        valid = []
        for c in cookies:
            if not isinstance(c, dict):
                continue
            expires = c.get("expires", -1)
            if expires is None:
                expires = -1
            if expires == -1 or expires > now:
                valid.append(c)
        if not valid:
            logger.info("缓存 cookies 已全部过期")
            return None
        logger.info("加载了 %d 个有效 cookies", len(valid))
        return valid

    # ------------------------------------------------------------------
    # SSO 扫码登录（Playwright 有头模式）
    # ------------------------------------------------------------------

    async def perform_sso_login(self, page: Any, context: Any) -> list[dict[str, Any]]:
        """在已有浏览器页面中执行 SSO 扫码 + 凭证登录。

        复用传入的 page/context，不在内部创建新浏览器窗口。
        调用方应确保 page 已打开到 OA 登录页（或会被重定向到登录页）。
        """
        # 1. 确保在当前页面操作
        logger.info("SSO 登录: 打开 %s", _LOGIN_URL)
        await page.goto(_LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)
        # 登录页 JS 异步渲染：等扫码图标或账密表单任一出现（替代固定 sleep(3)）
        await _wait_first(page, (*_QR_SELECTORS, 'input[name="userid"]'), 10_000)

        # 2. 尝试点击扫码图标（失败不阻塞，用户可手动点击）
        try:
            await _click_qr_icon(page)
            # 等二维码元素真正渲染出来（替代固定 sleep(2)）
            await _wait_first(page, _QR_SELECTORS, 5_000)
        except RuntimeError:
            logger.warning("未自动找到扫码图标，请在浏览器中手动点击扫码")
        logger.info("SSO 登录: 请用企业微信扫码（等待 %d 秒）", SSO_SCAN_TIMEOUT_MS // 1000)

        # 3. 等待扫码完成，跳转回 OA 登录页
        await page.wait_for_url("**/ims.jtn.com/**", timeout=SSO_SCAN_TIMEOUT_MS)
        # 等账密表单渲染完成（替代固定 sleep(3)）
        await page.wait_for_selector('input[name="userid"]', timeout=15_000)
        logger.info("SSO 登录: 扫码完成，回到 OA 登录页")

        # 4. 填写账号密码并登录
        await page.fill('input[name="userid"]', self._account)
        await page.fill('input[name="password"]', self._password)
        await page.click("button.input_btn")
        # 等跳离登录页（替代固定 sleep(5)）；超时仍停在登录页由下方统一报错
        try:
            await page.wait_for_url(lambda url: "login" not in url.lower(), timeout=15_000)
        except _PW_TIMEOUT:
            pass

        # 5. 验证登录结果
        if "login" in page.url.lower():
            raise RuntimeError("OA 登录失败，请检查账号密码")

        logger.info("SSO 登录成功，当前页面: %s", page.url)

        # 6. 捕获 cookies 并保存
        cookies = await self._capture_cookies(context)
        self.save_cookies(cookies)
        return cookies

    async def sso_login(self) -> list[dict[str, Any]]:
        """完整的 SSO 扫码 + 凭证登录流程（新建浏览器窗口）。

        适用于 standalone 场景（如首次登录或测试）。
        已打开 OA 页面的场景应使用 perform_sso_login() 复用现有窗口。
        """
        from apps.core.services.browser import create_browser_async

        # 这一行**必须**在起浏览器之前记：以前第一行日志在 perform_sso_login 里，
        # 2026-12-02 那次线程在「起浏览器」那几秒里被杀，于是日志只停在调用方的
        # 「SSO 登录 OA（需要扫码）」，看上去像什么都没发生，排障时无法区分
        # 「没扫码」与「进程已经被换掉」（见 services/session_heartbeat.py 的事故说明）。
        logger.info(
            "SSO 登录: 正在启动有头浏览器（窗口会弹在本机桌面），随后请用企业微信扫码，最多等 %d 秒",
            SSO_SCAN_TIMEOUT_MS // 1000,
        )
        async with create_browser_async("default", headless=False) as (page, context):
            return await self.perform_sso_login(page, context)

    async def sso_login_publish_qr(
        self, on_qr: Any, refresh_event: Any = None, abort_event: Any = None
    ) -> list[dict[str, Any]]:
        """无头 SSO 登录，并把**二维码截帧**通过 `on_qr(png_bytes, note)` 推给界面。

        ═══ 二维码是怎么来的（2026-12-04 逆向实测）═══
        页面 JS 调 `GET /api/tpslogin/link?login_scene=feilian&next=…` 拿到
        `data[0].login_url`，那个 URL 的 query 里带着 `qrscan_url`（企业微信
        OAuth 地址）和 `token`；二维码就是把 `qrscan_url` 画成 canvas。

        这一步**没法搬到浏览器外**：同样的请求头 + 同样的 cookie 用 httpx 重放，
        接口一律回 `data:null`（csrf-token / session / auth-node-index-web 全带上
        也不行），只有页面自己的 XHR 能拿到。所以做法是——**不点按钮，直接读页面
        自己那次请求的响应**，再把页面导到那个 `login_url`。

        好处：省掉「一键登录 → 协议与告知说明 → 同意」这一串点击（那是之前失败的
        主要来源：按钮没渲染出来就点了图标，于是同意框永远没人点）。实测出码从
        13~18 秒降到 ~7 秒，而且不再依赖任何按钮文案。
        """
        from apps.core.services.browser import create_browser_async

        logger.info("SSO 登录（无头 + 二维码推流）: 打开 %s", _LOGIN_URL)
        async with create_browser_async("default", headless=True) as (page, context):
            await _open_qr_page(page)
            on_qr(*await _capture_qr(page))
            await _wait_scan_refreshing_qr(page, context, on_qr, refresh_event, abort_event)

            target = page
            await target.wait_for_selector('input[name="userid"]', timeout=15_000)
            await target.fill('input[name="userid"]', self._account)
            await target.fill('input[name="password"]', self._password)
            await target.click("button.input_btn")
            try:
                await target.wait_for_url(lambda url: "login" not in url.lower(), timeout=15_000)
            except _PW_TIMEOUT:
                pass
            if "login" in target.url.lower():
                raise RuntimeError("OA 登录失败，请检查账号密码")

            cookies = await self._capture_cookies(context)
            self.save_cookies(cookies)
            return cookies

    async def _capture_cookies(self, context: Any) -> list[dict[str, Any]]:
        """从 Playwright context 捕获 cookies 并转为可序列化格式。"""
        raw_cookies: list[Any] = await context.cookies()
        return [
            {
                "name": c["name"],
                "value": c["value"],
                "domain": c["domain"],
                "path": c["path"],
                "expires": c.get("expires"),
            }
            for c in raw_cookies
        ]

    # ------------------------------------------------------------------
    # 统一入口
    # ------------------------------------------------------------------

    async def ensure_cookies(self) -> list[dict[str, Any]]:
        """确保有有效的 cookies，优先使用缓存，过期则 SSO 登录。"""
        cached = self.load_cookies()
        if cached is not None:
            return cached
        return await self.sso_login()

    # ------------------------------------------------------------------
    # HTTP POST 登录（无浏览器）
    # ------------------------------------------------------------------

    async def http_login(self) -> dict[str, str]:
        """通过 HTTP POST 登录 OA，返回 cookies dict。

        GET 登录页 → 提取 CSRFToken → POST 账号密码 → 返回 cookies。
        适用于 case_import / client_import 等不需要浏览器扫码的场景。
        失败判定为强口径：停在登录页且带账密表单、正文含登录失败文案，
        或被弹到 SSO 门户/网关（access.jtn.com / corplink）——后者说明会话
        未被网关放行，账密 POST 根本没到 OA 应用层，不能算登录成功。
        """
        from ..http_session import has_login_error_text, has_login_form, is_login_url, is_sso_gateway_url

        logger.info("HTTP 登录 OA: %s", _LOGIN_URL)

        async with httpx.AsyncClient(
            headers=_HTTP_HEADERS, follow_redirects=True, timeout=15, trust_env=False
        ) as client:
            login_resp = await client.get(_LOGIN_URL)
            csrf_match = re.search(r'name=["\']CSRFToken["\'] value=["\']([^"\']+)["\']', login_resp.text)
            csrf = csrf_match.group(1) if csrf_match else ""

            login_result = await client.post(
                _LOGIN_URL,
                data={"CSRFToken": csrf, "userid": self._account, "password": self._password},
            )

            if is_sso_gateway_url(login_result.url):
                raise RuntimeError(
                    "OA 登录被 SSO 网关拦截（access.jtn.com），HTTP 账密登录不可用；"
                    "请先在浏览器完成一次 OA 登录刷新会话后重试"
                )
            stayed_on_login_with_form = is_login_url(login_result.url) and has_login_form(login_result.text)
            if stayed_on_login_with_form or has_login_error_text(login_result.text):
                raise RuntimeError(f"OA 登录失败，账号或密码错误: {self._account}")

            # 会话 cookie 以客户端累积 jar 为准（会话往往由 GET 登录页的 Set-Cookie 下发）
            cookies = dict(client.cookies.items())

        logger.info("HTTP 登录成功，获取 cookie=%d", len(cookies))
        return cookies

    # ------------------------------------------------------------------
    # Cookie 注入
    # ------------------------------------------------------------------


# ↓↓ 由 JtnAuthService 下沉的模块级纯函数（四层架构静态方法棘轮）
#: 「一键登录」主按钮（点了才跳二维码页）
_ONE_CLICK_SELECTORS: tuple[str, ...] = (
    'button:has-text("一键登录")',
    'a:has-text("一键登录")',
    'div[role="button"]:has-text("一键登录")',
    "text=一键登录",
)

#: 二维码元素（企业微信 / 通用 SSO）
_QR_SELECTORS: tuple[str, ...] = (
    'img[src*="qrcode"]',
    'img[src*="qr"]',
    'img[src*="ewm"]',
    'img[src^="data:image"]',
    "canvas",
    ".qrcode img",
    ".qr-code img",
    "#qrcode img",
    ".login-qrcode img",
)


async def _wait_first(page: Any, selectors: tuple[str, ...], timeout_ms: int = 20_000) -> Any | None:
    """等第一个可见元素出现（页面是 JS 渲染的，一次性 `count()` 会踩空）。

    实测：同一个登录页，有时 1 秒就有「一键登录」，有时 6 秒才渲染出来。
    以前只查一次，查不到就退回点扫码图标 —— 而那条路不会弹同意框，于是二维码永远
    出不来（2026-12-04 线上就是这样卡了 3 分钟直到超时）。
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_ms / 1000
    while loop.time() < deadline:
        element = await _first_visible(page, selectors)
        if element is not None:
            return element
        await asyncio.sleep(0.4)
    return None


async def _first_visible(page: Any, selectors: tuple[str, ...]) -> Any | None:
    """按顺序找第一个可见元素；全找不到返回 None（不抛错）。"""
    for sel in selectors:
        loc = page.locator(sel)
        if await loc.count() == 0:
            continue
        first = loc.first
        if await first.is_visible():
            return first
    return None


def _latest_page(context: Any, fallback: Any) -> Any:
    """最新打开的标签页。企业微信扫码页常常是新标签，截错页面就截成登录页。"""
    pages = list(context.pages)
    return pages[-1] if len(pages) > 1 else fallback


async def _agree_and_click_login(page: Any, context: Any) -> None:
    """把登录页推进到「二维码可见」：点同意 + 一键登录 → 处理协议弹窗。"""
    await _check_agreement(page)

    # 页面是 JS 渲染的，按钮可能要等好几秒才出现
    clicked = await _wait_first(page, _ONE_CLICK_SELECTORS, 20_000)
    if clicked is not None:
        await clicked.click()
        logger.info("SSO 登录: 已点击「一键登录」")
    else:
        logger.warning("SSO 登录: 20 秒内没等到「一键登录」，改点右上角扫码图标")
        try:
            await _click_qr_icon(page)
        except RuntimeError:
            logger.warning("SSO 登录: 扫码图标也没找到，按当前页面继续")

    # 协议与告知说明：**点完哪个入口都可能弹**，必须等到并点同意，否则页面不会跳二维码
    try:
        await page.wait_for_selector(
            'button:has-text("同意"), div[role="button"]:has-text("同意")',
            timeout=15_000,
        )
        await _click_agree_dialog(page)
        logger.info("SSO 登录: 已点「协议与告知说明」里的同意")
    except _PW_TIMEOUT:
        logger.info("SSO 登录: 没有出现协议弹窗（可能已勾选过同意）")

    # 等可能弹出的新标签页（最多 5 秒）；没有新标签就继续用当前页
    if len(context.pages) > 1:
        logger.info("SSO 登录: 已打开新标签页（共 %d 个）", len(context.pages))
        return
    try:
        await context.wait_for_event("page", timeout=5_000)
        logger.info("SSO 登录: 已打开新标签页（共 %d 个）", len(context.pages))
    except _PW_TIMEOUT:
        pass


async def _check_agreement(page: Any) -> None:
    """勾上「我已阅读并同意」（只在它是原生 checkbox 时才点）。

    这页的勾选框是自绘的（input 被藏起来，只露一个方块），按坐标去猜会误点到
    「用户协议」链接、开出新标签。**不强求勾上**：不勾就点「一键登录」时，
    OA 自己会弹「协议与告知说明」，点「同意」效果相同且稳定（见 `_click_agree_dialog`）。
    """
    boxes = page.locator('input[type="checkbox"]')
    if await boxes.count() == 0:
        return
    first = boxes.first
    if await first.is_visible():
        if not await first.is_checked():
            await first.check()
            logger.info("SSO 登录: 已勾选同意事项（原生 checkbox）")


async def _click_agree_dialog(page: Any) -> bool:
    """点掉「协议与告知说明」弹窗里的「同意」。

    这是本页真正的同意入口：点完页面会跳到 `multiple-pages/qrcode-login.html`，
    二维码是页面里 240×240 的 `<canvas>`（没有 `<img>`、没有 iframe）。
    """
    for sel in ('button:has-text("同意")', 'div[role="button"]:has-text("同意")'):
        loc = page.locator(sel)
        if await loc.count() == 0:
            continue
        first = loc.first
        if await first.is_visible():
            await first.click()
            logger.info("SSO 登录: 已点「协议与告知说明」里的同意（%s）", sel)
            return True
    return False


async def _capture_qr(page: Any) -> tuple[bytes, str]:
    """截二维码，返回 `(png_bytes, 提示语)`；**等不到二维码元素就报错**。

    为什么不再退回整页截图：那会把一张缩小版的登录页推给律师，他对着那张图扫码，
    永远扫不上，而界面看起来「一切正常」。宁可直接失败并说清原因。
    """
    qr = await _wait_first(page, _QR_SELECTORS, 20_000)
    if qr is None:
        raise RuntimeError(f"页面没有出现二维码（当前地址 {page.url}）")
    box = await qr.bounding_box()
    if box and box["width"] >= 100 and box["height"] >= 100:
        return await qr.screenshot(type="png"), "请用企业微信扫码登录"
    return await qr.screenshot(type="png"), "请用企业微信扫码登录"


def _is_oa_host(url: str) -> bool:
    """URL 的主机名是不是 OA 本体（只看主机，避免被 query 里的 redirect_uri 骗到）。"""
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return False
    return host == "ims.jtn.com" or host.endswith(".ims.jtn.com")


async def _open_qr_page(page: Any) -> None:
    """打开二维码页：读页面自己那次 `/api/tpslogin/link` 的响应，再跳到 `login_url`。

    拿不到响应时才退回老的点击路径（一键登录 → 同意），保留作为兜底。
    """
    holder: dict[str, str] = {}
    login_url_ready = asyncio.Event()

    async def on_response(resp: Any) -> None:
        if "/api/tpslogin/link" not in resp.url or holder.get("login_url"):
            return
        try:
            payload = json.loads(await resp.text())
        except (ValueError, TypeError):
            return
        data = payload.get("data") or []
        if data and data[0].get("login_url"):
            holder["login_url"] = data[0]["login_url"]
            login_url_ready.set()

    page.on("response", lambda resp: asyncio.create_task(on_response(resp)))
    await page.goto(_LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)

    # 等页面自己那次 XHR 回包（事件驱动，最长 18s）；超时再退回点击路径
    try:
        await asyncio.wait_for(login_url_ready.wait(), timeout=18.0)
    except TimeoutError:
        pass

    if holder.get("login_url"):
        logger.info("SSO 登录: 已从页面 XHR 拿到二维码页地址，直接打开")
        await page.goto(holder["login_url"], wait_until="domcontentloaded", timeout=60_000)
        return

    logger.warning("SSO 登录: 没截到 /api/tpslogin/link 的响应，退回点击流程")
    await _agree_and_click_login(page, page.context)


async def _wait_scan_refreshing_qr(
    page: Any,
    context: Any,
    on_qr: Any,
    refresh_event: Any = None,
    abort_event: Any = None,
) -> None:
    """等扫码：每秒看一次主机名有没有回到 OA；手动刷新时重开二维码页。

    二维码**不会自己过期**（实测）：只有界面点「刷新二维码」才换一张。
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + SSO_SCAN_TIMEOUT_MS / 1000
    while loop.time() < deadline:
        for candidate in context.pages:
            if _is_oa_host(candidate.url):
                logger.info("SSO 登录: 扫码完成，已回到 OA（%s）", candidate.url)
                return
        if abort_event is not None and abort_event.is_set():
            raise RuntimeError("本次登录已被新的会话替换")
        if refresh_event is not None and refresh_event.is_set():
            refresh_event.clear()
            await _open_qr_page(page)
            on_qr(*await _capture_qr(page))
        await asyncio.sleep(1)
    raise TimeoutError("等待扫码超时（没有人扫码）")


async def _click_qr_icon(page: Any) -> None:
    """点击 SSO 页面右上角的扫码图标。

    按优先级尝试多种选择器策略，坐标匹配仅作最后兜底。
    """
    selectors = [
        'img[src*="scan"]',
        'img[src*="qr"]',
        'img[src*="ewm"]',  # 二维码的拼音
        'img[src*="code"]',
        'img[class*="scan"]',
        'img[class*="qr"]',
        'a[class*="scan"] img',
        'a[class*="qr"] img',
        "#scanIcon",
        "#qrIcon",
        ".scan-icon img",
        ".qr-code-icon",
    ]
    for sel in selectors:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                await el.click()
                logger.info("SSO 登录: 通过选择器 '%s' 找到扫码图标", sel)
                return
        except Exception:
            logger.debug("点击扫码图标失败（已忽略）", exc_info=True)
            continue

    # 策略 2: 宽松坐标匹配（页面右侧区域的小图标）
    all_els = await page.query_selector_all("img, svg, i[class*='icon'], span[class*='icon']")
    for el in all_els:
        try:
            box = await el.bounding_box()
            if box and box["x"] > 600 and box["y"] < 350 and box["width"] < 80 and box["height"] < 80:
                await el.click()
                logger.info("SSO 登录: 通过坐标匹配找到扫码图标 (x=%.0f, y=%.0f)", box["x"], box["y"])
                return
        except Exception:
            logger.debug("按坐标点击扫码图标失败（已忽略）", exc_info=True)
            continue

    raise RuntimeError("未找到 SSO 扫码图标")


# ↓↓ 由 JtnAuthService 下沉的模块级纯函数（四层架构静态方法棘轮）
def inject_to_httpx(client: Any, cookies: list[dict[str, Any]]) -> None:
    """将 cookies 注入 httpx.Client / httpx.AsyncClient。"""
    for c in cookies:
        client.cookies.set(c["name"], c["value"], domain=c["domain"])


# ↓↓ 由 JtnAuthService 下沉的模块级纯函数（四层架构静态方法棘轮）
async def inject_to_context(context: Any, cookies: list[dict[str, Any]]) -> None:
    """将 cookies 注入 Playwright BrowserContext。

    空 domain（旧版扁平落盘遗留的脏缓存）会触发 Playwright
    "Cookie should have a url or a domain/path pair"，按 resolve_cookie_domain
    还原域名（SSO 门户 cookie → access.jtn.com，其余 → ims.jtn.com），
    path 至少为 /。
    """
    from ..http_session import resolve_cookie_domain

    for c in cookies:
        await context.add_cookies(
            [
                {
                    "name": c["name"],
                    "value": c["value"],
                    "domain": resolve_cookie_domain(c),
                    "path": c.get("path") or "/",
                }
            ]
        )
