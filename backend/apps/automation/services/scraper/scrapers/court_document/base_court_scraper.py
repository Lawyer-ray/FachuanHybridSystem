"""
法院文书下载爬虫基类

提供通用的调试、文件管理和数据库保存功能
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from django.conf import settings
from django.db import DatabaseError

from apps.automation.services.scraper.scrapers.base import BaseScraper
from apps.automation.services.scraper.scrapers.court_document.errors import (
    COURT_DOCUMENT_DB_SAVE_FAILED,
    CourtDocumentDownloadError,
)
from apps.core.filesystem.upload_paths import MediaEntity
from apps.core.services.storage_service import resolve_media_path, to_media_abs

if TYPE_CHECKING:
    # 仅用于类型标注（本文件已有 `from __future__ import annotations`，运行期不求值）。
    # 放模块顶层会让纯 HTTP 平台（一张网等）在没装 playwright 包时连 import 都失败。
    from playwright.sync_api import BrowserContext, Page

    from apps.core.interfaces import ICourtDocumentService

logger = logging.getLogger("apps.automation")

# 调试模式配置(从 Django settings 读取)
DEBUG_MODE = getattr(settings, "DEBUG", False)  # 跟随 Django DEBUG 设置
PAUSE_ON_ERROR = False  # 设置为 True 在错误时暂停(需要手动继续)


def media_download_rel_dir(task_id: int) -> str:
    """文书下载目录的 media 相对路径：case_logs/{task_id}/documents"""
    return f"{MediaEntity.CASE_LOGS}/{task_id}/documents"


def media_download_target(task_id: int, safe_name: str) -> tuple[Path, str]:
    """构造 Playwright download.save_as 的落点（media 内），返回 (本地绝对路径, media 相对路径)。

    save_as 只接受本地文件系统路径，故经 to_media_abs 构造；落库/任务结果保存相对路径。
    """
    rel_path = f"{media_download_rel_dir(task_id)}/{safe_name}"
    abs_path = to_media_abs(rel_path)
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    return abs_path, rel_path


def as_sync_page(page: Page | None) -> Page:
    """同步方法内把 BaseScraper.page 收窄为 sync Page。

    None 断言与既有代码里的 ``assert self.page is not None`` 行为一致。
    """
    assert page is not None, "浏览器页面未初始化（page is None）"
    return page


def as_sync_context(context: BrowserContext | None) -> BrowserContext:
    """同步方法内把 BaseScraper.context 收窄为 sync BrowserContext。"""
    assert context is not None, "浏览器上下文未初始化（context is None）"
    return context


def write_page_state_artifact(prefix: str, suffix: str, text: str) -> Path:
    """写单个调试产物：mkstemp 创建即 0600、O_EXCL、随机名（不可预测、不跟随符号链接）。"""
    fd, path_str = tempfile.mkstemp(prefix=prefix, suffix=suffix)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return Path(path_str)


class BaseCourtDocumentScraper(BaseScraper):
    """
    法院文书下载爬虫基类

    提供通用功能:
    - 调试日志和页面状态保存
    - 文书服务依赖注入
    - 下载目录准备
    - 数据库保存
    """

    def __init__(self, task: Any, document_service: ICourtDocumentService | None = None) -> None:  # pragma: no cover
        super().__init__(task)
        self.site_name = "court_document"
        self.debug_info: dict[str, Any] = {}  # 存储调试信息
        self._document_service = document_service  # 文书服务(通过依赖注入)

    @property
    def document_service(self) -> ICourtDocumentService:  # pragma: no cover
        """
        获取文书服务实例

        使用延迟获取模式,支持依赖注入和默认实现
        """
        if self._document_service is None:
            from apps.core.interfaces import ServiceLocator

            self._document_service = ServiceLocator.get_court_document_service()
        return self._document_service

    def _debug_log(self, message: str, data: Any | None = None) -> None:  # pragma: no cover
        """调试日志"""
        if DEBUG_MODE:
            logger.info("[DEBUG] %s", message)
            if data:
                logger.info("[DEBUG] Data: %s", data)

    def _save_debug_info(self, key: str, value: Any) -> None:  # pragma: no cover
        """保存调试信息"""
        self.debug_info[key] = value
        if DEBUG_MODE:
            logger.info("[DEBUG] Saved %s: %s", key, type(value))

    def _analyze_page_elements(self) -> dict[str, Any]:  # pragma: no cover
        """
        分析页面元素,用于调试

        Returns:
            页面元素分析结果
        """
        analysis: dict[str, Any] = {
            "url": self.page.url,  # type: ignore
            "title": self.page.title(),  # type: ignore
            "buttons": [],
            "links": [],
            "download_elements": [],
            "iframes": [],
        }

        # 调试场景固定按同步页面处理，规避 Page|AsyncPage 联合类型下的索引/切片 mypy 误报
        page = cast(Any, self.page)

        try:
            # 分析按钮
            buttons = page.locator("button").all()
            for i, btn in enumerate(buttons[:10]):
                try:
                    analysis["buttons"].append(
                        {
                            "index": i,
                            "text": btn.inner_text()[:50] if btn.inner_text() else "",
                            "visible": btn.is_visible(),
                        }
                    )
                except Exception:
                    logger.exception("base_court_scraper._analyze_page_elements: 收集按钮信息失败")

                    pass

            # 分析链接
            links = page.locator("a").all()
            for i, link in enumerate(links[:10]):
                try:
                    analysis["links"].append(
                        {
                            "index": i,
                            "text": link.inner_text()[:50] if link.inner_text() else "",
                            "href": link.get_attribute("href")[:100] if link.get_attribute("href") else "",
                            "visible": link.is_visible(),
                        }
                    )
                except Exception:
                    logger.exception("base_court_scraper._analyze_page_elements: 收集链接信息失败")

                    pass

            # 分析包含"下载"的元素
            download_elements = page.locator('*:has-text("下载")').all()
            for i, elem in enumerate(download_elements[:10]):
                try:
                    tag = elem.evaluate("el => el.tagName")
                    analysis["download_elements"].append(
                        {
                            "index": i,
                            "tag": tag,
                            "text": elem.inner_text()[:50] if elem.inner_text() else "",
                            "visible": elem.is_visible(),
                        }
                    )
                except Exception:
                    logger.exception("base_court_scraper._analyze_page_elements: 收集可点击元素信息失败")

                    pass

            # 分析 iframe
            iframes = page.locator("iframe").all()
            for i, iframe in enumerate(iframes):
                try:
                    analysis["iframes"].append(
                        {
                            "index": i,
                            "src": iframe.get_attribute("src")[:100] if iframe.get_attribute("src") else "",
                        }
                    )
                except Exception:
                    logger.exception("base_court_scraper._analyze_page_elements: 收集 iframe 信息失败")

        except Exception as e:
            logger.exception("base_court_scraper._analyze_page_elements: 页面元素分析失败")
            analysis["error"] = str(e)

        return analysis

    def _save_page_state(self, name: str) -> dict[str, Any]:  # pragma: no cover
        """
        保存页面状态(截图 + HTML + 元素分析)

        调试产物不入 media，统一落系统 tempfile 目录。

        Args:
            name: 状态名称

        Returns:
            保存的文件路径字典
        """
        # 浏览器页面未初始化时，跳过截图/HTML/元素分析，避免用断言掩盖真实下载错误
        if self.page is None:
            logger.warning("[DEBUG] 无法保存页面状态 %s: 浏览器页面未初始化 (self.page is None)", name)
            return {"name": name, "screenshot": None, "html": None, "analysis": None}

        # 保存截图
        screenshot_path = self.screenshot(name)

        # 保存 HTML
        html_path = write_page_state_artifact(f"{self.task.id}_{name}_page_", ".html", self.page.content())

        # 保存元素分析
        analysis = self._analyze_page_elements()
        analysis_path = write_page_state_artifact(
            f"{self.task.id}_{name}_analysis_", ".json", json.dumps(analysis, ensure_ascii=False, indent=2)
        )

        logger.info("[DEBUG] 页面状态已保存: %s", name)
        logger.info("  - 截图: %s", screenshot_path)
        logger.info("  - HTML: %s", html_path)
        logger.info("  - 分析: %s", analysis_path)

        # 打印关键信息
        logger.info("  - URL: %s", analysis["url"])
        logger.info("  - 标题: %s", analysis["title"])
        logger.info("  - 按钮数: %s", len(analysis["buttons"]))
        logger.info("  - 链接数: %s", len(analysis["links"]))
        logger.info("  - 下载元素数: %s", len(analysis["download_elements"]))
        logger.info("  - iframe数: %s", len(analysis["iframes"]))

        return {
            "screenshot": screenshot_path,
            "html": str(html_path),
            "analysis": analysis,
        }

    def _prepare_download_dir(self) -> Path:  # pragma: no cover
        """
        准备下载目录（media 相对布局 case_logs/{task_id}/documents，经 to_media_abs 构造）

        Returns:
            下载目录路径
        """
        download_dir = to_media_abs(media_download_rel_dir(int(self.task.id)))
        download_dir.mkdir(parents=True, exist_ok=True)
        logger.info("下载目录: %s", download_dir)

        return download_dir

    def _save_document_to_db(
        self, document_data: dict[str, Any], download_result: tuple[bool, str | None, str | None]
    ) -> int | None:
        """
        保存单个文书记录到数据库

        此方法不会抛出异常,所有错误都会被捕获并记录,
        确保数据库保存失败不会阻断下载流程.

        Args:
            document_data: 文书数据字典,包含 API 返回的所有字段
            download_result: 下载结果元组 (成功标志, 文件路径, 错误信息)

        Returns:
            创建的文书记录 ID,失败时返回 None

        Raises:
            无异常抛出,所有错误通过日志记录
        """
        document: Any | None = None
        try:
            success, filepath, error = download_result

            # 先创建文书记录
            task_id_value = cast(int, self.task.id)  # type: ignore
            task_case_id = cast(int | None, self.task.case_id) if self.task.case else None  # type: ignore
            document = self.document_service.create_document_from_api_data(
                scraper_task_id=task_id_value, api_data=document_data, case_id=task_case_id
            )

            # 根据下载结果更新状态
            if success:
                # 获取文件大小（local_file_path 可能是 media 相对路径，需先解析）
                file_size = None
                if filepath:
                    try:
                        file_size = resolve_media_path(filepath).stat().st_size
                    except Exception as e:
                        logger.warning("无法获取文件大小: %s", e)

                # 更新为成功状态
                document = self.document_service.update_download_status(
                    document_id=cast(int, document.id), status="success", local_file_path=filepath, file_size=file_size
                )
            else:
                # 更新为失败状态
                document = self.document_service.update_download_status(
                    document_id=cast(int, document.id), status="failed", error_message=error
                )

            logger.info(
                "文书记录已保存到数据库",
                extra={
                    "operation_type": "save_document_to_db",
                    "timestamp": time.time(),
                    "document_id": cast(int, document.id),
                    "c_wsmc": document.c_wsmc,
                    "download_status": document.download_status,
                    "file_path": filepath,
                },
            )

            return cast(int, document.id)

        except Exception as e:
            # 捕获所有异常,记录详细日志,但不抛出
            logger.exception(
                "保存文书记录到数据库失败: %s",
                e,
                extra={
                    "operation_type": "save_document_to_db_error",
                    "timestamp": time.time(),
                    "error_type": type(e).__name__,
                    "download_success": bool(download_result[0]) if download_result else False,
                    "error": str(e),
                },
            )
            # S31-08（2026-11-23 二轮审计）：原实现建记录与更新下载状态跨两个事务，
            # 后一步失败时已提交的行会永久停在 PENDING、无 local_file_path 也无任何
            # 错误标记（半成品）。现在尽力把它标成 failed 并写明原因（补偿失败只记日志）。
            self._mark_document_failed(document, e)
            return None

    def _mark_document_failed(self, document: Any | None, error: Exception) -> None:
        """尽力把「已建行但更新下载状态失败」的文书标成 failed，避免半成品停在 PENDING。"""
        document_id = getattr(document, "id", None)
        if not document_id:
            return
        try:
            self.document_service.update_download_status(
                document_id=cast(int, document_id), status="failed", error_message=f"保存下载结果失败: {error!s}"
            )
        except (DatabaseError, ValueError, RuntimeError) as mark_error:
            logger.warning("标记文书下载失败状态也失败: document_id=%s, 错误: %s", document_id, mark_error)

    def _save_documents_batch(
        self, documents_with_results: list[tuple[dict[str, Any], tuple[bool, str | None, str | None]]]
    ) -> dict[str, Any]:
        """
        批量保存文书记录到数据库

        使用批量创建优化性能,同时确保单个失败不影响其他记录.

        Args:
            documents_with_results: 文书数据和下载结果的列表
                每个元素是 (document_data, download_result) 元组

        Returns:
            保存结果统计字典,包含:
            - total: 总数
            - success: 成功保存的数量
            - failed: 失败的数量
            - document_ids: 成功保存的文书 ID 列表

        Raises:
            CourtDocumentDownloadError: 整批一份都没落库（success == 0 且 total > 0）时抛出；
                单份失败仍隔离不抛，只有「全批 0 条入册」才升级为任务级失败。
        """
        start_time = time.time()
        total = len(documents_with_results)
        success_count = 0
        failed_count = 0
        document_ids: list[int] = []

        logger.info(
            "开始批量保存文书记录",
            extra={"operation_type": "save_documents_batch_start", "timestamp": time.time(), "total_count": total},
        )

        # 逐个保存(确保错误隔离)
        for document_data, download_result in documents_with_results:
            document_id = self._save_document_to_db(document_data, download_result)

            if document_id is not None:
                success_count += 1
                document_ids.append(document_id)
            else:
                failed_count += 1

        elapsed_time = (time.time() - start_time) * 1000  # 转换为毫秒

        logger.info(
            "批量保存文书记录完成",
            extra={
                "operation_type": "save_documents_batch_complete",
                "timestamp": time.time(),
                "total_count": total,
                "success_count": success_count,
                "failed_count": failed_count,
                "elapsed_time_ms": elapsed_time,
            },
        )

        if total > 0 and success_count == 0:
            raise CourtDocumentDownloadError(
                COURT_DOCUMENT_DB_SAVE_FAILED,
                f"{total} 份文书全部落库失败（0/{total}），文件已下载但一条文书记录也没建，逐条真因见上文错误日志",
                retriable=True,
                degradable=False,
                context={"total": total, "success": success_count, "failed": failed_count},
            )

        return {"total": total, "success": success_count, "failed": failed_count, "document_ids": document_ids}
