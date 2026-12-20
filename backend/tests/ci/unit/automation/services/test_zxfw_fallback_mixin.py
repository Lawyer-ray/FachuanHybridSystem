"""zxfw 页面点击回退下载的落点构造（_zxfw_fallback_mixin._download_single_doc）。

落点任务号必须取 `self.task.id`（与 sfdw/gdems/jysd 一致）：BaseScraper.__init__ 只交代
`self.task`，混入类的 `task_id: int` 只是注解、不产生属性，读它会抛 AttributeError 并被两个
`except Exception` 吞掉 → 恒返回 None → 第三级降级恒报「所有下载策略均失败」。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

_FALLBACK_MOD = "apps.automation.services.scraper.scrapers.court_document._zxfw_fallback_mixin"


def _make_scraper(task_id: int) -> MagicMock:
    """按 BaseScraper.__init__ 的真实赋值造实例，并让 expect_download 立刻吐出一个 download。"""
    from apps.automation.services.scraper.scrapers.court_document.zxfw_scraper import ZxfwCourtScraper

    scraper = ZxfwCourtScraper.__new__(ZxfwCourtScraper)
    scraper.task = MagicMock()
    scraper.task.id = task_id
    scraper.page = MagicMock()
    download_stub = scraper.page.expect_download.return_value.__enter__.return_value
    download_stub.value.suggested_filename = "document_1.pdf"
    return scraper


def test_download_button_uses_task_id_from_task() -> None:
    """#download 分支：落点任务号取 self.task.id，函数返回 media 相对路径。"""
    scraper = _make_scraper(4242)
    target = (Path("/tmp/media/case_logs/4242/documents/document_1.pdf"), "case_logs/4242/documents/document_1.pdf")

    with patch(f"{_FALLBACK_MOD}.media_download_target", return_value=target) as mock_target:
        rel_path = scraper._download_single_doc(MagicMock(), 1)

    assert rel_path == target[1]
    assert mock_target.call_args.args[0] == 4242


def test_fallback_xpath_uses_task_id_from_task() -> None:
    """备用 XPath 分支：同源同错，同样必须取 self.task.id。"""
    scraper = _make_scraper(5151)
    frame = MagicMock()
    main_btn = MagicMock()
    main_btn.first.wait_for.side_effect = TimeoutError("#download 不可见")
    frame.locator.side_effect = lambda selector: main_btn if selector == "#download" else MagicMock()
    target = (Path("/tmp/media/case_logs/5151/documents/document_1.pdf"), "case_logs/5151/documents/document_1.pdf")

    with patch(f"{_FALLBACK_MOD}.media_download_target", return_value=target) as mock_target:
        rel_path = scraper._download_single_doc(frame, 1)

    assert rel_path == target[1]
    assert mock_target.call_args.args[0] == 5151
