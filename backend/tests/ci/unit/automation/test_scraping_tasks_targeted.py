"""Additional coverage tests for scraping_tasks."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from apps.automation.models import ScraperTaskStatus

# 模块级只探测「插件在不在」，不整文件跳过：``plugins`` 是子模块，CI 不拉私有子模块时
# 整个文件会被跳掉，连带本文件里大量与插件无关的任务层单测一起归零。只有真正需要
# 插件才有意义的用例才挂 ``skipif``。
try:
    from plugins.court_automation import filing as _court_automation_filing  # 可用性探针，不做他用

    # 显式持有这个模块：探针本身的目的就是「导得进来就算有」，不需要它的属性。
    # 不留这一行，CodeQL 的 py/unused-import（Alerts gate 的唯一强制项）会把它判成死导入。
    _PLUGIN_PROBE_MODULE = _court_automation_filing
    _HAS_COURT_AUTOMATION_PLUGIN = True
except ImportError:
    _HAS_COURT_AUTOMATION_PLUGIN = False


from apps.automation.tasks.scraping_tasks import (
    execute_preservation_quote_task,
    execute_scraper_task,
    process_pending_tasks,
    reset_running_tasks,
)


class _NonRetriable(RuntimeError):
    """不可重试错误（链接被服务端判死、浏览器没装）：重跑只会得到同一个结果。

    任务层只按鸭子类型读 ``retriable``，不 import 任何 court_document 的错误类。
    """

    retriable = False


class _DegradableOnly(RuntimeError):
    """只带 ``degradable``、没有 ``retriable`` 的错误：``getattr`` 兜底 True，仍走退避。"""

    degradable = True


class TestExecuteScraperTaskExtra:
    def test_execute_with_kwargs_logs(self):
        with patch("apps.automation.models.ScraperTask") as MockModel:
            MockModel.DoesNotExist = type("DoesNotExist", (Exception,), {})
            MockModel.objects.get.side_effect = MockModel.DoesNotExist()
            # 带 kwargs 也不应抛异常，且不做后续更新
            result = execute_scraper_task(999, extra="param")
            assert result is None
            MockModel.objects.filter.assert_not_called()

    def test_execute_task_exception_no_retry(self):
        with patch("apps.automation.models.ScraperTask") as MockModel:
            with patch("apps.automation.tasks.scraping_tasks._get_scraper_map") as mock_map:
                task = MagicMock()
                task.should_execute_now.return_value = True
                task.task_type = "document"
                task.get_task_type_display.return_value = "doc"
                task.priority = 1
                task.can_retry.return_value = False
                MockModel.objects.get.return_value = task

                mock_cls = MagicMock()
                mock_cls.return_value.execute.side_effect = RuntimeError("fail")
                mock_map.return_value = {"document": mock_cls}

                execute_scraper_task(1)
                # retry_count should NOT be incremented since can_retry is False
                task.save.assert_called_once()
                # 重试耗尽必须落终态，否则任务停在 running 等 qcluster 重启兜底
                assert task.status == ScraperTaskStatus.FAILED
                assert task.error_message

    def test_execute_task_exception_retry_schedules(self):
        with patch("apps.automation.models.ScraperTask") as MockModel:
            with patch("apps.automation.tasks.scraping_tasks._get_scraper_map") as mock_map:
                with patch("apps.core.tasking.ScheduleQueryService") as MockSched:
                    task = MagicMock()
                    task.should_execute_now.return_value = True
                    task.task_type = "document"
                    task.get_task_type_display.return_value = "doc"
                    task.priority = 1
                    task.can_retry.return_value = True
                    task.retry_count = 1
                    task.max_retries = 3
                    MockModel.objects.get.return_value = task

                    # retry_count 已改为数据库原子自增 + refresh_from_db 回填内存，
                    # 用 db_state 模拟数据库侧状态
                    db_state = {"retry_count": 1}

                    def fake_refresh(fields=None, **kwargs):
                        if fields and "retry_count" in fields:
                            task.retry_count = db_state["retry_count"]

                    def fake_update(**kwargs):
                        # 仅重试 CAS（含 retry_count）才计数；任务抢占（status/started_at）不计数
                        if "retry_count" in kwargs:
                            db_state["retry_count"] += 1
                        return 1

                    task.refresh_from_db.side_effect = fake_refresh
                    MockModel.objects.filter.return_value.update.side_effect = fake_update

                    mock_cls = MagicMock()
                    mock_cls.return_value.execute.side_effect = RuntimeError("fail")
                    mock_map.return_value = {"document": mock_cls}

                    execute_scraper_task(1)
                    assert task.retry_count == 2
                    MockSched.return_value.create_once_schedule.assert_called_once()


class TestExecuteScraperTaskNonRetriable:
    """``retriable=False`` 的错误必须直接落终态，不排队重跑。"""

    def test_non_retriable_error_fails_without_backoff(self):
        with (
            patch("apps.automation.models.ScraperTask") as MockModel,
            patch("apps.automation.tasks.scraping_tasks._get_scraper_map") as mock_map,
            patch("apps.core.tasking.ScheduleQueryService") as MockSched,
        ):
            task = MagicMock()
            task.should_execute_now.return_value = True
            task.task_type = "document"
            task.get_task_type_display.return_value = "doc"
            task.priority = 1
            # 刻意让它「还能重试」：若代码没在 retriable 处早退，就会真的排上重试
            task.can_retry.return_value = True
            task.retry_count = 1
            task.max_retries = 3
            MockModel.objects.get.return_value = task

            retry_cas_updates = []

            def fake_update(**kwargs):
                # 只关心重试 CAS（带 retry_count）；任务抢占（status/started_at）不算
                if "retry_count" in kwargs:
                    retry_cas_updates.append(kwargs)
                return 1

            MockModel.objects.filter.return_value.update.side_effect = fake_update

            exc = _NonRetriable("[ZXFW_LINK_INVALID] 链接已失效")
            mock_cls = MagicMock()
            mock_cls.return_value.execute.side_effect = exc
            mock_map.return_value = {"document": mock_cls}

            execute_scraper_task(1)

            # 直接落终态，error_message 就是原始错误文本（内含错误码，用户一眼看到真因）
            assert task.status == ScraperTaskStatus.FAILED
            assert task.error_message == str(exc)
            task.save.assert_called_once_with(update_fields=["status", "error_message", "finished_at"])
            # 不排重试、retry_count 也不动
            MockSched.return_value.create_once_schedule.assert_not_called()
            assert retry_cas_updates == []
            assert task.retry_count == 1

    def test_missing_retriable_attribute_still_schedules_retry(self):
        """没有 ``retriable`` 属性的异常走原指数退避——鸭子类型判定不能误伤旧错误类型。"""
        with (
            patch("apps.automation.models.ScraperTask") as MockModel,
            patch("apps.automation.tasks.scraping_tasks._get_scraper_map") as mock_map,
            patch("apps.core.tasking.ScheduleQueryService") as MockSched,
        ):
            task = MagicMock()
            task.should_execute_now.return_value = True
            task.task_type = "document"
            task.get_task_type_display.return_value = "doc"
            task.priority = 1
            task.can_retry.return_value = True
            task.retry_count = 1
            task.max_retries = 3
            MockModel.objects.get.return_value = task

            # retry_count 是数据库原子自增 + refresh_from_db 回填内存，用 db_state 模拟库侧状态
            db_state = {"retry_count": 1}

            def fake_refresh(fields=None, **kwargs):
                if fields and "retry_count" in fields:
                    task.retry_count = db_state["retry_count"]

            def fake_update(**kwargs):
                if "retry_count" in kwargs:
                    db_state["retry_count"] += 1
                return 1

            task.refresh_from_db.side_effect = fake_refresh
            MockModel.objects.filter.return_value.update.side_effect = fake_update

            mock_cls = MagicMock()
            mock_cls.return_value.execute.side_effect = _DegradableOnly("网络抖动")
            mock_map.return_value = {"document": mock_cls}

            execute_scraper_task(1)

            assert task.retry_count == 2
            MockSched.return_value.create_once_schedule.assert_called_once()


class TestProcessPendingTasksExtra:
    @patch("apps.core.tasking.submit_task")
    @patch("apps.automation.models.ScraperTask")
    @patch("apps.automation.models.ScraperTaskStatus")
    def test_process_submit_exception(self, MockStatus, MockModel, mock_submit):
        task = MagicMock()
        task.id = 1
        task.should_execute_now.return_value = True
        qs = MagicMock()
        qs.count.return_value = 1
        qs.__iter__ = MagicMock(return_value=iter([task]))
        MockModel.objects.filter.return_value.order_by.return_value = qs
        mock_submit.side_effect = RuntimeError("queue error")
        result = process_pending_tasks()
        assert result == 0

    @patch("apps.core.tasking.submit_task")
    @patch("apps.automation.models.ScraperTask")
    @patch("apps.automation.models.ScraperTaskStatus")
    def test_process_not_due_skipped(self, MockStatus, MockModel, mock_submit):
        task = MagicMock()
        task.id = 2
        task.should_execute_now.return_value = False
        qs = MagicMock()
        qs.count.return_value = 1
        qs.__iter__ = MagicMock(return_value=iter([task]))
        MockModel.objects.filter.return_value.order_by.return_value = qs
        result = process_pending_tasks()
        assert result == 0


# 这批用例断言的是 ``execute_preservation_quote_task`` 的插件分支结果：插件不在时该函数
# 直接返回 ``{"status": "error"}``，这 4 条无插件跑全部失败（已实测），只能整类挂 skip。
@pytest.mark.skipif(not _HAS_COURT_AUTOMATION_PLUGIN, reason="court_automation plugin not installed")
class TestExecutePreservationQuoteTask:
    def test_quote_not_exists(self):
        with patch("apps.automation.models.PreservationQuote") as MockQuote:
            MockQuote.objects.filter.return_value.exists.return_value = False
            result = execute_preservation_quote_task(quote_id=999)
            assert result["status"] == "skipped"

    def test_token_error(self):
        from plugins.court_automation.preservation_quote.exceptions import TokenError

        with patch("apps.automation.models.PreservationQuote") as MockQuote:
            MockQuote.objects.filter.return_value.exists.return_value = True
            with patch("apps.automation.tasks.scraping_tasks.run_coro_sync") as mock_run:
                mock_run.side_effect = TokenError("token expired")
                with patch("apps.automation.models.QuoteStatus") as MockStatus:
                    MockStatus.FAILED = "failed"
                    quote = MagicMock()
                    MockQuote.objects.get.return_value = quote
                    result = execute_preservation_quote_task(quote_id=1)
                    assert result["status"] == "failed"
                    assert result["error"] == "token_error"

    def test_general_exception(self):
        with patch("apps.automation.models.PreservationQuote") as MockQuote:
            MockQuote.objects.filter.return_value.exists.return_value = True
            with patch("apps.automation.tasks.scraping_tasks.run_coro_sync") as mock_run:
                mock_run.side_effect = RuntimeError("network error")
                with patch("apps.automation.models.QuoteStatus") as MockStatus:
                    MockStatus.FAILED = "failed"
                    quote = MagicMock()
                    MockQuote.objects.get.return_value = quote
                    # 失败落库后不再向上 raise：避免 django-q2 按 max_attempts
                    # 自动重跑导致保险询价外呼被重复提交
                    result = execute_preservation_quote_task(quote_id=1)
                    assert result["status"] == "failed"
                    assert result["error"] == "execution_error"
                    quote.save.assert_called_once()

    def test_does_not_exist_exception(self):
        from django.core.exceptions import ObjectDoesNotExist

        with patch("apps.automation.models.PreservationQuote") as MockQuote:
            MockQuote.objects.filter.return_value.exists.return_value = True
            with patch("apps.automation.tasks.scraping_tasks.run_coro_sync") as mock_run:
                mock_run.side_effect = ObjectDoesNotExist("matching query does not exist")
                result = execute_preservation_quote_task(quote_id=1)
                assert result["status"] == "skipped"
