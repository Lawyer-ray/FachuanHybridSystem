"""
法院执行网 (zxfw.court.gov.cn) 文书下载爬虫

支持三级下载策略:
1. 优先:直接调用 API(无需浏览器,速度最快)
2. 次选:Playwright 拦截 API 响应
3. 回退:传统页面点击下载

降级纪律（错误分类见 ``errors.py``）：直连失败后**只有 degradable 的错误**才降级开浏览器；
浏览器可用性用 ``browser_binary_available()`` 真探测（包 + Chromium 二进制都得在），
探测不到则抛 ``ZXFW_BROWSER_UNAVAILABLE`` 并把直连真因一并写进文案。

降级前还有一道能力闸门：一张网的送达页会先问「手机号后四位」，没过核验页面根本不发
``getWsListBySdbhNew``，而没装 ``backend/plugins`` 私有插件的机型连核验接口都没有——
两条浏览器路只会各自超时。这类机型直接抛 ``ZXFW_IDENTITY_VERIFY_REQUIRED``（不重试、
不降级），并把直连真因一并写进 detail。直连本身不需要插件，闸门只能在直连之后。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ._zxfw_direct_api_mixin import (
    _FAILED_DETAILS_PREVIEW_COUNT,
    ZxfwDirectApiMixin,
    _missing_url_param_names,
    _summarize_failed_details,
)
from ._zxfw_fallback_mixin import ZxfwFallbackMixin
from ._zxfw_intercept_mixin import ZXFW_IDENTITY_VERIFY_DETAIL, ZxfwInterceptMixin, page_requires_identity_verification
from .base_court_scraper import BaseCourtDocumentScraper
from .errors import (
    ZXFW_ALL_METHODS_FAILED,
    ZXFW_BROWSER_UNAVAILABLE,
    ZXFW_FILE_DOWNLOAD_FAILED,
    ZXFW_IDENTITY_VERIFY_FAILED,
    ZXFW_IDENTITY_VERIFY_REQUIRED,
    ZXFW_NO_DOCUMENTS,
    ZXFW_URL_PARAMS_MISSING,
    CourtDocumentDownloadError,
)

logger = logging.getLogger("apps.automation")

# 单条失败原因在最终 detail 里的预览长度：三条路径的原因都得出现，又不能把真因淹掉
_METHOD_ERROR_PREVIEW_CHARS = 160


def _preview_error(error: Exception | None, limit: int = _METHOD_ERROR_PREVIEW_CHARS) -> str:
    """把异常压成一行短摘要（类型 + 信息，超长截断），用于拼进错误 detail。"""
    if error is None:
        return "无"
    text = f"{type(error).__name__}: {error}"
    return text if len(text) <= limit else f"{text[:limit]}…"


def _task_phone_tail4(task: Any) -> str:
    """从下载任务配置里取「手机号后四位」（提交入口写进去的 ``zxfw_phone_tail4``）。

    `config` 不是 dict 时一律当没填（单测里的 MagicMock、早期任务行都是这种），
    不足 4 位也当没填：宁可报「缺后四位」让律师补，也不能拿半截串去撞法院的核验——
    撞错的代价是「后四位不对」，比「缺后四位」难排查。
    """
    config = getattr(task, "config", None)
    if not isinstance(config, dict):
        return ""
    code = "".join(ch for ch in str(config.get("zxfw_phone_tail4") or "") if ch.isalnum())
    return code if len(code) == 4 else ""


def _document_data_from_ref(filename: str, url: str) -> dict[str, str]:
    """把 ``DocumentRef`` 的（含扩展名的文件名, 直链）还原成本仓保存文书用的 dict。

    ``_download_document_directly`` 会自己拼 ``{c_wsmc}.{c_wjgs}``，所以这里必须拆开，
    否则会存成 ``告知书.pdf.pdf``。
    """
    stem, dot, ext = filename.rpartition(".")
    if not dot or not stem:
        return {"wjlj": url, "c_wsmc": filename or "文书", "c_wjgs": "pdf"}
    return {"wjlj": url, "c_wsmc": stem, "c_wjgs": ext.lower()}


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

    def _download_via_browser_identity(
        self, digits: str, download_dir: Path, direct_api_error: Exception | None = None
    ) -> dict[str, Any]:  # pragma: no cover
        """无插件机型：用「浏览器 + 手机号后四位」过送达页核验后再下文书。

        为什么复用 ``sms/collect`` 而不是在这里再写一套 Playwright：那两步（打送达页、
        逐字敲后四位、从页面自己的请求里抄文书清单）已经有实测过的实现和单测
        （uni-app 输入框必须走键盘事件，JS 改 value 框架不认），重写一份必然漂移。
        这里只负责后半段：拿到的直链交给 ``_download_document_directly``——它用的
        文件头集已按 OSS 预签名要求去过 ``Content-Type``（见 PIT-039）。
        """
        # 局部 import 同上：避免与 sms.collect 包绕成循环。
        from apps.automation.services.sms.collect.browser import fetch_documents_via_browser
        from apps.automation.services.sms.collect.zxfw_api import DeliveryKey, IdentityVerificationError

        params = self._extract_url_params(self.task.url)
        if not params:
            raise CourtDocumentDownloadError(
                ZXFW_URL_PARAMS_MISSING,
                f"链接缺少必需参数（无法打开送达页核验）: {_missing_url_param_names(self.task.url)}",
                retriable=False,
                degradable=False,
            )
        key = DeliveryKey(sdbh=params["sdbh"], qdbh=params["qdbh"], sdsin=params["sdsin"])
        try:
            documents = fetch_documents_via_browser(key, digits)
        except IdentityVerificationError as exc:
            # 后四位不对：律师自己改一位就好，排队重跑只会拿同四位再撞一次墙
            raise CourtDocumentDownloadError(
                ZXFW_IDENTITY_VERIFY_FAILED,
                f"手机号后四位核验没通过（法院原话: {exc.message!s}），请核对后重新提交",
                retriable=False,
                degradable=False,
                context={"sdbh": key.sdbh},
            ) from exc

        if not documents:
            raise CourtDocumentDownloadError(
                ZXFW_NO_DOCUMENTS,
                "核验通过，但这条送达没有可取的文书（可能尚未生成），可稍后重试",
                retriable=True,
                degradable=False,
                context={"sdbh": key.sdbh},
            )

        logger.info("浏览器核验路拿到 %s 份文书,开始下载", len(documents))
        documents_with_results: list[tuple[dict[str, Any], tuple[bool, str | None, str | None]]] = []
        downloaded_files: list[str] = []
        success_count = 0
        failed_count = 0
        for i, document in enumerate(documents, 1):
            document_data = _document_data_from_ref(document.filename, document.url)
            logger.info("下载第 %s/%s 个文书: %s", i, len(documents), document_data["c_wsmc"])
            result = self._download_document_directly(document_data=document_data, download_dir=download_dir)
            success, filepath, _ = result
            if success:
                success_count += 1
                if filepath:
                    downloaded_files.append(filepath)
            else:
                failed_count += 1
            documents_with_results.append((document_data, result))

        db_save_result = self._save_documents_batch(documents_with_results)
        failed_details = [
            {"name": str(data.get("c_wsmc") or "未命名文书"), "error": error or "未知错误"}
            for data, (success, _filepath, error) in documents_with_results
            if not success
        ]
        if success_count == 0:
            raise CourtDocumentDownloadError(
                ZXFW_FILE_DOWNLOAD_FAILED,
                f"核验通过但 {len(documents)} 份文书文件全部下载失败，前 "
                f"{min(len(failed_details), _FAILED_DETAILS_PREVIEW_COUNT)} 条原因: "
                f"{_summarize_failed_details(failed_details)}",
                retriable=True,
                degradable=False,
                context={"document_count": len(documents), "failed_count": failed_count},
            )
        return {
            "source": "zxfw.court.gov.cn",
            "method": "browser_identity",
            "document_count": len(documents),
            "downloaded_count": success_count,
            "failed_count": failed_count,
            "files": downloaded_files,
            "failed_details": failed_details,
            "db_save_result": db_save_result,
            "direct_api_error": {
                "type": type(direct_api_error).__name__ if direct_api_error is not None else "",
                "message": str(direct_api_error) if direct_api_error is not None else "",
            },
            "message": f"浏览器核验方式:成功下载 {success_count}/{len(documents)} 份文书",
        }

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

        # 能力闸门：降级开浏览器要先过送达页的「身份核验」（手机号后四位 / 证件号后四位），
        # 而没装 backend/plugins 私有插件的机型连「核验接口」都没有——拦截器等不到列表请求、
        # 页面点击点不到 #download，只会空转一分钟再报「三路全败」。
        # 直连本身不需要插件，所以这道门必须在直连失败之后。
        # 函数内局部 import：sms.collect 包的 __init__ 会拉起 service.py，而 service.py 反过来
        # import 本包的 _zxfw_direct_api_mixin，模块级 import 会绕成循环。
        from apps.automation.services.sms.collect.capability import plugins_available

        if not plugins_available():
            # 无插件机型唯一能过核验的路是「浏览器 + 手机号后四位」。后四位由
            # `_sms_download_mixin._create_download_task` 从提交入口带进来（task.config），
            # 有就照着走一遍律师的操作，没有才判死——这样「填了四位就一定能收」对
            # 提交入口和后台任务都成立，而 task.config 里的键不会变成没人读的死管道。
            tail4 = _task_phone_tail4(getattr(self, "task", None))
            if tail4:
                logger.info("无插件机型，用任务里已有的手机号后四位走浏览器核验路")
                return self._download_via_browser_identity(tail4, download_dir, direct_api_error)
            raise CourtDocumentDownloadError(
                ZXFW_IDENTITY_VERIFY_REQUIRED,
                f"直连失败（{_preview_error(direct_api_error)}）；"
                "降级开浏览器要先过送达页的「身份核验」（手机号后四位 / 证件号后四位），"
                "这只有收到短信的人做得到，自动化过不去；"
                "本机也没有 backend/plugins 私有插件可走纯 API 核验。"
                "请改用「短信 + 后四位代收」入口取文书",
                retriable=False,
                degradable=False,
                context={
                    "direct_api_error": str(direct_api_error) if direct_api_error is not None else "",
                    "direct_api_code": getattr(direct_api_error, "code", ""),
                    "plugins_available": False,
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

            # 拦截已经失败，页面还停在「身份核验」闸门：页面点击只会再白等 15s
            # （0 button / 0 iframe 全超时）。这里必须显式判：run() 不会因为
            # degradable=False 就跳过第三路，它只是 catch 住异常就继续往下走。
            if page_requires_identity_verification(getattr(self, "page", None)):
                raise CourtDocumentDownloadError(
                    ZXFW_IDENTITY_VERIFY_REQUIRED,
                    ZXFW_IDENTITY_VERIFY_DETAIL,
                    retriable=False,
                    degradable=False,
                    context={
                        "url": self.task.url,
                        "method": "api_intercept",
                        "api_intercept_error": str(api_intercept_error),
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
