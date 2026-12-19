"""格式规范化失败必须落库 error_message；前缀剥离不得重复超链接文字。

两条路径都由「律师在列表页只看到 error_message 一行」这个可感知后果驱动：

- 失败落库：开放 API（``FormatTaskService.normalize_document``）与 admin 批量动作
  （``ReviewTaskAdmin.normalize_format``）原来只把失败塞进 HTTP 响应 / admin 消息，
  ``task.status`` 与 ``task.error_message`` 不动，律师刷新页面看不到任何原因。
- 超链接重复：``_strip_prefix`` 以 ``para.text`` 为原文口径，而 ``para.text`` 含
  ``w:hyperlink`` 文字、``_replace_para_text`` 只删 ``para.runs``（不含超链接内的
  run）—— 新 run 写一份、原超链接留一份，同一段文字在段落里出现两遍。

失败用例不连库：任务对象是记录 ``save(update_fields=...)`` 的假对象；成功写回走条件更新，要真行验。
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import pytest
from django.contrib.admin.sites import AdminSite
from django.test import RequestFactory

from apps.contract_review.admin.review_task_admin import ReviewTaskAdmin
from apps.contract_review.models import ReviewTask
from apps.contract_review.services.format_service import FormatTaskService, persist_task_failure


class _FakeReviewTask:
    """只提供落库路径用到的字段；``save`` 只记录 ``update_fields``。"""

    def __init__(self, *, status: str = "uploaded", error_message: str = "") -> None:
        self.id = uuid.uuid4()
        self.original_file = "contract_review/input/示例合同.docx"
        self.output_file = ""
        self.contract_title = ""
        self.status = status
        self.error_message = error_message
        self.saved_update_fields: list[list[str]] = []

    def save(self, update_fields: list[str] | None = None, **_: Any) -> None:
        self.saved_update_fields.append(list(update_fields or []))


def _as_review_task(task: _FakeReviewTask) -> ReviewTask:
    """假任务 duck-type 满足调用方，仅为了让类型检查过。"""
    return cast(ReviewTask, task)


class TestPersistTaskFailure:
    """``persist_task_failure`` 与 FormatNormalizeAdmin 同口径。"""

    def test_writes_exception_type_and_reason(self):
        task = _FakeReviewTask()
        persist_task_failure(_as_review_task(task), RuntimeError("soffice 转换超时"))

        assert task.status == "failed"
        assert task.error_message == "RuntimeError: soffice 转换超时"
        assert task.saved_update_fields == [["status", "error_message"]]

    def test_truncates_reason_to_2000_chars(self):
        task = _FakeReviewTask()
        persist_task_failure(_as_review_task(task), ValueError("x" * 5000))

        assert task.error_message.startswith("ValueError: xxx")
        assert len(task.error_message) == 2000


class TestOpenApiNormalizePersistsFailure:
    """开放 API 的 normalize 失败/成功都要回写任务。"""

    def _run(self, tmp_path: Path, task: Any, *, outcome: Any) -> dict[str, Any]:
        source = tmp_path / "示例合同.docx"
        source.write_bytes(b"placeholder")
        service = FormatTaskService()
        with (
            patch.object(service, "get_task_for_user", return_value=task),
            patch(
                "apps.contract_review.services.format_service.to_media_abs",
                return_value=source,
            ),
            patch(
                "apps.contract_review.services.format_service.normalize_to_media",
                side_effect=outcome if isinstance(outcome, BaseException) else None,
                return_value=None if isinstance(outcome, BaseException) else outcome,
            ),
        ):
            return service.normalize_document(task_id=task.id, user=None, reference_file=None)

    def test_failure_persists_status_and_error_message(self, tmp_path):
        task = _FakeReviewTask()
        result = self._run(tmp_path, task, outcome=RuntimeError("转换失败"))

        assert result["status"] == "failed"
        assert task.status == "failed"
        # 律师只能看到这一行：异常类型名 + 原文都要在
        assert task.error_message.startswith("RuntimeError")
        assert "转换失败" in task.error_message
        assert task.saved_update_fields == [["status", "error_message"]]

    @pytest.mark.django_db
    def test_success_clears_previous_error_message(self, tmp_path):
        task = ReviewTask.objects.create(
            original_file="contract_review/input/示例合同.docx", status="failed", error_message="RuntimeError: 上次失败"
        )
        result = self._run(tmp_path, task, outcome="contract_review/output/示例合同_规范化.docx")

        task.refresh_from_db()
        assert result["status"] == "success"
        assert task.output_file == "contract_review/output/示例合同_规范化.docx"
        # 与 FormatNormalizeAdmin 同口径：成功侧也写 status=completed
        assert task.status == "completed"
        assert task.error_message == ""


class TestAdminBatchNormalizePersistsFailure:
    """admin 批量「格式规范化」动作失败/成功都要回写任务。"""

    def _run(self, tmp_path: Path, task: _FakeReviewTask, *, outcome: Any) -> list[Any]:
        source = tmp_path / "示例合同.docx"
        source.write_bytes(b"placeholder")
        model_admin = ReviewTaskAdmin(ReviewTask, AdminSite())
        with (
            patch.object(model_admin, "message_user") as message_user,
            patch(
                "apps.contract_review.admin.review_task_admin.to_media_abs",
                return_value=source,
            ),
            patch(
                # 动作内部才 import，必须打在源模块上
                "apps.contract_review.services.format_normalizer.normalize_to_media",
                side_effect=outcome if isinstance(outcome, BaseException) else None,
                return_value=None if isinstance(outcome, BaseException) else outcome,
            ),
        ):
            model_admin.normalize_format(RequestFactory().get("/admin/"), [task])
        return cast(list[Any], message_user.call_args_list)

    def test_failure_persists_status_and_error_message(self, tmp_path):
        task = _FakeReviewTask()
        self._run(tmp_path, task, outcome=RuntimeError("转换失败"))

        assert task.status == "failed"
        assert task.error_message.startswith("RuntimeError")
        assert "转换失败" in task.error_message
        assert task.saved_update_fields == [["status", "error_message"]]

    def test_success_clears_previous_error_message(self, tmp_path):
        task = _FakeReviewTask(status="failed", error_message="RuntimeError: 上次失败")
        self._run(tmp_path, task, outcome="contract_review/output/示例合同_规范化.docx")

        assert task.output_file == "contract_review/output/示例合同_规范化.docx"
        assert task.status == "completed"
        assert task.error_message == ""
        assert task.saved_update_fields == [["output_file", "status", "error_message"]]


class TestStripPrefixKeepsHyperlinkTextOnce:
    """前缀剥离只重写 ``para.runs`` 的文本，超链接文字不得被再写一份。"""

    def _make_normalizer(self):
        from apps.contract_review.services.format_normalizer.docx_format_normalizer import DocxFormatNormalizer

        return DocxFormatNormalizer(input_path="/tmp/占位.docx")

    def _add_hyperlink(self, para: Any, text: str) -> None:
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn

        hyperlink = OxmlElement("w:hyperlink")
        hyperlink.set(qn("r:id"), "rId1")
        run = OxmlElement("w:r")
        run_text = OxmlElement("w:t")
        run_text.text = text
        run.append(run_text)
        hyperlink.append(run)
        para._p.append(hyperlink)

    def test_hyperlink_text_survives_once(self):
        from docx import Document

        document = Document()
        para = document.add_paragraph("1. 甲方应")
        self._add_hyperlink(para, "点击这里")
        para.add_run("签署。")

        normalizer = self._make_normalizer()
        normalizer._strip_prefix(para, 0)

        assert para.text.count("点击这里") == 1
        assert not para.text.startswith("1.")
        # run 文本被合并重写，超链接文字留在段尾（语序问题见交付说明，属既有行为）
        assert para.text == "甲方应签署。点击这里"

    def test_plain_paragraph_behaviour_unchanged(self):
        from docx import Document

        document = Document()
        para = document.add_paragraph("一、合同主体")

        normalizer = self._make_normalizer()
        normalizer._strip_prefix(para, 0)

        assert para.text == "合同主体"
