"""
爬虫基类
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, cast

from django.utils import timezone

from apps.automation.models import ScraperTask, ScraperTaskStatus

# 所有服务通过 ServiceLocator 获取

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page

logger = logging.getLogger("apps.automation")


def _safe_save_task(task: ScraperTask) -> None:  # pragma: no cover
    """
    安全地保存任务状态

    S31-05（2026-11-23 二轮审计）：原实现先 ``connection.close()`` 再 save。若 execute()
    被包在 transaction.atomic() 里（pytest-django 的 django_db、或将来 admin/usecase 包事务），
    atomic 块内 close() 会置 needs_rollback，随后的 save() 抛 TransactionManagementError，
    而这里正好把它吞成 warning → 任务终态（status/result/finished_at）静默不落库。
    现在改用 close_old_connections()：它在 atomic 块内不会真关连接，同时保留
    「保存前确保连接可用」的原意；保存失败日志也从 warning 升到 error。

    Args:
        task: 爬虫任务对象
    """
    try:
        from django.db import close_old_connections

        # 确保数据库连接是干净的（避免线程间共享连接的问题）
        close_old_connections()
        task.save()
    except Exception as e:
        # 不抛出：调用点分别在 execute() 主流程开头与 finally 里，抛出去会顶掉原异常。
        logger.exception("保存任务状态时出错（任务状态可能未落库）: task_id=%s, 错误: %s", task.pk, e)


def is_playwright_available() -> bool:
    """检查 Playwright 浏览器是否真的可用（Python 包 + Chromium 二进制都在）。

    不能只判 ``import playwright``：导入成功但 Chromium 没装时，预检会放行，
    随后在 ``create_context`` 才炸并掩盖真实失败原因。判定逻辑统一由
    ``apps.core.services.browser.browser_binary_available()`` 提供。
    """
    from apps.core.services.browser import browser_binary_available

    return browser_binary_available()


class BaseScraper:
    """
    爬虫基类

    所有具体的爬虫都应该继承此类并实现 _run 方法

    类属性:
        requires_browser: 是否需要浏览器环境，默认 True。
            设为 False 则 execute() 跳过浏览器创建，适用于纯 API 爬虫。
    """

    requires_browser: bool = True

    def __init__(self, task: ScraperTask):  # pragma: no cover
        """
        初始化爬虫

        Args:
            task: 爬虫任务对象
        """
        self.task = task

        # 通过 ServiceLocator 获取服务
        from apps.core.interfaces import ServiceLocator
        from apps.core.services.browser import anti_detection

        self.browser_service = ServiceLocator.get_browser_service()
        self.captcha_service = ServiceLocator.get_captcha_service()
        self.anti_detection = anti_detection
        self.validator = ServiceLocator.get_validator_service()
        self.security = ServiceLocator.get_security_service()
        self.monitor = ServiceLocator.get_monitor_service()
        self.context: BrowserContext | None = None
        self.page: Page | None = None
        self.site_name: str | None = None  # 子类应设置网站名称

    def execute(self) -> dict[str, Any]:  # pragma: no cover
        """
        执行爬虫任务

        Returns:
            执行结果字典
        """
        logger.info("开始执行任务 %s: %s", self.task.id, self.task.get_task_type_display())

        # 更新状态为执行中
        self.task.status = ScraperTaskStatus.RUNNING
        self.task.started_at = timezone.now()
        _safe_save_task(self.task)

        encrypted_config = self.task.config
        try:
            # 解密配置中的敏感信息（仅内存使用：finally 前恢复原加密配置，避免明文写回 DB）
            if self.task.config:
                self.task.config = self.security.decrypt_config(self.task.config)

            if self.requires_browser:
                # 需要浏览器：创建独立的浏览器上下文（启用反检测）
                if not is_playwright_available():
                    raise RuntimeError(
                        "当前任务需要 Playwright 浏览器，但 Chromium 不可用。"
                        "修复：python -m playwright install chromium"
                        "（Windows: .venv\\Scripts\\python.exe -m playwright install chromium；"
                        "想装到非默认位置先设 PLAYWRIGHT_BROWSERS_PATH）"
                    )
                self.context = self.browser_service.create_context(use_anti_detection=True)
                assert self.context is not None
                self.page = cast("BrowserContext", self.context).new_page()

            # 执行具体的爬虫逻辑
            result = self._run()

            # 更新为成功状态
            self.task.status = ScraperTaskStatus.SUCCESS
            self.task.result = result
            self.task.error_message = ""

            logger.info("任务 %s 执行成功", self.task.id)
            return result

        except Exception as e:
            # 更新为失败状态
            self.task.status = ScraperTaskStatus.FAILED
            self.task.error_message = str(e)
            logger.exception("任务 %s 执行失败: %s", self.task.id, e)
            raise

        finally:
            # 清理资源
            self._cleanup()
            # 恢复原始加密配置：decrypt_config 返回副本并删去 *_encrypted 标记，不能整份写回 DB
            self.task.config = encrypted_config
            self.task.finished_at = timezone.now()
            _safe_save_task(self.task)

    def _run(self) -> dict[str, Any]:  # pragma: no cover
        """
        具体的爬虫逻辑（子类必须实现）

        Returns:
            执行结果字典

        Raises:
            NotImplementedError: 子类未实现此方法
        """
        raise NotImplementedError("子类必须实现 _run 方法")

    def _cleanup(self) -> None:  # pragma: no cover
        """清理资源"""
        try:
            if self.page:
                self.page.close()
            if self.context:
                self.context.close()
            logger.info("任务 %s 资源已清理", self.task.id)
        except Exception as e:
            logger.warning("清理资源时出错: %s", e)

    def navigate_to_url(self, timeout: int = 30000) -> None:  # pragma: no cover
        """
        导航到任务指定的 URL

        Args:
            timeout: 超时时间（毫秒）
        """
        assert self.page is not None, "浏览器页面未初始化，请先调用 execute()"
        logger.info("导航到: %s", self.task.url)
        self.page.goto(self.task.url, timeout=timeout, wait_until="domcontentloaded")

    def wait_for_selector(self, selector: str, timeout: int = 10000) -> None:  # pragma: no cover
        """
        等待元素出现

        Args:
            selector: CSS 选择器
            timeout: 超时时间（毫秒）
        """
        assert self.page is not None, "浏览器页面未初始化，请先调用 execute()"
        logger.debug("等待元素: %s", selector)
        self.page.wait_for_selector(selector, timeout=timeout)

    def screenshot(self, name: str = "screenshot") -> str:  # pragma: no cover
        """
        截图（用于调试）

        调试产物不入 media，落系统 tempfile 目录。

        Args:
            name: 截图文件名

        Returns:
            截图文件路径
        """
        import os
        import tempfile
        from pathlib import Path

        assert self.page is not None, "浏览器页面未初始化，请先调用 execute()"
        # mkstemp：随机名、创建即 0600、O_EXCL —— 不跟随符号链接，其他用户不可读
        stamp = timezone.now().strftime("%Y%m%d_%H%M%S")
        fd, tmp_name = tempfile.mkstemp(prefix=f"{name}_{self.task.id}_{stamp}_", suffix=".png")
        os.close(fd)
        filepath = Path(tmp_name)
        self.page.screenshot(path=str(filepath))
        logger.info("截图已保存: %s", filepath)

        return str(filepath)

    def validate_and_clean_text(self, text: str) -> str:
        """校验并清洗文本"""
        return self.validator.clean_text(text)
