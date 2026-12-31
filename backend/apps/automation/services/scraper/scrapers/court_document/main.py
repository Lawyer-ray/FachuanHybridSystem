"""
法院文书下载爬虫主入口

根据 URL 或页面结构自动选择对应的下载策略
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlparse

import httpx

from apps.core.services.browser import BrowserInstallError, browser_binary_available
from apps.core.utils.outbound_guard import OutboundTargetError, validate_outbound_url

from ._http import court_client
from .base_court_scraper import BaseCourtDocumentScraper, as_sync_context, as_sync_page
from .errors import CourtDocumentDownloadError
from .zxfw_scraper import ZxfwCourtScraper

if TYPE_CHECKING:
    from apps.core.interfaces import ICourtDocumentService

logger = logging.getLogger("apps.automation")

# 跨平台安装命令：Windows 上没有 .venv/bin/playwright 这种路径，统一用 python -m
_PLAYWRIGHT_INSTALL_CMD = "python -m playwright install chromium"


def _probe_platform_via_http(url: str) -> str | None:  # pragma: no cover
    """用一次普通 HTTP GET 识别未知域名平台；命中就返回平台标识，不必启动浏览器。

    为什么静态探针能覆盖大多数情况：这些平台「我是谁」的痕迹多数直接写死在服务端返回的
    HTML 或跳转后的 URL 里——一张网的 ``getwslistbysdbhnew`` 接口名、道律短信入口的
    ``/hb/msg=``、简易送达页面里的 ``sifayun.com``、司法送达网的 ``checkyzm`` + ``wslist``、
    广东电子送达的 ``downloadpackclass``，都在首屏文本内，不必执行 JS 就能读到。
    相比之下开一次浏览器是秒级启动 + 常驻内存，还要求机器上确实装着 Chromium 二进制。

    探不出来的情况（留给 ``_detect_platform_by_structure`` 兜底）：
    - 特征字符串由 XHR/前端路由渲染后才出现，匿名 GET 的首屏 HTML 里没有；
    - 特征只体现在 ``page.frames`` 这类由 JS 注入的 iframe 结构上；
    - 特征只以 CSS 选择器形式成立（如 ``#checkCode``），HTML 里没有对应字面量；
    - 站点要求登录/鉴权，匿名 GET 被重定向到登录页；
    - 网络层直接失败（DNS、超时、TLS、状态码异常），连内容都拿不到。

    判定顺序固定：先 URL 硬特征（入口路径/域名），再 HTML 关键字；平台标识与浏览器结构探测
    共用同一套取值（jysd/daolv/zxfw/sfdw/gdems），避免同一页面在两条路径上得出不同结论。
    """
    try:
        with court_client(follow_redirects=True, timeout=20.0) as client:
            resp = client.get(url)
            resp.raise_for_status()
            final_url = str(resp.url).lower()
            content_lower = resp.text.lower()
            # 只把 URL 拆成 host / path 再判：对整串做 `"x.com" in url` 属于
            # 「不完整 URL 子串消毒」（CodeQL py/incomplete-url-substring-sanitization），
            # 既能被 `?u=sifayun.com` 这类查询串骗过，也是本仓 Alerts gate 的硬门之一。
            parsed_final = urlparse(final_url)
            final_host = (parsed_final.hostname or "").lower()
            final_path = parsed_final.path.lower()
    except (httpx.HTTPError, OSError, ValueError, OutboundTargetError) as exc:
        # court_client 的传输层会对每跳做过出站校验（公网 IP + 端口白名单 + 钉 IP），
        # 内网/云元数据/任意端口在这里抛 OutboundTargetError，探针按「认不出」处理。
        logger.warning("HTTP 平台探针失败（交给浏览器结构探测兜底）: url=%s, 错误=%s", url, exc)
        return None

    # 简易送达：内嵌 sifayun 页面（域名在最终 URL 里，或 HTML 里出现其品牌词/域名）
    # HTML 侧不拿完整域名字面量做子串匹配（CodeQL 会把「域名子串 in 字符串」一律当
    # 不完整 URL 消毒）：这里只认**品牌词** `sifayun`，对页面指纹够用，也不怕被查询串骗。
    if final_host == "sifayun.com" or final_host.endswith(".sifayun.com") or "sifayun" in content_lower:
        logger.info("HTTP 探针命中简易送达特征（sifayun）: %s", final_url)
        return "jysd"
    # 道律「司法送达网」平台：/sfsddz 账号入口 或 /hb/msg= 短信入口
    if final_path.startswith("/hb/msg=") or final_path.startswith("/sfsddz"):
        logger.info("HTTP 探针命中道律司法送达网特征: %s", final_url)
        return "daolv"
    # 人民法院在线服务网：wssd 路由 或 getwslistbysdbhnew 接口名
    if final_path.startswith("/pagesajkj/app/wssd/index") or "getwslistbysdbhnew" in content_lower:
        logger.info("HTTP 探针命中人民法院在线服务网特征: %s", final_url)
        return "zxfw"
    # 司法送达网：验证码方法名与文书列表方法名同时出现
    if "checkyzm" in content_lower and "wslist" in content_lower:
        logger.info("HTTP 探针命中司法送达网特征: %s", final_url)
        return "sfdw"
    # 广东电子送达：确认按钮 / 打包下载入口
    if "#submit-btn" in content_lower or "downloadpackclass" in content_lower:
        logger.info("HTTP 探针命中广东电子送达特征: %s", final_url)
        return "gdems"

    logger.info("HTTP 探针未命中任何已知平台特征: %s", final_url)
    return None


class CourtDocumentScraper(BaseCourtDocumentScraper):  # pragma: no cover
    """
    法院文书下载爬虫主入口

    平台识别策略：
    1. 优先使用已知域名快速识别（性能最好）
    2. 域名未命中时先用一次普通 HTTP GET 做静态探针（平台特征多数写在静态 HTML/最终 URL 里，不必开浏览器）
    3. HTTP 探针没结论、且本机确实有可用浏览器时，才打开页面做结构探测兜底
    4. 两条路都没结论 → COURT_PLATFORM_UNSUPPORTED（retriable=False），detail 带 host 与安装命令

    浏览器创建策略：
    - 如果目标子爬虫 requires_browser=True，在执行前创建浏览器上下文（探针已建则复用，不重建）
    - 如果目标子爬虫 requires_browser=False（如一张网纯 API），跳过浏览器创建
    - 探针/执行期间建的 context/page 一律挂在 self 上，由 BaseScraper.execute() 的 finally 统一关闭
    - 本机没有可用浏览器二进制时抛 ZXFW_BROWSER_UNAVAILABLE（环境问题，retriable=False）
    """

    # 浏览器创建由 _run() 根据子爬虫类型动态决定
    requires_browser = False

    def __init__(self, task: Any, document_service: ICourtDocumentService | None = None) -> None:  # pragma: no cover
        super().__init__(task, document_service)
        self._scraper: Any = None

    def _run(self) -> dict[str, Any]:  # pragma: no cover
        """执行文书下载任务"""
        logger.info("执行法院文书下载: %s", self.task.url)

        scraper_cls = self._resolve_scraper_class(self.task.url)

        # 根据子爬虫是否需要浏览器，决定是否创建浏览器上下文。
        # 注意：_resolve_scraper_class 里的结构探测可能已经建好 context/page 并挂在 self 上。
        # 这里必须判 None 复用而不是重建——重建会把手里的 context 变成没人关的悬空实例
        # （Chromium 进程跟着泄漏）；复用的这些资源最终由 BaseScraper.execute() 的
        # finally → _cleanup() 关闭，所以探针建的浏览器不会因为子爬虫 requires_browser=False
        # （如一张网纯 API）而遗留。
        scraper_requires_browser = getattr(scraper_cls, "requires_browser", True)
        if scraper_requires_browser:
            # 不在这里额外 probe 一次：``create_context()`` 内部本来就过
            # ``ensure_browser_binary()``，缺二进制会抛 ``BrowserInstallError``，
            # 由 ``_ensure_browser_context`` 转成 ZXFW_BROWSER_UNAVAILABLE。
            # 提前再 probe 一次等于每个任务多起一次 Node 驱动（几百毫秒），
            # 而结论完全一样——已知域名路径已经 probe 过（``_ensure_playwright``）。
            self._ensure_browser_context(f"「{scraper_cls.__name__}」需要浏览器执行")

        return self._dispatch_to_scraper(scraper_cls)

    def _extract_host(self, url: str) -> str:  # pragma: no cover
        return (urlparse(url).hostname or "").lower()

    def _host_equals_or_subdomain(self, host: str, domain: str) -> bool:  # pragma: no cover
        return host == domain or host.endswith(f".{domain}")

    def _resolve_scraper_class(self, url: str) -> Any:  # pragma: no cover
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        port = parsed.port

        # 第一层：已知域名快速识别
        if self._host_equals_or_subdomain(host, "zxfw.court.gov.cn"):
            return ZxfwCourtScraper

        # 以下平台需要 Playwright，按需延迟导入
        if self._host_equals_or_subdomain(host, "sd.gdems.com"):
            self._ensure_playwright("广东电子送达")
            from .gdems_scraper import GdemsCourtScraper

            return GdemsCourtScraper
        if self._host_equals_or_subdomain(host, "dzsd.hbfy.gov.cn"):
            self._ensure_playwright("湖北电子送达")
            from .hbfy_scraper import HbfyCourtScraper

            return HbfyCourtScraper
        if self._host_equals_or_subdomain(host, "sfsd.jxfy.gov.cn"):
            from .jxfy_scraper import JxfyCourtScraper

            return JxfyCourtScraper
        if self._host_equals_or_subdomain(host, "jysd.10102368.com"):
            self._ensure_playwright("简易送达")
            from .jysd_scraper import JysdCourtScraper

            return JysdCourtScraper
        if self._host_equals_or_subdomain(host, "sfpt.cdfy12368.gov.cn"):
            self._ensure_playwright("司法送达网")
            from .sfdw_scraper import SfdwCourtScraper

            return SfdwCourtScraper
        if host == "171.106.48.55" and port == 28083:
            self._ensure_playwright("司法送达网")
            from .sfdw_scraper import SfdwCourtScraper

            return SfdwCourtScraper

        # 第二层：HTTP 探针优先。未知域名下平台特征多数已写死在静态 HTML / 最终 URL 里，
        # 一次普通 GET 就能认出来，不必为「识别平台」启动一个 Chromium。
        probed_platform = _probe_platform_via_http(url)
        if probed_platform is not None:
            probed_scraper_cls = self._scraper_class_for_platform(probed_platform, host)
            if probed_scraper_cls is not None:
                logger.info("未知域名 %s 由 HTTP 探针识别为 %s（本次未启动浏览器）", host, probed_platform)
                return probed_scraper_cls

        # 第三层：探针没结论、且本机真有可用浏览器二进制时，才打开页面做结构探测兜底
        if browser_binary_available():
            self._ensure_browser_context(f"未知域名 {host} 需要浏览器结构探测")
            structure_platform = self._detect_platform_by_structure()
            if structure_platform is not None:
                structure_scraper_cls = self._scraper_class_for_platform(structure_platform, host)
                if structure_scraper_cls is not None:
                    logger.info("未知域名 %s 由浏览器结构探测识别为 %s", host, structure_platform)
                    return structure_scraper_cls
            probe_conclusion = "HTTP 探针与浏览器结构探测都未命中任何已知平台特征"
        else:
            probe_conclusion = "HTTP 探针未命中静态特征，且本机没有可用的 Playwright Chromium，无法再做结构探测"
            logger.warning("未知域名 %s：%s", host, probe_conclusion)

        raise CourtDocumentDownloadError(
            "COURT_PLATFORM_UNSUPPORTED",
            f"不支持的链接格式: {url}（host={host}）：{probe_conclusion}。"
            f"若确属已知平台，装浏览器后可重试：{_PLAYWRIGHT_INSTALL_CMD}",
            retriable=False,
            degradable=False,
            context={"url": url, "host": host, "probed_platform": probed_platform},
        )

    def _scraper_class_for_platform(  # pragma: no cover
        self, platform: str, host: str
    ) -> type[BaseCourtDocumentScraper] | None:
        """平台标识 → 子爬虫类；未知标识返回 None（调用方按「认不出该平台」处理）。

        HTTP 探针与浏览器结构探测共用这一张映射表，两条识别路径不会各自漂移。
        """
        if platform == "zxfw":
            return ZxfwCourtScraper
        if platform == "daolv":
            return self._resolve_daolv_scraper(host)
        if platform == "gdems":
            from .gdems_scraper import GdemsCourtScraper

            return GdemsCourtScraper
        if platform == "jysd":
            from .jysd_scraper import JysdCourtScraper

            return JysdCourtScraper
        if platform == "sfdw":
            from .sfdw_scraper import SfdwCourtScraper

            return SfdwCourtScraper
        logger.warning("平台标识 %s 没有对应的子爬虫类（探针取值超出已知集合）", platform)
        return None

    def _ensure_browser_context(self, reason: str) -> None:  # pragma: no cover
        """确保 self.context/self.page 就绪；已存在则复用，绝不重建。

        浏览器实例必须挂在 self 上：结构探测开的那个 Chromium 会被随后的执行复用，
        最终由 ``BaseScraper.execute()`` 的 finally → ``_cleanup()`` 统一关闭
        （本方法不关：关了执行阶段就没页面可用了）。

        Args:
            reason: 触发建浏览器的原因，写进错误 detail，便于定位是哪条路径缺环境
        """
        if self.context is not None and self.page is not None:
            return
        try:
            if self.context is None:
                self.context = self.browser_service.create_context(use_anti_detection=True, service_workers="block")
                self._install_outbound_route_guard()
            if self.page is None:
                self.page = as_sync_context(self.context).new_page()
        except BrowserInstallError as exc:
            raise CourtDocumentDownloadError(
                "ZXFW_BROWSER_UNAVAILABLE",
                f"{reason}，但本机 Playwright Chromium 不可用。修复：{_PLAYWRIGHT_INSTALL_CMD}",
                retriable=False,
                degradable=False,
                context={"reason": reason},
            ) from exc

    def _install_outbound_route_guard(self) -> None:  # pragma: no cover
        """给浏览器上下文装出站守卫：非 http(s) 或解析非公网/非白名单端口的请求一律 abort。

        页面/服务端可把浏览器导到内网或云元数据；context.route 覆盖子资源与重定向。
        """
        if self.context is None:
            return
        context = as_sync_context(self.context)

        def _guard(route: Any, request: Any) -> None:
            url = getattr(request, "url", "") or ""
            if not url.startswith(("http://", "https://")):
                route.abort()
                return
            if getattr(request, "resource_type", "") == "serviceworker":
                route.abort()
                return
            try:
                validate_outbound_url(url, schemes=("http", "https"))
            except (OutboundTargetError, ValueError):
                route.abort()
                return
            route.continue_()

        def _deny_websocket(ws: Any) -> None:
            # WebSocket 不受 page.route 约束，统一拒绝防绕过探测内网。
            ws.close()

        context.route("**/*", _guard)
        context.route_web_socket("**/*", _deny_websocket)

    def _ensure_playwright(self, platform_name: str) -> None:  # pragma: no cover
        """确保本机有可用的 Playwright Chromium，否则抛出明确错误"""
        if not browser_binary_available():
            raise CourtDocumentDownloadError(
                "ZXFW_BROWSER_UNAVAILABLE",
                f"「{platform_name}」平台需要 Playwright 浏览器支持，但本机没有可用的 Chromium。"
                f"修复：{_PLAYWRIGHT_INSTALL_CMD}",
                retriable=False,
                degradable=False,
                context={"platform": platform_name},
            )

    def _dispatch_to_scraper(self, scraper_cls: type[BaseCourtDocumentScraper]) -> dict[str, Any]:  # pragma: no cover
        self._scraper = scraper_cls(self.task, self._document_service)

        # 复用当前浏览器上下文（如果有的话），避免重复创建
        if hasattr(self, "page") and self.page is not None:
            self._scraper.page = self.page
        if hasattr(self, "context") and self.context is not None:
            self._scraper.context = self.context
        if hasattr(self, "browser") and self.browser is not None:
            self._scraper.browser = self.browser

        result = self._scraper.run()
        if not isinstance(result, dict):
            raise ValueError("法院文书爬虫返回结果格式错误")
        return cast(dict[str, Any], result)

    def _detect_platform_by_structure(self) -> str | None:  # pragma: no cover
        """使用 Playwright 打开页面并根据结构特征识别平台。"""
        try:
            validate_outbound_url(self.task.url, schemes=("http", "https"))
        except (OutboundTargetError, ValueError) as exc:
            logger.warning("结构识别目标地址未通过出站校验，拒绝导航: %s", exc)
            return None
        try:
            self.navigate_to_url(timeout=35000)
            page = as_sync_page(self.page)
            page.wait_for_timeout(1500)

            current_url = (page.url or "").lower()
            content_lower = page.content().lower()

            # 简易送达：典型是内嵌 sifayun iframe
            frame_urls = [(frame.url or "").lower() for frame in page.frames if frame is not None]
            if any(self._extract_host(frame_url) in {"sifayun.com", "www.sifayun.com"} for frame_url in frame_urls):
                logger.info("结构识别命中简易送达特征（sifayun iframe）")
                return "jysd"

            # 司法送达网：验证码输入框 + Vue 方法特征
            if self._has_selector("#checkCode") or ("checkyzm" in content_lower and "wslist" in content_lower):
                logger.info("结构识别命中司法送达网特征")
                return "sfdw"

            # 广东电子送达：确认按钮/下载按钮结构
            if self._has_selector("#submit-btn") or self._has_selector("a.downloadPackClass"):
                logger.info("结构识别命中广东电子送达特征")
                return "gdems"

            # 道律「司法送达网」平台：/sfsddz 账号入口 或 /hb/msg= 短信入口
            if "/hb/msg=" in current_url or "/sfsddz" in current_url:
                logger.info("结构识别命中道律司法送达网特征（%s）", current_url)
                return "daolv"

            # 人民法院在线服务网：hash 路由与 wssd 特征
            if "/pagesajkj/app/wssd/index" in current_url or "getwslistbysdbhnew" in content_lower:
                logger.info("结构识别命中人民法院在线服务网特征")
                return "zxfw"

            logger.warning("结构识别未命中任何已知平台特征: %s", current_url)
            return None

        except Exception as exc:
            logger.warning("结构识别失败，回退为不支持平台: %s", exc)
            return None

    def _has_selector(self, selector: str) -> bool:  # pragma: no cover
        """安全判断页面上是否存在指定选择器。"""
        try:
            return int(as_sync_page(self.page).locator(selector).count()) > 0
        except Exception:
            logger.debug("探测页面选择器失败（已忽略）", exc_info=True)
            return False

    # ── 道律平台动态解析 ─────────────────────────────────────────

    _DAOLV_KNOWN_DOMAINS: dict[str, str] = {
        "dzsd.hbfy.gov.cn": ".hbfy_scraper.HbfyCourtScraper",
        "sfsd.jxfy.gov.cn": ".jxfy_scraper.JxfyCourtScraper",
    }

    def _resolve_daolv_scraper(self, host: str) -> type[BaseCourtDocumentScraper]:  # pragma: no cover
        """根据域名解析道律平台爬虫。

        已注册的域名返回对应的专用子类；未注册的域名自动创建
        DaolvSifaSongdaScraper 子类，URL 常量从域名推导。
        """
        from .daolv_sifa_songda_scraper import DaolvSifaSongdaScraper

        # 已注册域名 → 延迟导入对应子类
        for domain_suffix, class_path in self._DAOLV_KNOWN_DOMAINS.items():
            if self._host_equals_or_subdomain(host, domain_suffix):
                module_path, class_name = class_path.rsplit(".", 1)
                import importlib

                module = importlib.import_module(module_path, package=__package__)
                scraper_cls: type[BaseCourtDocumentScraper] = getattr(module, class_name)
                logger.info("道律平台域名匹配: %s → %s", host, class_name)
                return scraper_cls

        # 未注册域名只在 .gov.cn 政务域内才允许动态适配；任意公网域名不得拼 URL 发登录 POST。
        if host == "gov.cn" or host.endswith(".gov.cn"):
            logger.info("道律平台未知政务域名，动态适配: %s", host)
            return _create_daolv_scraper_class(host)
        logger.warning("拒绝未注册的道律平台非政务域名: %s", host)
        raise CourtDocumentDownloadError(
            "COURT_PLATFORM_UNSUPPORTED",
            f"不支持的道律平台域名: {host}（仅允许已注册域名或 .gov.cn 政务域）",
            retriable=False,
            degradable=False,
            context={"host": host},
        )


# ↓↓ 由 CourtDocumentScraper 下沉的模块级纯函数（四层架构静态方法棘轮）
def _create_daolv_scraper_class(host: str) -> type[BaseCourtDocumentScraper]:  # pragma: no cover
    """为未知道律域名动态创建爬虫子类。

    道律平台的 URL 结构完全一致，仅域名不同：
      登录页: http://{host}/sfsddz
      验证码: http://{host}:80/deli/images/yanz.png
      ...
    """
    if host != "gov.cn" and not host.endswith(".gov.cn"):
        raise CourtDocumentDownloadError(
            "COURT_PLATFORM_UNSUPPORTED",
            f"不支持的道律平台域名: {host}（仅允许 .gov.cn 政务域）",
            retriable=False,
            degradable=False,
            context={"host": host},
        )
    from .daolv_sifa_songda_scraper import DaolvSifaSongdaScraper

    base = f"http://{host}:80"
    cls_name = f"DaolvScraper_{host.replace('.', '_').replace('-', '_')}"
    cls = type(
        cls_name,
        (DaolvSifaSongdaScraper,),
        {
            "requires_browser": False,
            "_DOMAIN": host,
            "_LOGIN_PAGE_URL": f"http://{host}/sfsddz",
            "_CAPTCHA_IMAGE_URL": f"{base}/deli/images/yanz.png",
            "_CAPTCHA_CHECK_URL": f"{base}/deli/deli-login!checkyzmAjaxp.action",
            "_LOGIN_URL": f"{base}/deli/easy-login!dologinAjax.action",
            "_MAIN_URL": f"{base}/deli/login!main.action",
            "_LIST_URLS": (
                f"{base}/deli/TdeliPubRecord/tdelipubrecord!todoList.action",
                f"{base}/deli/TdeliPubRecord/tdelipubrecord!doneList.action",
                f"{base}/deli/TdeliPubRecord/tdelipubrecord!expiredList.action",
            ),
            "_PLATFORM_LABEL": host.split(".")[0],
        },
    )

    # run() 方法：仅支持 /sfsddz 账号模式
    def _run(self_inner: Any) -> dict[str, Any]:
        url = self_inner.task.url
        task_url = urlparse(str(url).lower())
        # 同一条纪律：不拿 `f"{host}/sfsddz" in url` 判平台入口（可被查询串/路径前缀骗过）
        if (task_url.hostname or "").lower() == host and task_url.path.lower().startswith("/sfsddz"):
            result: dict[str, Any] = self_inner._run_account_mode(source_domain=host)
            return result
        raise CourtDocumentDownloadError(
            "COURT_PLATFORM_UNSUPPORTED",
            # 两截是**同一个 detail**，必须隐式拼成一个参数：中间那个逗号会把第二截
            # 变成第三个位置参数，而 `__init__(code, detail, *, retriable, ...)` 不收它
            # —— 真触发这条路径时抛的是 TypeError，把「平台不支持」变成「下载崩了」。
            f"不支持的道律平台链接: {url}（host={host}）：道律动态适配子类只支持 /sfsddz 账号入口，"  # privacy-allow：第三方平台产品名，非当事人信息
            "短信入口 /hb/msg= 走不了这一层。",
            retriable=False,
            degradable=False,
            context={"url": url, "host": host},
        )

    cls.run = _run  # type: ignore[attr-defined]
    return cls
