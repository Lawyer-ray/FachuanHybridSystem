"""zxfw Playwright API 拦截下载 Mixin"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from .errors import (
    ZXFW_API_ERROR,
    ZXFW_BROWSER_UNAVAILABLE,
    ZXFW_IDENTITY_VERIFY_REQUIRED,
    ZXFW_NO_DOCUMENTS,
    ZXFW_TRANSPORT_ERROR,
    CourtDocumentDownloadError,
)

if TYPE_CHECKING:
    from playwright.sync_api import Page

logger = logging.getLogger("apps.automation")

#: 送达页停在「身份核验」闸门的判据（命中任一即算）。
#: 没过核验页面根本不发 getWsListBySdbhNew，拦截器与页面点击只会空等超时。
_IDENTITY_VERIFY_TEXTS: Final[tuple[str, ...]] = ("身份核验", "请输入手机号后四位")

#: 身份核验闸门的统一口径：拦截轮询内与 run() 的兜底判定共用，避免两处文案漂移。
ZXFW_IDENTITY_VERIFY_DETAIL: Final[str] = (
    "送达页要求先做身份核验（手机号后四位/证件号后四位），自动化过不去，请改用「短信 + 后四位代收」"
)


def page_requires_identity_verification(page: Any) -> bool:
    """页面是否停在送达页的「身份核验」闸门（手机号后四位 / 证件号后四位）。

    这个判断只用来提前失败，它自己绝不能变成新的失败源：page 为 None、
    页面已关闭、Playwright 未安装、传入的是残缺对象，一律答 False。
    """
    if page is None:
        return False
    try:
        # playwright 只在装了浏览器的机型上存在，与仓库里其余调用点一样函数内 import
        from playwright.sync_api import Error as PlaywrightError
    except ImportError:
        return False
    try:
        return any(page.get_by_text(text).count() > 0 for text in _IDENTITY_VERIFY_TEXTS)
    except (PlaywrightError, AttributeError, TypeError):
        return False


class ZxfwInterceptMixin:
    """Playwright API 拦截下载方法"""

    page: Page

    def _debug_log(self, message: str, data: Any = None) -> None:
        if hasattr(super(), "_debug_log"):
            super()._debug_log(message, data)  # type: ignore
        elif hasattr(self, "_debug_log"):
            self._debug_log(message, data)

    def navigate_to_url(self) -> None:
        if hasattr(super(), "navigate_to_url"):
            super().navigate_to_url()  # type: ignore

    def random_wait(self, min_s: float, max_s: float) -> None:
        if hasattr(super(), "random_wait"):
            super().random_wait(min_s, max_s)  # type: ignore

    def _save_page_state(self, name: str) -> dict[str, Any]:
        if hasattr(super(), "_save_page_state"):
            return super()._save_page_state(name)  # type: ignore
        return {}

    def _download_document_directly(
        self,
        document_data: dict[str, Any],
        download_dir: Path,
        download_timeout: int,
    ) -> tuple[bool, str | None, str | None]:
        if hasattr(super(), "_download_document_directly"):
            return super()._download_document_directly(document_data, download_dir, download_timeout)  # type: ignore
        raise NotImplementedError("子类必须实现 _download_document_directly 方法")

    def _save_documents_batch(  # pragma: no cover
        self,
        documents_with_results: list[tuple[dict[str, Any], tuple[bool, str | None, str | None]]],
    ) -> dict[str, Any]:
        if hasattr(super(), "_save_documents_batch"):
            return super()._save_documents_batch(documents_with_results)  # type: ignore
        return {}

    # ── sync implementations ─────────────────────────────────────

    def _intercept_api_response_with_navigation(
        self, timeout: int = 30000
    ) -> dict[str, Any] | None:  # pragma: no cover
        """在导航前注册监听器，拦截 API 响应"""
        if self.page is None:
            error_msg = (
                "无法执行 API 拦截下载: 浏览器页面未初始化 (self.page is None)。"
                "该任务可能处于纯 API 模式(requires_browser=False)且直接 API 已失败，"
                "缺少浏览器上下文无法降级到 Playwright API 拦截。"
            )
            logger.error(error_msg, extra={"operation_type": "api_intercept_no_page", "timestamp": time.time()})
            # 明确写成「浏览器不可用」而不是笼统 RuntimeError：上层要按类型判断能否再降级
            raise CourtDocumentDownloadError(ZXFW_BROWSER_UNAVAILABLE, error_msg, retriable=False, degradable=False)
        api_url = "https://zxfw.court.gov.cn/yzw/yzw-zxfw-sdfw/api/v1/sdfw/getWsListBySdbhNew"
        intercepted_data: dict[str, Any] | None = None
        start_time = time.time()
        logger.info("开始拦截 API 响应(导航前注册),超时时间: %sms", timeout)

        def handle_response(response: Any) -> None:  # pragma: no cover
            nonlocal intercepted_data
            if api_url in response.url:
                try:
                    data = response.json()
                    intercepted_data = data
                    document_count = len(data.get("data", []))
                    response_time = (time.time() - start_time) * 1000
                    logger.info(
                        "成功拦截 API 响应",
                        extra={
                            "operation_type": "api_intercept",
                            "timestamp": time.time(),
                            "document_count": document_count,
                            "response_time_ms": response_time,
                            "api_url": api_url,
                        },
                    )
                except Exception as e:
                    logger.exception(
                        "解析 API 响应失败: %s",
                        e,
                        extra={
                            "operation_type": "api_intercept_parse_error",
                            "timestamp": time.time(),
                            "error": str(e),
                        },
                    )

        identity_verify_required = False
        try:
            self.page.on("response", handle_response)
            logger.info("已注册 API 响应监听器: %s", api_url)
            self._debug_log("开始导航到目标页面")
            self.navigate_to_url()
            self._debug_log("等待页面加载 (networkidle)")
            self.page.wait_for_load_state("networkidle", timeout=30000)
            self._debug_log("额外等待 3 秒,确保页面完全加载")
            self.random_wait(3, 5)
            if intercepted_data is None:
                timeout_seconds = timeout / 1000.0
                elapsed = 0.0
                check_interval = 0.5
                logger.info("API 响应尚未拦截到,继续等待...")
                while intercepted_data is None and elapsed < timeout_seconds:
                    time.sleep(check_interval)
                    elapsed += check_interval
                    # 每拍看一眼是否停在「身份核验」闸门：命中就立刻收工，别把 30s 空转完
                    # （放在轮询里而不是 handle_response 回调里：回调里抛异常会被 Playwright 吞掉）
                    if page_requires_identity_verification(self.page):
                        identity_verify_required = True
                        break
                if intercepted_data is None and not identity_verify_required:
                    logger.warning(
                        "API 拦截超时",
                        extra={
                            "operation_type": "api_intercept_timeout",
                            "timestamp": time.time(),
                            "timeout_ms": timeout,
                            "elapsed_ms": elapsed * 1000,
                            "api_url": api_url,
                        },
                    )
        except Exception as e:
            logger.exception(
                "API 拦截过程出错: %s",
                e,
                extra={"operation_type": "api_intercept_error", "timestamp": time.time(), "error": str(e)},
            )
        finally:
            try:
                self.page.remove_listener("response", handle_response)
                logger.info("已移除 API 响应监听器")
            except Exception as e:
                logger.warning("移除监听器失败: %s", e)
        if identity_verify_required:
            # 监听器已摘掉、页面真的停在核验页：报「要核验」而不是「拦截超时」，
            # 后者会把人引向「再试一次/加长超时」的错误方向
            waited_ms = (time.time() - start_time) * 1000
            logger.warning(
                "送达页停在身份核验闸门，提前结束 API 拦截等待",
                extra={
                    "operation_type": "api_intercept_identity_verify_required",
                    "timestamp": time.time(),
                    "elapsed_ms": waited_ms,
                    "api_url": api_url,
                },
            )
            raise CourtDocumentDownloadError(
                ZXFW_IDENTITY_VERIFY_REQUIRED,
                ZXFW_IDENTITY_VERIFY_DETAIL,
                retriable=False,
                degradable=False,
                context={"api_url": api_url, "elapsed_ms": waited_ms},
            )
        return intercepted_data

    def _download_via_api_intercept_with_navigation(self, download_dir: Path) -> dict[str, Any]:
        """通过 API 拦截方式下载文书（在导航前注册监听器）"""
        api_data = self._intercept_api_response_with_navigation(timeout=30000)
        self._debug_log("保存页面状态")
        self._save_page_state("zxfw_after_navigation")
        return self._process_api_data_and_download(api_data, download_dir)

    def _process_api_data_and_download(self, api_data: dict[str, Any] | None, download_dir: Path) -> dict[str, Any]:
        """处理 API 数据并下载文书"""
        # 5 个校验分支统一走 errors.py 的分类契约，与同文件 102/196 处同口径（浏览器路径内暂无消费者）
        if api_data is None:
            raise CourtDocumentDownloadError(ZXFW_TRANSPORT_ERROR, "API 拦截超时,未能获取文书列表", retriable=True, degradable=True)
        if not isinstance(api_data, dict):
            raise CourtDocumentDownloadError(
                ZXFW_API_ERROR, f"API 响应格式错误:期望 dict,实际 {type(api_data)}", retriable=True, degradable=False
            )
        if "data" not in api_data:
            raise CourtDocumentDownloadError(ZXFW_API_ERROR, "API 响应缺少 data 字段", retriable=True, degradable=False)
        documents = api_data.get("data", [])
        if not isinstance(documents, list):
            raise CourtDocumentDownloadError(
                ZXFW_API_ERROR, f"API 响应 data 字段格式错误:期望 list,实际 {type(documents)}", retriable=True, degradable=False
            )
        if len(documents) == 0:
            raise CourtDocumentDownloadError(ZXFW_NO_DOCUMENTS, "API 响应中没有文书数据", retriable=True, degradable=False)
        logger.info(
            "成功获取文书列表,共 %s 个文书",
            len(documents),
            extra={
                "operation_type": "api_intercept_parse_success",
                "timestamp": time.time(),
                "document_count": len(documents),
            },
        )
        downloaded_files: list[str] = []
        documents_with_results: list[tuple[dict[str, Any], tuple[bool, str | None, str | None]]] = []
        success_count = 0
        failed_count = 0
        for i, document_data in enumerate(documents, 1):
            logger.info("处理第 %s/%s 个文书: %s", i, len(documents), document_data.get("c_wsmc", "Unknown"))
            download_result = self._download_document_directly(
                document_data=document_data, download_dir=download_dir, download_timeout=60000
            )
            success, filepath, _ = download_result
            if success:
                success_count += 1
                if filepath:
                    downloaded_files.append(filepath)
            else:
                failed_count += 1
            documents_with_results.append((document_data, download_result))
            if i < len(documents):
                import random
                import time as _time

                delay = random.uniform(1, 2)
                logger.info("等待 %.2f 秒后继续下载下一个文书", delay)
                _time.sleep(delay)
        db_save_result = self._save_documents_batch(documents_with_results)
        logger.info(
            "文书下载完成",
            extra={
                "operation_type": "download_summary",
                "timestamp": time.time(),
                "total_count": len(documents),
                "success_count": success_count,
                "failed_count": failed_count,
                "db_saved_count": db_save_result.get("success", 0),
                "db_failed_count": db_save_result.get("failed", 0),
            },
        )
        return {
            "source": "zxfw.court.gov.cn",
            "method": "api_intercept",
            "document_count": len(documents),
            "downloaded_count": success_count,
            "failed_count": failed_count,
            "files": downloaded_files,
            "db_save_result": db_save_result,
            "message": f"API 拦截方式:成功下载 {success_count}/{len(documents)} 份文书",
        }
