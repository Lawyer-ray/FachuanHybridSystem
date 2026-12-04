"""金诚同达 OA 统一登录服务。

集中管理 SSO 扫码登录、HTTP POST 登录、Cookie 持久化。
所有子模块（filing / case_import / client_import）统一使用此服务。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

import httpx

from .constants import _HTTP_HEADERS, _LOGIN_URL, cookie_path

logger = logging.getLogger("apps.oa_filing.jtn_auth")

#: 等企业微信扫码的上限（毫秒）。单独抽常量：日志文案里的秒数必须由它派生，
#: 否则调大调小之后「日志说 180 秒、实际等 300 秒」这种漂移没人会发现。
SSO_SCAN_TIMEOUT_MS = 180_000

#: 等扫码期间「二维码刷新」的节拍：二维码会有有效期，界面上的图得跟着换。
QR_REFRESH_MS = 45_000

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
        """保存 cookies 到磁盘。"""
        self._cookie_path.parent.mkdir(parents=True, exist_ok=True)
        self._cookie_path.write_text(json.dumps(cookies, indent=2, ensure_ascii=False))
        logger.info("已保存 %d 个 cookies 到 %s", len(cookies), self._cookie_path)

    def load_cookies(self) -> list[dict[str, Any]] | None:
        """从磁盘加载 cookies，过滤已过期的。"""
        if not self._cookie_path.exists():
            return None
        try:
            cookies = json.loads(self._cookie_path.read_text())
        except (json.JSONDecodeError, OSError):
            return None

        now = time.time()
        valid = []
        for c in cookies:
            expires = c.get("expires", -1)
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
        await asyncio.sleep(3)

        # 2. 尝试点击扫码图标（失败不阻塞，用户可手动点击）
        try:
            await _click_qr_icon(page)
            await asyncio.sleep(2)
        except RuntimeError:
            logger.warning("未自动找到扫码图标，请在浏览器中手动点击扫码")
        logger.info("SSO 登录: 请用企业微信扫码（等待 %d 秒）", SSO_SCAN_TIMEOUT_MS // 1000)

        # 3. 等待扫码完成，跳转回 OA 登录页
        await page.wait_for_url("**/ims.jtn.com/**", timeout=SSO_SCAN_TIMEOUT_MS)
        await asyncio.sleep(3)
        logger.info("SSO 登录: 扫码完成，回到 OA 登录页")

        # 4. 填写账号密码并登录
        await page.fill('input[name="userid"]', self._account)
        await page.fill('input[name="password"]', self._password)
        await asyncio.sleep(0.5)
        await page.click("button.input_btn")
        await asyncio.sleep(5)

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

    async def sso_login_publish_qr(self, on_qr: Any) -> list[dict[str, Any]]:
        """无头 SSO 登录，并把**二维码截帧**通过 `on_qr(png_bytes, note)` 推给调用方。

        与 `sso_login()` 的区别只有一个：浏览器不开窗口，二维码从页面里截出来交给
        界面渲染。这样律师在网页上扫码即可，不需要「转头去看后端弹出来的那个窗口」——
        远程/服务器部署时那个窗口根本看不见。

        流程：打开登录页 → 勾同意 + 一键登录（或退到右上角扫码图标）→ 截二维码 →
        等扫码（每 45 秒重截一次，二维码会过期）→ 填账密 → 落 cookie。
        """
        from apps.core.services.browser import create_browser_async

        logger.info("SSO 登录（无头 + 二维码推流）: 打开 %s", _LOGIN_URL)
        async with create_browser_async("default", headless=True) as (page, context):
            await page.goto(_LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)
            await asyncio.sleep(3)
            await _agree_and_open_qr(page)
            await asyncio.sleep(2)
            on_qr(await _capture_qr(page), "请用企业微信扫码登录")
            await _wait_scan_refreshing_qr(page, on_qr)
            await asyncio.sleep(3)

            await page.fill('input[name="userid"]', self._account)
            await page.fill('input[name="password"]', self._password)
            await asyncio.sleep(0.5)
            await page.click("button.input_btn")
            await asyncio.sleep(5)
            if "login" in page.url.lower():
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
#: 页面上的「我已阅读并同意」勾选框（企业微信快捷登录页）
_AGREE_SELECTORS: tuple[str, ...] = (
    'input[type="checkbox"]',
    'label:has-text("我已阅读") input',
    ".agree input",
    ".el-checkbox__original",
)

#: 「一键登录」主按钮（点了才跳二维码页）
_ONE_CLICK_SELECTORS: tuple[str, ...] = (
    'button:has-text("一键登录")',
    'a:has-text("一键登录")',
    'div[role="button"]:has-text("一键登录")',
    ".one-click-login",
)

#: 二维码元素（企业微信 / 通用 SSO）
_QR_SELECTORS: tuple[str, ...] = (
    'img[src*="qrcode"]',
    'img[src*="qr"]',
    'img[src*="ewm"]',
    "canvas",
    ".qrcode img",
    ".qr-code img",
    "#qrcode img",
    ".login-qrcode img",
)


async def _first_visible(page: Any, selectors: tuple[str, ...]) -> Any | None:
    """按顺序找第一个可见元素；全找不到返回 None（不抛错）。

    用 `locator.count()` 而不是 `query_selector`：前者对「页面已跳转」是安全的，
    不会在等待扫码的过程中因为一次导航把异常抛到外层。
    """
    for sel in selectors:
        loc = page.locator(sel)
        if await loc.count() == 0:
            continue
        first = loc.first
        if await first.is_visible():
            return first
    return None


async def _agree_and_open_qr(page: Any) -> None:
    """把登录页推进到「二维码可见」：勾同意 → 点一键登录，退路是右上角扫码图标。"""
    agree = await _first_visible(page, _AGREE_SELECTORS)
    if agree is not None and not await agree.is_checked():
        await agree.check()
        logger.info("SSO 登录: 已自动勾选「我已阅读并同意」")

    one_click = await _first_visible(page, _ONE_CLICK_SELECTORS)
    if one_click is not None:
        await one_click.click()
        logger.info("SSO 登录: 已点击「一键登录」，等待二维码页")
        return

    try:
        await _click_qr_icon(page)
    except RuntimeError:
        logger.warning("SSO 登录: 既没找到「一键登录」也没找到扫码图标，按当前页面继续")


async def _capture_qr(page: Any) -> bytes:
    """截二维码：优先截二维码元素本身，找不到就退回整页截图（仍能扫）。"""
    qr = await _first_visible(page, _QR_SELECTORS)
    if qr is not None:
        box = await qr.bounding_box()
        if box and box["width"] >= 80 and box["height"] >= 80:
            return await qr.screenshot(type="png")
    return await page.screenshot(type="png")


async def _wait_scan_refreshing_qr(page: Any, on_qr: Any) -> None:
    """等扫码，同时每 45 秒重截一次二维码（二维码会过期，界面上的图不能一直不变）。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + SSO_SCAN_TIMEOUT_MS / 1000
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise TimeoutError("等待扫码超时（没有人扫码）")
        try:
            await page.wait_for_url("**/ims.jtn.com/**", timeout=min(QR_REFRESH_MS, int(remaining * 1000)))
            logger.info("SSO 登录: 扫码完成，已回到 OA 登录页")
            return
        except _PW_TIMEOUT:
            on_qr(await _capture_qr(page), "二维码已刷新，请用企业微信扫码")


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
    """将 cookies 注入 Playwright BrowserContext。"""
    for c in cookies:
        await context.add_cookies(
            [
                {
                    "name": c["name"],
                    "value": c["value"],
                    "domain": c["domain"],
                    "path": c.get("path", "/"),
                }
            ]
        )
