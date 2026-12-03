"""
法院执行网 (zxfw.court.gov.cn) 文书下载爬虫

支持三级下载策略:
1. 优先:直接调用 API(无需浏览器,速度最快)
2. 次选:Playwright 拦截 API 响应
3. 回退:传统页面点击下载

降级纪律（错误分类见 ``errors.py``）：直连失败后**只有 degradable 的错误**才降级开浏览器；
浏览器可用性用 ``browser_binary_available()`` 真探测（包 + Chromium 二进制都得在），
探测不到则抛 ``ZXFW_BROWSER_UNAVAILABLE`` 并把直连真因一并写进文案。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ._zxfw_direct_api_mixin import ZxfwDirectApiMixin
from ._zxfw_fallback_mixin import ZxfwFallbackMixin
from ._zxfw_intercept_mixin import ZxfwInterceptMixin
from .base_court_scraper import BaseCourtDocumentScraper
from .errors import ZXFW_ALL_METHODS_FAILED, ZXFW_BROWSER_UNAVAILABLE, CourtDocumentDownloadError

logger = logging.getLogger("apps.automation")

# 单条失败原因在最终 detail 里的预览长度：三条路径的原因都得出现，又不能把真因淹掉
_METHOD_ERROR_PREVIEW_CHARS = 160


def _preview_error(error: Exception | None, limit: int = _METHOD_ERROR_PREVIEW_CHARS) -> str:
    """把异常压成一行短摘要（类型 + 信息，超长截断），用于拼进错误 detail。"""
    if error is None:
        return "无"
    text = f"{type(error).__name__}: {error}"
    return text if len(text) <= limit else f"{text[:limit]}…"


class ZxfwCourtScraper(ZxfwDirectApiMixin, ZxfwInterceptMixin, ZxfwFallbackMixin, BaseCourtDocumentScraper):  # type: ignore
    """
    法院执行网 (zxfw.court.gov.cn) 文书下载爬虫

    特点:
    - 支持三级下载策略(直接 API → API 拦截 → 页面点击)
    - 纯 API 模式直接 API 失败后，按需懒创建浏览器上下文再走降级策略，用完即关
    - 直连错误不可降级（如链接被服务端判死）时原样抛出，不去开浏览器
    - 自动提取 URL 参数(sdbh, qdbh, sdsin)
    - 批量下载多个文书
    - 自动保存到数据库
    """

    # 一张网优先走纯 API，不强制要求浏览器
    requires_browser = False

    def _ensure_browser_context(self, direct_api_error: Exception | None = None) -> bool:  # pragma: no cover
        """确保浏览器上下文可用，返回是否由本次调用新建。

        纯 API 模式（requires_browser=False）下任务链路不会预建浏览器，
        直接 API 失败后需要在这里按需创建，否则拦截/页面点击两条降级
        策略会因 self.page is None 直接死路。

        Chromium 缺失时 ``create_context`` 抛 ``BrowserInstallError``（契约 A）。
        这里必须转成 ``ZXFW_BROWSER_UNAVAILABLE``：让它原样穿出会把直连真因
        彻底顶掉，用户只看到「下载失败，已重试3次」。
        """
        from apps.core.services.browser import BrowserInstallError

        if self.page is not None:
            return False
        logger.info("纯 API 模式无浏览器上下文，按需创建浏览器用于降级策略")
        try:
            context = self.browser_service.create_context(use_anti_detection=True)
            self.context = context
            self.page = context.new_page()
        except BrowserInstallError as exc:
            raise self._browser_unavailable_error(direct_api_error) from exc
        return True

    def _browser_unavailable_error(self, direct_api_error: Exception | None) -> CourtDocumentDownloadError:
        """构造「直连失败 + 浏览器不可用」复合错误：直连真因、浏览器缺失、跨平台修复命令三者都要出现。"""
        detail = (
            f"直连失败（{_preview_error(direct_api_error)}）；"
            "浏览器不可用（Playwright 包或 Chromium 二进制缺失），无法降级到拦截/页面点击。"
            "修复: python -m playwright install chromium"
            "（Windows: .venv\\Scripts\\python.exe -m playwright install chromium；"
            "也可用 PLAYWRIGHT_BROWSERS_PATH 指定安装位置）"
        )
        return CourtDocumentDownloadError(
            ZXFW_BROWSER_UNAVAILABLE,
            detail,
            retriable=False,
            degradable=False,
            context={
                "direct_api_error": str(direct_api_error) if direct_api_error is not None else "",
                "direct_api_code": getattr(direct_api_error, "code", ""),
            },
        )

    def _close_browser_context(self) -> None:  # pragma: no cover
        """关闭 _ensure_browser_context 自建的浏览器资源（共享上下文不动）。"""
        try:
            if self.page is not None:
                self.page.close()
            if self.context is not None:
                self.context.close()
            logger.info("降级策略自建浏览器上下文已关闭")
        except Exception as e:
            logger.warning("关闭降级策略浏览器上下文失败: %s", e)
        finally:
            # mixin 声明为非可选 Page，但运行时与 BaseScraper 一致允许 None
            self.page = None  # type: ignore[assignment]
            self.context = None

    def run(self) -> dict[str, Any]:
        """执行文书下载任务"""
        logger.info("=" * 60)
        logger.info("处理 zxfw.court.gov.cn 链接...")
        logger.info("=" * 60)

        download_dir: Path = self._prepare_download_dir()

        # ========== 第一优先级:直接调用 API（无需浏览器）==========
        direct_api_error: Exception | None = None
        try:
            logger.info(
                "尝试直接调用 API 获取文书列表(无需浏览器)",
                extra={"operation_type": "direct_api_attempt", "timestamp": time.time(), "url": self.task.url},
            )
            result = self._download_via_direct_api(self.task.url, download_dir)
            logger.info(
                "直接 API 调用成功",
                extra={
                    "operation_type": "direct_api_success",
                    "timestamp": time.time(),
                    "document_count": result.get("document_count", 0),
                    "downloaded_count": result.get("downloaded_count", 0),
                },
            )
            return result
        except Exception as e:
            direct_api_error = e
            # 降级纪律：只有 degradable 的错误才值得开浏览器。链接被服务端判死（code=401）
            # 这类错误换浏览器同样被拒，必须原样抛给任务层（它只认 retriable 属性）
            if getattr(e, "degradable", True) is False:
                logger.warning(
                    "直接 API 失败且该错误不值得降级到浏览器（%s: %s），直接抛出",
                    type(e).__name__,
                    e,
                    extra={
                        "operation_type": "direct_api_failed_not_degradable",
                        "timestamp": time.time(),
                        "error": str(e),
                        "error_type": type(e).__name__,
                    },
                )
                raise
            logger.warning(
                "直接 API 调用失败(%s: %s)，尝试降级到 Playwright 拦截方式",
                type(e).__name__,
                e,
                extra={
                    "operation_type": "direct_api_failed",
                    "timestamp": time.time(),
                    "error": str(e),
                    "error_type": type(e).__name__,
                },
            )

        # 契约 A（L1 提供）：真探测 Playwright 包 + Chromium 二进制都在，缺失返回 False 而不抛
        from apps.core.services.browser import browser_binary_available

        if not browser_binary_available():
            raise self._browser_unavailable_error(direct_api_error)

        # ========== 纯 API 模式无浏览器：按需创建，用完在 finally 关闭 ==========
        browser_created_here = self._ensure_browser_context(direct_api_error)
        try:
            # ========== 第二优先级:Playwright 拦截 API ==========
            api_intercept_error: Exception | None = None
            try:
                logger.info(
                    "尝试使用 Playwright API 拦截方式",
                    extra={"operation_type": "api_intercept_attempt", "timestamp": time.time(), "url": self.task.url},
                )
                result = self._download_via_api_intercept_with_navigation(download_dir)
                result["method"] = "api_intercept"
                result["direct_api_error"] = {
                    "type": type(direct_api_error).__name__,
                    "message": str(direct_api_error),
                }
                logger.info(
                    "Playwright API 拦截成功",
                    extra={
                        "operation_type": "api_intercept_success",
                        "timestamp": time.time(),
                        "document_count": result.get("document_count", 0),
                        "downloaded_count": result.get("downloaded_count", 0),
                    },
                )
                return result
            except Exception as e:
                api_intercept_error = e
                logger.warning(
                    "Playwright API 拦截失败(%s: %s)，回退到传统方式",
                    type(e).__name__,
                    e,
                    extra={
                        "operation_type": "api_intercept_failed",
                        "timestamp": time.time(),
                        "error": str(e),
                        "error_type": type(e).__name__,
                    },
                )

            # ========== 第三优先级:传统页面点击 ==========
            try:
                logger.info(
                    "使用回退机制:传统页面点击下载",
                    extra={"operation_type": "fallback_attempt", "timestamp": time.time()},
                )
                result = self._download_via_fallback()
                result["method"] = "fallback"
                result["direct_api_error"] = {
                    "type": type(direct_api_error).__name__,
                    "message": str(direct_api_error),
                }
                result["api_intercept_error"] = {
                    "type": type(api_intercept_error).__name__,
                    "message": str(api_intercept_error),
                }
                logger.info(
                    "回退机制执行成功",
                    extra={
                        "operation_type": "fallback_success",
                        "timestamp": time.time(),
                        "downloaded_count": result.get("downloaded_count", 0),
                    },
                )
                return result
            except Exception as fallback_error:
                logger.exception(
                    "所有下载方式均失败",
                    extra={
                        "operation_type": "all_methods_failed",
                        "timestamp": time.time(),
                        "direct_api_error": str(direct_api_error),
                        "api_intercept_error": str(api_intercept_error),
                        "fallback_error": str(fallback_error),
                    },
                )
                # 不用 ExternalServiceError：它的 __str__ 只留 "CODE: message"，三条路径的真因全丢
                raise CourtDocumentDownloadError(
                    ZXFW_ALL_METHODS_FAILED,
                    "三条下载路径全部失败（直连 / Playwright 拦截 / 页面点击）——"
                    f"直连={_preview_error(direct_api_error)}；"
                    f"拦截={_preview_error(api_intercept_error)}；"
                    f"页面点击={_preview_error(fallback_error)}",
                    retriable=True,
                    degradable=False,
                    context={
                        "url": self.task.url,
                        "browser_initialized": getattr(self, "page", None) is not None,
                        "direct_api_error": str(direct_api_error),
                        "api_intercept_error": str(api_intercept_error),
                        "fallback_error": str(fallback_error),
                    },
                ) from fallback_error
        finally:
            if browser_created_here:
                self._close_browser_context()
